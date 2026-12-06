# IMPORTANT: This script must comply with GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsTechnicalTechnique.md
# and folder placement rules in GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsFolderStructureTechnique.md.
"""Update an explicitly selected local main worktree from a verified queue delivery."""
from pathlib import Path
import os
import re
import stat

from GitFlowRepairWorkspace import parallel_files


def target_path(queue, root, config, path):
    target = queue.plain(path)
    workspace = queue.plain(config['workspace_root'])
    if target == root or target == workspace or workspace in target.parents or target in workspace.parents:
        raise queue.QueueError('Choose a separate project main worktree outside the publisher workspace.')
    return target


def require_worktree(queue, target, expected_common, fields):
    if (len(fields) != 2 or queue.plain(fields[0]) != target
            or queue.plain(fields[1]) != expected_common):
        raise queue.QueueError('The selected checkout must be an exact worktree of the configured repository.')


def selected_worktree(queue, root, config, path):
    """Require the exact root of a separate linked worktree of the configured repository."""
    target = target_path(queue, root, config, path)
    fields = queue.git(target, 'rev-parse', '--path-format=absolute', '--show-toplevel', '--git-common-dir').splitlines()
    require_worktree(queue, target, queue.common(root), fields)
    return target


def head(queue, target, *, expected_common=None):
    location = []
    if expected_common is not None:
        location = ['--path-format=absolute', '--show-toplevel', '--git-common-dir']
    fields = queue.git(target, 'rev-parse', *location, '--absolute-git-dir', 'HEAD', '--symbolic-full-name', 'HEAD').splitlines()
    if expected_common is not None:
        require_worktree(queue, target, expected_common, fields[:2])
        fields = fields[2:]
    if len(fields) != 3 or fields[2] != 'refs/heads/main':
        raise queue.QueueError('The selected worktree is no longer on main.')
    git_dir = Path(fields[0])
    for name in ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-apply', 'rebase-merge', 'sequencer', 'BISECT_START'):
        if (git_dir / name).exists():
            raise queue.QueueError('Finish the existing Git operation before synchronizing local main.')
    return fields[1]


def snapshot(queue, target, *, refresh_index=False):
    # The real fast-forward needs Git's stat cache refreshed for restored, byte-identical files.
    options = {'env': {'GIT_OPTIONAL_LOCKS': '1'}} if refresh_index else {}
    status = queue.git(target, 'status', '--porcelain=v2', '-z', '--no-renames', '--untracked-files=all', **options)
    names = []
    index = {}
    needs_index = set()
    for entry in filter(None, status.split('\0')):
        if entry.startswith('# '):
            continue
        if entry.startswith('u '):
            raise queue.QueueError('The local index has unresolved entries.')
        if entry.startswith('? '):
            names.append(entry[2:])
            continue
        fields = entry.split(' ', 8)
        if len(fields) != 9 or fields[0] != '1':
            raise queue.QueueError('Unexpected Git status record while preserving local work.')
        mode, identity, name = fields[4], fields[7], fields[8]
        names.append(name)
        if mode == '000000':
            # Git can omit an intent-to-add entry from its porcelain index fields.
            needs_index.add(name)
        else:
            index[name] = f'{mode} {identity} 0'

    def inspect(group):
        observed = {}
        for name in group:
            path, leaf = queue.plain_with_stat(target / name)
            if leaf is None:
                observed[name] = None
            elif stat.S_ISREG(leaf.st_mode):
                observed[name] = queue.file_digest(path)
            else:
                raise queue.QueueError('Review the non-file local change before synchronizing: ' + name)
        return observed

    if len(names) < 128:
        working = inspect(names)
    else:
        workers = 4
        size = (len(names) + workers - 1) // workers
        groups = (names[start:start + size] for start in range(0, len(names), size))
        working = {}
        for observed in parallel_files(inspect, groups):
            working.update(observed)

    if needs_index:
        for row in filter(None, queue.git(target, 'ls-files', '--stage', '-z').split('\0')):
            metadata, name = row.split('\t', 1)
            if name in needs_index:
                index[name] = metadata
    return status, working, index


def overlap(local, incoming):
    if os.name == 'nt':
        local, incoming = {name.casefold() for name in local}, {name.casefold() for name in incoming}
    else:
        local, incoming = set(local), set(incoming)
    local_parents = {str(parent).replace('\\', '/') for name in local for parent in Path(name).parents}
    incoming_parents = {str(parent).replace('\\', '/') for name in incoming for parent in Path(name).parents}
    return sorted((local & incoming) | (local & incoming_parents) | (incoming & local_parents))


def fast_forward(queue, target, before, accepted, expected_common, journal, request):
    if not queue.ancestor(target, before, accepted):
        raise queue.QueueError('Local main diverged from the accepted delivery. Preserve its commits for review.')
    incoming = queue.git(target, 'diff', '--no-renames', '--name-only', '-z', before, accepted).split('\0')
    initial = snapshot(queue, target, refresh_index=True)
    if conflict := overlap(initial[1], filter(None, incoming)):
        raise queue.QueueError('Incoming changes overlap local work: ' + conflict[0])
    status, working, index = initial
    queue.durable(journal, dict(schema=queue.SCHEMA, checkout=str(target), before=before, main=accepted,
                                request=request, snapshot=queue.digest(initial), status_digest=queue.digest(status),
                                working=working, index=index, started_utc=queue.utc()))
    queue.git(target, 'read-tree', '-n', '-m', '-u', before, accepted)
    if snapshot(queue, target) != initial or head(queue, target, expected_common=expected_common) != before:
        raise queue.QueueError('The worktree changed during the fast-forward preflight.')
    queue.git(target, 'merge', '--ff-only', '--no-autostash', '--no-overwrite-ignore', accepted)
    if snapshot(queue, target) != initial or head(queue, target, expected_common=expected_common) != accepted:
        raise queue.QueueError('Post-sync verification found a changed local worktree. Review it before continuing.')
    return len(initial[1])


def sync(queue, root, config, target, recent=None, *, idle_main=None, acknowledge=None):
    """Record a local result without changing the request, its gates or the owner's lease."""
    expected_common = queue.common(root)
    control = expected_common / 'gameforge_queue'
    with queue.exclusive(control / 'checkout_sync.lock'):
        return sync_locked(queue, root, config, target, recent, control / 'checkout_sync.json', expected_common,
                           idle_main, acknowledge=acknowledge)


def observe_remote_main(queue, root, remote, recent):
    """Read fresh main and optionally advertise the recent control ref for a combined object check."""
    main_ref = 'refs/heads/main'
    if not recent:
        return queue.remote_ref(root, remote, main_ref), None

    identifier = recent['id']
    if not isinstance(identifier, str) or not re.fullmatch(r'request_[0-9a-f]{40}', identifier):
        raise queue.QueueError('Checkout synchronization requires an exact recent request identity.')
    request_ref = queue.PREFIX + identifier
    observed = {}
    for row in queue.git(root, 'ls-remote', '--refs', remote, main_ref, request_ref).splitlines():
        fields = row.split()
        if len(fields) != 2:
            raise queue.QueueError('Malformed advertised checkout synchronization ref.')
        identity, reference = fields
        if reference not in (main_ref, request_ref) or reference in observed or not re.fullmatch(r'[0-9a-f]{40}', identity):
            raise queue.QueueError('Unexpected or duplicate advertised checkout synchronization ref.')
        observed[reference] = identity
    main = observed.get(main_ref)
    advertised = [(observed[request_ref], request_ref)] if request_ref in observed else []
    return main, advertised


def save_result(queue, record, previous, result):
    if isinstance(previous, dict) and {key: value for key, value in previous.items() if key != 'observed_utc'} == result:
        return previous
    result['observed_utc'] = queue.utc()
    queue.durable(record, result)
    return result


def retain_legacy_failure(queue, journal, previous, target):
    if (not journal.exists() and isinstance(previous, dict) and previous.get('state') == 'blocked'
            and previous.get('checkout') == str(target) and isinstance(previous.get('detail'), str)
            and previous['detail'].startswith('QueueError: Post-sync verification found a changed local worktree.')):
        queue.durable(journal, dict(schema=queue.SCHEMA, checkout=str(target), before=previous.get('before'),
                                    main=previous.get('main'), request=previous.get('request'), legacy_failure=previous))


def resolve_preservation(queue, journal, pending, target, current, expected_common, acknowledge):
    if (not isinstance(pending, dict) or pending.get('schema') != queue.SCHEMA
            or pending.get('checkout') != str(target)
            or not all(isinstance(pending.get(field), str) and re.fullmatch('[0-9a-f]{40}', pending[field])
                       for field in ('before', 'main'))
            or not isinstance(pending.get('request'), str) or not re.fullmatch('request_[0-9a-f]{40}', pending['request'])
            or current not in (pending['before'], pending['main'])):
        raise queue.QueueError('The pending sync belongs to a different checkout or main commit. Preserve it for review.')
    if acknowledge is not None:
        if acknowledge != queue.digest(pending):
            raise queue.QueueError('The preservation journal changed. Review its current identity before acknowledging.')
        if head(queue, target, expected_common=expected_common) != current:
            raise queue.QueueError('Local main changed during preservation review.')
        archive = journal.with_name('checkout_sync_reviewed_' + acknowledge[:16] + '.json')
        if archive.exists():
            if queue.read_json(archive) != pending:
                raise queue.QueueError('A different local preservation archive exists. Preserve both records.')
        else:
            queue.durable(archive, pending)
        return dict(state='reviewed', main=current, request=pending['request'], review_archive=str(archive))
    if ('legacy_failure' in pending or not isinstance(pending.get('working'), dict)
            or queue.digest(snapshot(queue, target)) != pending.get('snapshot')
            or head(queue, target, expected_common=expected_common) != current):
        raise queue.QueueError('Prior fast-forward preservation remains unverified. Review the retained journal.')
    if current == pending['main']:
        return dict(state='synchronized', before=pending['before'], main=current, request=pending['request'],
                    preserved=len(pending['working']))
    return None


def sync_locked(queue, root, config, target, recent, record, expected_common, idle_main=None, *, acknowledge=None):
    previous = queue.read_json(record) if record.is_file() else None
    journal = queue.plain(record.with_name('checkout_sync_pending.json'))
    result = dict(schema=queue.SCHEMA, checkout=str(target), state='blocked')
    try:
        target = target_path(queue, root, config, target)
        before = head(queue, target, expected_common=expected_common)
        result['before'] = before
        retain_legacy_failure(queue, journal, previous, target)
        if journal.exists():
            pending = queue.read_json(journal)
            resolved = resolve_preservation(queue, journal, pending, target, before, expected_common, acknowledge)
            if resolved is not None:
                result.update(resolved)
                receipt = save_result(queue, record, previous, result)
                journal.unlink()
                return receipt
            journal.unlink()
        elif acknowledge is not None:
            return dict(result, detail='There is no pending local preservation journal to acknowledge.')
        remote = config['remote']
        # The idle observation confirms an already-current checkout. An update uses fresh remote reads.
        if idle_main == (remote, before):
            main, advertised = before, None
        else:
            main, advertised = observe_remote_main(queue, root, remote, recent)
        result['main'] = main
        if not main:
            raise queue.QueueError('The configured remote did not advertise main.')
        use_recent = bool(recent and before != main and recent.get('main_commit') == main)
        if advertised is not None and not use_recent:
            queue.commit_objects(root, remote, [main])
        if before == main:
            if (isinstance(previous, dict) and previous.get('checkout') == str(target)
                    and previous.get('main') == main and previous.get('state') == 'synchronized'):
                return previous
            result['state'] = 'current'
        else:
            if use_recent:
                rows = queue.read_entries(root, remote, advertised, required_commits=(main,))
            else:
                rows = queue.entries(root, remote)
            matches = [(identity, value) for identity, _, value in rows
                       if value['state'] == 'integrated' and value.get('main_commit') == main]
            if len(matches) != 1:
                raise queue.QueueError('Remote main needs one exact integrated queue receipt before local synchronization.')
            identity, value = matches[0]
            result['request'] = value['id']
            if (value.get('pulls', {}).get('publisher') != 'passed' or value.get('candidate') != main
                    or not queue.ancestor(root, value['source'], main)):
                raise queue.QueueError('The integrated request does not prove the exact accepted main.')
            queue.verify_published_evidence(root, identity, value)
            result.update(state='synchronized', preserved=fast_forward(queue, target, before, main, expected_common,
                                                                         journal, value['id']))
    except (queue.QueueError, OSError, ValueError, KeyError, TypeError) as error:
        result.update(state='blocked', detail=type(error).__name__ + ': ' + str(error))
        if journal.exists():
            result['preservation_journal'] = str(journal)
            try:
                result['review_identity'] = queue.digest(queue.read_json(journal))
            except (queue.QueueError, OSError, ValueError):
                pass
    receipt = save_result(queue, record, previous, result)
    if result['state'] == 'synchronized':
        journal.unlink()
    return receipt
