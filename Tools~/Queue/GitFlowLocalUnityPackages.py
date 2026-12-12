"""Select already prepared Unity sources for one publisher-owned native invocation."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import stat


MANIFEST = 'Packages/manifest.json'
LOCK = 'Packages/packages-lock.json'
COMPATIBILITY = 'com.geurts.gameforge.compatibility'
WINDOWS_DIRECTORY_MONITOR_FILE = re.compile(r'~UnityDirMonSyncFile~[0-9a-f]{32}~')


def validate(q, policy):
    """Only the paired native adapter may use an explicitly reviewed local profile."""
    selected = policy.get('local_unity_packages')
    if selected is None:
        return
    if (not isinstance(selected, dict) or set(selected) != {'profile', 'sha256'}
            or not isinstance(selected['profile'], str) or not Path(selected['profile']).is_absolute()
            or not isinstance(selected['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', selected['sha256'])):
        raise q.QueueError('Select an absolute owner-local Unity package profile and its reviewed SHA-256.')
    commands = [check['command'] for check in policy['checks'] if check['kind'] == 'compilation']
    version = policy.get('native_version_command')
    if (not all(native(command, 'compile-project') for command in commands)
            or version and not native(version, 'synchronize-version')):
        raise q.QueueError('Local Unity packages require GitFlow native compilation and version commands.')


def native(command, action):
    return len(command) >= 3 and Path(command[1]).name == 'GitFlowUnity.py' and command[2] == action


def outside_git(q, path):
    """The profile and prepared sources belong outside every Git checkout."""
    path = q.plain(path)
    if any((parent / '.git').exists() for parent in [path, *path.parents] if parent.is_dir()):
        raise q.QueueError('Store local Unity packages and their profile outside Git checkouts.')
    return path


def observe(q, root):
    """Observe complete native source membership and file state without changing package caches."""
    members = {}
    pending = [(os.fspath(root), '')]
    while pending:
        folder, prefix = pending.pop()
        # Recheck the directory before opening it. The enumeration's cached
        # attributes must not send traversal through a replaced junction.
        current = os.lstat(folder)
        if not stat.S_ISDIR(current.st_mode) or getattr(current, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise q.QueueError('Unsupported private Unity package member: ' + folder)
        if prefix:
            members[prefix] = [current.st_size, current.st_mtime_ns]
        windows_package_root = os.name == 'nt' and not prefix
        with os.scandir(folder) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                directory = stat.S_ISDIR(info.st_mode)
                if (len(entry.path) > 259 or entry.name.casefold() == '.git' or stat.S_ISLNK(info.st_mode)
                        or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                        or not (directory or stat.S_ISREG(info.st_mode))):
                    raise q.QueueError('Unsupported private Unity package member: ' + entry.path)
                # Unity briefly creates an empty synchronization file in each watched package root.
                # Keep ordinary files, nested members and reparse points subject to the same checks.
                if (windows_package_root and not directory and info.st_size == 0
                        and WINDOWS_DIRECTORY_MONITOR_FILE.fullmatch(entry.name)):
                    continue
                relative = f'{prefix}/{entry.name}' if prefix else entry.name
                if directory:
                    pending.append((entry.path, relative))
                else:
                    members[relative] = [info.st_size, info.st_mtime_ns]
    return members


def profile(q, selection):
    data = q.reviewed_policy(outside_git(q, selection['profile']), selection['sha256'])
    if (not isinstance(data, dict) or set(data) != {'schema', 'compatibility_revision', 'packages'}
            or type(data['schema']) is not int or data['schema'] != 1 or not isinstance(data['compatibility_revision'], str)
            or not re.fullmatch('[0-9a-f]{40}', data['compatibility_revision'])
            or not isinstance(data['packages'], dict) or not data['packages']):
        raise q.QueueError('Unsupported local Unity package profile.')
    for name, item in data['packages'].items():
        if (not re.fullmatch(r'com\.unity\.[a-z0-9]+(?:[.\-][a-z0-9]+)*', name) or not isinstance(item, dict)
                or set(item) != {'path', 'original_version', 'prepared_version'}
                or not all(isinstance(value, str) and value for value in item.values())
                or not Path(item['path']).is_absolute()
                or not all(re.fullmatch(r'\d+\.\d+\.\d+(?:[.-][\w.-]+)?', item[key])
                           for key in ('original_version', 'prepared_version'))):
            raise q.QueueError('Declare each exact Unity package path and original/prepared version.')
    return data


def prepared_root(q, name, item):
    root = outside_git(q, item['path'])
    if not root.is_dir():
        raise q.QueueError('Prepared Unity package is unavailable: ' + name)
    metadata = q.read_json(q.plain(root / 'package.json'))
    if not isinstance(metadata, dict) or (metadata.get('name'), metadata.get('version')) != (name, item['prepared_version']):
        raise q.QueueError('Prepared Unity package identity changed: ' + name)
    return root


def require_available(q, selection):
    """Check the reviewed profile and package identities before a request is claimed."""
    data = profile(q, selection)
    for name, item in data['packages'].items():
        prepared_root(q, name, item)


@contextmanager
def inputs(q, workspace, evidence, policy, command, session_outputs=(), checkpoint=None):
    """Restore publishable project bytes with the parent-owned session after Unity stops."""
    from GitFlowSession import Snapshot
    selected = (policy or {}).get('local_unity_packages') if any(
        native(command, action) for action in ('compile-project', 'synchronize-version')) else None
    names = list(dict.fromkeys([*session_outputs, *([MANIFEST, LOCK] if selected else [])]))
    snapshot = Snapshot(q, workspace, evidence, names) if names else None
    try:
        if checkpoint is not None:
            checkpoint(evidence, names)
        if not selected:
            yield lambda: None
            return
        data = profile(q, selected)
        manifest = json.loads(snapshot.files[MANIFEST].decode('utf-8-sig'))
        lock = json.loads(snapshot.files[LOCK].decode('utf-8-sig'))['dependencies']
        revision = data['compatibility_revision']
        dependencies = manifest['dependencies']
        if (not dependencies.get(COMPATIBILITY, '').endswith('#' + revision)
                or lock.get(COMPATIBILITY, {}).get('hash') != revision):
            raise q.QueueError('The candidate does not pin the profile’s exact Compatibility release.')
        roots, resolved, inventory = {}, {}, {}
        for name, item in data['packages'].items():
            original = lock.get(name, {})
            if (original.get('version') != item['original_version']
                    or original.get('source') not in {'registry', 'builtin'}
                    or dependencies.get(name, item['original_version']) != item['original_version']):
                raise q.QueueError('The candidate Unity package pin changed: ' + name)
            root = prepared_root(q, name, item)
            roots[name] = root
            resolved[name] = 'file:' + root.as_posix()
            inventory[name] = observe(q, root)
        dependencies.update(resolved)
        manifest_path = q.plain(workspace / MANIFEST)
        manifest_path.write_bytes(q.encoded(manifest).encode('utf-8'))
        invocation_manifest = manifest_path.read_bytes()

        def verify_resolution():
            after = q.read_json(q.plain(workspace / LOCK))['dependencies']
            if (manifest_path.read_bytes() != invocation_manifest or set(after) != set(lock)
                    or any(after[name].get('version') != location or after[name].get('source') != 'local'
                           for name, location in resolved.items())
                    or any({k: v for k, v in after[name].items() if k != 'depth'}
                           != {k: v for k, v in entry.items() if k != 'depth'}
                           for name, entry in lock.items() if name not in resolved)):
                raise q.QueueError('Unity did not resolve the declared local packages and unchanged remaining dependencies.')
            if any(observe(q, root) != inventory[name] for name, root in roots.items()):
                raise q.QueueError('Local Unity package files changed during native validation.')
            q.durable(evidence / 'local-unity-packages.json', dict(schema=1, candidate=snapshot.head,
                profile_sha256=selected['sha256'], compatibility_revision=revision, sources={
                    name: dict(original_version=item['original_version'], prepared_version=item['prepared_version'],
                               member_count=len(inventory[name])) for name, item in data['packages'].items()}))

        yield verify_resolution
    finally:
        if snapshot:
            snapshot.restore()
