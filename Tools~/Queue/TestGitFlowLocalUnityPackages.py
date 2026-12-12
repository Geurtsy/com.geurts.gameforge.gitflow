"""Real Git verifies that temporary native dependencies cannot become candidate files."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

import GitFlowQueue as queue
from GitFlowLocalUnityPackages import COMPATIBILITY, LOCK, MANIFEST, inputs, validate


class LocalUnityPackagesAcceptance(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gqu_', dir='C:/' if os.name == 'nt' else None)
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.repository = root / 'Game'
        self.repository.mkdir()
        self.evidence = root / 'Evidence'
        self.evidence.mkdir()
        self.prepared = root / 'Prepared'
        self.prepared.mkdir()
        self.package = 'com.unity.ugui'
        self.revision = 'f' * 40
        self.package_version = '2.6.3-geurts.1'
        self.original = '2.6.0'
        queue.durable(self.prepared / 'package.json', dict(name=self.package, version=self.package_version))
        self.profile = root / 'profile.json'
        queue.durable(self.profile, dict(schema=1, compatibility_revision=self.revision, packages={
            self.package: dict(path=str(self.prepared), original_version=self.original, prepared_version=self.package_version)}))
        queue.durable(self.repository / MANIFEST, dict(dependencies={
            self.package: self.original, COMPATIBILITY: 'https://example.invalid/compatibility.git#' + self.revision}))
        self.lock = dict(dependencies={
            self.package: dict(version=self.original, source='registry', depth=0),
            COMPATIBILITY: dict(source='git', hash=self.revision, depth=0),
            'com.unity.collections': dict(source='registry', version='6.6.0', depth=2)})
        queue.durable(self.repository / LOCK, self.lock)
        queue.git(self.repository, 'init', '-b', 'main')
        queue.git(self.repository, 'config', 'core.autocrlf', 'false')
        queue.git(self.repository, 'config', 'user.name', 'GitFlow test')
        queue.git(self.repository, 'config', 'user.email', 'gitflow@example.invalid')
        queue.git(self.repository, 'add', '.')
        queue.git(self.repository, 'commit', '-m', 'Record registry dependencies')
        self.candidate = queue.git(self.repository, 'rev-parse', 'HEAD')
        self.originals = {name: (self.repository / name).read_bytes() for name in (MANIFEST, LOCK)}
        self.command = [sys.executable, 'GitFlowUnity.py', 'compile-project']
        self.policy = dict(checks=[dict(kind='compilation', command=self.command)],
            local_unity_packages=dict(profile=str(self.profile), sha256=queue.file_digest(self.profile)))

    def assert_restored(self):
        self.assertEqual(queue.git(self.repository, 'rev-parse', 'HEAD'), self.candidate)
        self.assertEqual(queue.git(self.repository, 'status', '--porcelain'), '')
        for name, original in self.originals.items():
            self.assertEqual((self.repository / name).read_bytes(), original)

    def simulate_native_resolution(self):
        manifest = queue.read_json(self.repository / MANIFEST)
        self.assertEqual(manifest['dependencies'][self.package], 'file:' + self.prepared.as_posix())
        lock = json.loads(json.dumps(self.lock))
        lock['dependencies'][self.package].update(source='local', version='file:' + self.prepared.as_posix())
        lock['dependencies']['com.unity.collections']['depth'] = 1
        queue.durable(self.repository / LOCK, lock)
        return lock

    def test_verified_overlay_restores_exact_candidate_inputs(self):
        validate(queue, self.policy)
        with inputs(queue, self.repository, self.evidence, self.policy, self.command) as verify:
            self.simulate_native_resolution()
            verify()
        self.assert_restored()
        receipt = queue.read_json(self.evidence / 'local-unity-packages.json')
        self.assertEqual(receipt['candidate'], self.candidate)
        self.assertNotIn(str(self.prepared), json.dumps(receipt))

    def test_native_failure_and_unrelated_dependency_drift_restore_files(self):
        with self.assertRaisesRegex(RuntimeError, 'engine stopped'):
            with inputs(queue, self.repository, self.evidence, self.policy, self.command):
                self.simulate_native_resolution()
                raise RuntimeError('engine stopped')
        self.assert_restored()
        with self.assertRaisesRegex(queue.QueueError, 'unchanged remaining dependencies'):
            with inputs(queue, self.repository, self.evidence, self.policy, self.command) as verify:
                lock = self.simulate_native_resolution()
                lock['dependencies']['com.unity.collections']['version'] = '6.6.1'
                queue.durable(self.repository / LOCK, lock)
                verify()
        self.assert_restored()

    def test_changed_nested_package_file_blocks_and_restores_candidate(self):
        source = self.prepared / 'Runtime' / 'Example.cs'
        source.parent.mkdir()
        source.write_bytes(b'class Example {}')
        with self.assertRaisesRegex(queue.QueueError, 'Local Unity package files changed'):
            with inputs(queue, self.repository, self.evidence, self.policy, self.command) as verify:
                self.simulate_native_resolution()
                source.write_bytes(b'class Example { int member; }')
                verify()
        self.assert_restored()
        self.assertEqual(source.read_bytes(), b'class Example { int member; }')

    @unittest.skipUnless(os.name == 'nt', 'Unity directory-monitor files are Windows-specific')
    def test_empty_root_monitor_file_does_not_change_prepared_inputs(self):
        marker = self.prepared / ('~UnityDirMonSyncFile~' + 'a' * 32 + '~')
        marker.touch()
        with inputs(queue, self.repository, self.evidence, self.policy, self.command) as verify:
            self.simulate_native_resolution()
            marker.unlink()
            marker.with_name('~UnityDirMonSyncFile~' + 'b' * 32 + '~').touch()
            verify()
        self.assert_restored()

    @unittest.skipUnless(os.name == 'nt', 'Unity directory-monitor files are Windows-specific')
    def test_monitor_like_names_do_not_hide_package_members(self):
        name = '~UnityDirMonSyncFile~' + 'a' * 32 + '~'
        nested = self.prepared / 'Runtime'
        nested.mkdir()
        for parent, contents in ((self.prepared, b'source data'), (nested, b'')):
            with self.subTest(parent=parent.name):
                marker = parent / name
                with self.assertRaisesRegex(queue.QueueError, 'Local Unity package files changed'):
                    with inputs(queue, self.repository, self.evidence, self.policy, self.command) as verify:
                        self.simulate_native_resolution()
                        marker.write_bytes(contents)
                        verify()
                self.assert_restored()
                marker.unlink()

    def test_tampered_profile_and_repository_package_are_refused(self):
        good = self.profile.read_bytes()
        self.profile.write_bytes(good + b' ')
        with self.assertRaisesRegex(queue.QueueError, 'Reviewed policy bytes changed'):
            with inputs(queue, self.repository, self.evidence, self.policy, self.command):
                self.fail('Changed profile reached the native invocation')
        self.assert_restored()
        value = json.loads(good)
        value['packages'][self.package]['path'] = str(self.repository)
        queue.durable(self.profile, value)
        self.policy['local_unity_packages']['sha256'] = queue.file_digest(self.profile)
        with self.assertRaisesRegex(queue.QueueError, 'outside Git checkouts'):
            with inputs(queue, self.repository, self.evidence, self.policy, self.command):
                self.fail('Git checkout reached the native invocation')
        self.assert_restored()

    def test_missing_profile_inputs_leave_request_queued_and_resume_after_restoration(self):
        root = self.repository.parent
        remote = root / 'Remote.git'
        workspace = root / 'Publisher'
        helper = root / 'GitFlowUnity.py'
        helper.write_text(
            'import json, sys\n'
            'from pathlib import Path\n'
            'evidence, candidate, run = sys.argv[2:]\n'
            'manifest = json.loads(Path("Packages/manifest.json").read_bytes())["dependencies"]\n'
            'path = Path("Packages/packages-lock.json")\n'
            'lock = json.loads(path.read_bytes())\n'
            'lock["dependencies"]["com.unity.ugui"].update(source="local", version=manifest["com.unity.ugui"])\n'
            'path.write_text(json.dumps(lock), encoding="utf-8")\n'
            'result = dict(run=run, candidate=candidate, status="passed", warnings=0, errors=0, skipped=0)\n'
            '(Path(evidence) / "result.json").write_text(json.dumps(result), encoding="utf-8")\n',
            encoding='utf-8',
        )
        (self.repository / 'version.txt').write_text('1.0.0\n')
        queue.git(self.repository, 'add', 'version.txt')
        queue.git(self.repository, 'commit', '-m', 'Seed version')
        base = queue.git(self.repository, 'rev-parse', 'HEAD')
        queue.git(root, 'init', '--bare', str(remote))
        queue.git(self.repository, 'remote', 'add', 'origin', str(remote))
        queue.git(self.repository, 'push', 'origin', 'main')
        command = [sys.executable, str(helper), 'compile-project', '{evidence}', '{candidate}', '{run}']
        policy = dict(self.policy, schema=1, version_file='version.txt', documentation_only=False,
                      checks=[dict(name='compile_project', kind='compilation', command=command,
                                   inputs=['.'], timeout_seconds=30)])
        config = queue.configure(self.repository, 'origin', workspace, policy)
        queue.git(self.repository, 'switch', '-c', 'worker')
        (self.repository / 'task.txt').write_text('Fixture change\n')
        queue.git(self.repository, 'add', 'task.txt')
        queue.git(self.repository, 'commit', '-m', 'Prepare fixture change')
        queued = queue.submit(self.repository, 'origin', 'Fixture profile preflight', 'patch',
                              'Exercise a publisher-side delay', committed_only=True)
        rows = queue.entries(self.repository, 'origin')
        self.assertEqual(rows[0][2], queued)
        control = queue.common(self.repository) / 'gameforge_queue'

        def untouched():
            self.assertEqual(queue.entries(self.repository, 'origin'), rows)
            self.assertEqual(queue.remote_ref(self.repository, 'origin', 'refs/heads/main'), base)
            self.assertEqual(queue.leases.snapshot(queue, self.repository, 'origin'), (None, None))
            self.assertFalse((workspace / 'Workspace').exists())

        original_profile = self.profile.read_bytes()
        self.profile.write_bytes(original_profile + b' ')
        with self.assertRaisesRegex(queue.LocalUnityProfileUnavailable, 'Reviewed policy bytes changed'):
            queue.process_once(self.repository)
        untouched()
        self.profile.write_bytes(original_profile)
        metadata = self.prepared / 'package.json'
        original_metadata = metadata.read_bytes()
        metadata.unlink()
        restored = False

        def after_wait(_seconds):
            nonlocal restored
            observed = queue.read_json(control / 'state.json')
            if not restored:
                self.assertEqual(observed['state'], 'waiting_for_local_unity_packages')
                self.assertEqual(observed['request'], queued['id'])
                self.assertIn('package.json', observed['detail'])
                untouched()
                metadata.write_bytes(original_metadata)
                restored = True
            elif observed['state'] == 'idle':
                queue.durable(control / 'stop.json', dict(schema=queue.SCHEMA))

        with mock.patch.object(queue, 'time', mock.Mock(wraps=time)) as clock:
            clock.sleep.side_effect = after_wait
            queue.serve(self.repository, queue.digest(config))
        self.assertTrue(restored)
        origin, _, delivered = queue.entries(self.repository, 'origin')[0]
        self.assertEqual(delivered['id'], queued['id'])
        self.assertEqual(delivered['state'], 'integrated')
        self.assertEqual(len(delivered['attempts']), 1)
        self.assertEqual(queue.remote_ref(self.repository, 'origin', 'refs/heads/main'), delivered['main_commit'])
        queue.verify_published_evidence(self.repository, origin, delivered)
