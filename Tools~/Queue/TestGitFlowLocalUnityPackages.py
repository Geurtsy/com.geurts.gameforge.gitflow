"""Real Git verifies that temporary native dependencies cannot become candidate files."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

import GitFlowQueue as queue
from GitFlowLocalUnityPackages import COMPATIBILITY, LOCK, MANIFEST, inputs, validate


class LocalUnityPackagesAcceptance(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gitflow_unity_packages_')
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
