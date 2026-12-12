"""Disposable real-Git acceptance for publication, loss recovery and storage risks.

These tests are necessary: source inspection cannot establish atomic remote
arbitration, unchanged-input reuse or recovery after a successful publication.
"""
import json
import re
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import datetime
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest import mock

import GitFlowQueue as queue


class UnityQualificationWorkerSelection(unittest.TestCase):
    def test_worker_request_requires_supported_compatibility_and_available_cpus(self):
        from GitFlowUnity import qualifier_workers

        cases = (
            ('0.5.0', 16, 12),
            ('0.6.1', 16, 12),
            ('0.6.1', 32, 12),
            ('0.6.1', 15, None),
            ('0.6.1', 12, None),
            ('0.6.1', None, None),
            ('0.4.9', 16, None),
            ('0.6.1-preview', 16, None),
        )
        for version, available_cpus, expected in cases:
            with self.subTest(version=version, available_cpus=available_cpus):
                self.assertEqual(qualifier_workers(version, available_cpus), expected)


    def test_failed_qualification_supplies_exact_warning_without_copying_private_inputs(self):
        from types import SimpleNamespace
        import GitFlowUnity as unity

        with tempfile.TemporaryDirectory(prefix='gq_diagnostics_') as temporary:
            root = Path(temporary)
            project, evidence = root / 'Project', root / ('compile_project_' + 'c' * 32)
            project.mkdir()
            editor = root / 'Unity.exe'
            editor.touch()
            package = root / 'Compatibility'
            (package / 'Tools~').mkdir(parents=True)
            (package / 'Tools~/qualify_compilers.py').touch()
            queue.durable(package / 'package.json', dict(name='com.geurts.gameforge.compatibility', version='0.5.0'))
            candidate, run = 'a' * 40, 'b' * 32
            diagnostic = 'Assets/Probe.cs(1,1): error CS0168: variable probe is declared but never used.'

            def process(command, **_options):
                if command[0] == str(editor):
                    (evidence / 'Unity.log').write_text('Native build completed.\n', encoding='utf-8')
                    queue.durable(evidence / 'compilation.json', dict(
                        full_script_rebuild_requested=True, pipeline_started=True, expected_assemblies=2,
                        run=run, candidate=candidate, observed_warnings=0, observed_errors=0,
                        compatibility_package_root=str(package), compatibility_version='0.5.0'))
                    return SimpleNamespace(returncode=0)

                private = Path(command[command.index('--destination') + 1])
                failing, external = private / '0000-Assembly-CSharp', root / 'Outside'
                failing.mkdir(parents=True)
                external.mkdir()
                (failing / 'compiler.log').write_text('Compiler banner\n' + diagnostic + '\n', encoding='utf-8')
                (external / 'compiler.log').write_text('error CS9999: unrelated local content\n', encoding='utf-8')
                for directory in (failing, external):
                    (directory / 'qualification.rsp').write_text('Private compiler arguments\n', encoding='utf-8')
                queue.durable(private / 'qualification.json', dict(
                    passed=False, diagnosticPolicyVersion='native-default-diagnostics-v1',
                    inputsUnchanged=True, diagnosticPolicyCopiesUnchanged=True,
                    nativeResponseCount=2, parallelWorkers=2, assemblies=[
                        dict(assembly='Assembly-CSharp', diagnosticCount=1, exitCode=1,
                             copiedResponse=str(failing / 'qualification.rsp')),
                        dict(assembly='External', diagnosticCount=1, exitCode=1,
                             copiedResponse=str(external / 'qualification.rsp'))]))
                return SimpleNamespace(returncode=1)

            arguments = SimpleNamespace(action='compile-project', repository=str(project), unity=str(editor),
                                        evidence=str(evidence), run=run, candidate=candidate)
            with mock.patch.object(unity, 'process_run', side_effect=process), \
                    mock.patch.object(unity, 'begin_native'), mock.patch.object(unity, 'finish_native'):
                with self.assertRaisesRegex(queue.QueueError, 'Unsuppressed full compiler qualification failed'):
                    unity.execute(arguments)
            flat = evidence / 'compiler-qualification-diagnostics.json'
            report = queue.read_json(flat)
            self.assertEqual((report['run'], report['candidate']), (run, candidate))
            self.assertEqual(report['assemblies'][0]['diagnostics'], [diagnostic])
            self.assertEqual(report['assemblies'][0]['status'], 'complete')
            self.assertEqual(report['assemblies'][1]['status'], 'unavailable')
            self.assertNotIn('unrelated local content', flat.read_text(encoding='utf-8'))
            self.assertNotIn('Private compiler arguments', flat.read_text(encoding='utf-8'))
            self.assertFalse((evidence / 'result.json').exists())
            status = queue.failure_diagnostic(queue.QueueError('Required gate compile_project failed with exit 1;'),
                                              'required_check', evidence, 'compile_project')
            self.assertIn(evidence.name + '/' + flat.name, status['evidence'])


class UnityJoinedCandidateHandoff(unittest.TestCase):
    """Use a contained child and real Git objects to exercise the candidate permit."""

    native = """
import json
from pathlib import Path
import sys
import time
evidence, root, run = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
proof = evidence / 'version-proof.json'
temporary = proof.with_suffix('.pending')
temporary.write_text(json.dumps(dict(protocol=1, project=root, version='1.2.3',
    run=run, api='PlayerSettings.bundleVersion')), encoding='utf-8')
temporary.replace(proof)
permit = evidence / 'joined-candidate.json'
deadline = time.monotonic() + 10
while not permit.is_file() and time.monotonic() < deadline:
    time.sleep(0.03)
if not permit.is_file():
    sys.exit(2)
(evidence / 'permit-read.json').write_bytes(permit.read_bytes())
"""

    def setUp(self):
        from types import SimpleNamespace
        temporary = tempfile.TemporaryDirectory(prefix='gq_joined_')
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name).resolve()
        self.root = directory / 'Repository'
        self.evidence = directory / 'Evidence'
        self.root.mkdir()
        self.evidence.mkdir()
        queue.git(self.root, 'init')
        queue.git(self.root, 'config', 'user.name', 'GitFlow test')
        queue.git(self.root, 'config', 'user.email', 'gitflow@example.invalid')
        queue.git(self.root, 'commit', '--allow-empty', '-m', 'Approve candidate')
        self.candidate = queue.git(self.root, 'rev-parse', 'HEAD')
        self.arguments = SimpleNamespace(run='1' * 32, version='1.2.3')

    def run_handoff(self, run, prepare_candidate):
        import GitFlowUnity as unity
        command = [sys.executable, '-c', self.native, str(self.evidence), str(self.root), run]
        return unity.run_joined(command, self.root, subprocess.DEVNULL, time.monotonic() + 15,
                                self.arguments, self.evidence, prepare_candidate)

    def test_native_proof_precedes_exact_candidate_permit(self):
        def prepare(_deadline):
            self.assertFalse((self.evidence / 'joined-candidate.json').exists())
            self.assertEqual(queue.read_json(self.evidence / 'version-proof.json')['run'], self.arguments.run)
            return self.candidate

        self.assertEqual(self.run_handoff(self.arguments.run, prepare), (0, self.candidate))
        self.assertEqual(queue.read_json(self.evidence / 'permit-read.json'),
                         dict(protocol=1, run=self.arguments.run, version=self.arguments.version,
                              candidate=self.candidate))

    def test_wrong_run_never_reaches_candidate_preparation(self):
        prepare = mock.Mock(return_value=self.candidate)
        with self.assertRaisesRegex(queue.QueueError, 'Native version proof does not match'):
            self.run_handoff('2' * 32, prepare)
        prepare.assert_not_called()
        self.assertFalse((self.evidence / 'joined-candidate.json').exists())

    def test_tree_object_cannot_be_used_as_candidate(self):
        tree = queue.git(self.root, 'rev-parse', 'HEAD^{tree}')
        with self.assertRaisesRegex(queue.QueueError, 'exact committed candidate'):
            self.run_handoff(self.arguments.run, lambda _deadline: tree)
        self.assertFalse((self.evidence / 'joined-candidate.json').exists())


class PackageCheckoutJson(unittest.TestCase):
    def test_disjoint_additions_removals_and_pair_wide_conflicts(self):
        from GitFlowCheckoutPackages import FILES, reconcile

        manifest, lock = FILES
        base = b'{"dependencies":{"remove":"1","shared":"1"}}'
        overlay = b'{"dependencies":{"remove":"1","local" : "file:example" ,"shared":"1"},"someSetting":true}'
        accepted = b'{"dependencies":{"shared":"1","add":"1"}}'
        base_lock = b'{"dependencies":{"shared":{"version":"1"}}}'
        blobs = {manifest: (base, overlay, accepted), lock: (base_lock, base_lock, base_lock)}
        merged = reconcile(blobs, {manifest})
        self.assertEqual(merged[manifest], b'{"dependencies":{"local" : "file:example" ,"shared":"1","add":"1"},"someSetting":true}')

        duplicate = b'{"dependencies":{"shared":"1","shared":"2"}}'
        blobs[manifest] = base, duplicate, accepted
        self.assertIsNone(reconcile(blobs, {manifest}))
        blobs[manifest] = base, overlay.replace(b'"shared":"1"', b'"shared":"2"'), accepted
        blobs[lock] = base_lock, base_lock, base_lock.replace(b'"version":"1"', b'"version":"3"')
        self.assertIsNone(reconcile(blobs, {manifest}))


class QueueAcceptance(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='gq_', dir='C:/' if os.name == 'nt' else None)
        self.root = Path(self.temporary.name)
        self.remote = self.root / 'Remote.git'
        self.repository = self.root / 'Source'
        self.repository.mkdir()
        queue.git(self.root, 'init', '--bare', str(self.remote))
        queue.git(self.repository, 'init', '-b', 'main')
        queue.git(self.repository, 'config', 'user.name', 'GitFlow disposable acceptance')
        queue.git(self.repository, 'config', 'user.email', 'acceptance@example.invalid')
        queue.git(self.repository, 'config', 'core.autocrlf', 'false')
        (self.repository / '.gitignore').write_text('Library/\n')
        (self.repository / 'version.txt').write_text('1.0.0\n')
        (self.repository / 'feature.txt').write_text('base\n')
        (self.repository / 'Gate.py').write_text(
            'import json,sys\nfrom pathlib import Path\n'
            'folder=Path(sys.argv[1]); candidate=sys.argv[2]; run=sys.argv[3]\n'
            'if Path("fail.txt").exists(): raise SystemExit("required gate failed")\n'
            'report=dict(run=run,candidate=candidate,status="passed",warnings=0,errors=0,skipped=0)\n'
            '(folder/"result.json").write_text(json.dumps(report))\n')
        queue.git(self.repository, 'add', '.')
        queue.git(self.repository, 'commit', '-m', 'Initial project')
        queue.git(self.repository, 'remote', 'add', 'origin', str(self.remote))
        queue.git(self.repository, 'push', 'origin', 'main')
        self.base = queue.git(self.repository, 'rev-parse', 'HEAD')
        self.workspace_root = self.root / 'Processor'
        self.policy = dict(schema=1, version_file='version.txt', checks=[dict(name='compile_project', kind='compilation',
            command=['{python}', 'Gate.py', '{evidence}', '{candidate}', '{run}'], inputs=['.'], timeout_seconds=30)])
        queue.configure(self.repository, 'origin', self.workspace_root, self.policy)

    def tearDown(self):
        # Only a temporary root created by this test is cleaned; never user workspaces.
        if not self.root.name.startswith('gq_') or self.root.parent != Path(self.temporary.name).parent:
            raise AssertionError('Unexpected fixture cleanup root')
        self.temporary.cleanup()

    def source(self, name='feature.txt', text='changed\n'):
        queue.git(self.repository, 'switch', '-c', 'worker_' + str(len(queue.entries(self.repository, 'origin'))))
        (self.repository / name).write_text(text)
        queue.git(self.repository, 'add', name)
        queue.git(self.repository, 'commit', '-m', 'Task source')
        return queue.submit(self.repository, 'origin', 'Task', 'patch', 'Focused acceptance change')

    def test_package_checkout_reconciles_and_recovers_exact_published_dependency_edits(self):
        import GitFlowCheckoutPackages as packages
        from GitFlowCheckoutSync import snapshot, sync, without_paths

        config = queue.configuration(self.repository)
        root = self.repository
        local = self.root / 'Local packages'
        queue.git(root, 'switch', '-c', 'unity-packages-seed')
        queue.git(root, 'worktree', 'add', str(local), 'main')
        (root / 'Packages').mkdir()
        manifest, lock = packages.FILES
        base_manifest = b'{\n  "dependencies": {\n    "com.example.release": "1.0.0",\n    "com.example.local": "1.0.0"\n  }\n}\n'
        base_lock = b'{\n  "dependencies": {\n    "com.example.release": {"version": "1.0.0"},\n    "com.example.local": {"version": "1.0.0"}\n  }\n}\n'
        for name, content in zip(packages.FILES, (base_manifest, base_lock)):
            (root / name).write_bytes(content)
        queue.git(root, 'add', *packages.FILES)
        queue.git(root, 'commit', '-m', 'Seed the released Unity package pair')
        queue.submit(root, 'origin', 'Seed Unity packages', 'patch', 'Tracked dependency pair')
        seed = queue.process_once(root)
        self.assertEqual(sync(queue, root, config, local, seed)['state'], 'synchronized')

        private_manifest = base_manifest.replace(b'"com.example.local": "1.0.0"',
                                                 b'"com.example.local": "file:../privately-prepared"')
        private_lock = base_lock.replace(b'"com.example.local": {"version": "1.0.0"}',
                                         b'"com.example.local": { "version": "file:../privately-prepared" }')
        private_manifest = b'\xef\xbb\xbf' + private_manifest.replace(b'\n', b'\r\n')
        for name, content in zip(packages.FILES, (private_manifest, private_lock)):
            (local / name).write_bytes(content)
        (local / 'feature.txt').write_bytes(b'First staged local change\n')
        queue.git(local, 'add', 'feature.txt')
        (local / 'feature.txt').write_bytes(b'Later unstaged local change\n')
        (local / 'draft.txt').write_bytes(b'Untracked local change\n')
        original = without_paths(snapshot(queue, local), packages.FILES)

        queue.git(root, 'switch', '-c', 'unity-packages-release', seed['main_commit'])
        for name, content in zip(packages.FILES, (base_manifest, base_lock)):
            (root / name).write_bytes(content.replace(b'"1.0.0"', b'"2.0.0"', 1))
        (root / 'adopt.txt').write_bytes(b'Other published file\n')
        queue.git(root, 'add', *packages.FILES, 'adopt.txt')
        queue.git(root, 'commit', '-m', 'Advance the independent release pin')
        queue.submit(root, 'origin', 'Advance the dependency', 'patch', 'Disjoint Unity pin')
        accepted = queue.process_once(root)
        self.assertEqual(accepted['state'], 'integrated')

        collision = private_lock.replace(b'"1.0.0"', b'"3.0.0"', 1)
        (local / lock).write_bytes(collision)
        blocked = sync(queue, root, config, local, accepted)
        self.assertIn('Incoming changes overlap local work', blocked['detail'])
        self.assertEqual((local / lock).read_bytes(), collision)
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), seed['main_commit'])
        (local / lock).write_bytes(private_lock)
        hooks = self.root / 'Hooks'
        hooks.mkdir()
        queue.git(local, 'config', 'core.hooksPath', hooks.as_posix())
        post_merge = hooks / 'post-merge'
        post_merge.write_bytes(b'#!/bin/sh\nmkdir -p Library\nprintf "native merge hook\\n" >> Library/post-merge.log\n')
        post_merge.chmod(0o755)

        replace = os.replace

        def interrupt_second_file(source, destination):
            if Path(destination) == local / lock:
                raise PermissionError('Unity reopened the lock file during replacement')
            return replace(source, destination)

        with mock.patch.object(packages.os, 'replace', side_effect=interrupt_second_file):
            interrupted = sync(queue, root, config, local, accepted)
        self.assertEqual(interrupted['state'], 'blocked', interrupted)
        journal = Path(interrupted['preservation_journal'])
        self.assertTrue(journal.is_file())
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), accepted['main_commit'])
        self.assertEqual((local / lock).read_bytes(), private_lock)
        self.assertEqual((local / manifest).read_bytes(), private_manifest.replace(b'"1.0.0"', b'"2.0.0"', 1))
        result = sync(queue, root, config, local, accepted)
        self.assertEqual(result['state'], 'synchronized', result)
        self.assertEqual(result['reconciled_packages'], sorted(packages.FILES))
        self.assertEqual(result['preserved'], 4)
        self.assertEqual((local / lock).read_bytes(), private_lock.replace(b'"1.0.0"', b'"2.0.0"', 1))
        self.assertEqual((local / 'adopt.txt').read_bytes(), b'Other published file\n')
        self.assertEqual(without_paths(snapshot(queue, local), packages.FILES), original)
        self.assertFalse(journal.exists())
        self.assertEqual((local / 'Library/post-merge.log').read_bytes(), b'native merge hook\n')
        self.assertEqual(queue.git(local, 'diff', '--cached', '--name-only'), 'feature.txt')
        for name in packages.FILES:
            data = (local / name).read_bytes()
            unstored = queue.run(['git', 'hash-object', '--stdin'], local, data=data).decode().strip()
            with self.assertRaises(queue.QueueError):
                queue.git(local, 'cat-file', '-e', unstored)

    def test_verified_local_submission_wakes_an_idle_publisher(self):
        from GitFlowProcess import child_process

        control = queue.common(self.repository) / 'gameforge_queue'
        worker = self.root / 'Worker'
        queue.git(self.repository, 'worktree', 'add', '-b', 'wake-worker', str(worker))
        (worker / 'feature.txt').write_text('Wake the publisher.\n')
        queue.git(worker, 'add', 'feature.txt')
        queue.git(worker, 'commit', '-m', 'Local wake acceptance')
        config = queue.configuration(self.repository)
        argv = [sys.executable, '-B', queue.__file__, '--repository', str(self.repository),
                'serve', '--operator', '--expected-configuration', queue.digest(config)]

        def await_state(predicate, timeout):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                self.assertIsNone(publisher.poll(), 'Disposable publisher exited')
                record = control / 'state.json'
                if record.is_file() and predicate(queue.read_json(record)):
                    return
                time.sleep(0.15)
            self.fail('Publisher did not observe the local submission before its normal poll')

        with child_process(argv, cwd=self.repository, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as publisher:
            await_state(lambda record: record['state'] == 'idle' and record['pid'] == publisher.pid, 20)
            self.assertIsNone(queue.submission_wake(control))
            queued = queue.submit(worker, 'origin', 'Local wake', 'patch', 'Change one fixture file', committed_only=True)
            observed = queue.submission_wake(control)
            self.assertIsNotNone(observed)
            await_state(lambda record: record.get('request') == queued['id'] and record['state'] in
                        {'preparing', 'validating', 'publishing', 'integrated'}, 15)
            repeated = queue.submit(worker, 'origin', 'Local wake', 'patch', 'Change one fixture file', committed_only=True)
            self.assertEqual(repeated['id'], queued['id'])
            self.assertEqual(queue.submission_wake(control), observed)
            queue.durable(control / 'stop.json', dict(schema=queue.SCHEMA))
            self.assertEqual(publisher.wait(timeout=30), 0)
        row, = queue.entries(self.repository, 'origin')
        self.assertEqual(row[2]['state'], 'integrated')
        queue.verify_published_evidence(self.repository, row[0], row[2])

    def test_local_wake_write_failure_preserves_verified_submission(self):
        durable = queue.durable

        def fail_only_wake(path, value):
            if path.name == queue.SUBMISSION_WAKE:
                raise OSError('The optional wake file is unavailable')
            return durable(path, value)

        with mock.patch.object(queue, 'durable', side_effect=fail_only_wake):
            queued = self.source()
        row, = queue.entries(self.repository, 'origin')
        self.assertEqual(row[2], queued)
        self.assertEqual(queue.remote_ref(self.repository, 'origin', 'refs/heads/main'), self.base)

    def test_service_sync_preserves_unrelated_changes_in_the_selected_main_worktree(self):
        from GitFlowCheckoutSync import snapshot

        queued = self.source()
        local = self.root / 'Local'
        queue.git(self.repository, 'worktree', 'add', str(local), 'main')
        (local / 'Gate.py').unlink()
        (local / 'staged.txt').write_text('staged bytes')
        queue.git(local, 'add', 'staged.txt')
        (local / 'staged.txt').write_text('newer working bytes')
        (local / 'draft.txt').write_text('untracked bytes')
        drafts = {f'draft-{number:03}.txt': f'untracked draft {number}\n'.encode() for number in range(128)}
        for name, contents in drafts.items():
            (local / name).write_bytes(contents)
        (local / 'Library').mkdir()
        cache = local / 'Library/cache'
        cache.write_bytes(b'ignored bytes')
        with mock.patch.object(queue, 'git', wraps=queue.git) as reads:
            before = snapshot(queue, local)
        self.assertEqual([call.args[1] for call in reads.call_args_list], ['status'])
        self.assertEqual(set(before[1]), {'Gate.py', 'staged.txt', 'draft.txt', *drafts})
        self.assertEqual({name: before[1][name] for name in drafts}, {name: queue.digest(contents) for name, contents in drafts.items()})
        index = queue.git(local, 'ls-files', '--stage', '-z', '--', 'Gate.py', 'staged.txt')
        self.assertEqual(before[2], {name: metadata for metadata, name in
                                    (row.split('\t', 1) for row in index.rstrip('\0').split('\0'))})
        control = queue.common(self.repository) / 'gameforge_queue'
        config = queue.configuration(self.repository)
        process = queue.process_once

        def process_and_stop(root, **options):
            result = process(root, **options)
            queue.durable(control / 'stop.json', dict(schema=queue.SCHEMA))
            return result

        with mock.patch.object(queue, 'process_once', side_effect=process_and_stop):
            queue.serve(self.repository, queue.digest(config), local)
        receipt = queue.read_json(control / 'checkout_sync.json')
        self.assertEqual(receipt['state'], 'synchronized')
        self.assertEqual(receipt['request'], queued['id'])
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), receipt['main'])
        self.assertEqual(snapshot(queue, local), before)
        self.assertEqual(cache.read_bytes(), b'ignored bytes')

    def test_local_sync_refreshes_restored_file_stat_before_fast_forward(self):
        from GitFlowCheckoutSync import snapshot, sync

        self.source()
        local = self.root / 'Local with restored file'
        queue.git(self.repository, 'worktree', 'add', str(local), 'main')
        restored = local / 'feature.txt'
        original = restored.read_bytes()
        restored.write_bytes(b'local draft\n')
        restored.write_bytes(original)
        info = restored.stat()
        os.utime(restored, ns=(info.st_atime_ns, info.st_mtime_ns - 30_000_000_000))
        (local / 'draft.txt').write_bytes(b'unrelated local draft\n')
        self.assertIn('feature.txt', queue.git(local, 'diff-files', '--name-only').splitlines())
        before = snapshot(queue, local)
        self.assertEqual(set(before[1]), {'draft.txt'})
        config = queue.configuration(self.repository)
        accepted = queue.process_once(self.repository)

        result = sync(queue, self.repository, config, local, accepted)

        self.assertEqual(result['state'], 'synchronized', result)
        self.assertEqual(result['main'], accepted['main_commit'])
        self.assertEqual(snapshot(queue, local), before)
        self.assertNotEqual(restored.read_bytes(), original)

    def test_only_exact_stale_generated_bundle_version_can_fast_forward_unstaged_settings(self):
        from GitFlowCheckoutSync import UNITY_SETTINGS, fast_forward, resolve_preservation, snapshot

        settings = self.repository / UNITY_SETTINGS
        settings.parent.mkdir()
        release_text = b'PlayerSettings:\n  bundleVersion: %s\n  companyName: Kept\n'
        revisions = []
        for version in ('1.0.0', '1.0.1', '1.0.2'):
            settings.write_bytes(release_text % version.encode())
            (self.repository / 'version.txt').write_bytes(version.encode() + b'\n')
            queue.git(self.repository, 'add', UNITY_SETTINGS, 'version.txt')
            queue.git(self.repository, 'commit', '-m', 'Generated version ' + version)
            revisions.append(queue.git(self.repository, 'rev-parse', 'HEAD'))
        _, before, accepted = revisions
        queue.git(self.repository, 'switch', '--detach', accepted)
        queue.git(self.repository, 'branch', '-f', 'main', before)
        local = self.root / 'Local'
        queue.git(self.repository, 'worktree', 'add', str(local), 'main')
        config = dict(self.policy, native_version_command=[sys.executable, 'GitFlowUnity.py', 'synchronize-version'],
                      native_version_outputs=[UNITY_SETTINGS])
        journal = self.root / 'pending.json'
        request = 'request_' + '1' * 40
        common = queue.common(local)
        local_settings = local / UNITY_SETTINGS
        (local / 'feature.txt').write_bytes(b'staged local content\n')
        queue.git(local, 'add', 'feature.txt')
        (local / 'feature.txt').write_bytes(b'unstaged local content\n')
        (local / 'draft.txt').write_bytes(b'untracked local content\n')
        untouched = snapshot(queue, local)

        def deliver():
            return fast_forward(queue, local, before, accepted, common, journal, request, config)

        for rejected in (release_text % b'1.0.0' + b'  display: Author edit\n', release_text % b'9.0.0'):
            with self.subTest(rejected=rejected):
                local_settings.write_bytes(rejected)
                with self.assertRaisesRegex(queue.QueueError, 'Incoming changes overlap local work'):
                    deliver()
                self.assertEqual(local_settings.read_bytes(), rejected)
                self.assertFalse(journal.exists())
        stale = release_text % b'1.0.0'
        local_settings.write_bytes(stale)
        queue.git(local, 'add', UNITY_SETTINGS)
        with self.assertRaisesRegex(queue.QueueError, 'Incoming changes overlap local work'):
            deliver()
        queue.git(local, 'restore', '--staged', '--', UNITY_SETTINGS)
        real_git = queue.git

        def interrupt(root, *args, **kwargs):
            if args[0] == 'merge':
                raise queue.QueueError('Interrupted before Git fast-forward')
            return real_git(root, *args, **kwargs)

        with mock.patch.object(queue, 'git', side_effect=interrupt):
            with self.assertRaisesRegex(queue.QueueError, 'Interrupted before Git fast-forward'):
                deliver()
        pending = queue.read_json(journal)
        self.assertEqual(pending['generated_bundle_version']['stale_version'], '1.0.0')
        self.assertEqual(local_settings.read_bytes(), release_text % b'1.0.1')
        self.assertIsNone(resolve_preservation(queue, journal, pending, local, before, common, None))
        local_settings.write_bytes(stale)
        self.assertIsNone(resolve_preservation(queue, journal, pending, local, before, common, None))
        result = deliver()
        count, generated = result['preserved'], result['generated_bundle_version']
        self.assertEqual(count, 2)
        self.assertEqual(generated, dict(path=UNITY_SETTINGS, stale_version='1.0.0', installed_version='1.0.2'))
        self.assertEqual(local_settings.read_bytes(), release_text % b'1.0.2')
        self.assertEqual(snapshot(queue, local), untouched)
        verified = resolve_preservation(queue, journal, queue.read_json(journal), local, accepted, common, None)
        self.assertEqual(verified['generated_bundle_version'], generated)

    @unittest.skipUnless(os.name == 'nt', 'Requires Windows file sharing')
    def test_local_sync_retries_a_locked_incoming_file_without_partial_checkout(self):
        from GitFlowCheckoutSync import snapshot, sync

        self.source()
        local = self.root / 'Local'
        queue.git(self.repository, 'worktree', 'add', str(local), 'main')
        (local / 'draft.txt').write_bytes(b'unrelated local draft\n')
        before = snapshot(queue, local)
        config = queue.configuration(self.repository)
        accepted = queue.process_once(self.repository)
        control = queue.common(self.repository) / 'gameforge_queue'

        with (local / 'feature.txt').open('rb') as held:
            original = held.read()
            blocked = sync(queue, self.repository, config, local, accepted)
            self.assertEqual(blocked['state'], 'blocked', blocked)
            self.assertIn('Windows delete sharing: feature.txt', blocked['detail'])
            self.assertFalse((control / 'checkout_sync_pending.json').exists())
            self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), self.base)
            self.assertEqual(snapshot(queue, local), before)
            self.assertEqual((local / 'feature.txt').read_bytes(), original)

        result = sync(queue, self.repository, config, local, accepted)
        self.assertEqual(result['state'], 'synchronized', result)
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), accepted['main_commit'])
        self.assertEqual(snapshot(queue, local), before)

    def test_local_sync_retains_failed_preservation_until_exact_review(self):
        from GitFlowCheckoutSync import sync

        self.source()
        local = self.root / 'Local preservation'
        queue.git(self.repository, 'worktree', 'add', str(local), 'main')
        draft = local / 'draft.txt'
        original = b'original private draft\n'
        updated = b'new private draft\n'
        draft.write_bytes(original)
        config = queue.configuration(self.repository)
        first = queue.process_once(self.repository)
        command = queue.git

        def save_concurrently(root, *args, **options):
            output = command(root, *args, **options)
            if root == local and args[:2] == ('merge', '--ff-only'):
                draft.write_bytes(updated)
            return output

        with mock.patch.object(queue, 'git', side_effect=save_concurrently):
            failure = sync(queue, self.repository, config, local, first)
        self.assertEqual(failure['state'], 'blocked')
        self.assertIn('Post-sync verification', failure['detail'])
        journal = Path(failure['preservation_journal'])
        stored = queue.read_json(journal)
        self.assertEqual(stored['working']['draft.txt'], queue.digest(original))
        identity = failure['review_identity']
        self.assertEqual(identity, queue.digest(stored))
        self.assertEqual(draft.read_bytes(), updated)

        rechecked = sync(queue, self.repository, config, local, idle_main=('origin', first['main_commit']))
        self.assertEqual((rechecked['state'], rechecked['review_identity']), ('blocked', identity))
        self.source('another.txt')
        later = queue.process_once(self.repository)
        self.assertEqual(later['state'], 'integrated')
        held = sync(queue, self.repository, config, local, later)
        self.assertEqual(held['review_identity'], identity)
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), first['main_commit'])
        self.assertFalse((local / 'another.txt').exists())

        refused = sync(queue, self.repository, config, local, acknowledge='0' * 64)
        self.assertEqual(refused['state'], 'blocked')
        self.assertEqual(queue.read_json(journal), stored)
        reviewed = sync(queue, self.repository, config, local, acknowledge=identity)
        self.assertEqual(reviewed['state'], 'reviewed')
        self.assertFalse(journal.exists())
        self.assertEqual(queue.read_json(Path(reviewed['review_archive'])), stored)
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), first['main_commit'])
        self.assertEqual(sync(queue, self.repository, config, local, later)['state'], 'synchronized')
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), later['main_commit'])
        self.assertEqual(draft.read_bytes(), updated)

    def test_interrupted_local_sync_recovers_exact_preservation_receipt(self):
        from GitFlowCheckoutSync import sync

        self.source()
        local = self.root / 'Local interrupted'
        queue.git(self.repository, 'worktree', 'add', str(local), 'main')
        draft = local / 'draft.txt'
        draft.write_bytes(b'preserved draft\n')
        config = queue.configuration(self.repository)
        accepted = queue.process_once(self.repository)
        durable = queue.durable

        def interrupt_receipt(path, result):
            if path.name == 'checkout_sync.json' and result.get('state') == 'synchronized':
                raise OSError('interrupted receipt')
            return durable(path, result)

        with mock.patch.object(queue, 'durable', side_effect=interrupt_receipt):
            with self.assertRaisesRegex(OSError, 'interrupted receipt'):
                sync(queue, self.repository, config, local, accepted)
        control = queue.common(self.repository) / 'gameforge_queue'
        journal = control / 'checkout_sync_pending.json'
        self.assertTrue(journal.is_file())
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), accepted['main_commit'])
        recovered = sync(queue, self.repository, config, local, idle_main=('origin', accepted['main_commit']))
        self.assertEqual(recovered['state'], 'synchronized')
        self.assertEqual(recovered['request'], accepted['id'])
        self.assertEqual(recovered['preserved'], 1)
        self.assertFalse(journal.exists())
        self.assertEqual(draft.read_bytes(), b'preserved draft\n')

    def test_local_sync_retains_legacy_post_fast_forward_failure(self):
        from GitFlowCheckoutSync import sync

        self.source()
        local = self.root / 'Local legacy'
        queue.git(self.repository, 'worktree', 'add', str(local), 'main')
        config = queue.configuration(self.repository)
        accepted = queue.process_once(self.repository)
        self.assertEqual(sync(queue, self.repository, config, local, accepted)['state'], 'synchronized')
        record = queue.common(self.repository) / 'gameforge_queue' / 'checkout_sync.json'
        prior = queue.read_json(record)
        prior.update(state='blocked', detail='QueueError: Post-sync verification found a changed local worktree. Review it before continuing.')
        queue.durable(record, prior)
        recovered = sync(queue, self.repository, config, local, idle_main=('origin', accepted['main_commit']))
        self.assertEqual(recovered['state'], 'blocked')
        self.assertEqual(queue.read_json(Path(recovered['preservation_journal']))['legacy_failure'], prior)
        self.assertEqual(sync(queue, self.repository, config, local, acknowledge=recovered['review_identity'])['state'], 'reviewed')


    def test_preservation_snapshot_keeps_intent_to_add_and_refuses_unmerged_index(self):
        from GitFlowCheckoutSync import snapshot

        name = 'intent with spaces.txt'
        (self.repository / name).write_bytes(b'work in progress')
        queue.git(self.repository, 'add', '-N', '--', name)
        with mock.patch.object(queue, 'git', wraps=queue.git) as reads:
            _, working, index = snapshot(queue, self.repository)
        self.assertEqual([call.args[1] for call in reads.call_args_list], ['status', 'ls-files'])
        self.assertEqual(working, {name: queue.digest(b'work in progress')})
        actual = queue.git(self.repository, 'ls-files', '--stage', '-z', '--', name)
        self.assertEqual(index, {name: actual.split('\t', 1)[0]})

        blob = queue.git(self.repository, 'rev-parse', 'HEAD:version.txt')
        stages = f'0 {"0" * 40}\tversion.txt\n100644 {blob} 2\tversion.txt\n'.encode('ascii')
        queue.run(['git', 'update-index', '--index-info'], self.repository, data=stages)
        with self.assertRaisesRegex(queue.QueueError, 'local index has unresolved entries'):
            snapshot(queue, self.repository)

    def test_local_sync_reads_head_once_and_rejects_checkout_drift(self):
        from GitFlowCheckoutSync import head

        queue.git(self.repository, 'switch', '-c', 'sync-worker')
        local = self.root / 'Local head'
        queue.git(self.repository, 'worktree', 'add', str(local), 'main')
        with mock.patch.object(queue, 'git', wraps=queue.git) as calls:
            self.assertEqual(head(queue, local), self.base)
            self.assertEqual(calls.call_count, 1)

        queue.git(local, 'switch', '-c', 'other')
        with self.assertRaisesRegex(queue.QueueError, 'no longer on main'):
            head(queue, local)
        queue.git(local, 'switch', '--detach', self.base)
        with self.assertRaisesRegex(queue.QueueError, 'no longer on main'):
            head(queue, local)

        queue.git(local, 'switch', 'main')
        git_dir = Path(queue.git(local, 'rev-parse', '--absolute-git-dir'))
        (git_dir / 'MERGE_HEAD').write_text(self.base + '\n', encoding='ascii')
        with self.assertRaisesRegex(queue.QueueError, 'existing Git operation'):
            head(queue, local)

    def test_local_sync_binds_checkout_identity_in_one_read_and_rechecks_before_merge(self):
        from GitFlowCheckoutSync import sync

        self.source()
        local = self.root / 'Local main'
        queue.git(self.repository, 'worktree', 'add', str(local), 'main')
        config = queue.configuration(self.repository)
        with mock.patch.object(queue, 'git', wraps=queue.git) as reads:
            current = sync(queue, self.repository, config, local, idle_main=('origin', self.base))
        self.assertEqual(current['state'], 'current')
        self.assertEqual(reads.call_count, 2)
        self.assertEqual(reads.call_args_list[0].args, (self.repository, 'rev-parse', '--git-common-dir'))
        target_read = reads.call_args_list[1].args
        self.assertEqual(target_read[0], local)
        self.assertIn('--show-toplevel', target_read)
        self.assertIn('--git-common-dir', target_read)
        self.assertIn('--symbolic-full-name', target_read)

        foreign = self.root / 'Independent main'
        queue.git(self.root, 'clone', '--no-local', '--branch', 'main', str(self.remote), str(foreign))
        queue.git(foreign, 'remote', 'set-url', 'origin', config['remote_url'])
        self.assertEqual(queue.git(foreign, 'rev-parse', 'HEAD'), self.base)
        self.assertEqual(queue.git(foreign, 'remote', 'get-url', 'origin'), config['remote_url'])
        blocked = sync(queue, self.repository, config, foreign, idle_main=('origin', self.base))
        self.assertIn('exact worktree of the configured repository', blocked['detail'])

        accepted = queue.process_once(self.repository)
        foreign_common = queue.common(foreign)
        real_git = queue.git
        dry_runs = []

        def rebind_after_dry_run(root, *arguments, **options):
            if root == local and arguments[0] == 'merge':
                self.fail('A rebound checkout must not be modified')
            output = real_git(root, *arguments, **options)
            if root == local and arguments[:2] == ('read-tree', '-n'):
                dry_runs.append(True)
            if root == local and dry_runs and arguments[0] == 'rev-parse' and '--git-common-dir' in arguments:
                fields = output.splitlines()
                fields[1] = str(foreign_common)
                return '\n'.join(fields)
            return output

        with mock.patch.object(queue, 'git', side_effect=rebind_after_dry_run):
            blocked = sync(queue, self.repository, config, local, accepted)
        self.assertEqual(dry_runs, [True])
        self.assertEqual(blocked['state'], 'blocked')
        self.assertIn('exact worktree of the configured repository', blocked['detail'])
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), self.base)

    def test_idle_consumer_batches_refs_and_rechecks_before_updates(self):
        queue.git(self.repository, 'switch', '-c', 'idle-worker')
        local = self.root / 'Local'
        queue.git(self.repository, 'worktree', 'add', str(local), 'main')
        config = queue.configuration(self.repository)
        control = queue.common(self.repository) / 'gameforge_queue'
        process = queue.process_once
        real_git = queue.git
        advertisements = []
        combined = (queue.PREFIX + '*', 'refs/heads/main')

        def record_refs(root, *arguments, **options):
            if arguments[0] == 'ls-remote':
                advertisements.append(arguments[3:])
            return real_git(root, *arguments, **options)

        def run_service(prepare_delivery):
            def process_and_stop(root, **options):
                if prepare_delivery:
                    accepted = process(root)
                    self.assertEqual(accepted['state'], 'integrated')
                    self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), self.base)
                    advertisements.clear()
                result = process(root, **options)
                expected = accepted['main_commit'] if prepare_delivery else self.base
                self.assertEqual(result, {'state': 'idle', 'observed_main': ('origin', expected)})
                queue.durable(control / 'stop.json', dict(schema=queue.SCHEMA))
                return result

            with mock.patch.object(queue, 'git', side_effect=record_refs):
                with mock.patch.object(queue, 'process_once', side_effect=process_and_stop):
                    queue.serve(self.repository, queue.digest(config), local)
            return queue.read_json(control / 'checkout_sync.json')

        self.assertEqual(run_service(False)['state'], 'current')
        self.assertEqual(advertisements, [('refs/heads/main',), combined])
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), self.base)

        request = self.source()
        queue.resume_service(self.repository, queue.digest(config))
        advertisements.clear()
        synchronized = run_service(True)
        self.assertEqual(advertisements, [combined, combined])
        self.assertEqual(synchronized['state'], 'synchronized')
        self.assertEqual(synchronized['request'], request['id'])
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), synchronized['main'])

    def test_selected_sync_blocks_overlap_and_unreceipted_remote_main(self):
        from GitFlowCheckoutSync import sync

        self.source()
        local = self.root / 'Local'
        queue.git(self.repository, 'worktree', 'add', str(local), 'main')
        config = queue.configuration(self.repository)
        (local / 'feature.txt').write_bytes(b'local feature')
        accepted = queue.process_once(self.repository)
        blocked = sync(queue, self.repository, config, local)
        self.assertEqual(accepted['state'], 'integrated')
        self.assertEqual(blocked['state'], 'blocked')
        self.assertIn('feature.txt', blocked['detail'])
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), self.base)
        self.assertEqual((local / 'feature.txt').read_bytes(), b'local feature')

        # A nonqueue push in this disposable fixture must not advance local main.
        queue.git(self.repository, 'switch', '--detach', accepted['main_commit'])
        queue.git(self.repository, 'commit', '--allow-empty', '-m', 'No queue receipt')
        queue.git(self.repository, 'push', 'origin', 'HEAD:refs/heads/main')
        blocked = sync(queue, self.repository, config, local)
        self.assertEqual(blocked['state'], 'blocked')
        self.assertIn('exact integrated queue receipt', blocked['detail'])
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), self.base)

    def test_recent_consumer_sync_batches_refs_and_tracks_a_later_delivery(self):
        from GitFlowCheckoutSync import sync

        self.source()
        local = self.root / 'Local'
        queue.git(self.repository, 'worktree', 'add', str(local), 'main')
        configuration = queue.configuration(self.repository)
        first = queue.process_once(self.repository)
        first_ref = queue.PREFIX + first['id']
        missing = sync(queue, self.repository, configuration, local, dict(first, id='request_' + '0' * 40))
        self.assertEqual(missing['state'], 'blocked')
        self.assertIn('one exact integrated queue receipt', missing['detail'])
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), self.base)
        real_git = queue.git
        observations = []

        def record_refs(root, *arguments, **options):
            if arguments[0] == 'ls-remote':
                observations.append(arguments[3:])
            return real_git(root, *arguments, **options)

        with mock.patch.object(queue, 'git', side_effect=record_refs):
            synced = sync(queue, self.repository, configuration, local, first)
        self.assertEqual(observations, [(first_ref, 'refs/heads/main')])
        self.assertEqual(synced['state'], 'synchronized')
        self.assertEqual(synced['request'], first['id'])
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), first['main_commit'])

        queue.git(self.repository, 'switch', '--detach', first['main_commit'])
        self.source('later.txt', 'later publication\n')
        second = queue.process_once(self.repository)
        observations.clear()
        with mock.patch.object(queue, 'git', side_effect=record_refs):
            synced = sync(queue, self.repository, configuration, local, first)
        self.assertEqual(observations, [(first_ref, 'refs/heads/main'), (queue.PREFIX + '*', 'refs/heads/main')])
        self.assertEqual(synced['state'], 'synchronized')
        self.assertEqual(synced['request'], second['id'])
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), second['main_commit'])

    def test_recent_consumer_sync_fetches_missing_main_and_receipt_together(self):
        self.consumer_sync_fetches_missing_objects(recent_delivery=True)

    def test_idle_consumer_sync_fetches_missing_main_and_receipt_together(self):
        self.consumer_sync_fetches_missing_objects(recent_delivery=False)

    def consumer_sync_fetches_missing_objects(self, *, recent_delivery):
        from GitFlowCheckoutSync import sync

        receiver = self.root / 'Receiver'
        local = self.root / 'Local'
        queue.git(self.root, 'clone', '--no-local', '--single-branch', '--branch', 'main',
                  str(self.remote), str(receiver))
        queue.git(receiver, 'switch', '--detach', self.base)
        queue.git(receiver, 'worktree', 'add', str(local), 'main')
        self.source()
        configuration = queue.configuration(self.repository)
        recent = queue.process_once(self.repository)
        main = recent['main_commit']
        control = queue.remote_ref(self.repository, 'origin', queue.PREFIX + recent['id'])
        for identity in (main, control):
            with self.assertRaises(queue.QueueError):
                queue.git(receiver, 'cat-file', '-e', identity)
        fetch_head = Path(queue.git(receiver, 'rev-parse', '--path-format=absolute', '--git-path', 'FETCH_HEAD'))
        fetch_head.write_bytes(b'preserve previous fetch observation\n')
        (local / 'draft.txt').write_bytes(b'preserve uncommitted content\n')
        with mock.patch.object(queue, 'run', wraps=queue.run) as calls:
            if recent_delivery:
                result = sync(queue, receiver, configuration, local, recent)
                patterns = [queue.PREFIX + recent['id'], 'refs/heads/main']
            else:
                result = sync(queue, receiver, configuration, local, idle_main=('origin', main))
                patterns = [queue.PREFIX + '*', 'refs/heads/main']
        self.assertEqual([call.args[0] for call in calls.call_args_list if call.args[0][:2] == ['git', 'ls-remote']],
                         [['git', 'ls-remote', '--refs', 'origin', *patterns]])
        fetches = [call for call in calls.call_args_list if call.args[0][:2] == ['git', 'fetch']]
        self.assertEqual(len(fetches), 1)
        self.assertEqual(fetches[0].args[0], ['git', 'fetch', '--no-tags', '--no-write-fetch-head', '--stdin', 'origin'])
        self.assertEqual(fetches[0].kwargs['data'].decode('ascii').splitlines(), [main, control])
        self.assertEqual(result['state'], 'synchronized')
        self.assertEqual(result['request'], recent['id'])
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), main)
        self.assertEqual(fetch_head.read_bytes(), b'preserve previous fetch observation\n')
        self.assertEqual((local / 'draft.txt').read_bytes(), b'preserve uncommitted content\n')

    def unconfirmed_finalization(self, *, lands):
        from GitFlowCheckoutSync import snapshot, sync

        queued = self.source()
        local = self.root / 'Local'
        queue.git(self.repository, 'worktree', 'add', str(local), 'main')
        (local / 'draft.txt').write_text('keep the local draft')
        before = snapshot(queue, local)
        config = queue.configuration(self.repository)
        control = queue.common(self.repository) / 'gameforge_queue'
        real = queue.leases.transport
        request_ref = queue.PREFIX + queued['id']
        attempted = []

        def interrupt(api, root, *args, **options):
            if args[:3] == ('push', '--atomic', 'origin'):
                child, reference = args[3].split(':', 1)
                self.assertEqual(reference, queue.LOCK)
                proposed = queue.read_request(root, child)
                if proposed['state'] == 'released':
                    (terminal, target), = [spec.split(':', 1) for spec in args[4:]]
                    self.assertEqual(target, request_ref)
                    self.assertEqual(queue.read_request(root, terminal)['state'], 'integrated')
                    attempted.append(terminal)
                    if lands:
                        real(api, root, *args, **options)
                        raise subprocess.TimeoutExpired('fixture terminal push acknowledgement', options['timeout'])
                    raise queue.leases.Rejected('Fixture remote rejected the atomic finalization.')
            return real(api, root, *args, **options)

        with mock.patch.object(queue.leases, 'transport', side_effect=interrupt):
            queue.serve(self.repository, queue.digest(config), local)

        self.assertEqual(len(attempted), 1)
        retained = queue.read_json(control / 'lease_failure.json')
        self.assertEqual(retained['targets'], {request_ref: attempted[0]})
        identity, _, value = queue.entries(self.repository, 'origin')[0]
        self.assertEqual(value['id'], queued['id'])
        self.assertEqual(value['state'], 'integrated' if lands else 'published')
        self.assertEqual(identity == attempted[0], lands)
        queue.verify_published_evidence(self.repository, identity, value)
        stopped = queue.read_json(control / 'state.json')
        self.assertEqual(stopped['state'], 'blocked')
        self.assertEqual(stopped['request'], queued['id'])
        self.assertEqual(stopped['candidate'], value['main_commit'])
        self.assertEqual(stopped['diagnostic']['cause_code'], 'ownership_uncertain')
        lease_tip, lease = queue.leases.snapshot(queue, self.repository, 'origin')
        self.assertEqual(lease['state'], 'released' if lands else 'owned')
        if not lands:
            self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), self.base)
            self.assertEqual(snapshot(queue, local), before)
            # The fixture's stopped owner can be reviewed and released by exact ref.
            queue.leases.confirmed_release(queue, self.repository, 'origin', lease_tip)
            with mock.patch.object(queue, 'execute_gate', side_effect=AssertionError('Published work must not compile again')):
                recovered = queue.process_once(self.repository)
            self.assertEqual(recovered['version'], value['version'])
            self.assertEqual(recovered['main_commit'], value['main_commit'])
            self.assertEqual(recovered['receipt'], value['receipt'])
            self.assertEqual(sync(queue, self.repository, config, local, recovered)['state'], 'synchronized')
        synced = queue.read_json(control / 'checkout_sync.json')
        self.assertEqual(synced['state'], 'synchronized')
        self.assertEqual(synced['request'], queued['id'])
        self.assertEqual(queue.git(local, 'rev-parse', 'HEAD'), value['main_commit'])
        self.assertEqual(snapshot(queue, local), before)

    def test_local_sync_recovers_verified_atomic_finalization_with_lost_reply(self):
        self.unconfirmed_finalization(lands=True)

    def test_rejected_atomic_finalization_resumes_existing_publication(self):
        self.unconfirmed_finalization(lands=False)


    def test_portable_push_guard_rejects_direct_main_and_keeps_existing_hook_for_queue_publication(self):
        hooks = queue.common(self.repository) / 'hooks'
        original = hooks / 'pre-push'
        inherited_log = hooks.parent / 'inherited-push-test.log'
        log_path = shlex.quote(inherited_log.as_posix())
        inherited = f'#!/bin/sh\n{{ printf "remote: %s\\n" "$1"; cat; }} >> {log_path}\n'.encode()
        original.write_bytes(inherited)
        original.chmod(0o755)
        config = queue.configuration(self.repository)
        runner = Path(config['runner'])
        def install_guard():
            payload = queue.run([sys.executable, '-B', str(runner), '--repository', str(self.repository), '--remote', 'origin',
                                 'install-push-guard', '--operator', '--expected-configuration', queue.digest(config)],
                                self.repository)
            return json.loads(payload)
        installed = install_guard()
        self.assertEqual(installed['state'], 'installed')
        self.assertTrue(installed['original_preserved'])
        self.assertEqual((hooks / 'pre-push.gitflow-previous').read_bytes(), inherited)
        self.assertEqual(install_guard()['state'], 'already_installed')

        before = queue.remote_ref(self.repository, 'origin', 'refs/heads/main')
        queue.git(self.repository, 'switch', '-c', 'direct-main-probe')
        (self.repository / 'direct.txt').write_text('direct publish attempt')
        queue.git(self.repository, 'add', 'direct.txt')
        queue.git(self.repository, 'commit', '-m', 'Direct publish probe')
        with self.assertRaisesRegex(queue.QueueError, 'Submit the change to the queue'):
            queue.git(self.repository, 'push', 'origin', 'HEAD:refs/heads/main')
        self.assertEqual(queue.remote_ref(self.repository, 'origin', 'refs/heads/main'), before)

        queue.git(self.repository, 'switch', 'main')
        access = self.source()
        result = queue.process_once(self.repository)
        self.assertEqual(result['id'], access['id'])
        self.assertEqual(result['state'], 'integrated')
        self.assertEqual(queue.remote_ref(self.repository, 'origin', 'refs/heads/main'), result['main_commit'])
        transactions = [block.splitlines() for block in inherited_log.read_text().split('remote: origin\n') if block]
        main_updates = [block for block in transactions if any(row.split()[2] == 'refs/heads/main' for row in block)]
        self.assertEqual(len(main_updates), 1)
        self.assertEqual({row.split()[2] for row in main_updates[0]},
                         {'refs/heads/main', queue.LOCK, queue.PREFIX + result['id']})

    def test_idle_pass_uses_locked_git_directory_and_checks_the_effective_push_guard(self):
        from GitFlowPushGuard import install

        guarded = self.root / 'Guarded'
        queue.git(self.root, 'clone', '--branch', 'main', str(self.remote), str(guarded))
        config = queue.configure(guarded, 'origin', self.root / 'Publisher', self.policy, push_guard_required=True)
        self.assertEqual(install(queue, guarded, queue.digest(config))['state'], 'installed')
        repository = queue.common(guarded)
        lock = repository / 'gameforge_queue/processor.lock'
        real_configuration = queue.configuration

        def check_lock(root, **options):
            self.assertEqual(options, {'common_dir': repository})
            with self.assertRaisesRegex(queue.QueueError, 'Another local owner'), queue.exclusive(lock):
                self.fail('The processor must hold the lock before reading its configuration')
            return real_configuration(root, **options)

        with queue.exclusive(repository / 'gameforge_queue/service.lock'), \
                mock.patch.object(queue, 'configuration', side_effect=check_lock), \
                mock.patch.object(queue, 'git', wraps=queue.git) as calls:
            self.assertEqual(queue.process_once(guarded, service_common=repository)['state'], 'idle')
        self.assertEqual([call.args[1:] for call in calls.call_args_list if call.args[1] == 'rev-parse'],
                         [('rev-parse', '--path-format=absolute', '--git-common-dir', '--git-path', 'hooks')])
        self.assertEqual(queue.read_json(repository / 'gameforge_queue/state.json')['state'], 'idle')

        different = queue.common(self.repository)
        with queue.exclusive(different / 'gameforge_queue/service.lock'), \
                mock.patch.object(queue, 'configuration', side_effect=AssertionError('The service common directory changed')):
            with self.assertRaisesRegex(queue.QueueError, 'controller Git directory changed'):
                queue.process_once(guarded, service_common=different)

        hook = repository / 'hooks/pre-push'
        hook.write_bytes(hook.read_bytes() + b'\n# Modified fixture hook.\n')
        with queue.exclusive(repository / 'gameforge_queue/service.lock'), \
                mock.patch.object(queue, 'request_refs', side_effect=AssertionError('An invalid guard must stop the poll')):
            with self.assertRaisesRegex(queue.QueueError, 'differs from its journal'):
                queue.process_once(guarded, service_common=repository)

    def test_changed_controller_directory_fences_the_gate_passed_candidate(self):
        request = self.source()
        original = queue.common(self.repository)
        real_gate = queue.execute_gate
        real_common = queue.common
        compiled = []

        def gate(*arguments, **options):
            result = real_gate(*arguments, **options)
            compiled.append(True)
            return result

        def changed_common(root):
            if root == self.repository and compiled:
                return self.root / 'Changed common directory'
            return real_common(root)

        with mock.patch.object(queue, 'execute_gate', side_effect=gate), \
                mock.patch.object(queue, 'common', side_effect=changed_common):
            with self.assertRaises(queue.leases.LeaseError):
                queue.process_once(self.repository)
        self.assertEqual(compiled, [True])
        retained = queue.read_json(original / 'gameforge_queue/state.json')
        self.assertEqual(retained['state'], 'blocked')
        self.assertEqual(retained['request'], request['id'])
        self.assertIn('controller Git directory changed', retained['detail'])
        self.assertEqual(queue.remote_ref(self.repository, 'origin', 'refs/heads/main'), self.base)
        row, = queue.entries(self.repository, 'origin')
        self.assertEqual(row[2]['state'], 'validating')
        self.assertEqual(queue.git(self.workspace_root / 'Workspace', 'rev-parse', 'HEAD'), row[2]['candidate'])

    def test_fresh_unity_publisher_requires_the_committed_version_seed(self):
        from GitFlowPublisher import settings
        fresh = self.root / 'Fresh'
        queue.git(self.root, 'clone', '--branch', 'main', str(self.remote), str(fresh))
        queue.git(fresh, 'config', 'user.name', 'GitFlow disposable acceptance')
        queue.git(fresh, 'config', 'user.email', 'acceptance@example.invalid')
        project_settings = fresh / 'ProjectSettings'
        project_settings.mkdir()
        (project_settings / 'ProjectVersion.txt').write_text('m_EditorVersion: 6000.6.10f1\n')
        initial = project_settings / 'GeurtsGameForgeQueueVersion.txt'
        initial.write_text('1.2.3\n')
        editor = self.root / '6000.6.10f1' / 'Editor' / 'Unity.exe'
        editor.parent.mkdir(parents=True)
        editor.touch()
        control = queue.common(fresh) / 'gameforge_queue'
        with self.assertRaisesRegex(queue.QueueError, 'ordinary committed version record'):
            settings(queue, fresh, 'origin', str(editor))
        self.assertFalse(control.exists())
        self.assertEqual(initial.read_text(), '1.2.3\n')
        queue.git(fresh, 'add', 'ProjectSettings')
        queue.git(fresh, 'commit', '-m', 'Seed fresh Unity publisher')
        queue.git(fresh, 'push', 'origin', 'main')
        ready = settings(queue, fresh, 'origin', str(editor))
        self.assertEqual(ready['state'], 'new_publisher')
        self.assertEqual(ready['initial_version'], '1.2.3')
        self.assertFalse(ready['automatic_repair'])
        self.assertFalse(control.exists())
        self.assertFalse(Path(ready['workspace_root']).exists())

        from GitFlowPublisher import MAX_WORKSPACE_ROOT_LENGTH, unity_policy, validate_workspace
        from GitFlowProcess import child_process
        import time

        blank_policy = unity_policy(queue, fresh, str(editor), ' ', dict(enabled=False))
        self.assertEqual([item['kind'] for item in blank_policy['checks']], ['compilation'])
        cli = [sys.executable, str(Path(queue.__file__)), '--repository', str(fresh)]
        workspace = self.root / 'UnityPublisher'
        filter_value = 'Game.Tests.Saves;Game.Tests.Lobby'
        setup = [*cli, 'configure-unity', '--workspace-root', str(workspace),
                 '--unity', str(editor), '--test-filter', filter_value, '--require-push-guard']
        def configure_with(*flags, expected_code):
            result = subprocess.run([*setup, *flags], cwd=self.root, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, check=False, timeout=45)
            self.assertEqual(result.returncode, expected_code, (result.stdout, result.stderr))
            return result.stdout

        configure_with(expected_code=2)
        rejected = json.loads(configure_with('--operator', '--enable-repair', expected_code=1))
        self.assertEqual(rejected['state'], 'blocked')
        self.assertFalse(workspace.exists())
        unusable = self.root / ('do-not-echo-this-workspace-' + 'a' * MAX_WORKSPACE_ROOT_LENGTH)
        invalid_setup = list(setup)
        invalid_setup[invalid_setup.index('--workspace-root') + 1] = str(unusable)
        failed = subprocess.run([*invalid_setup, '--operator'], cwd=self.root, capture_output=True, timeout=45)
        self.assertEqual(failed.returncode, 1, (failed.stdout, failed.stderr))
        diagnostic = json.loads(failed.stdout)['diagnostic']
        self.assertEqual(diagnostic['cause_code'], 'publisher_workspace_too_long')
        self.assertIn(str(MAX_WORKSPACE_ROOT_LENGTH), diagnostic['cause'])
        self.assertEqual(diagnostic['workspace_root'], ready['workspace_root'])
        self.assertNotIn(b'do-not-echo-this-workspace', failed.stdout + failed.stderr)
        self.assertFalse(unusable.exists())
        self.assertFalse(control.exists())

        reserved = self.root / 'Reserved'
        reserved.mkdir()
        keepsake = reserved / 'keep.txt'
        keepsake.write_bytes(b'existing workspace content')
        with mock.patch('GitFlowPublisher.suggested_workspace', return_value=reserved):
            with self.assertRaises(queue.QueueError) as occupied:
                settings(queue, fresh, 'origin', str(editor))
        self.assertEqual(occupied.exception.diagnostic['cause_code'], 'publisher_workspace_occupied')
        self.assertNotIn('workspace_root', occupied.exception.diagnostic)
        with self.assertRaises(queue.QueueError) as manual:
            validate_workspace(queue, fresh, reserved)
        self.assertEqual(manual.exception.diagnostic['workspace_root'], ready['workspace_root'])
        self.assertEqual(keepsake.read_bytes(), b'existing workspace content')
        self.assertFalse(control.exists())

        config_reply = json.loads(configure_with('--operator', expected_code=0))
        configured = queue.configuration(fresh)
        identity = queue.digest(configured)
        self.assertEqual(config_reply['configuration_identity'], identity)
        self.assertFalse((control / 'state.json').exists())
        self.assertFalse(configured['policy']['repair']['enabled'])
        self.assertTrue(configured['push_guard_required'])
        self.assertTrue(settings(queue, fresh, 'origin', str(editor))['push_guard_required'])
        compiler, final = configured['policy']['checks']
        native = str(Path(configured['runner']).with_name('GitFlowUnity.py'))
        self.assertEqual(compiler['kind'], 'compilation')
        self.assertEqual(compiler['command'], [sys.executable, native, 'compile-project',
                         '--repository', '{repository}', '--unity', str(editor), '--evidence', '{evidence}',
                         '--run', '{run}', '--candidate', '{candidate}'])
        self.assertEqual(final['kind'], 'final')
        self.assertEqual(final['command'], [sys.executable, native, 'run-tests', *compiler['command'][3:],
                                           '--test-filter', filter_value])
        native_version = configured['policy']['native_version_command']
        self.assertEqual(native_version[:3], [sys.executable, native, 'synchronize-version'])
        self.assertEqual(native_version[-2:], ['--version', '{version}'])
        self.assertEqual(configured['policy']['native_version_outputs'], ['ProjectSettings/ProjectSettings.asset'])
        self.assertEqual(queue.git(fresh, 'status', '--porcelain', '--untracked-files=all'), '')
        self.assertEqual(configured, queue.read_json(workspace / 'ownership.json'))

        serve = [*cli, 'serve', '--operator', '--expected-configuration', identity]
        unguarded = subprocess.run(serve, cwd=self.root, capture_output=True, check=False, timeout=45)
        self.assertEqual(unguarded.returncode, 1, (unguarded.stdout, unguarded.stderr))
        refused = json.loads(unguarded.stdout)
        self.assertEqual(refused['diagnostic']['cause_code'], 'push_guard_unverified')
        self.assertIn('install-push-guard', refused['diagnostic']['next_action'])
        self.assertFalse((control / 'state.json').exists())
        guard = [*cli, 'install-push-guard', '--operator', '--expected-configuration', identity]
        self.assertEqual(json.loads(queue.run(guard, self.root))['state'], 'installed')
        self.assertEqual(queue.digest(queue.configuration(fresh)), identity)

        with child_process(serve, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if (control / 'state.json').is_file():
                    state = queue.read_json(control / 'state.json')
                    if state['state'] == 'idle':
                        break
                if process.poll() is not None:
                    self.fail('The configured publisher exited before reporting idle.')
                time.sleep(0.1)
            else:
                self.fail('The configured publisher never reported idle.')
            self.assertEqual(state['pid'], process.pid)
            queue.run([*cli, 'request-stop', '--operator'], self.root)
            process.communicate(timeout=20)
            self.assertEqual(process.returncode, 0)
        self.assertEqual(queue.read_json(control / 'state.json')['state'], 'stopped')
        guard_hook = queue.common(fresh) / 'hooks' / 'pre-push'
        guard_hook.write_bytes(guard_hook.read_bytes() + b'\n# Changed after stop.\n')
        with self.assertRaisesRegex(queue.QueueError, 'differs from its journal'):
            queue.resume_service(fresh, identity)
        self.assertTrue((control / 'stop.json').is_file())

    def test_submission_batches_preflight_and_reuses_the_existing_request(self):
        (self.repository / 'feature.txt').write_text('Candidate content\n')
        queue.git(self.repository, 'add', 'feature.txt')
        queue.git(self.repository, 'commit', '-m', 'Candidate')
        source = queue.git(self.repository, 'rev-parse', 'HEAD')
        reference = queue.PREFIX + 'request_' + source
        with mock.patch.object(queue, 'git', wraps=queue.git) as calls:
            value = queue.submit_source(self.repository, 'origin', source, 'Task', 'patch', 'Candidate')
        reads = [call.args[1:] for call in calls.call_args_list if call.args[1] == 'ls-remote']
        self.assertEqual(len(reads), 2)
        self.assertIn('refs/heads/main', reads[0])
        self.assertIn('refs/heads/codex/queue/*', reads[0])
        self.assertIn(reference, reads[0])
        self.assertEqual(reads[1], ('ls-remote', '--refs', 'origin', reference))
        self.assertEqual(value['base'], self.base)

        with mock.patch.object(queue, 'git', wraps=queue.git) as calls:
            result = queue.submit_source(self.repository, 'origin', source, 'Retry', 'patch', 'Repeated click')
        self.assertEqual(result, value)
        self.assertEqual(sum(call.args[1] == 'ls-remote' for call in calls.call_args_list), 1)
        self.assertFalse(any(call.args[1] == 'push' for call in calls.call_args_list))

    def test_submission_preflight_preserves_legacy_main_and_dependency_guards(self):
        queue.git(self.repository, 'push', 'origin', self.base + ':refs/heads/codex/queue/legacy')
        with self.assertRaisesRegex(queue.QueueError, 'legacy queue exists'):
            queue.submit_source(self.repository, 'origin', self.base, 'Task', 'patch', 'Candidate')
        queue.git(self.repository, 'push', 'origin', ':refs/heads/codex/queue/legacy')
        with self.assertRaisesRegex(queue.QueueError, 'already on main'):
            queue.submit_source(self.repository, 'origin', self.base, 'Task', 'patch', 'Candidate')
        (self.repository / 'feature.txt').write_text('Candidate content\n')
        queue.git(self.repository, 'add', 'feature.txt')
        queue.git(self.repository, 'commit', '-m', 'Candidate')
        source = queue.git(self.repository, 'rev-parse', 'HEAD')
        with self.assertRaisesRegex(queue.QueueError, 'existing exact request'):
            queue.submit_source(self.repository, 'origin', source, 'Task', 'patch', 'Candidate',
                                dependencies=['request_' + '1' * 40])
        self.assertIsNone(queue.remote_ref(self.repository, 'origin', queue.PREFIX + 'request_' + source))

    def test_submission_reconciles_a_completed_push_without_sending_twice(self):
        (self.repository / 'feature.txt').write_text('Candidate content\n')
        queue.git(self.repository, 'add', 'feature.txt')
        queue.git(self.repository, 'commit', '-m', 'Candidate')
        source = queue.git(self.repository, 'rev-parse', 'HEAD')
        original_git = queue.git

        def lose_acknowledgement(*arguments, **options):
            result = original_git(*arguments, **options)
            if arguments[1] == 'push':
                raise queue.QueueError('Simulated lost acknowledgement')
            return result

        with mock.patch.object(queue, 'git', side_effect=lose_acknowledgement) as calls:
            result = queue.submit_source(self.repository, 'origin', source, 'Task', 'patch', 'Candidate')
        self.assertEqual(result['source'], source)
        self.assertEqual(result['state'], 'queued')
        self.assertEqual(sum(call.args[1] == 'push' for call in calls.call_args_list), 1)
        self.assertEqual(queue.entries(self.repository, 'origin')[0][2], result)

    def test_documentation_publication_is_truthful_and_resumes_without_compilation(self):
        (self.repository / 'Docs').mkdir()
        value = self.source('Docs/GDD.md', '# Snapshot\n')
        with mock.patch.object(queue, 'execute_gate', side_effect=AssertionError('Documentation must not compile')):
            with mock.patch.object(queue, 'synchronize', side_effect=queue.QueueError('Injected pull failure')):
                self.assertRaises(queue.QueueError, queue.process_once, self.repository)
        identity, _, published = queue.entries(self.repository, 'origin')[0]
        self.assertEqual(published['state'], 'published')
        check = published['receipt']['checks'][0]
        self.assertEqual(check['applicability'], 'not_applicable')
        report = json.loads(queue.git(self.repository, 'show', identity + ':0-result.json'))
        self.assertEqual(report['status'], 'not_applicable')
        self.assertNotIn('warnings', report)
        queue.verify_published_evidence(self.repository, identity, published)
        # Even consistently re-hashed portable artifacts must retain their original source proof.
        files = {name: queue.run(['git', 'show', identity + ':' + name], self.repository)
                 for name in ('0-result.json', '0-scope.json')}
        scope = json.loads(files['0-scope.json'])
        scope['paths'] = ['Docs/invented.md']
        files['0-scope.json'] = queue.encoded(scope).encode()
        forged = json.loads(queue.encoded(published))
        forged['receipt']['checks'][0]['artifacts']['scope.json'] = queue.digest(files['0-scope.json'])
        files['receipt.json'] = queue.encoded(forged['receipt']).encode()
        forged_identity = queue.object_commit(self.repository, identity, forged, 'Tampered evidence fixture', files)
        self.assertRaises(queue.QueueError, queue.verify_published_evidence, self.repository, forged_identity, forged)
        with mock.patch.object(queue, 'execute_gate', side_effect=AssertionError('Published work must not compile')):
            result = queue.process_once(self.repository)
        self.assertEqual(result['state'], 'integrated')
        self.assertEqual(result['version'], '1.0.1')
        self.assertTrue(queue.ancestor(self.repository, value['source'], result['main_commit']))

    def test_documentation_classifier_rejects_mixed_imported_binary_and_executable_changes(self):
        docs = self.repository / 'Docs'
        docs.mkdir()
        # A coincidental marker inside Assets must never make imported docs eligible.
        marker = self.repository / 'Assets/ProjectSettings/ProjectVersion.txt'
        marker.parent.mkdir(parents=True)
        marker.write_text('m_EditorVersion: 6000.6.8f1\n')
        queue.git(self.repository, 'add', '.')
        queue.git(self.repository, 'commit', '-m', 'Imported marker fixture')
        for name, raw, mode in [('Docs/GDD.md', b'# safe\n', '100644'),
                                ('Assets/README.md', b'# imported\n', '100644'),
                                ('Assets/Docs/GDD.md', b'# imported nested\n', '100644'),
                                ('Docs/build.rsp', b'/nowarn:all\n', '100644'),
                                ('Docs/data.md', b'bad\0binary', '100644'),
                                ('Docs/run.md', b'# executable\n', '100755')]:
            with self.subTest(path=name):
                before = queue.git(self.repository, 'rev-parse', 'HEAD')
                path = self.repository / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(raw)
                queue.git(self.repository, 'add', name)
                if mode == '100755':
                    queue.git(self.repository, 'update-index', '--chmod=+x', name)
                queue.git(self.repository, 'commit', '-m', 'Classification input')
                head = queue.git(self.repository, 'rev-parse', 'HEAD')
                scope = queue.documentation_scope(self.repository, before, head, head, self.policy, '1.0.0')
                self.assertEqual(scope is not None, name == 'Docs/GDD.md')

    def test_documentation_mixed_code_still_blocks_on_a_single_warning(self):
        (self.repository / 'Docs').mkdir()
        (self.repository / 'Docs/GDD.md').write_text('# Snapshot\n')
        gate = self.repository / 'Gate.py'
        gate.write_text(gate.read_text().replace('warnings=0', 'warnings=1'))
        queue.git(self.repository, 'add', '.')
        queue.git(self.repository, 'commit', '-m', 'Documentation and compiler input')
        queue.submit(self.repository, 'origin', 'GDD title is not classification', 'patch', 'Mixed changes')
        self.assertRaises(queue.QueueError, queue.process_once, self.repository)
        self.assertEqual(queue.remote_ref(self.repository, 'origin', 'refs/heads/main'), self.base)
        self.assertEqual(queue.entries(self.repository, 'origin')[0][2]['state'], 'validation_failed')

    def test_documentation_native_version_exception_rejects_other_player_settings(self):
        root = self.repository / 'Game'
        (root / 'ProjectSettings').mkdir(parents=True)
        (root / 'Docs').mkdir()
        settings = root / 'ProjectSettings/ProjectSettings.asset'
        settings.write_bytes(b'PlayerSettings:\n  bundleVersion: 1.0.0\n  scriptingDefineSymbols: SAFE\n')
        (root / 'ProjectSettings/ProjectVersion.txt').write_text('m_EditorVersion: 6000.6.8f1\n')
        queue.git(self.repository, 'add', '.')
        queue.git(self.repository, 'commit', '-m', 'Native project baseline')
        base = queue.git(self.repository, 'rev-parse', 'HEAD')
        (root / 'Docs/GDD.md').write_text('# Snapshot\n')
        queue.git(self.repository, 'add', '.')
        queue.git(self.repository, 'commit', '-m', 'Nested documentation')
        source = queue.git(self.repository, 'rev-parse', 'HEAD')
        policy = dict(self.policy, native_version_outputs=['Game/ProjectSettings/ProjectSettings.asset'])
        settings.write_bytes(settings.read_bytes().replace(b'1.0.0', b'1.0.1'))
        (self.repository / 'version.txt').write_text('1.0.1\n')
        queue.git(self.repository, 'add', '.')
        queue.git(self.repository, 'commit', '-m', 'Native version stamp')
        candidate = queue.git(self.repository, 'rev-parse', 'HEAD')
        self.assertIsNotNone(queue.documentation_scope(self.repository, base, source, candidate, policy, '1.0.1'))
        settings.write_bytes(settings.read_bytes().replace(b'SAFE', b'CHANGED'))
        queue.git(self.repository, 'add', '.')
        queue.git(self.repository, 'commit', '-m', 'Unsafe settings change')
        candidate = queue.git(self.repository, 'rev-parse', 'HEAD')
        self.assertIsNone(queue.documentation_scope(self.repository, base, source, candidate, policy, '1.0.1'))

    def test_documentation_final_gate_remains_required_unless_explicitly_code_only(self):
        (self.repository / 'Docs').mkdir()
        self.source('Docs/GDD.md', '# Snapshot\n')
        original = queue.configuration(self.repository)
        names = ['compile_project']
        self.assertRaises(queue.QueueError, queue.set_documentation_checks, self.repository, 'stale', names)
        queue.set_documentation_checks(self.repository, queue.digest(original), names)
        changed = queue.configuration(self.repository)
        before = json.loads(queue.encoded(original['policy']))
        after = json.loads(queue.encoded(changed['policy']))
        self.assertTrue(after['checks'][0].pop('code_only'))
        self.assertEqual(before, after)
        # A final check without explicit applicability retains its real command/evidence.
        final = dict(self.policy['checks'][0], name='runtime_gate', kind='final')
        changed['policy']['checks'].append(final)
        changed['policy_hash'] = queue.digest(changed['policy'])
        queue.durable(queue.common(self.repository) / 'gameforge_queue/configuration.json', changed)
        queue.durable(self.workspace_root / 'ownership.json', changed)
        with mock.patch.object(queue, 'execute_gate', wraps=queue.execute_gate) as gates:
            result = queue.process_once(self.repository)
        self.assertEqual(gates.call_count, 1)
        self.assertEqual(result['receipt']['checks'][1]['name'], 'runtime_gate')
        self.assertNotIn('applicability', result['receipt']['checks'][1])
        from GitFlowObserve import projection
        self.assertEqual(projection({'applicability': 'not_applicable'}), {'applicability': 'not_applicable'})
        self.assertEqual(projection({'applicability': 'private raw output'}), {})
        self.policy['checks'][0]['code_only'] = False
        self.assertIs(queue.validate_policy(self.policy), self.policy)
        self.policy['checks'][0]['code_only'] = 'false'
        self.assertRaises(queue.QueueError, queue.validate_policy, self.policy)

    def test_exact_source_is_idempotent_and_delivery_retains_ancestry(self):
        value = self.source()
        again = queue.submit(self.repository, 'origin', 'Other label', 'minor', 'Does not create a duplicate')
        self.assertEqual(value['id'], again['id'])
        self.assertEqual(len(queue.entries(self.repository, 'origin')), 1)
        with mock.patch.object(queue, 'entries', wraps=queue.entries) as reads:
            result = queue.process_once(self.repository)
        self.assertEqual(reads.call_count, 1, 'No second queue scan is needed without dependencies')
        self.assertEqual(result['state'], 'integrated')
        self.assertEqual(result['version'], '1.0.1')
        self.assertTrue(queue.ancestor(self.repository, value['source'], result['main_commit']))
        self.assertEqual(result['pulls']['publisher'], 'passed')
        self.assertEqual(result['pulls']['original'], 'not_on_main')
        integrated = queue.remote_ref(self.repository, 'origin', queue.PREFIX + value['id'])
        published = queue.git(self.repository, 'rev-parse', integrated + '^')
        self.assertEqual(queue.read_request(self.repository, published)['state'], 'published')
        self.assertEqual(queue.read_request(self.repository, integrated)['state'], 'integrated')

        def evidence_tree(identity):
            return [row for row in queue.git(self.repository, 'ls-tree', identity).splitlines()
                    if row.split('\t', 1)[1] != queue.REQUEST]

        self.assertEqual(evidence_tree(integrated), evidence_tree(published))
        queue.verify_published_evidence(self.repository, integrated, result)
        self.assertEqual(queue.process_once(self.repository)['state'], 'idle')

    def test_control_commit_batches_exact_artifacts_in_linked_worktree(self):
        workspace = self.root / 'Linked checkout'
        queue.git(self.repository, 'worktree', 'add', '--detach', str(workspace), self.base)
        queue.git(self.repository, 'config', 'core.autocrlf', 'true')
        (workspace / 'feature.txt').write_bytes(b'locally staged\r\n')
        queue.git(workspace, 'add', 'feature.txt')
        (workspace / 'retained.txt').write_bytes(b'untracked')
        git_dir = Path(queue.git(workspace, 'rev-parse', '--absolute-git-dir'))
        fetch_head = git_dir / 'FETCH_HEAD'
        fetch_head.write_bytes(b'retained fetch evidence\n')
        before_index = (git_dir / 'index').read_bytes()
        before_status = queue.git(workspace, 'status', '--porcelain=v1')

        original = b'unchanged receipt evidence'
        inherited = {'retained.json': queue.run(['git', 'hash-object', '-w', '--stdin'], workspace, data=original).decode().strip()}
        artifacts = {'portable.txt': b'first\r\nsecond\n', 'empty.txt': b'', 'binary.bin': b'\0\xff\n'}
        value = {'schema': queue.SCHEMA, 'state': 'published'}
        with mock.patch.object(queue, 'run', wraps=queue.run) as commands:
            batched = queue.object_commit(workspace, self.base, value, 'Batched artifacts', artifacts, inherited)
        hashes = [call for call in commands.call_args_list if 'hash-object' in call.args[0]]
        self.assertEqual(len(hashes), 1)
        self.assertIn('--no-filters', hashes[0].args[0])
        self.assertFalse(hashes[0].args[1].exists())

        with mock.patch.object(queue, 'write_control_blob_batch', side_effect=OSError('Scratch storage unavailable')):
            direct = queue.object_commit(workspace, self.base, value, 'Direct artifacts', artifacts, inherited)
        self.assertEqual(queue.git(workspace, 'rev-parse', batched + '^{tree}'),
                         queue.git(workspace, 'rev-parse', direct + '^{tree}'))
        for name, contents in (artifacts | {'retained.json': original}).items():
            self.assertEqual(queue.run(['git', 'show', batched + ':' + name], workspace), contents)
        self.assertEqual(queue.read_request(workspace, batched), value)
        self.assertEqual(queue.git(workspace, 'rev-parse', 'HEAD'), self.base)
        self.assertEqual(queue.git(workspace, 'status', '--porcelain=v1'), before_status)
        self.assertEqual((git_dir / 'index').read_bytes(), before_index)
        self.assertEqual(fetch_head.read_bytes(), b'retained fetch evidence\n')

    def test_published_evidence_batches_binary_blobs_and_rejects_changes(self):
        payloads = {'a.bin': b'abc\n\0', 'b.bin': b'x' * 20, 'c.bin': b'c' * 10, 'd.bin': b'd' * 5}
        groups = [('a.bin', 'b.bin'), ('c.bin', 'd.bin')]
        checks = [dict(candidate=self.base, artifacts={name: queue.digest(payloads[name]) for name in names})
                  for names in groups]
        receipt = dict(source=self.base, main_commit=self.base, checks=checks)
        value = dict(receipt=receipt, source=self.base, main_commit=self.base)
        files = {f'{index}-{name}': payloads[name] for index, names in enumerate(groups) for name in names}
        files['receipt.json'] = queue.encoded(receipt).encode()

        def control(artifacts):
            return queue.object_commit(self.repository, self.base, value, 'Portable evidence fixture', artifacts)

        identity = control(files)
        with mock.patch.object(queue, 'run', wraps=queue.run) as reads:
            queue.verify_published_evidence(self.repository, identity, value)
        self.assertEqual([call.args[0][1:] for call in reads.call_args_list],
                         [['cat-file', '--batch-check'], ['cat-file', '--batch']])
        expected = ['receipt.json', '0-a.bin', '0-b.bin', '1-c.bin', '1-d.bin']
        self.assertEqual([[item.split(':', 1)[1] for item in call.kwargs['data'].decode('ascii').splitlines()]
                          for call in reads.call_args_list], [expected, expected])
        with mock.patch.object(queue, 'BLOB_BATCH_BYTES', 16), mock.patch.object(queue, 'run', wraps=queue.run) as reads:
            queue.verify_published_evidence(self.repository, identity, value)
        self.assertEqual([call.args[0][1] for call in reads.call_args_list], ['cat-file'] * 5)
        groups = [[item.split(':', 1)[1] for item in call.kwargs['data'].decode('ascii').splitlines()]
                  for call in reads.call_args_list[1:]]
        self.assertEqual(groups, [['receipt.json'], ['0-a.bin'], ['0-b.bin'], ['1-c.bin', '1-d.bin']])

        changed = files | {'1-c.bin': b'replaced'}
        with self.assertRaisesRegex(queue.QueueError, 'artifact checksum differs'):
            queue.verify_published_evidence(self.repository, control(changed), value)
        missing = {name: content for name, content in files.items() if name != '0-b.bin'}
        with self.assertRaisesRegex(queue.QueueError, 'Missing or malformed control blob'):
            queue.verify_published_evidence(self.repository, control(missing), value)
        swapped = files | {'receipt.json': queue.encoded(dict(receipt, version='different')).encode()}
        with self.assertRaisesRegex(queue.QueueError, 'receipt is missing or differs'):
            queue.verify_published_evidence(self.repository, control(swapped), value)

        real_run = queue.run
        def unexpected_bytes(arguments, *args, **options):
            output = real_run(arguments, *args, **options)
            return output + b'unexpected' if arguments == ['git', 'cat-file', '--batch'] else output

        with mock.patch.object(queue, 'run', side_effect=unexpected_bytes):
            with self.assertRaisesRegex(queue.QueueError, 'Unexpected trailing control blob output'):
                queue.verify_published_evidence(self.repository, identity, value)

    def test_published_scene_proof_shares_gate_evidence_batch(self):
        request_id = 'request_' + self.base
        native_request, native_result = b'{"field":"_cursor"}', b'{"status":"saved_and_reopened"}'
        proof = dict(source=self.base, request=request_id,
                     request_sha256=queue.digest(native_request), result_sha256=queue.digest(native_result))
        result = b'compiler gate evidence'
        receipt = dict(source=self.base, main_commit=self.base, native_scene_recovery=proof,
                       checks=[dict(candidate=self.base, artifacts={'result.json': queue.digest(result)})])
        value = dict(id=request_id, source=self.base, main_commit=self.base, receipt=receipt, native_scene_recovery=proof)
        files = {'receipt.json': queue.encoded(receipt).encode(), '0-result.json': result,
                 'scene-recovery-native-request.json': native_request, 'scene-recovery-native-result.json': native_result}

        def control(artifacts):
            return queue.object_commit(self.repository, self.base, value, 'Scene receipt fixture', artifacts)

        identity = control(files)
        with mock.patch('GitFlowSceneRecovery.verify_scene'), mock.patch.object(queue, 'run', wraps=queue.run) as reads:
            queue.verify_published_evidence(self.repository, identity, value)
        self.assertEqual([call.args[0][1:] for call in reads.call_args_list],
                         [['cat-file', '--batch-check'], ['cat-file', '--batch']])
        self.assertEqual([item.split(':', 1)[1] for item in reads.call_args_list[0].kwargs['data'].decode().splitlines()],
                         ['receipt.json', 'scene-recovery-native-request.json', 'scene-recovery-native-result.json', '0-result.json'])

        with mock.patch('GitFlowSceneRecovery.verify_scene'):
            with self.assertRaisesRegex(queue.QueueError, 'native scene recovery artifact changed'):
                queue.verify_published_evidence(self.repository, control(files | {'scene-recovery-native-result.json': b'altered'}), value)
        missing = {name: data for name, data in files.items() if name != 'scene-recovery-native-result.json'}
        with self.assertRaisesRegex(queue.QueueError, 'Missing or malformed control blob'):
            queue.verify_published_evidence(self.repository, control(missing), value)

    def test_guarded_priority_runs_exact_waiting_request_then_restores_fifo(self):
        first = self.source('first.txt', 'first\n')
        queue.git(self.repository, 'switch', 'main')
        later = self.source('later.txt', 'later\n')
        before = {row[2]['id']: row for row in queue.entries(self.repository, 'origin')}
        control = queue.common(self.repository) / 'gameforge_queue'
        expected = queue.digest(queue.configuration(self.repository))
        later_control = before[later['id']][0]
        with self.assertRaisesRegex(queue.QueueError, 'Record a graceful stop'):
            queue.process_priority(self.repository, later_control, expected)
        queue.durable(control / 'stop.json', dict(schema=queue.SCHEMA, requested_utc=queue.utc()))
        with queue.exclusive(control / 'service.lock'):
            with self.assertRaises(queue.QueueError):
                queue.process_priority(self.repository, later_control, expected)
        with self.assertRaisesRegex(queue.QueueError, 'configuration changed'):
            queue.process_priority(self.repository, later_control, 'wrong')
        with self.assertRaisesRegex(queue.QueueError, 'no longer pending'):
            queue.process_priority(self.repository, later['source'], expected)

        result = queue.process_priority(self.repository, later_control, expected)
        self.assertEqual(result['id'], later['id'])
        self.assertEqual(result['state'], 'integrated')
        self.assertEqual(result['receipt']['checks'][0]['candidate'], result['main_commit'])
        after = {row[2]['id']: row for row in queue.entries(self.repository, 'origin')}
        self.assertEqual(after[first['id']], before[first['id']])
        self.assertTrue(queue.ancestor(self.repository, later_control, after[later['id']][0]))
        self.assertTrue((control / 'stop.json').is_file())
        queue.resume_service(self.repository, expected)
        self.assertEqual(queue.process_once(self.repository)['id'], first['id'])

    def test_failure_blocks_following_work_and_never_changes_main(self):
        value = self.source('fail.txt', 'fail\n')
        self.assertRaises(queue.QueueError, queue.process_once, self.repository)
        self.assertEqual(queue.remote_ref(self.repository, 'origin', 'refs/heads/main'), self.base)
        second = self.source('later.txt', 'later\n')
        result = queue.process_once(self.repository)
        self.assertEqual(result['id'], value['id'])
        self.assertEqual(result['state'], 'validation_failed')
        rows = {row[2]['id']: row[2] for row in queue.entries(self.repository, 'origin')}
        self.assertEqual(rows[second['id']]['state'], 'queued')
        control = queue.common(self.repository) / 'gameforge_queue'
        queue.durable(control / 'stop.json', dict(schema=queue.SCHEMA, requested_utc=queue.utc()))
        second_control = queue.remote_ref(self.repository, 'origin', queue.PREFIX + second['id'])
        with self.assertRaisesRegex(queue.QueueError, 'Finish the existing active or blocked request'):
            queue.process_priority(self.repository, second_control, queue.digest(queue.configuration(self.repository)))
        self.assertEqual(queue.remote_ref(self.repository, 'origin', queue.PREFIX + second['id']), second_control)
        self.assertEqual(len(rows[value['id']]['attempts']), 1)
        diagnostic = rows[value['id']]['diagnostic']
        self.assertEqual(diagnostic['stage'], 'required_check')
        self.assertEqual(diagnostic['cause_code'], 'required_check_exit')
        self.assertEqual(diagnostic['check_name'], 'compile_project')
        self.assertEqual(diagnostic['exit_code'], 1)
        self.assertFalse(diagnostic['automatic_repair'])
        owner = self.workspace_root / 'Evidence' / value['id']
        retained = queue.read_json(owner / 'diagnostic.json')
        self.assertEqual(retained['diagnostic'], diagnostic)
        self.assertTrue((owner / diagnostic['owner_failure_file']).is_file())
        for relative in diagnostic['evidence']:
            self.assertTrue((owner / relative).is_file())

    def test_published_pull_failure_resumes_without_retest_or_second_version(self):
        value = self.source()
        with mock.patch.object(queue, 'synchronize', side_effect=queue.QueueError('Injected post-publication pull failure')):
            self.assertRaises(queue.QueueError, queue.process_once, self.repository)
        published = queue.entries(self.repository, 'origin')[0][2]
        self.assertEqual(published['state'], 'published')
        self.assertEqual(published['diagnostic']['stage'], 'synchronization')
        self.assertEqual(published['diagnostic']['cause_code'], 'synchronization_pending')
        self.assertTrue(queue.ancestor(self.repository, value['source'], queue.remote_ref(self.repository, 'origin', 'refs/heads/main')))
        with mock.patch.object(queue, 'execute_gate', side_effect=AssertionError('Must not revalidate already published source')):
            result = queue.process_once(self.repository)
        self.assertEqual(result['state'], 'integrated')
        self.assertEqual(result['version'], published['version'])
        self.assertEqual(result['main_commit'], published['main_commit'])
        self.assertEqual(result['diagnostic']['state'], 'resolved')

    def test_current_publisher_checkout_skips_redundant_pull(self):
        self.source()
        workspace = self.workspace_root / 'Workspace'
        real_git = queue.git
        pulls = []

        def record_pull(root, *arguments, **options):
            if arguments[0] == 'pull':
                pulls.append(Path(root))
            return real_git(root, *arguments, **options)

        with mock.patch.object(queue, 'git', side_effect=record_pull):
            result = queue.process_once(self.repository)
            main = result['main_commit']
            self.assertEqual(result['state'], 'integrated')
            self.assertEqual(result['pulls'], dict(publisher='passed', original='not_on_main', verified_main=main))
            self.assertEqual(pulls, [])

            queue.git(self.repository, 'switch', 'main')
            configuration = queue.configuration(self.repository)
            self.assertEqual(queue.git(self.repository, 'rev-parse', 'HEAD'), self.base)
            synced = queue.synchronize(self.repository, configuration, workspace, result)
            self.assertEqual(synced, dict(publisher='passed', original='passed', verified_main=main))
            self.assertEqual(pulls, [self.repository])
            self.assertEqual(queue.git(self.repository, 'rev-parse', 'HEAD'), main)

            queue.git(self.repository, 'update-ref', '-d', 'refs/remotes/origin/main')
            queue.synchronize(self.repository, configuration, workspace, result)
            self.assertEqual(pulls, [self.repository, workspace])
            self.assertEqual(queue.git(workspace, 'rev-parse', 'refs/remotes/origin/main'), main)

    def test_synchronize_batches_both_ancestors_and_fast_forwards_to_new_main(self):
        source = self.source()['source']
        delivered = queue.git(self.repository, 'commit-tree', source + '^{tree}', '-p', self.base,
                              '-p', source, '-m', 'Recorded delivery')
        newer = queue.git(self.repository, 'commit-tree', delivered + '^{tree}', '-p', delivered,
                          '-m', 'Later remote main')
        config = queue.configuration(self.repository)
        workspace = queue.workspace_for(self.repository, config, delivered)
        queue.git(self.repository, 'push', 'origin', newer + ':refs/heads/main')
        with mock.patch.object(queue, 'git', wraps=queue.git) as calls:
            result = queue.synchronize(self.repository, config, workspace,
                                       dict(main_commit=delivered, source=source))
        graph_reads = [call.args[1:] for call in calls.call_args_list if call.args[1] in {'rev-list', 'merge-base'}]
        self.assertEqual(graph_reads, [('rev-list', '--max-count=1', '--end-of-options', delivered, source, '^' + newer)])
        self.assertIn(mock.call(self.repository, 'ls-remote', '--refs', 'origin', 'refs/heads/main'), calls.call_args_list)
        self.assertIn(mock.call(workspace, 'pull', '--ff-only', 'origin', 'main'), calls.call_args_list)
        self.assertEqual(result, dict(publisher='passed', original='not_on_main', verified_main=newer))
        self.assertEqual(queue.git(workspace, 'rev-parse', 'HEAD'), newer)
        self.assertEqual(queue.git(self.repository, 'rev-parse', 'HEAD'), source)

    def test_synchronize_refuses_to_pull_if_either_receipt_commit_is_missing_from_main(self):
        missed = queue.git(self.repository, 'commit-tree', self.base + '^{tree}', '-p', self.base,
                           '-m', 'Unpublished commit')
        config = queue.configuration(self.repository)
        workspace = queue.workspace_for(self.repository, config, self.base)
        for delivered, source in ((missed, self.base), (self.base, missed), (missed, missed)):
            with self.subTest(delivered=delivered, source=source), mock.patch.object(queue, 'git', wraps=queue.git) as calls:
                with self.assertRaisesRegex(queue.QueueError, 'does not contain the recorded exact delivery/source'):
                    queue.synchronize(self.repository, config, workspace, dict(main_commit=delivered, source=source))
                self.assertTrue(all(call.args[1] != 'pull' for call in calls.call_args_list))
        self.assertEqual(queue.git(workspace, 'rev-parse', 'HEAD'), self.base)
        self.assertEqual(queue.remote_ref(self.repository, 'origin', 'refs/heads/main'), self.base)

    def test_dirty_user_checkout_preserved_and_record_stays_published(self):
        value = self.source()
        queue.git(self.repository, 'switch', 'main')
        (self.repository / 'feature.txt').write_bytes(b'user unsaved changes\r\n')
        self.assertRaises(queue.QueueError, queue.process_once, self.repository)
        self.assertEqual((self.repository / 'feature.txt').read_bytes(), b'user unsaved changes\r\n')
        self.assertEqual(queue.entries(self.repository, 'origin')[0][2]['state'], 'published')
        self.assertEqual(queue.git(self.repository, 'rev-parse', 'HEAD'), self.base)

    def test_stale_owner_atomic_publication_is_rejected(self):
        queue.git(self.repository, 'update-ref', 'refs/remotes/origin/main', self.base)
        first = queue.leases.Lease(queue, self.repository, 'origin').acquire()
        now = [0.0]
        second = queue.leases.Lease(queue, self.repository, 'origin', clock=lambda: now[0])
        self.assertRaises(queue.leases.Contended, second.acquire)
        now[0] = queue.leases.SECONDS + 1
        second.acquire()
        target = 'refs/heads/gameforge/stale-attempt'
        self.assertRaises(queue.leases.LeaseError, first.publish, self.repository, 'origin', [self.base + ':' + target])
        self.assertIsNone(queue.remote_ref(self.repository, 'origin', target))
        second.close()

    def test_shared_workspace_and_library_are_reused(self):
        self.source()
        queue.process_once(self.repository)
        workspace = self.workspace_root / 'Workspace'
        library = workspace / 'Library'
        library.mkdir()
        (library / 'fixture_cache.bin').write_bytes(b'cache' * 1024)
        identity = (library / 'fixture_cache.bin').stat().st_ino
        queue.git(self.repository, 'switch', 'main')
        queue.git(self.repository, 'pull', '--ff-only', 'origin', 'main')
        self.source('second.txt', 'second source\n')
        result = queue.process_once(self.repository)
        self.assertEqual(result['version'], '1.0.2')
        self.assertEqual((library / 'fixture_cache.bin').stat().st_ino, identity)
        self.assertEqual(queue.common(workspace), queue.common(self.repository))
        self.assertEqual(len(list(self.workspace_root.glob('Workspace*'))), 1)

    def test_saved_inspector_capture_preserves_live_branch_index_and_unrelated_work(self):
        assets = self.repository / 'Assets' / 'Game'
        assets.mkdir(parents=True)
        (assets / 'Enemy.asset').write_bytes(b'MovementSpeed: 3\r\n')
        (assets / 'Enemy.asset.meta').write_bytes(b'guid: 12345678901234567890123456789012\r\n')
        (self.repository / 'Assets/Game.meta').write_text('folderAsset: yes\n')
        queue.git(self.repository, 'add', 'Assets')
        queue.git(self.repository, 'commit', '-m', 'Existing inspector asset')
        queue.git(self.repository, 'push', 'origin', 'main')
        head = queue.git(self.repository, 'rev-parse', 'HEAD')
        (assets / 'Enemy.asset').write_bytes(b'MovementSpeed: 4\r\n')
        (self.repository / 'feature.txt').write_text('unrelated staged work\n')
        queue.git(self.repository, 'add', 'feature.txt')
        (self.repository / 'feature.txt').write_text('unrelated later working edit\n')
        index = (self.repository / '.git/index').read_bytes()
        status = queue.git(self.repository, 'status', '--porcelain')
        value = queue.queue_local_changes(self.repository, 'origin', ['Assets/Game'], 'Enemy speed', 'patch', 'Raise speed from 3 to 4', snapshot_only=True)
        again = queue.queue_local_changes(self.repository, 'origin', ['Assets/Game'], 'Same capture', 'patch', 'Same saved bytes', snapshot_only=True)
        self.assertEqual(value['id'], again['id'])
        self.assertEqual(value['state'], 'queued')
        self.assertEqual(queue.git(self.repository, 'rev-parse', 'HEAD'), head)
        self.assertEqual(queue.git(self.repository, 'branch', '--show-current'), 'main')
        self.assertEqual((self.repository / '.git/index').read_bytes(), index)
        self.assertEqual(queue.git(self.repository, 'status', '--porcelain'), status)
        self.assertEqual(queue.git(self.repository, 'show', value['source'] + ':Assets/Game/Enemy.asset'), 'MovementSpeed: 4')
        self.assertEqual(queue.git(self.repository, 'show', value['source'] + ':feature.txt'), 'base')
        self.assertIn('Assets/Game/Enemy.asset.meta', value['capture']['files'])
        self.assertIn('Assets/Game.meta', value['capture']['files'])

    def test_capture_exclusions_and_changed_bytes_stop_without_submission(self):
        import GitFlowCapture as capture
        assets = self.repository / 'Assets'
        (assets / 'Game').mkdir(parents=True)
        (assets / 'Plugins').mkdir()
        (assets / 'Game/Enemy.asset').write_text('speed: 3\n')
        (assets / 'Plugins/vendor.dll').write_bytes(b'licensed fixture')
        original = capture.signature
        calls = []
        def changing_signature(*args):
            result = original(*args)
            calls.append(1)
            if len(calls) == 1:
                (assets / 'Game/Enemy.asset').write_text('speed: 4\n')
            return result
        with mock.patch.object(capture, 'signature', side_effect=changing_signature):
            self.assertRaisesRegex(queue.QueueError, 'changed during capture', queue.queue_local_changes,
                self.repository, 'origin', ['Assets'], 'Capture', 'patch', 'Fixture')
        self.assertEqual(queue.entries(self.repository, 'origin'), [])
        self.assertEqual((assets / 'Game/Enemy.asset').read_text(), 'speed: 4\n')
        plan = capture.inventory(queue, self.repository, ['Assets'])
        self.assertNotIn('Assets/Plugins/vendor.dll', plan['paths'])
        self.assertIn('Assets/Plugins/vendor.dll', plan['excluded'])

    def test_capture_batches_literal_unity_metadata_and_refuses_ignored_companions(self):
        import GitFlowCapture as capture
        assets = self.repository / 'Assets' / 'Game'
        assets.mkdir(parents=True)
        tracked = assets / 'Prop [1].asset'
        tracked.write_text('before\n')
        tracked.with_suffix('.asset.meta').write_text('guid: tracked\n')
        (assets.parent / 'Game.meta').write_text('folderAsset: yes\n')
        queue.git(self.repository, 'add', 'Assets')
        queue.git(self.repository, 'commit', '-m', 'Existing Unity asset and companions')
        tracked.write_text('after\n')
        new = assets / 'Prop [2].asset'
        new.write_text('new\n')
        new.with_suffix('.asset.meta').write_text('guid: untracked\n')
        with mock.patch.object(queue, 'run', wraps=queue.run) as calls:
            plan = capture.inventory(queue, self.repository, ['Assets/Game'])
        self.assertEqual(plan['paths'], ['Assets/Game.meta', 'Assets/Game/Prop [1].asset',
                                        'Assets/Game/Prop [1].asset.meta', 'Assets/Game/Prop [2].asset',
                                        'Assets/Game/Prop [2].asset.meta'])
        self.assertEqual(len(calls.call_args_list), 3)
        self.assertIn('--literal-pathspecs', calls.call_args_list[-1].args[0])

        with (self.repository / '.gitignore').open('a') as ignore:
            ignore.write('Assets/Game/Prop \\[2\\].asset.meta\n')
        with self.assertRaisesRegex(queue.QueueError, r'Required Unity metadata is ignored.*Prop \[2\]'):
            capture.inventory(queue, self.repository, ['Assets/Game'])

        names = [f'Assets/Game/{i:03d}-' + 'a' * 120 + '.asset.meta' for i in range(80)]
        batches = list(capture.metadata_groups(names))
        self.assertGreater(len(batches), 1)
        self.assertEqual([name for batch in batches for name in batch], names)
        self.assertTrue(all(sum(len(name.encode('utf-16-le')) + 4 for name in batch) <= 16_384 for batch in batches))

    def test_current_publisher_workspace_is_reused_without_ancestry_or_merge(self):
        config = queue.configuration(self.repository)
        workspace = queue.workspace_for(self.repository, config, self.base)
        common_dir = queue.common(self.repository)
        with mock.patch.object(queue, 'git', wraps=queue.git) as calls:
            self.assertEqual(queue.workspace_for(self.repository, config, self.base, common_dir=common_dir), workspace)
        self.assertEqual(calls.call_args_list, [
            mock.call(workspace, 'rev-parse', '--path-format=absolute', '--show-toplevel', '--git-common-dir', '--git-path', 'MERGE_HEAD'),
            mock.call(workspace, 'status', '--porcelain=v2', '-z', '--branch', '--no-ahead-behind', '--untracked-files=all'),
        ])
        with self.assertRaisesRegex(queue.QueueError, 'Workspace Git identity differs'):
            queue.workspace_for(self.repository, config, self.base, common_dir=common_dir / 'other')
        self.assertEqual(queue.git(workspace, 'rev-parse', 'HEAD'), self.base)

    def test_publisher_workspace_only_fast_forwards_and_preserves_divergence(self):
        config = queue.configuration(self.repository)
        workspace = queue.workspace_for(self.repository, config, self.base)
        newer = queue.git(self.repository, 'commit-tree', self.base + '^{tree}', '-p', self.base, '-m', 'New main')
        with mock.patch.object(queue, 'git', wraps=queue.git) as calls:
            self.assertEqual(queue.workspace_for(self.repository, config, newer), workspace)
        self.assertIn(mock.call(workspace, 'merge', '--ff-only', newer), calls.call_args_list)
        self.assertEqual(queue.git(workspace, 'rev-parse', 'HEAD'), newer)
        self.assertEqual(queue.git(self.repository, 'rev-parse', 'HEAD'), self.base)
        queue.git(workspace, 'commit', '--allow-empty', '-m', 'Retained candidate')
        retained = queue.git(workspace, 'rev-parse', 'HEAD')
        with self.assertRaisesRegex(queue.QueueError, 'Retained candidate requires explicit'):
            queue.workspace_for(self.repository, config, newer)
        self.assertEqual(queue.git(workspace, 'rev-parse', 'HEAD'), retained)

    def test_current_publisher_workspace_preserves_dirty_and_unfinished_work(self):
        config = queue.configuration(self.repository)
        workspace = queue.workspace_for(self.repository, config, self.base)
        draft = workspace / 'draft.txt'
        draft.write_bytes(b'keep this work')
        with self.assertRaisesRegex(queue.QueueError, 'uncommitted/untracked work'):
            queue.workspace_for(self.repository, config, self.base)
        self.assertEqual(draft.read_bytes(), b'keep this work')
        draft.unlink()
        merge_head = Path(queue.git(workspace, 'rev-parse', '--path-format=absolute', '--git-path', 'MERGE_HEAD'))
        for unbound in ('# branch.oid (initial)\0# branch.head (detached)\0', '# branch.oid ' + self.base):
            with self.subTest(status=unbound), mock.patch.object(queue, 'git', return_value=unbound):
                with self.assertRaisesRegex(queue.QueueError, 'Unable to read the exact publisher workspace HEAD'):
                    queue.clean(workspace, merge_head=merge_head, return_head=True)
        contents = (self.base + '\n').encode('ascii')
        merge_head.write_bytes(contents)
        with self.assertRaisesRegex(queue.QueueError, 'unresolved merge'):
            queue.workspace_for(self.repository, config, self.base)
        self.assertEqual(merge_head.read_bytes(), contents)
        self.assertEqual(queue.git(workspace, 'rev-parse', 'HEAD'), self.base)

    def test_publisher_accepts_native_lf_rewrite_without_touching_the_index(self):
        root = self.repository
        name = "native-output.asset"
        path = root / name
        canonical = b"native serialization\n"
        queue.git(root, "config", "core.autocrlf", "true")
        path.write_bytes(canonical.replace(b"\n", b"\r\n"))
        queue.git(root, "add", "--", name)
        queue.git(root, "commit", "-m", "Seed native session file")
        head = queue.git(root, "rev-parse", "HEAD")
        self.assertEqual(canonical, queue.run(["git", "show", "HEAD:" + name], root))
        path.write_bytes(canonical)
        self.assertIn("1 .M ", queue.git(root, "status", "--porcelain=v2", "--", name))
        index = root / ".git/index"
        before_index = index.read_bytes()
        self.assertEqual(head, queue.clean(root, return_head=True))
        merge_head = Path(queue.git(root, 'rev-parse', '--path-format=absolute', '--git-path', 'MERGE_HEAD'))
        self.assertEqual(head, queue.clean(root, merge_head=merge_head, return_head=True))
        self.assertEqual(before_index, index.read_bytes())
        self.assertEqual(canonical, path.read_bytes())

        path.write_bytes(b"authored content\n")
        with self.assertRaisesRegex(queue.QueueError, "uncommitted/untracked work"):
            queue.clean(root, return_head=True)
        queue.git(root, "add", "--", name)
        path.write_bytes(canonical)
        with self.assertRaisesRegex(queue.QueueError, "uncommitted/untracked work"):
            queue.clean(root, return_head=True)
        self.assertEqual(b"authored content", queue.git(root, "show", ":" + name).encode("utf-8"))

    def test_publisher_refuses_nested_directory_as_its_workspace(self):
        config = dict(queue.configuration(self.repository), workspace_root=str(self.repository))
        nested = self.repository / 'Workspace'
        nested.mkdir()
        draft = nested / 'draft.txt'
        draft.write_bytes(b'keep this work')
        with self.assertRaisesRegex(queue.QueueError, 'Workspace Git identity differs'):
            queue.workspace_for(self.repository, config, self.base)
        self.assertEqual(draft.read_bytes(), b'keep this work')

    def test_processor_claim_batches_main_and_lease_but_rechecks_main_before_publication(self):
        requested = self.source()
        main_ref = 'refs/heads/main'
        newer = queue.git(self.repository, 'commit-tree', self.base + '^{tree}', '-p', self.base, '-m', 'New remote main')
        queue.git(self.repository, 'push', 'origin', newer + ':' + main_ref)
        calls = []
        original = queue.process_run

        def trace(arguments, **options):
            if arguments[0] == 'git':
                calls.append(tuple(arguments[1:]))
            return original(arguments, **options)

        with mock.patch.object(queue, 'process_run', side_effect=trace):
            result = queue.process_once(self.repository, observe_idle_main=True)
        claim = next(index for index, command in enumerate(calls)
                     if command[:2] == ('push', 'origin') and command[-1].endswith(':' + queue.LOCK))
        reads = [command for command in calls[:claim] if command[0] == 'ls-remote']
        self.assertEqual(reads, [('ls-remote', '--refs', 'origin', queue.PREFIX + '*', main_ref),
                                 ('ls-remote', 'origin', queue.LOCK, main_ref)])
        self.assertIn(('ls-remote', '--refs', 'origin', main_ref), calls[claim + 1:])
        self.assertEqual(result['id'], requested['id'])
        self.assertEqual(result['state'], 'integrated')
        self.assertEqual(result['receipt']['base_main'], newer)
        self.assertTrue(queue.ancestor(self.repository, newer, result['main_commit']))
        self.assertEqual(queue.remote_ref(self.repository, 'origin', main_ref), result['main_commit'])

    def test_processor_cannot_claim_a_lease_without_advertised_main(self):
        requested = self.source()
        queue.git(self.remote, 'update-ref', '-d', 'refs/heads/main')
        with self.assertRaisesRegex(queue.leases.LeaseError, 'Remote main is missing'):
            queue.process_once(self.repository, observe_idle_main=True)
        self.assertIsNone(queue.remote_ref(self.repository, 'origin', queue.LOCK))
        item, = queue.entries(self.repository, 'origin')
        self.assertEqual(item[2]['id'], requested['id'])
        self.assertEqual(item[2]['state'], 'queued')

    def test_gate_and_publication_read_candidate_and_merge_marker_together(self):
        (self.repository / 'Docs').mkdir()
        submitted = self.source('Docs/Example.md', '# Requires compilation under this policy\n')
        config = queue.configuration(self.repository)
        config['policy']['documentation_only'] = False
        config['policy_hash'] = queue.digest(config['policy'])
        with (mock.patch.object(queue, 'configuration', return_value=config),
              mock.patch.object(queue, 'documentation_scope', side_effect=AssertionError('Exception is disabled')),
              mock.patch.object(queue, 'git', wraps=queue.git) as calls):
            result = queue.process_once(self.repository)
        commands = [call.args[1:] for call in calls.call_args_list]
        read = ('rev-parse', '--path-format=absolute', '--git-path', 'MERGE_HEAD', 'HEAD')
        batched = [call for call in calls.call_args_list if call.args[1:] == read]
        self.assertEqual(len(batched), 3)
        self.assertTrue(all(call.args[0] == self.workspace_root / 'Workspace' for call in batched))
        assignment = commands.index(('show', self.base + ':version.txt'))
        self.assertEqual(commands[assignment:commands.index(read, assignment) + 1], [
            ('show', self.base + ':version.txt'), ('diff', '--name-only'), ('add', '--', 'version.txt'),
            ('commit', '-m', 'Assign integration version 1.0.1'),
            ('status', '--porcelain', '--untracked-files=all'), read,
        ])
        self.assertEqual(result['id'], submitted['id'])
        self.assertEqual(result['state'], 'integrated')
        check, = result['receipt']['checks']
        self.assertEqual(check['candidate'], result['main_commit'])
        self.assertEqual(queue.read_json(Path(check['folder']) / 'result.json')['warnings'], 0)
        self.assertEqual(queue.remote_ref(self.repository, 'origin', 'refs/heads/main'), result['main_commit'])

    def test_passing_gate_cannot_move_the_clean_candidate_head(self):
        config = queue.configuration(self.repository)
        workspace = queue.workspace_for(self.repository, config, self.base)
        execute = queue.process_run
        changed = []

        def change_gate_head(arguments, **options):
            result = execute(arguments, **options)
            if len(arguments) > 1 and arguments[1] == 'Gate.py':
                self.assertEqual(result.returncode, 0)
                queue.git(workspace, 'commit', '--allow-empty', '-m', 'Unexpected gate commit')
                changed.append(queue.git(workspace, 'rev-parse', 'HEAD'))
            return result

        evidence = self.workspace_root / 'GateEvidence'
        check, = config['policy']['checks']
        with mock.patch.object(queue, 'process_run', side_effect=change_gate_head):
            with self.assertRaisesRegex(queue.GateFailure, 'Gate changed candidate HEAD'):
                queue.execute_gate(workspace, evidence, check, self.base, config['policy_hash'], {}, config['policy'])
        self.assertEqual(len(changed), 1)
        self.assertEqual(queue.git(workspace, 'rev-parse', 'HEAD'), changed[0])
        self.assertEqual(queue.remote_ref(self.repository, 'origin', 'refs/heads/main'), self.base)
        self.assertEqual(len(list(evidence.glob('*/failure.json'))), 1)

    def test_prepublication_preserves_clean_candidate_head_changed_after_gate(self):
        submitted = self.source()
        execute = queue.execute_gate
        changed = []

        def change_head_after_gate(workspace, *args, **options):
            result = execute(workspace, *args, **options)
            queue.git(workspace, 'commit', '--allow-empty', '-m', 'Unexpected post-gate commit')
            changed.append(queue.git(workspace, 'rev-parse', 'HEAD'))
            return result

        with mock.patch.object(queue, 'execute_gate', side_effect=change_head_after_gate):
            with self.assertRaisesRegex(queue.QueueError, 'Candidate changed while validation'):
                queue.process_once(self.repository)
        actual, = [value for _, _, value in queue.entries(self.repository, 'origin') if value['id'] == submitted['id']]
        self.assertEqual(actual['state'], 'validation_failed')
        self.assertEqual(queue.remote_ref(self.repository, 'origin', 'refs/heads/main'), self.base)
        self.assertEqual(len(changed), 1)
        self.assertEqual(queue.git(self.workspace_root / 'Workspace', 'rev-parse', 'HEAD'), changed[0])

    def test_candidate_head_read_preserves_an_unfinished_merge(self):
        config = queue.configuration(self.repository)
        workspace = queue.workspace_for(self.repository, config, self.base)
        merge_marker = Path(queue.git(workspace, 'rev-parse', '--path-format=absolute', '--git-path', 'MERGE_HEAD'))
        original = (self.base + '\n').encode('ascii')
        merge_marker.write_bytes(original)
        with self.assertRaisesRegex(queue.QueueError, 'An unresolved merge remains'):
            queue.clean(workspace, return_head=True)
        self.assertEqual(merge_marker.read_bytes(), original)
        self.assertEqual(queue.git(workspace, 'rev-parse', 'HEAD'), self.base)

    def test_main_cannot_publish_while_gate_runs_or_overwrite_new_main(self):
        self.source()
        execute = queue.execute_gate
        moved = []
        def gate(*args, **kwargs):
            self.assertEqual(queue.remote_ref(self.repository, 'origin', 'refs/heads/main'), self.base)
            result = execute(*args, **kwargs)
            external = queue.git(self.repository, 'commit-tree', self.base + '^{tree}', '-p', self.base, '-m', 'Independent main movement')
            queue.git(self.repository, 'push', 'origin', external + ':refs/heads/main')
            moved.append(external)
            return result
        with mock.patch.object(queue, 'execute_gate', side_effect=gate):
            self.assertRaisesRegex(queue.QueueError, 'Main moved', queue.process_once, self.repository)
        self.assertEqual(queue.remote_ref(self.repository, 'origin', 'refs/heads/main'), moved[0])
        self.assertEqual(queue.entries(self.repository, 'origin')[0][2]['state'], 'validation_failed')





    def test_conflict_only_guard_refuses_outside_edits_assertion_removal_and_attribute_loss(self):
        import GitFlowRepair as repair
        original = 'header\n<<<<<<< HEAD\nRequire(Mouse());\n=======\nRequire(Audio());\n>>>>>>> incoming\nfooter\n'
        good = 'header\nRequire(Mouse()); Require(Audio());\nfooter\n'
        repair.guard_conflict_resolution(queue, 'Assets/Editor/Check.cs', original, good)
        for updated in [good.replace('header', 'changed'), 'header\nPass();\nfooter\n', good.replace('Require(Audio());', 'Assert.Ignore("skip");')]:
            self.assertRaises(queue.QueueError, repair.guard_conflict_resolution, queue, 'Assets/Editor/Check.cs', original, updated)
        attributes = '# common\n<<<<<<< HEAD\na.cs text eol=crlf\n=======\nb.cs text eol=crlf\n>>>>>>> incoming\n'
        self.assertRaises(queue.QueueError, repair.guard_conflict_resolution, queue, '.gitattributes', attributes, '# common\na.cs text eol=crlf\n')
        repair.guard_conflict_resolution(queue, '.gitattributes', attributes, '# common\na.cs text eol=crlf\nb.cs text eol=crlf\n')

    def test_conflict_scope_change_is_stopped_guarded_and_preserves_ownership(self):
        prior = queue.configuration(self.repository)
        paths = ['.gitattributes', 'Assets/Editor/Check.cs']
        identity = queue.digest(prior)
        with mock.patch.object(queue, 'inspect_owner', return_value=dict(state='owned')):
            self.assertRaises(queue.QueueError, queue.set_repair_conflict_paths, self.repository, identity, paths)
        self.assertEqual(queue.configuration(self.repository), prior)
        self.assertRaises(queue.QueueError, queue.set_repair_conflict_paths, self.repository, '0' * 64, paths)
        self.assertRaises(queue.QueueError, queue.set_repair_conflict_paths, self.repository, identity, ['Gate.py'])
        result = queue.set_repair_conflict_paths(self.repository, identity, paths)
        revised = queue.configuration(self.repository)
        self.assertEqual(result['state'], 'repair_conflict_scope_updated')
        self.assertEqual(revised['policy']['repair']['conflict_paths'], paths)
        self.assertEqual(revised['policy']['checks'], prior['policy']['checks'])
        self.assertEqual(revised, queue.read_json(self.workspace_root / 'ownership.json'))
        self.assertEqual(len(list((queue.common(self.repository) / 'gameforge_queue').glob('conflict_scope_*.json'))), 1)
        for path in ['../bad.cs', 'Assets/../bad.cs', 'C:/bad.cs', 'Assets\\Editor\\Bad.cs', 'Assets/Editor/*.cs', 'Packages/Bad.cs', 'Tools/Bad.py', '.git/config', 'Assets/Editor/Bad.cs.']:
            with self.assertRaises(queue.QueueError):
                queue.validate_policy(dict(self.policy, repair=dict(conflict_paths=[path])))




    def test_native_diagnostics_require_actionable_messages_without_a_size_ceiling(self):
        import GitFlowRepair as repair
        folder = self.root / 'NativeEvidence'; folder.mkdir()
        native = folder / 'Unity.log'; native.write_text('No recognized failure message\n')
        self.assertRaisesRegex(queue.QueueError, 'owner must supply diagnostics.json', repair.native_diagnostics, queue, folder)
        native.write_bytes(b'x' * (9 * 1024 * 1024) + b'\nCompiler.cs(1): error CS1234: actual failure\n')
        self.assertIn('error CS1234', repair.native_diagnostics(queue, folder)['complete_matching_diagnostics'][0])

    def test_diagnosis_transport_accepts_larger_context_and_bounded_reply(self):
        import GitFlowModels as models
        context = '\u00e9' * (1024 * 1024)
        catalogue = dict(account_state='signed_in', models=[dict(model='selected-model', efforts=['high'])])
        response = dict(diagnosis='', proposal='', limitations='', edits=[])
        baseline = json.dumps(response).encode()
        response['diagnosis'] = 'd' * (300 * 1024)
        encoded = json.dumps(response).encode()
        outputs = [encoded, encoded + b' ']
        def run(arguments, **options):
            self.assertIn(context.encode(), options['input'])
            Path(arguments[arguments.index('-o') + 1]).write_bytes(outputs.pop(0))
            return subprocess.CompletedProcess(arguments, 0)
        with mock.patch.object(models, 'discover', return_value=catalogue), mock.patch.object(models, 'executable', return_value='fixture'), mock.patch.object(models, 'process_run', side_effect=run) as transport:
            result = models.diagnose('fixture', 'selected-model', 'high', context, propose_edits=True)
            self.assertEqual(result['proposal'], response)
            self.assertEqual(models.diagnose('fixture', 'selected-model', 'high', context + 'x', propose_edits=True)['proposal'], response)
            self.assertEqual(transport.call_count, 2)

    def test_stopped_runner_adoption_preserves_history_and_rejects_busy_owner(self):
        self.source()
        prior = queue.configuration(self.repository)
        identity = queue.digest(prior)
        queue.git(self.repository, 'update-ref', 'refs/remotes/origin/main', self.base)
        lease = queue.leases.Lease(queue, self.repository, 'origin').acquire()
        self.assertRaisesRegex(queue.QueueError, 'not verifiably released', queue.upgrade_runner, self.repository, identity)
        self.assertEqual(queue.configuration(self.repository), prior)
        lease.close()
        before = queue.entries(self.repository, 'origin')
        result = queue.upgrade_runner(self.repository, identity)
        self.assertEqual(result['state'], 'runner_adopted')
        self.assertEqual(queue.entries(self.repository, 'origin'), before)
        revised = queue.configuration(self.repository)
        self.assertEqual(revised['workspace_root'], prior['workspace_root'])
        self.assertEqual(revised['runner_history'][0]['runner_hash'], prior['runner_hash'])
        self.assertRaisesRegex(queue.QueueError, 'Configuration changed', queue.upgrade_runner, self.repository, identity)

    def test_deployed_repair_and_native_helper_survive_package_cache_removal(self):
        cache = self.root / 'PackageCache'
        cache.mkdir()
        for path in Path(queue.__file__).parent.glob('GitFlow*.py'):
            (cache / path.name).write_bytes(path.read_bytes())
        # A controlled proposal transport exercises the real late import and exact-edit
        # guard without paid inference. Every other runner/gate path remains real.
        models = cache / 'GitFlowModels.py'
        with models.open('a', encoding='utf-8') as output:
            output.write('\ndef repair_project(settings, context, workspace, evidence, maximum_seconds, review=False):\n'
                '    if review: return dict(model_invoked=False, proposal=dict(approved=True, reason="Source defect fixed; gate intact", limitations=""))\n'
                '    path=workspace/"Assets/Game.cs"; path.write_bytes(path.read_bytes().replace(b"speed = 3", b"speed = 4"))\n'
                '    return dict(model_invoked=False, proposal=dict(status="changed", summary="Corrected speed", limitations=""))\n')
        gate = self.repository / 'Gate.py'
        (self.repository / '.gitattributes').write_bytes(b'*.cs text eol=crlf\n')
        gate.write_text('import json,sys,shutil,subprocess\nfrom pathlib import Path\n'
            'cache=Path(' + repr(str(cache)) + ').resolve()\n'
            'assert cache.parent==Path.cwd().parent.parent and cache.name=="PackageCache"\n'
            'if cache.exists(): shutil.rmtree(cache)\n'
            'subprocess.run([sys.executable,sys.argv[4],"--help"],check=True,stdout=subprocess.DEVNULL)\n'
            'if "speed = 3" in Path("Assets/Game.cs").read_text(): raise SystemExit("Source correction required")\n'
            'folder=Path(sys.argv[1]); report=dict(run=sys.argv[3],candidate=sys.argv[2],status="passed",warnings=0,errors=0,skipped=0)\n'
            '(folder/"result.json").write_text(json.dumps(report))\n')
        queue.git(self.repository, 'add', 'Gate.py', '.gitattributes')
        queue.git(self.repository, 'commit', '-m', 'Independent cache-removal gate fixture')
        queue.git(self.repository, 'push', 'origin', 'main')
        self.base = queue.git(self.repository, 'rev-parse', 'HEAD')
        config = queue.configuration(self.repository)
        config['policy']['checks'][0]['command'].append(str(cache / 'GitFlowUnity.py'))
        config['policy']['repair'] = dict(enabled=True, executable='fixture', model='selected-model', effort='high', window_seconds=10800)
        config['policy_hash'] = queue.digest(config['policy'])
        control = self.repository / '.git/gameforge_queue/configuration.json'
        queue.durable(control, config)
        queue.durable(self.workspace_root / 'ownership.json', config)
        cli = [sys.executable, str(cache / 'GitFlowQueue.py'), '--repository', str(self.repository)]
        queue.run([*cli, 'upgrade-runner', '--operator', '--expected-configuration', queue.digest(config)], self.root)
        deployed = queue.read_json(control)
        self.assertEqual(deployed['workspace_root'], config['workspace_root'])
        self.assertEqual(deployed['policy']['repair'], config['policy']['repair'])
        self.assertEqual(Path(deployed['policy']['checks'][0]['command'][-1]).parent, Path(deployed['runner']).parent)
        (self.repository / 'Assets').mkdir()
        value = self.source('Assets/Game.cs', 'class Game { int speed = 3; }\n' + '// complete source\n' * 2200)
        result = json.loads(queue.run([*cli, 'process', '--operator'], self.root))
        self.assertEqual(result['state'], 'integrated')
        self.assertFalse(cache.exists())
        self.assertEqual(len(result['repair']['attempts']), 1)
        self.assertFalse(result['repair']['attempts'][0]['model_invoked'])
        self.assertTrue(queue.ancestor(self.repository, value['source'], result['main_commit']))
        self.assertIn('speed = 4', (self.workspace_root / 'Workspace/Assets/Game.cs').read_text())
        self.assertTrue(Path(deployed['runner']).is_file())
        # A direct restart from the preserved owner needs no original package folder.
        idle = json.loads(queue.run([sys.executable, deployed['runner'], '--repository', str(self.repository), 'process', '--operator'], self.root))
        self.assertEqual(idle['state'], 'idle')

    def test_incomplete_or_changed_deployment_is_refused_before_claim(self):
        config = queue.configuration(self.repository)
        repair = Path(config['runner']).with_name('GitFlowRepair.py')
        repair.write_bytes(repair.read_bytes() + b'\n# changed after adoption\n')
        before = queue.remote_ref(self.repository, 'origin', 'refs/heads/main')
        self.assertRaisesRegex(queue.QueueError, 'Configured runner differs', queue.process_once, self.repository)
        self.assertEqual(queue.remote_ref(self.repository, 'origin', 'refs/heads/main'), before)
        self.assertEqual(queue.inspect_owner(self.repository, 'origin')['state'], 'not_configured')

    def test_deployed_configuration_validates_one_copy_and_refuses_tampering(self):
        config = queue.configuration(self.repository)
        runner = Path(config['runner'])
        with mock.patch.object(queue, 'runner_hash', return_value='0' * 64):
            with self.assertRaisesRegex(queue.QueueError, 'Configured runner differs'):
                queue.configuration(self.repository)
        with mock.patch.object(queue, '__file__', str(runner)), \
                mock.patch.object(queue, 'runner_hash', side_effect=AssertionError('Repeated installed hash')):
            self.assertEqual(queue.configuration(self.repository), config)
            module = runner.with_name('GitFlowRepair.py')
            module.write_bytes(module.read_bytes() + b'\n# changed after adoption\n')
            with self.assertRaisesRegex(queue.QueueError, 'Configured runner differs'):
                queue.configuration(self.repository)

    def test_deployed_service_keeps_pid_and_explicit_stop_resume_guards(self):
        import time
        from GitFlowProcess import child_process
        config = queue.configuration(self.repository)
        control = self.repository / '.git/gameforge_queue'
        cli = [sys.executable, str(Path(queue.__file__)), '--repository', str(self.repository)]
        with child_process([*cli, 'serve', '--operator', '--expected-configuration', queue.digest(config)],
                cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if (control / 'state.json').exists():
                    state = queue.read_json(control / 'state.json')
                    if state['state'] == 'idle': break
                if process.poll() is not None: self.fail('Deployed service exited before idle')
                time.sleep(0.1)
            else: self.fail('Deployed service never reported idle')
            self.assertEqual(state['pid'], process.pid, 'Startup forwarding must retain the real owner PID')
            queue.run([*cli, 'request-stop', '--operator'], self.root)
            process.communicate(timeout=20)
            self.assertEqual(process.returncode, 0)
        stopped = (control / 'stop.json').read_bytes()
        self.assertRaisesRegex(queue.QueueError, 'reviewed publisher configuration changed',
            queue.resume_service, self.repository, '0' * 64)
        self.assertEqual((control / 'stop.json').read_bytes(), stopped)
        self.assertEqual(queue.resume_service(self.repository, queue.digest(config))['state'], 'ready_to_start')
        self.assertFalse((control / 'stop.json').exists())


    def test_concurrent_claims_have_one_winner_and_renewal_resets_observation(self):
        queue.git(self.repository, 'update-ref', 'refs/remotes/origin/main', self.base)
        contenders = [queue.leases.Lease(queue, self.repository, 'origin') for _ in range(2)]
        def claim(owner):
            try:
                owner.acquire()
                return owner
            except queue.leases.Contended:
                return None
        with ThreadPoolExecutor(max_workers=2) as threads:
            results = list(threads.map(claim, contenders))
        winners = [item for item in results if item]
        self.assertEqual(len(winners), 1)
        winner = winners[0]
        clock = [0.0]
        observer = queue.leases.Lease(queue, self.repository, 'origin', clock=lambda: clock[0])
        self.assertRaises(queue.leases.Contended, observer.acquire)
        first = winner.oid
        winner.advance(); winner.advance()
        self.assertNotEqual(first, winner.oid)
        clock[0] = queue.leases.SECONDS + 1
        self.assertRaises(queue.leases.Contended, observer.acquire)
        self.assertEqual(queue.remote_ref(self.repository, 'origin', queue.LOCK), winner.oid)
        winner.close()

    def test_uncertain_ack_fences_owner_without_repeating_accepted_atomic_write(self):
        queue.git(self.repository, 'update-ref', 'refs/remotes/origin/main', self.base)
        lease = queue.leases.Lease(queue, self.repository, 'origin').acquire()
        real = queue.leases.transport
        pushes = []
        target = 'refs/heads/gameforge/uncertain-fixture'
        def uncertain(q, root, *arguments, **kwargs):
            result = real(q, root, *arguments, **kwargs)
            if arguments[0] == 'push':
                pushes.append(arguments)
                raise subprocess.TimeoutExpired('injected lost acknowledgement', 300)
            return result
        with mock.patch.object(queue.leases, 'transport', side_effect=uncertain):
            self.assertRaises(queue.leases.LeaseError, lease.publish, self.repository, 'origin', [self.base + ':' + target])
            self.assertRaises(queue.leases.LeaseError, lease.publish, self.repository, 'origin', [self.base + ':' + target])
        self.assertEqual(len(pushes), 1)
        self.assertEqual(queue.remote_ref(self.repository, 'origin', target), self.base)
        self.assertTrue(lease.stop.is_set())
        self.assertRaises(queue.leases.LeaseError, lease.close)

    def test_unknown_and_legacy_owner_records_are_never_treated_as_available(self):
        queue.git(self.repository, 'update-ref', 'refs/remotes/origin/main', self.base)
        parent = self.base
        for metadata in [dict(legacy=True), dict(lease_protocol=99), dict(lease_protocol=1, state='owned')]:
            child = queue.object_commit(self.repository, parent, metadata, 'Unsupported fixture owner')
            queue.git(self.repository, 'push', 'origin', child + ':' + queue.LOCK)
            lease = queue.leases.Lease(queue, self.repository, 'origin')
            self.assertRaises(queue.leases.LeaseError, lease.acquire)
            self.assertEqual(queue.remote_ref(self.repository, 'origin', queue.LOCK), child)
            self.assertEqual(queue.inspect_owner(self.repository, 'origin')['state'], 'unknown')
            parent = child

    def heartbeat_case(self, mode):
        queue.git(self.repository, 'update-ref', 'refs/remotes/origin/main', self.base)
        now = [0.0]
        lease = queue.leases.Lease(queue, self.repository, 'origin', clock=lambda: now[0]).acquire()
        held, deadline = lease.oid, lease.deadline
        real = queue.leases.transport
        pushes = []
        def rejected(q, root, *arguments, **kwargs):
            if arguments[0] != 'push':
                result = real(q, root, *arguments, **kwargs)
                if mode == 'late': now[0] = deadline
                return result
            pushes.append(arguments)
            if len(pushes) == 1 or mode == 'twice':
                if mode == 'accepted': real(q, root, *arguments, **kwargs)
                if mode == 'successor':
                    metadata = lease.metadata('owned', 'other owner')
                    metadata['owner'] = 'f' * 32
                    child = queue.object_commit(root, held, metadata, 'Competing successor')
                    real(q, root, 'push', 'origin', child + ':' + queue.LOCK)
                raise queue.leases.Rejected('Injected completed heartbeat rejection')
            return real(q, root, *arguments, **kwargs)
        with mock.patch.object(queue.leases, 'transport', side_effect=rejected):
            if mode in {'successor', 'twice', 'late'}:
                self.assertRaises(queue.leases.LeaseError, lease.advance)
                self.assertTrue(lease.stop.is_set())
                self.assertRaises(queue.leases.LeaseError, lease.advance)
            else:
                lease.advance()
                self.assertFalse(lease.stop.is_set())
        self.assertEqual(len(pushes), 2 if mode in {'retry', 'twice'} else 1)
        if mode in {'accepted', 'retry'}:
            self.assertEqual(queue.remote_ref(self.repository, 'origin', queue.LOCK), lease.oid)
            receipt = queue.read_json(queue.common(self.repository)/'gameforge_queue'/('heartbeat_'+lease.oid+'.json'))
            self.assertEqual(receipt['state'], 'verified')
            self.assertEqual(receipt['retried'], mode == 'retry')
            lease.close()
        else:
            self.assertEqual(lease.deadline, deadline)

    def test_rejected_heartbeat_retries_once_after_exact_held_owner_readback(self):
        self.heartbeat_case('retry')

    def test_rejected_but_applied_heartbeat_is_verified_without_another_push(self):
        self.heartbeat_case('accepted')

    def test_rejected_heartbeat_with_changed_owner_is_permanently_fenced(self):
        self.heartbeat_case('successor')

    def test_repeated_heartbeat_rejection_is_bounded_and_permanently_fenced(self):
        self.heartbeat_case('twice')

    def test_heartbeat_readback_cannot_revive_the_old_deadline(self):
        self.heartbeat_case('late')

    def test_completed_delivery_rejection_never_retries_as_a_heartbeat(self):
        queue.git(self.repository,'update-ref','refs/remotes/origin/main',self.base)
        lease=queue.leases.Lease(queue,self.repository,'origin').acquire()
        real=queue.leases.transport
        pushes=[]
        def reject(q,root,*arguments,**kwargs):
            if arguments[0]=='push':
                pushes.append(arguments)
                raise queue.leases.Rejected('Injected delivery rejection')
            return real(q,root,*arguments,**kwargs)
        with mock.patch.object(queue.leases,'transport',side_effect=reject):
            self.assertRaises(queue.leases.LeaseError,lease.publish,self.repository,'origin',[self.base+':refs/heads/gameforge/rejected'])
        self.assertEqual(len(pushes),1)
        self.assertTrue(lease.stop.is_set())
        self.assertIsNone(queue.remote_ref(self.repository,'origin','refs/heads/gameforge/rejected'))

    def test_native_timeout_restores_only_declared_parent_owned_outputs(self):
        session = self.repository/'session.meta'
        data = b'\xef\xbb\xbfNative original\r\n'
        session.write_bytes(data)
        script = self.repository/'Native.py'
        script.write_text('from pathlib import Path\nimport time\n'
                          'Path("session.meta").write_bytes(b"native session output")\n'
                          'Path("unknown.txt").write_bytes(b"preserve unknown")\n'
                          'time.sleep(60)\n')
        queue.git(self.repository,'add','session.meta','Native.py')
        queue.git(self.repository,'commit','-m','Native timeout fixture')
        candidate=queue.git(self.repository,'rev-parse','HEAD')
        index=Path(queue.git(self.repository,'rev-parse','--path-format=absolute','--git-path','index'))
        before=index.read_bytes()
        check=dict(self.policy['checks'][0],command=['{python}','Native.py'],timeout_seconds=2,session_outputs=['session.meta'])
        self.assertRaises(queue.GateFailure,queue.execute_gate,self.repository,self.workspace_root/'Evidence',check,candidate,'policy',{})
        self.assertEqual(session.read_bytes(),data)
        self.assertEqual(index.read_bytes(),before)
        self.assertEqual((self.repository/'unknown.txt').read_bytes(),b'preserve unknown')
        receipts=list((self.workspace_root/'Evidence').glob('*/session-restoration.json'))
        self.assertEqual(queue.read_json(receipts[0])['restored'],['session.meta'])
        import GitFlowSession
        for names in [['../source'],['*.meta'],['.git/index'],['x','x'],[{}]]:
            self.assertRaises(queue.QueueError,GitFlowSession.validate,queue,names)

    def test_native_session_divergence_is_preserved_before_any_restoration(self):
        import GitFlowSession
        path=self.repository/'owned.meta';path.write_bytes(b'original')
        queue.git(self.repository,'add','owned.meta');queue.git(self.repository,'commit','-m','Owned session output')
        folder=self.workspace_root/'Session';folder.mkdir()
        snapshot=GitFlowSession.Snapshot(queue,self.repository,folder,['owned.meta'])
        path.write_bytes(b'changed and staged')
        queue.git(self.repository,'add','owned.meta')
        self.assertRaises(queue.QueueError,snapshot.restore)
        self.assertEqual(path.read_bytes(),b'changed and staged')
        self.assertTrue((folder/'session-originals.json').exists())
        queue.git(self.repository,'reset','--','owned.meta')
        path.unlink()
        self.assertRaises(queue.QueueError,snapshot.restore)
        self.assertFalse(path.exists())

    def test_native_session_batches_keep_native_filters_unicode_and_raw_originals(self):
        import GitFlowSession
        (self.repository/'.gitattributes').write_text('*.meta text eol=crlf\n*.filtered filter=canonical -text\n')
        (self.repository/'Filter.py').write_text('import sys\nsys.stdout.buffer.write(sys.stdin.buffer.read().replace(b"working",b"canonical"))\n')
        queue.git(self.repository,'config','filter.canonical.clean','"'+sys.executable.replace('\\','/')+'" Filter.py')
        originals={f'Native {number} café.meta':b'native original\r\n' if number%2 else b'native original\n' for number in range(70)}
        originals['Original.filtered']=b'working bytes\r\n'
        for name,data in originals.items():(self.repository/name).write_bytes(data)
        queue.git(self.repository,'add','.');queue.git(self.repository,'commit','-m','Native filter and batch boundary fixture')
        folder=self.workspace_root/'Session';folder.mkdir()
        snapshot=GitFlowSession.Snapshot(queue,self.repository,folder,list(originals))
        for name in ('Original.filtered','Native 0 café.meta'):
            blob=queue.run(['git','hash-object','--stdin','--path='+name],self.repository,data=originals[name]).decode().strip()
            self.assertEqual(queue.read_json(folder/'session-originals.json')['files'][name]['blob'],blob)
            (self.repository/name).write_bytes(b'native session output')
        snapshot.restore()
        self.assertEqual({name:(self.repository/name).read_bytes() for name in originals},originals)

    def test_native_session_capture_race_preserves_the_new_bytes(self):
        import GitFlowSession
        path=self.repository/'owned.meta';path.write_bytes(b'original')
        queue.git(self.repository,'add','owned.meta');queue.git(self.repository,'commit','-m','Capture race fixture')
        folder=self.workspace_root/'Session';folder.mkdir();original=queue.run
        def race(arguments,*args,**kwargs):
            result=original(arguments,*args,**kwargs)
            if arguments[:2]==['git','hash-object']:path.write_bytes(b'concurrent change')
            return result
        with mock.patch.object(queue,'run',side_effect=race):
            self.assertRaisesRegex(queue.QueueError,'changed during capture',GitFlowSession.Snapshot,queue,self.repository,folder,['owned.meta'])
        self.assertEqual(path.read_bytes(),b'concurrent change')
        self.assertEqual((folder/'session-original-0.bin').read_bytes(),b'original')

    def test_repair_model_selection_is_explicit_stopped_and_preserves_gates(self):
        import GitFlowModels
        config=queue.configuration(self.repository)
        config['policy']['repair']=dict(enabled=True,executable='fixture',model='configured',effort='max',window_seconds=10800)
        config['policy_hash']=queue.digest(config['policy'])
        control=queue.common(self.repository)/'gameforge_queue'
        queue.durable(control/'configuration.json',config)
        queue.durable(self.workspace_root/'ownership.json',config)
        catalogue=dict(account_state='signed_in',models=[dict(model='configured',efforts=['high','max'])])
        with mock.patch.object(GitFlowModels,'discover',return_value=catalogue):
            self.assertRaises(queue.QueueError,queue.set_repair_model,self.repository,'0'*64,'configured','high')
            self.assertRaises(queue.QueueError,queue.set_repair_model,self.repository,queue.digest(config),'other','high')
            lease=queue.leases.Lease(queue,self.repository,'origin').acquire()
            self.assertRaises(queue.QueueError,queue.set_repair_model,self.repository,queue.digest(config),'configured','high')
            self.assertRaises(queue.QueueError,queue.set_native_session_outputs,self.repository,queue.digest(config),'compile_project',['session.meta'])
            lease.close()
            result=queue.set_repair_model(self.repository,queue.digest(config),'configured','high')
        updated=queue.configuration(self.repository)
        self.assertEqual(result['effort'],'high')
        self.assertEqual(updated['policy']['checks'],config['policy']['checks'])
        self.assertEqual(updated['policy']['repair'],dict(config['policy']['repair'],effort='high'))
        self.assertRaises(queue.QueueError,queue.set_native_session_outputs,self.repository,queue.digest(updated),'unknown',['session.meta'])
        self.assertRaises(queue.QueueError,queue.set_native_session_outputs,self.repository,queue.digest(updated),'compile_project',['../source'])
        queue.set_native_session_outputs(self.repository,queue.digest(updated),'compile_project',['session.meta'])
        final=queue.configuration(self.repository)
        self.assertEqual(final['policy']['repair'],updated['policy']['repair'])
        self.assertEqual(final['policy']['checks'],[dict(updated['policy']['checks'][0],session_outputs=['session.meta'])])

    def test_repair_configuration_can_select_an_executable_before_explicit_enablement(self):
        import GitFlowModels
        initial = queue.configuration(self.repository)
        program = self.root / ('Codex.exe' if os.name == 'nt' else 'codex')
        program.touch()
        catalogue = dict(account_state='signed_in', models=[dict(model='configured', efforts=['high'])])
        with mock.patch.object(GitFlowModels, 'discover', return_value=catalogue):
            selected = queue.set_repair_model(self.repository, queue.digest(initial), 'configured', 'high', str(program))
            self.assertFalse(selected['automatic_repair'])
            configured = queue.configuration(self.repository)
            enabled = queue.set_repair_model(self.repository, queue.digest(configured), 'configured', 'high', enable_repair=True)
        self.assertTrue(enabled['automatic_repair'])
        final = queue.configuration(self.repository)
        self.assertEqual(final['policy']['checks'], initial['policy']['checks'])
        self.assertEqual(final['policy']['repair'], dict(enabled=True, executable=str(program.resolve()),
                                                         model='configured', effort='high', window_seconds=10800))
        self.assertEqual(queue.read_json(self.workspace_root / 'ownership.json'), final)

    def test_mandatory_gate_delivers_with_an_unread_legacy_evidence_cache(self):
        cache = self.workspace_root / 'evidence_cache.json'
        legacy_bytes = b'invalid legacy cache bytes'
        cache.write_bytes(legacy_bytes)
        self.source()
        with mock.patch.object(queue, 'read_json', wraps=queue.read_json) as reads:
            delivered = queue.process_once(self.repository)
        self.assertFalse(any(call.args[0] == cache for call in reads.call_args_list))
        self.assertEqual(cache.read_bytes(), legacy_bytes)
        self.assertEqual(delivered['state'], 'integrated')
        gate, = delivered['receipt']['checks']
        self.assertEqual(gate['kind'], 'compilation')
        self.assertEqual(gate['evidence_candidate'], delivered['main_commit'])
        self.assertFalse(gate['reused'])
        report = queue.read_json(Path(gate['folder']) / 'result.json')
        self.assertEqual((report['status'], report['warnings'], report['errors'], report['skipped']), ('passed', 0, 0, 0))
        control, = queue.entries(self.repository, 'origin')
        queue.verify_published_evidence(self.repository, control[0], delivered)

    def test_specialist_cache_persists_fresh_evidence_and_keeps_reused_bytes(self):
        config = queue.configuration(self.repository)
        specialist = dict(config['policy']['checks'][0], name='review_gate', kind='specialist', inputs=['Gate.py'])
        config['policy']['checks'].append(specialist)
        config['policy_hash'] = queue.digest(config['policy'])
        queue.durable(queue.common(self.repository) / 'gameforge_queue/configuration.json', config)
        queue.durable(self.workspace_root / 'ownership.json', config)
        cache = self.workspace_root / 'evidence_cache.json'
        legacy = {'legacy': {'kind': 'compilation'}}
        queue.durable(cache, legacy)

        self.source()
        first = queue.process_once(self.repository)
        compilation, specialist = first['receipt']['checks']
        self.assertFalse(compilation['reused'])
        self.assertFalse(specialist['reused'])
        self.assertEqual(set(queue.read_json(cache)), {'legacy', specialist['key']})
        retained = cache.read_bytes()

        self.source('unrelated.txt')
        with mock.patch.object(queue, 'durable', wraps=queue.durable) as writes:
            second = queue.process_once(self.repository)
        self.assertEqual(second['state'], 'integrated')
        self.assertFalse(any(call.args[0] == cache for call in writes.call_args_list))
        self.assertEqual(cache.read_bytes(), retained)
        compilation, reused = second['receipt']['checks']
        self.assertEqual(compilation['evidence_candidate'], second['main_commit'])
        self.assertFalse(compilation['reused'])
        self.assertTrue(reused['reused'])
        self.assertEqual(reused['candidate'], second['main_commit'])
        self.assertEqual(reused['evidence_candidate'], first['main_commit'])


    def test_specialist_reuses_only_identical_declared_inputs_and_preserves_provenance(self):
        check = dict(self.policy['checks'][0], kind='specialist', inputs=['feature.txt', 'Gate.py'])
        cache = {}
        evidence = self.workspace_root / 'Evidence'
        first = queue.execute_gate(self.repository, evidence, check, self.base, 'fixture-policy', cache)
        unrelated = self.source('unrelated.txt', 'unrelated\n')
        second = queue.execute_gate(self.repository, evidence, check, unrelated['source'], 'fixture-policy', cache)
        self.assertTrue(second['reused'])
        self.assertEqual(second['evidence_candidate'], self.base)
        self.assertEqual(second['candidate'], unrelated['source'])
        (self.repository / 'feature.txt').write_text('changed declared input\n')
        queue.git(self.repository, 'add', 'feature.txt'); queue.git(self.repository, 'commit', '-m', 'Changed specialist input')
        head = queue.git(self.repository, 'rev-parse', 'HEAD')
        third = queue.execute_gate(self.repository, evidence, check, head, 'fixture-policy', cache)
        self.assertFalse(third['reused'])
        self.assertNotEqual(third['key'], first['key'])


class ReferenceReadAcceptance(unittest.TestCase):
    """Real Git batching, fresh-ref and preservation risks need observable integration checks."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='gqr_')
        self.root = Path(self.temporary.name)
        self.remote = self.root / 'Remote.git'
        self.writer = self.root / 'Writer'
        self.reader = self.root / 'Reader'
        self.addCleanup(self.temporary.cleanup)
        # Scope trust to these fixtures and the Git commands that access them.
        # Mutating os.environ on Windows can leave native child settings behind.
        fixture_environment = {'GIT_CONFIG_COUNT': '3'}
        for index, path in enumerate((self.writer, self.reader, self.remote)):
            fixture_environment['GIT_CONFIG_KEY_' + str(index)] = 'safe.directory'
            fixture_environment['GIT_CONFIG_VALUE_' + str(index)] = path.as_posix()
        run = queue.run

        def fixture_git(arguments, root, *args, environment=None, **options):
            return run(arguments, root, *args,
                       environment={**(environment or {}), **fixture_environment}, **options)

        settings = mock.patch.object(queue, 'run', new=fixture_git)
        settings.start()
        self.addCleanup(settings.stop)
        queue.git(self.root, 'init', '--bare', str(self.remote))
        queue.git(self.root, 'init', '-b', 'main', str(self.writer))
        queue.git(self.writer, 'config', 'user.name', 'Reference read fixture')
        queue.git(self.writer, 'config', 'user.email', 'fixture@example.invalid')
        (self.writer / 'tracked.txt').write_bytes(b'base\r\n')
        queue.git(self.writer, 'add', '.')
        queue.git(self.writer, 'commit', '-m', 'Fixture base')
        queue.git(self.writer, 'remote', 'add', 'origin', str(self.remote))
        queue.git(self.writer, 'push', 'origin', 'main')
        queue.git(self.root, 'clone', '--branch', 'main', str(self.remote), str(self.reader))
        self.base = queue.git(self.writer, 'rev-parse', 'HEAD')

    def tearDown(self):
        self.temporary.cleanup()

    def records(self, count):
        values = []
        tree = queue.git(self.writer, 'rev-parse', 'HEAD^{tree}')
        for index in range(count):
            source = queue.git(self.writer, 'commit-tree', tree, '-p', self.base, '-m', 'Source ' + str(index))
            value = dict(schema=1, id='request_' + source, source=source, state='queued', submitted_utc=str(count - index).zfill(3))
            identity = queue.object_commit(self.writer, source, value, 'Request ' + str(index))
            queue.git(self.writer, 'update-ref', queue.PREFIX + value['id'], identity)
            values.append((identity, value))
        queue.git(self.writer, 'push', 'origin', 'refs/heads/gameforge/queue/*:refs/heads/gameforge/queue/*')
        return values

    def test_request_headers_are_verified_once_before_reading_multiple_payload_groups(self):
        first = dict(message='one')
        second = dict(message='two')
        first_commit = queue.object_commit(self.writer, self.base, first, 'First')
        second_commit = queue.object_commit(self.writer, first_commit, second, 'Second')
        requests = [first_commit, second_commit] * 70
        with mock.patch.object(queue, 'run', wraps=queue.run) as commands:
            self.assertEqual(queue.read_requests(self.writer, requests), [first, second] * 70)
        self.assertEqual([call.args[0][-1] for call in commands.call_args_list],
                         ['--batch-check', '--batch', '--batch'])
        self.assertEqual([len(call.kwargs['data'].splitlines()) for call in commands.call_args_list], [140, 128, 12])
        with mock.patch.object(queue, 'run', wraps=queue.run) as commands:
            with self.assertRaisesRegex(queue.QueueError, 'Missing or malformed control blob'):
                queue.read_requests(self.writer, [*requests, '0' * 40])
        self.assertEqual([call.args[0][-1] for call in commands.call_args_list], ['--batch-check'])

    def test_publisher_poll_reuses_integrated_refs_and_observes_every_changed_tip(self):
        terminal, withdrawn, active = self.records(3)
        integrated = {}
        expected_integrated = {}
        pushes = []
        for original, record in (terminal, withdrawn):
            reference = queue.PREFIX + record['id']
            identity = queue.object_commit(self.writer, original, dict(record, state='integrated'), 'Integrated')
            expected_integrated[reference] = identity
            pushes.append(identity + ':' + reference)
        queue.git(self.writer, 'push', '--atomic', 'origin', *pushes)
        pending = queue.pending_requests(self.reader, 'origin', integrated)
        self.assertEqual([value for _, _, value in pending], [active[1]])
        self.assertEqual(integrated, expected_integrated)

        with mock.patch.object(queue, 'read_requests', wraps=queue.read_requests) as reads, \
                mock.patch.object(queue, 'run', wraps=queue.run) as commands:
            self.assertEqual(queue.pending_requests(self.reader, 'origin', integrated), pending)
        reads.assert_called_once_with(self.reader, [active[0]])
        self.assertEqual(sum(call.args[0][1] == 'ls-remote' for call in commands.call_args_list), 1)

        first_ref, removed_ref = (queue.PREFIX + record['id'] for _, record in (terminal, withdrawn))
        first_old = integrated[first_ref]
        blocked = dict(terminal[1], state='blocked')
        moved = queue.object_commit(self.writer, first_old, blocked, 'Same request is blocked')
        queue.git(self.writer, 'push', '--atomic', 'origin', moved + ':' + first_ref, ':' + removed_ref)
        queue.commit_objects(self.reader, 'origin', [moved])
        queue.git(self.reader, 'replace', moved, first_old)
        self.assertEqual([value for _, _, value in queue.pending_requests(self.reader, 'origin', integrated)],
                         [active[1], blocked])
        self.assertEqual(integrated, {})

    def test_batch_reuses_objects_preserves_checkout_and_observes_changed_refs(self):
        records = self.records(18)
        (self.reader / 'tracked.txt').write_bytes(b'staged\r\n')
        queue.git(self.reader, 'add', 'tracked.txt')
        (self.reader / 'tracked.txt').write_bytes(b'working\r\n')
        fetch_head = self.reader / '.git/FETCH_HEAD'
        fetch_head.write_bytes(b'original FETCH_HEAD\n')
        index = (self.reader / '.git/index').read_bytes()
        references = queue.git(self.reader, 'show-ref')
        with mock.patch.object(queue, 'run', wraps=queue.run) as calls:
            values = queue.entries(self.reader, 'origin')
        commands = [call.args[0] for call in calls.call_args_list]
        self.assertEqual(sum(command[1] == 'fetch' for command in commands), 1)
        self.assertEqual(sum(command[1] == 'ls-remote' for command in commands), 1)
        self.assertEqual(sum(command[1:] == ['cat-file', '--batch'] for command in commands), 1)
        self.assertEqual([row[2]['submitted_utc'] for row in values], sorted(value['submitted_utc'] for _, value in records))
        with mock.patch.object(queue, 'run', wraps=queue.run) as calls:
            self.assertEqual(queue.entries(self.reader, 'origin'), values)
            self.assertEqual(queue.remote_ref(self.reader, 'origin', 'refs/heads/main'), self.base)
        self.assertFalse(any(call.args[0][1] == 'fetch' for call in calls.call_args_list))
        self.assertEqual(sum(call.args[0][1] == 'ls-remote' for call in calls.call_args_list), 2)
        selected_ids = [records[0][1]['id'], records[1][1]['id']]
        with mock.patch.object(queue, 'run', wraps=queue.run) as calls:
            selected = queue.entries(self.reader, 'origin', selected_ids)
            self.assertEqual(queue.entries(self.reader, 'origin', []), [])
        self.assertEqual({row[2]['id'] for row in selected}, set(selected_ids))
        commands = [call.args[0] for call in calls.call_args_list]
        self.assertEqual(sum(command[1] == 'ls-remote' for command in commands), 1)
        self.assertFalse(any(command[1] == 'fetch' for command in commands))
        self.assertFalse(any(queue.PREFIX + '*' in command for command in commands))
        original, value = records[0]
        changed = dict(value, state='blocked')
        successor = queue.object_commit(self.writer, original, changed, 'Changed request')
        queue.git(self.writer, 'push', 'origin', successor + ':' + queue.PREFIX + value['id'])
        with mock.patch.object(queue, 'run', wraps=queue.run) as calls:
            current = {row[2]['id']: row for row in queue.entries(self.reader, 'origin')}
        self.assertEqual(sum(call.args[0][1] == 'fetch' for call in calls.call_args_list), 1)
        self.assertEqual(current[value['id']][0], successor)
        self.assertEqual(current[value['id']][2]['state'], 'blocked')
        self.assertEqual(fetch_head.read_bytes(), b'original FETCH_HEAD\n')
        self.assertEqual((self.reader / '.git/index').read_bytes(), index)
        self.assertEqual((self.reader / 'tracked.txt').read_bytes(), b'working\r\n')
        self.assertEqual(queue.git(self.reader, 'rev-parse', 'HEAD'), self.base)
        self.assertEqual(queue.git(self.reader, 'show-ref'), references)

    def test_batch_refuses_invalid_objects_without_a_control_blob_size_ceiling(self):
        identity, _ = self.records(1)[0]
        queue.commit_objects(self.reader, 'origin', [identity])
        with mock.patch.object(queue, 'MAXIMUM_BYTES', 8), mock.patch.object(queue, 'run', wraps=queue.run) as calls:
            self.assertEqual(len(queue.entries(self.reader, 'origin')), 1)
        self.assertTrue(any(call.args[0][1:] == ['cat-file', '--batch'] for call in calls.call_args_list))
        blob = queue.git(self.reader, 'rev-parse', 'HEAD:tracked.txt')
        with mock.patch.object(queue, 'run', wraps=queue.run) as calls:
            self.assertRaisesRegex(queue.QueueError, 'not a commit', queue.commit_objects, self.reader, 'origin', [blob])
            self.assertRaisesRegex(queue.QueueError, 'exact SHA-1', queue.commit_objects, self.reader, 'origin', ['unknown'])
        self.assertFalse(any(call.args[0][1] == 'fetch' for call in calls.call_args_list))
        diagnostic = queue.failure_diagnostic(queue.QueueError('token=DO_NOT_DISPLAY arbitrary-private-output'), 'password=DO_NOT_DISPLAY')
        self.assertNotIn('DO_NOT_DISPLAY', queue.encoded(diagnostic))
        self.assertNotIn('arbitrary-private-output', queue.encoded(diagnostic))
        self.assertEqual(diagnostic['stage'], 'unknown')
        from GitFlowObserve import projection
        visible = projection(dict(diagnostic=diagnostic, failure='token=DO_NOT_DISPLAY'))
        self.assertEqual(visible['diagnostic']['cause_code'], 'operation_failed')
        self.assertNotIn('DO_NOT_DISPLAY', queue.encoded(visible))


if __name__ == '__main__':
    unittest.main(verbosity=2)
