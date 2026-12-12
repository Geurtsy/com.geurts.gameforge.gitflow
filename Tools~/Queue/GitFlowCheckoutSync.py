# IMPORTANT: This script must comply with GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsTechnicalTechnique.md
# and folder placement rules in GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsFolderStructureTechnique.md.
"""Update an explicitly selected local main worktree from a verified queue delivery."""
from pathlib import Path
import os
import re
import stat

from GitFlowRepairWorkspace import parallel_files
import GitFlowCheckoutPackages as packages


UNITY_SETTINGS = 'ProjectSettings/ProjectSettings.asset'
BUNDLE_VERSION = re.compile(rb'(?m)^  bundleVersion: ([0-9]+\.[0-9]+\.[0-9]+)\r?$')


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


def snapshot(queue, target, *, refresh_index=False, index_file=None):
    # The real fast-forward needs Git's stat cache refreshed for restored, byte-identical files.
    env = {'GIT_OPTIONAL_LOCKS': '1'} if refresh_index else {}
    if index_file is not None:
        env['GIT_INDEX_FILE'] = str(index_file)
    status = queue.git(target, 'status', '--porcelain=v2', '-z', '--no-renames', '--untracked-files=all', env=env)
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
        for row in filter(None, queue.git(target, 'ls-files', '--stage', '-z', env=env).split('\0')):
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


def require_windows_checkout_sharing(queue, target, incoming):
    """Detect existing handles that prevent Git from replacing incoming paths."""
    if os.name != 'nt':
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    open_path, close = kernel.CreateFileW, kernel.CloseHandle
    open_path.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    open_path.restype = wintypes.HANDLE
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    invalid_handle = wintypes.HANDLE(-1).value
    delete_access = 0x00010000
    share_read_write_delete = 0x00000007
    open_existing = 3
    open_reparse_point_or_directory = 0x00200000 | 0x02000000
    missing_path = {2, 3, 267}  # File missing, path missing, or a parent is a file.
    sharing_violation = 32
    for name in incoming:
        handle = open_path(str(target / name), delete_access, share_read_write_delete, None,
                           open_existing, open_reparse_point_or_directory, None)
        if handle != invalid_handle:
            if not close(handle):
                raise ctypes.WinError(ctypes.get_last_error())
            continue
        error = ctypes.get_last_error()
        if error == sharing_violation:
            raise queue.QueueError('An incoming file is open without Windows delete sharing: ' + name)
        if error not in missing_path:
            raise queue.QueueError(f'Could not check Windows file sharing for {name}: {ctypes.WinError(error)}')


def generated_bundle_overlap(queue, target, before, accepted, policy, local):
    """Recognize the version-only edit left by an Editor on the previous release."""
    from GitFlowLocalUnityPackages import native

    if (UNITY_SETTINGS not in policy.get('native_version_outputs', [])
            or not native(policy.get('native_version_command') or (), 'synchronize-version')
            or queue.git(target, 'diff', '--cached', '--name-only', '--', UNITY_SETTINGS)):
        return None
    versions = policy['version_file']
    try:
        previous, current, incoming = (queue.git(target, 'show', revision + ':' + versions).strip().encode('ascii')
                                       for revision in (before + '^', before, accepted))
    except (queue.QueueError, UnicodeError):
        return None
    if not all(re.fullmatch(rb'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)', version)
               for version in (previous, current, incoming)):
        return None
    versions_in_order = [tuple(map(int, version.split(b'.'))) for version in (previous, current, incoming)]
    if not versions_in_order[0] < versions_in_order[1] < versions_in_order[2]:
        return None

    path = queue.plain(target / UNITY_SETTINGS)
    working = path.read_bytes()
    if queue.digest(working) != local[1].get(UNITY_SETTINGS):
        return None
    expected = None
    for data, version in ((working, previous),
                          (queue.run(['git', 'show', before + ':' + UNITY_SETTINGS], target), current),
                          (queue.run(['git', 'show', accepted + ':' + UNITY_SETTINGS], target), incoming)):
        data = data.replace(b'\r\n', b'\n')
        if BUNDLE_VERSION.findall(data) != [version]:
            return None
        comparable = BUNDLE_VERSION.sub(b'  bundleVersion: <generated>', data)
        if expected is not None and comparable != expected:
            return None
        expected = comparable
    return dict(path=UNITY_SETTINGS, stale_version=previous.decode('ascii'), installed_version=incoming.decode('ascii'))


def without_paths(local, names):
    status, working, index = local
    parts = [line for line in status.split('\0') if not (line.startswith('1 ') and line.split(' ', 8)[-1] in names)]
    return ('\0'.join(parts), {key: value for key, value in working.items() if key not in names},
            {key: value for key, value in index.items() if key not in names})


def preservation_details(pending):
    result = dict(preserved=len(pending['working']))
    if generated := pending.get('generated_bundle_version'):
        result['generated_bundle_version'] = generated
    if reconciliation := pending.get('package_reconciliation'):
        paths = sorted(reconciliation['paths'])
        result['reconciled_packages'] = paths
        result['preserved'] += len(paths)
    return result


def fast_forward(queue, target, before, accepted, expected_common, journal, request, policy):
    if not queue.ancestor(target, before, accepted):
        raise queue.QueueError('Local main diverged from the accepted delivery. Preserve its commits for review.')
    incoming = [name for name in queue.git(target, 'diff', '--no-renames', '--name-only', '-z', before, accepted).split('\0') if name]
    initial = snapshot(queue, target, refresh_index=True)
    generated = None
    edits = None
    if conflict := overlap(initial[1], incoming):
        supported = set((*packages.FILES, UNITY_SETTINGS)) & initial[1].keys() & set(incoming)
        if conflict != overlap(supported, supported):
            raise queue.QueueError('Incoming changes overlap local work: ' + conflict[0])
        if UNITY_SETTINGS in supported:
            generated = generated_bundle_overlap(queue, target, before, accepted, policy, initial)
            if not generated:
                raise queue.QueueError('Incoming changes overlap local work: ' + UNITY_SETTINGS)
        if package_paths := supported - {UNITY_SETTINGS}:
            edits = packages.plan(queue, target, before, accepted, initial, package_paths)
            if not edits:
                raise queue.QueueError('Incoming changes overlap local work: ' + sorted(package_paths)[0])
    require_windows_checkout_sharing(queue, target, incoming)
    pre_sync = without_paths(initial, {UNITY_SETTINGS}) if generated else initial
    expected = without_paths(pre_sync, edits) if edits else pre_sync
    status, working, index = expected
    pending = dict(schema=queue.SCHEMA, checkout=str(target), before=before, main=accepted,
                   request=request, snapshot=queue.digest(expected), status_digest=queue.digest(status),
                   working=working, index=index, started_utc=queue.utc())
    if generated:
        pending.update(generated_bundle_version=generated, original_snapshot=queue.digest(initial))
    if edits:
        pending.update(package_reconciliation=packages.create_prepared(queue, target, journal, edits, initial[1]),
                       original_snapshot=queue.digest(initial), pre_sync_snapshot=queue.digest(pre_sync))
    queue.durable(journal, pending)
    if generated:
        if head(queue, target, expected_common=expected_common) != before or snapshot(queue, target) != initial:
            raise queue.QueueError('The worktree changed before restoring the stale generated bundle version.')
        queue.git(target, 'restore', '--source=' + before, '--worktree', '--', UNITY_SETTINGS)
        if snapshot(queue, target, refresh_index=True) != pre_sync:
            raise queue.QueueError('The worktree changed while restoring the stale generated bundle version.')
        if edits:
            _, _, index_file, _ = packages.handoff(queue, target, journal, pending)
            pending['package_reconciliation']['index'] = queue.file_digest(index_file)
            queue.durable(journal, pending)
    if edits:
        packages.fast_forward(queue, target, journal, pending, pre_sync, expected_common)
        return preservation_details(pending)
    queue.git(target, 'read-tree', '-n', '-m', '-u', before, accepted)
    if snapshot(queue, target) != expected or head(queue, target, expected_common=expected_common) != before:
        raise queue.QueueError('The worktree changed during the fast-forward preflight.')
    queue.git(target, 'merge', '--ff-only', '--no-autostash', '--no-overwrite-ignore', accepted)
    if snapshot(queue, target) != expected or head(queue, target, expected_common=expected_common) != accepted:
        raise queue.QueueError('Post-sync verification found a changed local worktree. Review it before continuing.')
    return preservation_details(pending)


def sync(queue, root, config, target, recent=None, *, idle_main=None, acknowledge=None):
    """Record a local result without changing the request, its gates or the owner's lease."""
    expected_common = queue.common(root)
    control = expected_common / 'gameforge_queue'
    with queue.exclusive(control / 'checkout_sync.lock'):
        return sync_locked(queue, root, config, target, recent, control / 'checkout_sync.json', expected_common,
                           idle_main, acknowledge=acknowledge)


def checkout_refs(queue, root, remote, request_ids=None):
    """Bind the proposed main and receipt refs to one fresh remote advertisement."""
    main = None
    receipts = []
    for identity, reference in queue.request_refs(root, remote, request_ids, include_main=True):
        if reference == 'refs/heads/main':
            main = identity
        else:
            receipts.append((identity, reference))
    return main, receipts


def observe_checkout(queue, root, remote, before, recent, idle_main):
    if idle_main == (remote, before):
        return before, []
    if recent:
        identifier = recent['id']
        if not isinstance(identifier, str) or not re.fullmatch(r'request_[0-9a-f]{40}', identifier):
            raise queue.QueueError('Checkout synchronization requires an exact recent request identity.')
        main, receipts = checkout_refs(queue, root, remote, (identifier,))
        if main in (None, before, recent.get('main_commit')):
            return main, receipts
    elif idle_main is None or idle_main[0] != remote:
        # Startup and manual sync can establish equality without listing queue history.
        main, receipts = checkout_refs(queue, root, remote, ())
        if main in (None, before):
            return main, receipts
    return checkout_refs(queue, root, remote)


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
    if 'package_reconciliation' in pending:
        if packages.resume(queue, target, journal, pending, current, expected_common):
            return dict(state='synchronized', before=pending['before'], main=current, request=pending['request'],
                        **preservation_details(pending))
        return None
    expected = {pending.get('snapshot')}
    generated = pending.get('generated_bundle_version')
    if generated and current == pending['before']:
        expected.add(pending.get('original_snapshot'))
    if ('legacy_failure' in pending or not isinstance(pending.get('working'), dict)
            or queue.digest(snapshot(queue, target)) not in expected
            or head(queue, target, expected_common=expected_common) != current):
        raise queue.QueueError('Prior fast-forward preservation remains unverified. Review the retained journal.')
    if current == pending['main']:
        return dict(state='synchronized', before=pending['before'], main=current, request=pending['request'],
                    **preservation_details(pending))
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
        main, advertised = observe_checkout(queue, root, remote, before, recent, idle_main)
        result['main'] = main
        if not main:
            raise queue.QueueError('The configured remote did not advertise main.')
        if before == main:
            if (isinstance(previous, dict) and previous.get('checkout') == str(target)
                    and previous.get('main') == main and previous.get('state') == 'synchronized'):
                return previous
            result['state'] = 'current'
        else:
            rows = queue.read_entries(root, remote, advertised, required_commits=(main,))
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
            preservation = fast_forward(queue, target, before, main, expected_common, journal,
                                        value['id'], config['policy'])
            result.update(state='synchronized', **preservation)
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
