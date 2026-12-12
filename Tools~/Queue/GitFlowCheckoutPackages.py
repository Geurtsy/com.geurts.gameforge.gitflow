# IMPORTANT: This script must comply with GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsTechnicalTechnique.md
# and folder placement rules in GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsFolderStructureTechnique.md.
"""Plan dependency-only Unity checkout updates without serializing local package data into Git."""
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
import re
import shutil
import stat
import uuid

from GitFlowLocalUnityPackages import LOCK, MANIFEST


FILES = (MANIFEST, LOCK)
SPACE = re.compile(r'[ \t\r\n]*')
MISSING = object()


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate Unity package JSON key.')
    return result


def invalid_constant(_):
    raise ValueError('Non-JSON constant in Unity package data.')


DECODER = json.JSONDecoder(object_pairs_hook=unique_object, parse_constant=invalid_constant)


@dataclass(frozen=True)
class Member:
    start: int
    value: int
    end: int
    trailing: int


def members(text, start):
    """Locate members of a JSON object already checked by the decoder."""
    start += 1
    result = {}
    while text[position := SPACE.match(text, start).end()] != '}':
        key, colon = DECODER.raw_decode(text, position)
        value = SPACE.match(text, SPACE.match(text, colon).end() + 1).end()
        _, end = DECODER.raw_decode(text, value)
        delimiter = SPACE.match(text, end).end()
        if text[delimiter] == '}':
            result[key] = Member(start, value, end, end)
            return result, end, delimiter
        result[key] = Member(start, value, end, delimiter)
        start = delimiter + 1
    return result, start, position


@dataclass(frozen=True)
class PackageJson:
    text: str
    data: dict
    start: int
    closing_space: int
    end: int
    entries: dict

    @classmethod
    def load(cls, raw, name):
        text = raw.decode('utf-8')
        start = SPACE.match(text, int(text.startswith('\ufeff'))).end()
        data = DECODER.decode(text[start:])
        if not isinstance(data, dict) or not isinstance(data.get('dependencies'), dict):
            raise ValueError('Unity package JSON has no dependency object.')
        kind = str if name == MANIFEST else dict
        if any(not isinstance(value, kind) for value in data['dependencies'].values()):
            raise ValueError('Unexpected Unity package dependency value.')
        root, _, _ = members(text, start)
        start = root['dependencies'].value
        entries, closing_space, end = members(text, start)
        return cls(text, data, start, closing_space, end, entries)

    @property
    def dependencies(self):
        return self.data['dependencies']

    def with_dependencies(self, accepted, changed, name):
        expected = self.dependencies.copy()
        rows = []
        newline = '\r\n' if '\r\n' in self.text else '\n'

        def upstream_text(start, end):
            return accepted.text[start:end].replace('\r\n', '\n').replace('\n', newline)

        for key, part in self.entries.items():
            if key not in changed:
                rows.append(self.text[part.start:part.trailing])
            elif key in accepted.entries:
                next_part = accepted.entries[key]
                rows.append(self.text[part.start:part.value] + upstream_text(next_part.value, next_part.end)
                            + self.text[part.end:part.trailing])
                expected[key] = accepted.dependencies[key]
            else:
                del expected[key]
        for key, part in accepted.entries.items():
            if key in changed and key not in self.entries:
                rows.append(upstream_text(part.start, part.end))
                expected[key] = accepted.dependencies[key]

        result = (self.text[:self.start + 1] + ','.join(rows)
                  + self.text[self.closing_space:self.end] + self.text[self.end:]).encode('utf-8')
        if canonical(self.load(result, name).data) != canonical(dict(self.data, dependencies=expected)):
            raise ValueError('Reconciled Unity package JSON differs from the exact dependency plan.')
        return result


def canonical(value):
    return MISSING if value is MISSING else json.dumps(value, sort_keys=True, allow_nan=False)


def changed_keys(before, after):
    return {key for key in before.keys() | after.keys()
            if canonical(before.get(key, MISSING)) != canonical(after.get(key, MISSING))}


def reconcile(blobs, overlaps):
    """Return local checkout bytes by path, or decline an ambiguous package pair."""
    try:
        sources = {name: tuple(PackageJson.load(raw, name) for raw in blobs[name]) for name in FILES}
    except (ValueError, UnicodeError, RecursionError):
        return None
    local_keys = set()
    upstream_keys = set()
    edits = {}
    for name, (before, local, accepted) in sources.items():
        local_keys.update(changed_keys(before.dependencies, local.dependencies))
        upstream = changed_keys(before.dependencies, accepted.dependencies)
        upstream_keys.update(upstream)
        if name in overlaps:
            upstream_other = changed_keys(before.data, accepted.data) - {'dependencies'}
            if upstream_other or not upstream:
                return None
            edits[name] = (local, accepted, upstream)
    if local_keys & upstream_keys:
        return None
    return {name: local.with_dependencies(accepted, changed, name)
            for name, (local, accepted, changed) in edits.items()}


def source_entries(queue, target, commit):
    result = {}
    for row in filter(None, queue.git(target, 'ls-tree', '-z', commit, '--', *FILES).split('\0')):
        metadata, name = row.split('\t', 1)
        mode, kind, identity = metadata.split()
        if mode == '100644' and kind == 'blob':
            result[name] = identity
    return result


def plan(queue, target, before, accepted, initial, overlaps):
    """Require the standard tracked Unity pair and unstaged ordinary local files."""
    if queue.git(target, 'diff', '--cached', '--name-only', '--', *FILES):
        return None
    attributes = queue.git(target, 'check-attr', '-z', 'filter', 'working-tree-encoding', '--', *FILES).split('\0')
    if any(value not in ('unspecified', 'unset') for value in attributes[2::3]):
        return None
    old = source_entries(queue, target, before)
    new = source_entries(queue, target, accepted)
    if set(old) != set(FILES) or set(new) != set(FILES):
        return None
    blobs = {}
    for name in FILES:
        path, leaf = queue.plain_with_stat(target / name)
        if leaf is None or not stat.S_ISREG(leaf.st_mode):
            return None
        working = path.read_bytes()
        if name in initial[1] and queue.digest(working) != initial[1][name]:
            return None
        blobs[name] = (queue.run(['git', 'cat-file', 'blob', old[name]], target), working,
                       queue.run(['git', 'cat-file', 'blob', new[name]], target))
    try:
        result = reconcile(blobs, overlaps)
    except (ValueError, RecursionError):
        return None
    if result is not None:
        return {name: (new[name], raw) for name, raw in result.items()}


def create_prepared(queue, target, journal, edits, working):
    """Write a private, recoverable plan outside Git's object database."""
    transaction = uuid.uuid4().hex
    folder = queue.plain(journal.parent / ('checkout_packages_' + transaction))
    index = queue.plain(queue.git(target, 'rev-parse', '--path-format=absolute', '--git-path', 'index'))
    if any(os.stat((target / name).parent).st_dev != os.stat(folder.parent).st_dev for name in edits):
        raise queue.QueueError('Unity package checkout replacements require a shared filesystem with Git metadata.')
    folder.mkdir()
    paths = {}
    for name, (identity, content) in edits.items():
        flush(folder / (str(FILES.index(name)) + '.package'), content)
        paths[name] = dict(blob=identity, original=working[name], merged=queue.digest(content))
    return dict(transaction=transaction, index=queue.file_digest(index), paths=paths)


def flush(path, content):
    with path.open('xb') as output:
        output.write(content)
        output.flush()
        os.fsync(output.fileno())


def handoff(queue, target, journal, pending):
    """Validate the retained private payload location and identity before any recovery."""
    record = pending['package_reconciliation']
    transaction, paths = record['transaction'], record['paths']
    if (not re.fullmatch('[0-9a-f]{32}', transaction) or not paths or set(paths) - set(FILES)
            or not re.fullmatch('[0-9a-f]{64}', record['index'])
            or any(not re.fullmatch('[0-9a-f]{40}', item['blob'])
                   or any(not re.fullmatch('[0-9a-f]{64}', item[name]) for name in ('original', 'merged'))
                   for item in paths.values())):
        raise queue.QueueError('Retained Unity package synchronization evidence is invalid.')
    folder = queue.plain(journal.parent / ('checkout_packages_' + transaction))
    index = queue.plain(queue.git(target, 'rev-parse', '--path-format=absolute', '--git-path', 'index'))
    return paths, folder, index, ('gameforge-checkout:' + transaction + '\n').encode('ascii')


def unpack_paths(queue, target, paths, folder):
    """Replace only expected local bytes, with each logical package file installed atomically."""
    for name, proof in paths.items():
        path = queue.plain(target / name)
        current = queue.file_digest(path)
        if current == proof['merged']:
            continue
        prepared = queue.plain(folder / (str(FILES.index(name)) + '.package'))
        if current != proof['original'] or queue.file_digest(prepared) != proof['merged']:
            raise queue.QueueError('Unity package bytes changed during local synchronization: ' + name)
        prepared.chmod(stat.S_IMODE(path.stat().st_mode))
        os.replace(prepared, path)


def cleanup(folder):
    for name in ('0.package', '1.package', 'merge-index'):
        (folder / name).unlink(missing_ok=True)
    if folder.is_dir():
        folder.rmdir()


@contextmanager
def hold_index(queue, index, marker):
    """Use Git's real lock name while Git reads and writes a private alternate index."""
    lock = queue.plain(index.with_name(index.name + '.lock'))
    try:
        flush(lock, marker)
    except FileExistsError as error:
        raise queue.QueueError('A Git index lock already exists. Preserve it for checkout review.') from error
    try:
        yield
    finally:
        if lock.read_bytes() != marker:
            raise queue.QueueError('The checkout index lock changed during local synchronization.')
        lock.unlink()


def prove(queue, target, alternate, paths, expected, *, merged):
    from GitFlowCheckoutSync import snapshot, without_paths

    env = {'GIT_INDEX_FILE': str(alternate)}
    if queue.digest(without_paths(snapshot(queue, target, index_file=alternate), paths)) != expected:
        raise queue.QueueError('Post-sync verification found a changed local worktree. Review it before continuing.')
    selected = queue.git(target, 'ls-files', '--stage', '-z', '--', *paths, env=env)
    entries = {name: metadata for metadata, name in (row.split('\t', 1) for row in selected.split('\0') if row)}
    for name, proof in paths.items():
        allowed = {proof['merged']} if merged else {proof['original'], proof['merged']}
        if (entries.get(name) != f"100644 {proof['blob']} 0"
                or queue.file_digest(queue.plain(target / name)) not in allowed):
            raise queue.QueueError('Post-sync Unity package preservation could not be verified: ' + name)


def finish(queue, target, pending, expected_common, index, paths, folder):
    from GitFlowCheckoutSync import head

    alternate = queue.plain(folder / 'merge-index')
    if head(queue, target, expected_common=expected_common) != pending['main']:
        raise queue.QueueError('Local main moved before finishing package synchronization.')
    if alternate.is_file():
        if queue.file_digest(index) != pending['package_reconciliation']['index']:
            raise queue.QueueError('The original Git index changed during package synchronization.')
        prove(queue, target, alternate, paths, pending['snapshot'], merged=False)
        unpack_paths(queue, target, paths, folder)
        prove(queue, target, alternate, paths, pending['snapshot'], merged=True)
        if head(queue, target, expected_common=expected_common) != pending['main']:
            raise queue.QueueError('Local main moved while installing the reconciled package files.')
        with alternate.open('r+b') as prepared_index:
            os.fsync(prepared_index.fileno())
        os.replace(alternate, index)
    prove(queue, target, index, paths, pending['snapshot'], merged=True)
    if head(queue, target, expected_common=expected_common) != pending['main']:
        raise queue.QueueError('Local main moved after installing the reconciled package files.')
    cleanup(folder)


def fast_forward(queue, target, journal, pending, initial, expected_common):
    from GitFlowCheckoutSync import head, snapshot

    before, accepted = pending['before'], pending['main']
    paths, folder, index, marker = handoff(queue, target, journal, pending)
    alternate = queue.plain(folder / 'merge-index')
    env = {'GIT_INDEX_FILE': str(alternate)}
    with hold_index(queue, index, marker):
        if (queue.file_digest(index) != pending['package_reconciliation']['index']
                or snapshot(queue, target) != initial
                or head(queue, target, expected_common=expected_common) != before):
            raise queue.QueueError('The worktree changed before package synchronization.')
        shutil.copyfile(index, alternate)
        for name, proof in paths.items():
            queue.git(target, 'update-index', '--cacheinfo', f"100644,{proof['blob']},{name}", env=env)
        # The selected package blobs already match the incoming index, so Git leaves the
        # working copies untouched. Git still owns all other changes and the fast-forward.
        queue.git(target, 'read-tree', '-n', '-m', '-u', before, accepted, env=env)
        if snapshot(queue, target) != initial or head(queue, target, expected_common=expected_common) != before:
            raise queue.QueueError('The worktree changed during package synchronization preflight.')
        queue.git(target, 'merge', '--ff-only', '--no-autostash', '--no-overwrite-ignore', accepted, env=env)
        finish(queue, target, pending, expected_common, index, paths, folder)


def resume(queue, target, journal, pending, current, expected_common):
    from GitFlowCheckoutSync import head, snapshot

    paths, folder, index, marker = handoff(queue, target, journal, pending)
    with hold_index(queue, index, marker):
        if current == pending['main']:
            finish(queue, target, pending, expected_common, index, paths, folder)
            return True
        if (queue.digest(snapshot(queue, target)) not in (pending['original_snapshot'], pending['pre_sync_snapshot'])
                or head(queue, target, expected_common=expected_common) != current):
            raise queue.QueueError('Prior package synchronization remains unverified. Review the retained journal.')
        cleanup(folder)
        return False
