# IMPORTANT: This script must comply with GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsTechnicalTechnique.md
# and folder placement rules in GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsFolderStructureTechnique.md.
"""Join the standard native stamp and first compiler gate under the preparing checkpoint."""
from pathlib import Path
import re
import subprocess
import sys
import time
from types import SimpleNamespace
import uuid

from GitFlowInterruptedValidation import version_session_outputs, workspace_identity
from GitFlowLocalUnityPackages import LOCK, MANIFEST, inputs

SETTINGS = 'ProjectSettings/ProjectSettings.asset'
VERSION = 'ProjectSettings/GeurtsGameForgeQueueVersion.txt'
BUNDLE_VERSION = re.compile(rb'(?m)^  bundleVersion: [^\r\n]+')
LFS_HOOKS = {
    'post-commit': 'f3eb4d1f62924c09d481a0563a84b158c66eb2feb3431cfdb3e6760aab4d661d',
    'post-merge': 'cecb594e8fa65831654fc95e96db9f1249e09c52810c6fbb2b428280aac22158',
}
COMMIT_IDENTITY = {
    'GIT_AUTHOR_NAME': '%an', 'GIT_AUTHOR_EMAIL': '%ae', 'GIT_AUTHOR_DATE': '%aI',
    'GIT_COMMITTER_NAME': '%cn', 'GIT_COMMITTER_EMAIL': '%ce', 'GIT_COMMITTER_DATE': '%cI',
}


class SeparateVersionRequired(Exception):
    """A known native output needs the existing separate version adapter."""


def editor_for(policy):
    """Recognize the same supported Unity project/Editor in both declarations."""
    if policy.get('version_file') != VERSION or policy.get('native_version_outputs') != [SETTINGS]:
        return None
    native = policy.get('native_version_command', [])
    first = policy['checks'][0]
    if (first['kind'] != 'compilation' or len(native) != 11 or Path(native[1]).name != 'GitFlowUnity.py'
            or first['command'][:2] != native[:2]):
        return None
    editor = native[6]
    shared = ['--repository', '{repository}', '--unity', editor, '--evidence', '{evidence}']
    if (native[2:] != ['synchronize-version', *shared, '--version', '{version}']
            or first['command'][2:] != ['compile-project', *shared, '--run', '{run}', '--candidate', '{candidate}']):
        return None
    return editor


def history_mode(q, workspace):
    """Choose the version checkout that preserves this repository's standard Git hooks."""
    hooks = q.plain(q.git(workspace, 'rev-parse', '--path-format=absolute', '--git-path', 'hooks'))
    if (q.git(workspace, 'config', '--type=bool', '--default=false', '--get', 'commit.gpgSign') != 'false'
            or q.git(workspace, 'replace', '--list')):
        return None
    if any((hooks / name).exists() for name in ('pre-commit', 'prepare-commit-msg', 'commit-msg')):
        return None
    present = {name: hooks / name for name in LFS_HOOKS if (hooks / name).exists()}
    if not present:
        return 'fast_forward'
    try:
        if any(not q.plain(path).is_file() or q.file_digest(path) != LFS_HOOKS[name]
               for name, path in present.items()):
            return None
        q.git(workspace, 'lfs', 'version')
    except (q.QueueError, OSError):
        return None
    return 'lfs_commit'


def may_use(q, workspace, policy):
    editor = editor_for(policy)
    if editor and policy.get('joined_native_validation') and (mode := history_mode(q, workspace)):
        return editor, mode


def bundle_stamp(original, version):
    result, matches = BUNDLE_VERSION.subn(b'  bundleVersion: ' + version.encode('ascii'), original)
    if matches != 1:
        raise SeparateVersionRequired()
    return result


def verify_stamp(q, workspace, base, candidate, version):
    """Check an exact direct child whose only changes are the two version records."""
    if not isinstance(candidate, str) or not re.fullmatch('[0-9a-f]{40}', candidate):
        raise q.QueueError('Invalid joined version commit identity.')
    if q.git(workspace, 'replace', '--list'):
        raise q.QueueError('Joined version recovery requires unmodified Git object identities.')
    parents = q.git(workspace, 'rev-list', '--parents', '-n', '1', candidate).split()
    changes = q.changed_files(workspace, base, candidate)
    if (parents != [candidate, base]
            or not {VERSION} <= {path for _, path in changes} <= {SETTINGS, VERSION}
            or any(fields[:2] != [':100644', '100644'] for fields, _ in changes)):
        raise q.QueueError('Joined version commit contains a change outside its exact version outputs.')
    before = q.run(['git', 'show', base+':'+SETTINGS], workspace)
    after = q.run(['git', 'show', candidate+':'+SETTINGS], workspace)
    version_file = q.run(['git', 'show', candidate+':'+VERSION], workspace)
    try:
        expected = bundle_stamp(before, version)
    except SeparateVersionRequired as error:
        raise q.QueueError('Joined version commit has no single Unity bundle version.') from error
    if after != expected or version_file.decode('utf-8-sig').strip() != version:
        raise q.QueueError('Joined version commit differs from the Unity stamp and assigned version.')


def commit_with_lfs(q, workspace, base, candidate, version, evidence):
    """Replay the exact prepared object through Git's ordinary commit and post-commit hook."""
    fields = q.git(workspace, 'show', '-s', '--format=' + '%x00'.join(COMMIT_IDENTITY.values()), candidate)
    environment = dict(zip(COMMIT_IDENTITY, fields.split('\0'), strict=True))
    alternate = {'GIT_INDEX_FILE': str(q.plain(evidence / 'materialize-index'))}
    identity = workspace_identity(q, workspace)
    q.git(workspace, 'read-tree', base, env=alternate)
    q.git(workspace, 'restore', '--worktree', '--source=' + candidate, '--', SETTINGS, VERSION, env=alternate)
    # Keep the real index unchanged until Git commits. Interrupted recovery can restore
    # these two unstaged outputs using its existing session snapshot.
    if workspace_identity(q, workspace) != identity:
        raise q.QueueError('Joined version replay changed the original index or parent.')
    q.git(workspace, 'commit', '--only', '-m', 'Assign integration version ' + version,
          '--', SETTINGS, VERSION, env=environment)


def materialize(q, workspace, base, candidate, version, *, mode='fast_forward', evidence=None):
    """Advance only a clean workspace to the verified version commit."""
    verify_stamp(q, workspace, base, candidate, version)
    clean = q.clean(workspace, return_head=True)
    if clean == base:
        if history_mode(q, workspace) != mode:
            raise q.QueueError('Git hooks or commit settings changed during joined versioning; preserve the candidate.')
        if mode == 'lfs_commit':
            commit_with_lfs(q, workspace, base, candidate, version, evidence)
        else:
            q.git(workspace, 'merge', '--ff-only', candidate)
    if q.clean(workspace, return_head=True) != candidate:
        raise q.QueueError('The exact joined version commit could not be checked out.')


def execute(q, workspace, evidence_root, config, eligible, main, version, lease, arm, remember):
    """Return the first gate's result or failure alongside its exact committed candidate."""
    from GitFlowFolderMetadata import prepare as metadata_plan
    import GitFlowUnity as unity

    policy = config['policy']
    editor, mode = eligible
    check = policy['checks'][0]
    head, index = workspace_identity(q, workspace)
    if q.clean(workspace, return_head=True) != head:
        raise q.QueueError('Joined validation requires the exact clean merged source.')
    old = q.plain(workspace / VERSION).read_bytes()
    if old.decode('utf-8-sig').strip() == version:
        return None
    try:
        expected_settings = bundle_stamp(q.plain(workspace / SETTINGS).read_bytes(), version)
    except SeparateVersionRequired:
        return None
    identity = uuid.uuid4().hex
    preparation = q.plain(evidence_root / ('version_' + identity))
    preparation.mkdir(parents=True)
    # The existing route owns metadata generation and any resulting new candidate.
    if metadata_plan(q, workspace, preparation, policy, [SETTINGS], main):
        return None
    originals = preparation / 'version-originals'
    originals.mkdir()
    gate = q.plain(evidence_root / (check['name'] + '_' + identity))
    gate.mkdir()
    names = list(dict.fromkeys([*version_session_outputs(policy), *check.get('session_outputs', [])]))
    args = SimpleNamespace(action='compile-project', repository=str(workspace), unity=editor,
                           evidence=str(gate), run=identity, candidate=None, version=version)
    candidate = None
    error = None
    dismissed = False
    started = q.utc()

    def checkpoint(_folder, outputs):
        q.durable(preparation / 'invocation.json', dict(run=identity, candidate=head, index=index,
                  version=version, session_outputs=outputs, joined=True, history_mode=mode))
        arm(preparation, outputs, joined=True)

    def verify_inputs():
        if workspace_identity(q, workspace) != (head, index):
            raise q.QueueError('Joined compilation observed a changed primary HEAD or index.')
        rows = q.git(workspace, 'status', '--porcelain', '-z', '--untracked-files=all').split('\0')
        if any(row and (not row.startswith(' M ') or row[3:] not in names) for row in rows):
            raise q.QueueError('Joined compilation changed files outside its declared native outputs.')

    def prepare_candidate(deadline):
        nonlocal candidate
        lease.guard()
        # SaveAssets can report the version before Unity's native disk write is visible.
        wait_until = min(deadline, time.monotonic() + 5)
        settings = q.plain(workspace / SETTINGS)
        while settings.read_bytes() != expected_settings:
            lease.guard()
            if time.monotonic() >= wait_until:
                raise SeparateVersionRequired()
            time.sleep(0.1)
        verify_inputs()
        if q.plain(workspace / VERSION).read_bytes() != old:
            raise q.QueueError('Unity changed the controller-owned version record.')
        newline = '\r\n' if b'\r\n' in old else '\n'
        q.plain(workspace / VERSION).write_bytes((version + newline).encode())
        environment = {'GIT_INDEX_FILE': str(preparation / 'version-index')}
        q.git(workspace, 'read-tree', head, env=environment)
        q.git(workspace, 'add', '--', SETTINGS, VERSION, env=environment)
        tree = q.git(workspace, 'write-tree', env=environment)
        stamp = q.git(workspace, 'commit-tree', tree, '-p', head, '-m', 'Assign integration version ' + version,
                      env=environment)
        verify_stamp(q, workspace, head, stamp, version)
        verify_inputs()
        lease.guard()
        remember(stamp)
        candidate = stamp
        return stamp

    try:
        with inputs(q, workspace, originals, policy, check['command'], names, checkpoint) as verify_resolution:
            unity.execute(args, prepare_candidate=prepare_candidate, timeout=check['timeout_seconds'], cancelled=lease.stop)
            verify_inputs()
            if q.plain(workspace / SETTINGS).read_bytes() != expected_settings or \
                    q.plain(workspace / VERSION).read_bytes().decode('utf-8-sig').strip() != version:
                raise q.QueueError('Native compilation changed the prepared version inputs.')
            verify_resolution()
    except SeparateVersionRequired:
        dismissed = True
    except (q.QueueError, unity.QueueError, subprocess.TimeoutExpired) as failure:
        if lease.failure:
            raise
        diagnostic = q.failure_diagnostic(failure, 'required_check', gate, check['name'])
        details = dict(run=identity, candidate=candidate, diagnostic=diagnostic, error=str(failure))
        q.durable(gate / 'failure.json', details)
        q.durable(preparation / 'failure.json', details)
        error = q.GateFailure(str(failure), gate)
        error.diagnostic = diagnostic

    if q.clean(workspace, return_head=True) != head:
        raise q.QueueError('Joined validation did not restore the original merged checkout.')
    if dismissed:
        return None
    if error and candidate is None:
        raise error
    lease.guard()
    materialize(q, workspace, head, candidate, version, mode=mode, evidence=preparation)
    if error:
        return candidate, None, error

    overlay = originals / 'local-unity-packages.json'
    if overlay.is_file():
        # verify_stamp proves this successor changes no package files.
        profile = q.read_json(overlay)
        if profile['candidate'] != head:
            raise q.QueueError('Joined package evidence differs from the restored source.')
        q.durable(gate / overlay.name, dict(profile, candidate=candidate))
    environment = q.gate_environment(workspace, check)
    key = q.input_key(workspace, check, config['policy_hash'], environment)
    q.durable(gate / 'invocation.json', dict(run=identity, candidate=candidate, inputs=key,
              editor=editor, joined_version=version, history_mode=mode, environment=environment, started_utc=started))
    result = q.accept_gate(workspace, gate, check, identity, candidate, key, environment, started)
    return candidate, result, None
