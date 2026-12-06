"""Register an explicit Windows logon task for an already guarded publisher."""
import base64
from contextlib import redirect_stderr, redirect_stdout
import json
import os
from pathlib import Path
import subprocess
import sys
import traceback

from GitFlowCheckoutSync import head, selected_worktree
from GitFlowProcess import process_run


REGISTER = r'''
$ErrorActionPreference = 'Stop'
$plan = [Console]::In.ReadToEnd() | ConvertFrom-Json
$user = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-ScheduledTaskPrincipal -UserId $user.User.Value -LogonType Interactive -RunLevel Limited
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user.Name
$periodic = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(5)) -RepetitionInterval (New-TimeSpan -Minutes 5)
$periodic.Repetition.StopAtDurationEnd = $false
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Disable
$action = New-ScheduledTaskAction -Execute $plan.executable -Argument $plan.arguments -WorkingDirectory $plan.repository
$existing = @(Get-ScheduledTask -TaskPath '\' | Where-Object TaskName -CEQ $plan.name)
if ($existing.Count -gt 1) { throw 'Multiple matching Windows publisher tasks.' }
$report = 'already_registered'
if ($existing.Count -eq 0) {
    Register-ScheduledTask -TaskName $plan.name -TaskPath '\' -Description $plan.description -Action $action -Trigger @($trigger, $periodic) -Principal $principal -Settings $settings | Out-Null
    $report = 'registered'
}
$task = Get-ScheduledTask -TaskName $plan.name -TaskPath '\'
$logonTriggers = @($task.Triggers | Where-Object { $_.CimClass.CimClassName -eq 'MSFT_TaskLogonTrigger' })
$timeTriggers = @($task.Triggers | Where-Object { $_.CimClass.CimClassName -eq 'MSFT_TaskTimeTrigger' })
if ($task.Triggers.Count -ne 2 -or $logonTriggers.Count -ne 1 -or $timeTriggers.Count -ne 1) {
    throw 'Existing Windows task is missing the reviewed logon and periodic triggers. Preserve it for operator review.'
}
$taskUser = $task.Principal.UserId
if ($taskUser -notmatch '^S-\d-') {
    $taskUser = ([Security.Principal.NTAccount]::new($taskUser)).Translate([Security.Principal.SecurityIdentifier]).Value
}
$triggerUser = $logonTriggers[0].UserId
if ($triggerUser -notmatch '^S-\d-') {
    $triggerUser = ([Security.Principal.NTAccount]::new($triggerUser)).Translate([Security.Principal.SecurityIdentifier]).Value
}
if ($task.Description -cne $plan.description -or $task.Actions.Count -ne 1 -or
    $task.Actions[0].Execute -cne $plan.executable -or $task.Actions[0].Arguments -cne $plan.arguments -or
    $task.Actions[0].WorkingDirectory -cne $plan.repository -or $taskUser -cne $user.User.Value -or
    $task.Principal.LogonType.ToString() -ne 'Interactive' -or $task.Principal.RunLevel.ToString() -ne 'Limited' -or
    $triggerUser -cne $user.User.Value -or -not $logonTriggers[0].Enabled -or
    -not $timeTriggers[0].Enabled -or $timeTriggers[0].EndBoundary -or
    $timeTriggers[0].Repetition.Interval -ne 'PT5M' -or $timeTriggers[0].Repetition.Duration -or
    $timeTriggers[0].Repetition.StopAtDurationEnd -or
    $task.Settings.MultipleInstances.ToString() -ne 'IgnoreNew' -or $task.Settings.RestartCount -ne 3 -or
    $task.Settings.RestartInterval -ne 'PT1M' -or $task.Settings.ExecutionTimeLimit -ne 'PT0S' -or
    -not $task.Settings.StartWhenAvailable -or $task.Settings.DisallowStartIfOnBatteries -or
    $task.Settings.StopIfGoingOnBatteries) {
    throw 'Existing Windows task differs from the reviewed publisher plan. Preserve it for operator review.'
}
if ($report -eq 'registered') {
    Enable-ScheduledTask -TaskName $plan.name -TaskPath '\' | Out-Null
    $task = Get-ScheduledTask -TaskName $plan.name -TaskPath '\'
}
if (-not $task.Settings.Enabled) { throw 'The reviewed Windows publisher task is disabled.' }
if ($plan.start -and $task.State -eq 'Ready') {
    Start-ScheduledTask -TaskName $plan.name -TaskPath '\'
    $report = 'start_dispatched'
    $task = Get-ScheduledTask -TaskName $plan.name -TaskPath '\'
}
[ordered]@{state=$report; task=$plan.name; scheduler=($task.State.ToString())} | ConvertTo-Json -Compress
'''


def install(q, root, remote, expected, checkout, start):
    if os.name != 'nt':
        raise q.QueueError('Windows publisher tasks require Windows Task Scheduler.')
    root = q.plain(root)
    common_dir = q.common(root)
    config = q.configuration(root, common_dir=common_dir)
    if config['remote'] != remote or q.digest(config) != expected:
        raise q.QueueError('The selected remote or reviewed publisher configuration changed.')
    if not config.get('runner_source') or not config.get('push_guard_required'):
        raise q.QueueError('Windows tasks require a deployed publisher with mandatory local main protection.')
    q.require_push_guard(q, root, config, common_dir=common_dir)
    control = common_dir / 'gameforge_queue'
    if start and (control / 'stop.json').exists():
        raise q.QueueError('A graceful stop is recorded. Use guarded resume before starting the task.')
    pythonw = q.plain(Path(sys.executable).with_name('pythonw.exe'))
    if not pythonw.is_file():
        raise q.QueueError('Select a Windows Python installation that includes pythonw.exe.')
    arguments = ['-B', config['runner'], '--repository', str(root), '--remote', remote,
                 'windows-task-run', '--operator', '--expected-configuration', expected]
    if checkout:
        selected = selected_worktree(q, root, config, checkout)
        head(q, selected, expected_common=common_dir)
        arguments.extend(['--sync-checkout', str(selected)])
    identity = q.digest(str(common_dir).casefold())[:16]
    plan = dict(name='GitFlow Publisher ' + identity, repository=str(root), executable=str(pythonw),
                arguments=subprocess.list2cmdline(arguments), description='GitFlow publisher for ' + str(common_dir),
                start=start)
    powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    script = base64.b64encode(REGISTER.encode('utf-16-le')).decode('ascii')
    result = process_run([str(powershell), '-NoProfile', '-NonInteractive', '-EncodedCommand', script],
                         input=json.dumps(plan, ensure_ascii=True).encode('ascii'), capture_output=True, timeout=35)
    if result.returncode:
        evidence = Path(config['workspace_root']) / 'windows-task-registration.json'
        q.durable(evidence, dict(task=plan['name'], observed_utc=q.utc(), returncode=result.returncode,
                                 stderr=result.stderr.decode(errors='replace').strip()))
        failure = q.QueueError('Windows task registration could not be verified.')
        failure.diagnostic = dict(q.failure_diagnostic(failure, 'command'), cause_code='windows_task_unverified',
                                  cause=str(failure), evidence_file=str(evidence),
                                  next_action='Review the exact registered task and its settings before dispatch.')
        raise failure
    receipt = json.loads(result.stdout)
    return dict(receipt, repository=str(root), configuration_identity=expected,
                log=str(Path(config['workspace_root']) / 'windows-publisher.log'))


def run(q, root, remote, expected, checkout):
    if os.name != 'nt':
        raise q.QueueError('Windows publisher tasks require Windows Task Scheduler.')
    config = q.configuration(root)
    if (q.digest(config) != expected or config['remote'] != remote
            or not config.get('push_guard_required') or not config.get('runner_source')):
        raise q.QueueError('The Windows publisher task no longer matches the reviewed configuration.')
    q.require_push_guard(q, root, config)
    control = q.common(root) / 'gameforge_queue'
    if (control / 'stop.json').exists():
        return
    os.environ.update(GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never', GIT_OPTIONAL_LOCKS='0')
    path = q.plain(Path(config['workspace_root']) / 'windows-publisher.log')
    with path.open('a', encoding='utf-8', buffering=1) as log, redirect_stdout(log), redirect_stderr(log):
        print(q.utc() + ' Starting the reviewed GitFlow publisher.')
        try:
            q.serve(root, expected, checkout)
        except Exception:
            traceback.print_exc()
            raise
