"""Built-in Unity publisher policy, read-only defaults and local process observations."""
import ctypes
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import sys


MAX_WORKSPACE_ROOT_LENGTH = 259 - 220


def suggested_workspace(root, common):
    identity = hashlib.sha256(str(common).casefold().encode()).hexdigest()[:10]
    return Path(root.anchor) / ('gfq' + identity)


def validate_workspace(queue, root, path, *, common=None):
    """Check the Unity path budget before creating any owner directories."""
    path = Path(os.path.abspath(path))
    if len(str(path)) > MAX_WORKSPACE_ROOT_LENGTH:
        code = 'publisher_workspace_too_long'
        cause = (f'The processor root must be at most {MAX_WORKSPACE_ROOT_LENGTH} characters. '
                 'Unity requires the remaining path space.')
    else:
        path = queue.plain(path)
        if not path.exists():
            return path
        code = 'publisher_workspace_occupied'
        cause = 'The processor root already exists. GitFlow requires a new path.'

    error = queue.QueueError(cause)
    diagnostic = queue.failure_diagnostic(error, 'command')
    diagnostic.update(cause_code=code, cause=cause,
                      next_action=f'Choose a new processor root of at most {MAX_WORKSPACE_ROOT_LENGTH} characters.')
    try:
        recommended = queue.plain(suggested_workspace(root, common or queue.common(root)))
        if len(str(recommended)) <= MAX_WORKSPACE_ROOT_LENGTH and not recommended.exists():
            diagnostic['workspace_root'] = str(recommended)
            diagnostic['next_action'] = f'Review the available processor root {recommended} and retry setup.'
    except (queue.QueueError, OSError):
        pass
    error.diagnostic = diagnostic
    raise error


def settings(queue, root, remote, active_unity):
    """Reuse exact existing policy or propose a deterministic short root and exact Editor for a new publisher."""
    root = queue.plain(root)
    common = queue.common(root)
    control = common / 'gameforge_queue/configuration.json'
    if control.exists():
        config = queue.configuration(root)
        if config['remote'] != remote:
            raise queue.QueueError('Select the existing publisher remote: ' + config['remote'])
        unity, tests = '', ''
        for check in config['policy']['checks']:
            command = check['command']
            if '--unity' in command:
                unity = command[command.index('--unity') + 1]
            if '--test-filter' in command:
                tests = command[command.index('--test-filter') + 1]
        return dict(state='configured', workspace_root=config['workspace_root'], unity=unity,
                    test_filter=tests or '(existing required validation policy)',
                    automatic_repair=config['policy'].get('repair', {}).get('enabled', False),
                    push_guard_required=config.get('push_guard_required', False),
                    process_health=process_health(queue.read_json(control.with_name('state.json'))) if control.with_name('state.json').exists() else 'not_started',
                    configuration_identity=queue.digest(config), detail='Existing policy retained unchanged.')
    version_file = queue.plain(root / 'ProjectSettings/ProjectVersion.txt')
    if not version_file.is_file():
        raise queue.QueueError('Automatic setup requires a Unity project. Use the reviewed-policy controls for other repositories.')
    match = re.search(r'^m_EditorVersion:\s*(\S+)\s*$', version_file.read_text(encoding='utf-8-sig'), re.M)
    if not match:
        raise queue.QueueError('Cannot determine this project\'s exact Unity Editor version.')
    version = match[1]
    # The active Editor is accepted only when its installation directory matches the selected project.
    candidates = [Path(active_unity)] if active_unity else []
    candidates.append(Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'Unity/Hub/Editor' / version / 'Editor/Unity.exe')
    unity = next((path for path in candidates if path.is_file() and path.parent.parent.name == version), None)
    if unity is None:
        raise queue.QueueError('Install Unity ' + version + ' or select its executable manually in the publisher fields.')
    workspace = validate_workspace(queue, root, suggested_workspace(root, common), common=common)
    initial_version = queue.publisher_base(root, remote, 'ProjectSettings/GeurtsGameForgeQueueVersion.txt')
    return dict(state='new_publisher', workspace_root=str(workspace), unity=str(unity), test_filter='',
                initial_version=initial_version, automatic_repair=False,
                detail='Zero-warning compilation is required. A selected Edit Mode filter adds a required test gate.')


def unity_policy(queue, root, unity, test_filter, repair):
    """Build the same required native policy for CLI and Editor setup."""
    root = queue.plain(root)
    if not (root / 'ProjectSettings/ProjectVersion.txt').is_file():
        raise queue.QueueError('Select the root of a Unity project.')
    editor = queue.plain(unity)
    if not editor.is_file():
        raise queue.QueueError('Select the installed Unity Editor.')
    adapter = str(Path(__file__).with_name('GitFlowUnity.py').resolve())
    shared = ['--repository', '{repository}', '--unity', str(editor), '--evidence', '{evidence}']
    invocation = ['--run', '{run}', '--candidate', '{candidate}']
    checks = [dict(name='compile_project', kind='compilation', inputs=['.'], timeout_seconds=7200,
                   command=[sys.executable, adapter, 'compile-project', *shared, *invocation])]
    if test_filter.strip():
        checks.append(dict(name='validate_project', kind='final', inputs=['.'], timeout_seconds=7200,
                           command=[sys.executable, adapter, 'run-tests', *shared, *invocation,
                                    '--test-filter', test_filter]))
    return dict(schema=1, version_file='ProjectSettings/GeurtsGameForgeQueueVersion.txt', checks=checks,
                native_version_command=[sys.executable, adapter, 'synchronize-version', *shared,
                                        '--version', '{version}'],
                native_version_outputs=['ProjectSettings/ProjectSettings.asset'], repair=repair)


def process_health(processor):
    """Verify a Windows PID's lifetime against its recorded observation without acquiring a queue lock."""
    if processor is None:
        return 'not_started'
    if not isinstance(processor, dict):
        return 'unknown'
    process_id = processor.get('pid')
    if type(process_id) is not int or process_id <= 0 or os.name != 'nt':
        return 'unknown'
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, process_id)
    if not handle:
        return 'not_running' if ctypes.get_last_error() == 87 else 'unknown'
    try:
        code = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
            return 'unknown'
        if code.value != 259:
            return 'not_running'
        created, exited, system, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(system), ctypes.byref(user)):
            return 'unknown'
        if exited.dwHighDateTime or exited.dwLowDateTime:
            return 'not_running'
        born = ((created.dwHighDateTime << 32) | created.dwLowDateTime) / 10000000 - 11644473600
        observed = datetime.fromisoformat(processor['updated_utc'].replace('Z', '+00:00')).astimezone(timezone.utc).timestamp()
        # A reused PID starts after the old observation and cannot stand in for the original publisher.
        return 'running' if born <= observed else 'not_running'
    except (KeyError, ValueError, TypeError, OverflowError):
        return 'unknown'
    finally:
        kernel.CloseHandle(handle)
