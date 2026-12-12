"""Real-Git verification reads and same-service fenced recovery; no live fault injection."""
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest import mock

import GitFlowQueue as q
import GitFlowLease as leases
from TestGitFlowQueue import QueueAcceptance


class OwnershipAcceptance(unittest.TestCase):
    setUp = QueueAcceptance.setUp
    tearDown = QueueAcceptance.tearDown
    source = QueueAcceptance.source

    def owner(self):
        q.git(self.repository, 'update-ref', 'refs/remotes/origin/main', self.base)
        return leases.Lease(q, self.repository, 'origin').acquire()

    def test_local_commit_keeps_fresh_ref_verification_when_fetch_is_unavailable(self):
        owner = self.owner()
        real = leases.transport
        operations = []

        def observed(api, root, *arguments, **options):
            operations.append(arguments[0])
            if arguments[0] == 'fetch':
                raise subprocess.TimeoutExpired('git fetch exact lease', options['timeout'])
            return real(api, root, *arguments, **options)

        with mock.patch.object(leases, 'transport', side_effect=observed):
            owner.advance()
            oid, record = leases.snapshot(q, self.repository, 'origin')
        self.assertEqual(operations.count('ls-remote'), 2)
        self.assertEqual(operations.count('push'), 1)
        self.assertNotIn('fetch', operations)
        self.assertFalse(owner.failure)
        self.assertEqual(owner.verification['expected_object_location'], 'local')
        self.assertEqual(owner.verification['observations'], [owner.oid])
        self.assertEqual(oid, owner.oid)
        self.assertEqual(record['owner'], owner.owner)
        owner.close()

    def test_released_descendant_proves_exact_final_request_ref(self):
        owner = self.owner()
        request = self.source()
        previous, reference, _ = q.entries(self.repository, 'origin', [request['id']])[0]
        final = q.object_commit(self.repository, previous, dict(request, state='integrated'), 'Fixture terminal request')
        owner.close(final_updates=(final + ':' + reference,))
        released = owner.oid
        self.assertEqual(q.remote_ref(self.repository, 'origin', reference), final)
        owner.close()
        self.assertEqual(q.remote_ref(self.repository, 'origin', q.LOCK), released)
        self.assertRaises(leases.LeaseError, owner.close, final_updates=(final + ':' + reference,))

        successor = self.owner()
        try:
            check = dict(released=True, expected_owner=owner.owner, expected_targets={reference: final})
            proof = leases.verify_child(q, self.repository, 'origin', released, **check)
            self.assertEqual(proof['matched'], 'released_descendant')
            next_control = q.object_commit(self.repository, final, dict(request, state='integrated'), 'Fixture changed control')
            successor.publish(self.repository, 'origin', [next_control + ':' + reference])
            with self.assertRaisesRegex(leases.LeaseError, 'Published targets differ'):
                leases.verify_child(q, self.repository, 'origin', released, **check)
        finally:
            successor.close()

    def test_missing_exact_commit_fetch_recovers_read_only(self):
        owner = self.owner()
        observer = self.root / 'Observer'
        observer.mkdir()
        q.git(observer, 'init')
        q.git(observer, 'remote', 'add', 'origin', str(self.remote))
        real = leases.transport
        counts = dict(fetch=0, push=0)

        def once(api, root, *arguments, **options):
            if arguments[0] in counts:
                counts[arguments[0]] += 1
            if arguments[0] == 'fetch' and counts['fetch'] == 1:
                raise leases.Rejected('Injected exit 128; no output')
            return real(api, root, *arguments, **options)

        with mock.patch.object(leases, 'transport', side_effect=once):
            proof = leases.verify_child(q, observer, 'origin', owner.oid, expected_owner=owner.owner)
        self.assertEqual(counts, dict(fetch=2, push=0))
        self.assertEqual(len(proof['read_failures']), 1)
        self.assertEqual(proof['matched'], 'exact_child')
        self.assertEqual(proof['expected_object_location'], 'fetched')
        self.assertEqual(proof['observations'], [owner.oid, owner.oid])
        owner.close()

    def test_timed_out_ref_retry_can_use_more_of_the_original_budget(self):
        owner = self.owner()
        real = leases.transport
        clock = [0.0]
        read_limits = []
        pushes = []

        def slow_ref(api, root, *arguments, **options):
            if arguments[0] == 'push':
                pushes.append(arguments)
            if arguments[0] == 'ls-remote':
                limit = options['timeout']
                read_limits.append(limit)
                elapsed = 35
                clock[0] += min(elapsed, limit)
                if elapsed > limit:
                    raise subprocess.TimeoutExpired('git ls-remote', limit)
            return real(api, root, *arguments, **options)

        with mock.patch.object(leases.time, 'monotonic', side_effect=lambda: clock[0]), \
                mock.patch.object(leases, 'transport', side_effect=slow_ref):
            owner.advance()
        self.assertEqual(read_limits, [leases.COORDINATION_TIMEOUT, leases.RETRIED_REF_READ_TIMEOUT])
        self.assertEqual(len(pushes), 1)
        self.assertLess(clock[0], leases.VERIFICATION_BUDGET)
        self.assertEqual(owner.verification['matched'], 'exact_child')
        self.assertEqual(owner.verification['read_failures'][0]['exception_type'], 'TimeoutExpired')
        self.assertFalse(owner.failure)
        owner.close()

    def test_changed_owner_during_read_retry_is_never_accepted(self):
        owner = self.owner()
        real = leases.transport
        failures = []
        def moved(api, root, *arguments, **options):
            if arguments[0] == 'ls-remote' and not failures:
                failures.append(True)
                held = q.remote_ref(root, 'origin', q.LOCK)
                value = owner.metadata('owned', 'competing owner')
                value['owner'] = 'f' * 32
                child = q.object_commit(root, held, value, 'Competing owner during read')
                real(api, root, 'push', 'origin', child + ':' + q.LOCK)
                raise leases.Rejected('Injected ref read interruption')
            return real(api, root, *arguments, **options)
        with mock.patch.object(leases, 'transport', side_effect=moved):
            self.assertRaises(leases.LeaseError, owner.advance)
        self.assertFalse(owner.verification['retryable_read_failure'])
        self.assertTrue(owner.stop.is_set())
        self.assertRaises(leases.LeaseError, owner.advance)

    def test_failed_read_cannot_extend_verification_budget(self):
        owner = self.owner()
        real = leases.transport
        clock = [0.0]
        reads = []
        def late(api, root, *arguments, **options):
            if arguments[0] == 'ls-remote':
                reads.append(arguments)
                clock[0] = leases.VERIFICATION_BUDGET + 1
                raise leases.Rejected('Read exhausted the original verification allowance')
            return real(api, root, *arguments, **options)
        with mock.patch.object(leases.time, 'monotonic', side_effect=lambda: clock[0]), mock.patch.object(leases, 'transport', side_effect=late):
            self.assertRaises(leases.LeaseError, leases.verify_child, q, self.repository, 'origin', owner.oid, expected_owner=owner.owner)
        self.assertEqual(len(reads), 1)
        owner.close()

    def test_service_recovers_a_landed_claim_timeout_without_reusing_the_fenced_owner(self):
        self.landed_claim_recovery('push_timeout')

    def test_service_recovers_an_exact_claim_after_a_push_error(self):
        self.landed_claim_recovery('push_error_exact_child')

    def test_service_recovers_when_claim_readback_after_a_push_error_is_unavailable(self):
        self.landed_claim_recovery('push_error_read_unavailable')

    def test_service_recovers_when_a_successful_claim_cannot_be_verified(self):
        self.landed_claim_recovery('verification_read_unavailable')

    def test_rejected_claim_with_no_landed_child_stays_blocked(self):
        request = self.source()
        attempted = []
        real = leases.transport

        def reject_without_updating(api, repo, *arguments, **options):
            if arguments[:2] == ('push', 'origin'):
                attempted.append(arguments[2])
                raise leases.Rejected('Disposable fixture denied this push before updating the ref')
            return real(api, repo, *arguments, **options)

        with mock.patch.object(leases, 'transport', side_effect=reject_without_updating):
            q.serve(self.repository)
        self.assertEqual(len(attempted), 1)
        self.assertEqual(q.read_json(q.state_file(self.repository))['state'], 'blocked')
        self.assertEqual(q.remote_ref(self.repository, 'origin', 'refs/heads/main'), self.base)
        self.assertIsNone(q.remote_ref(self.repository, 'origin', q.LOCK))
        row, = q.entries(self.repository, 'origin')
        self.assertEqual(row[2], request)

    def landed_claim_recovery(self, fault):
        request = self.source()
        request_before = q.entries(self.repository, 'origin')[0][0]
        control = q.common(self.repository) / 'gameforge_queue'
        real_lease, real_transport, real_process = leases.Lease, leases.transport, q.process_once
        clock, owners, claims = [0.0], [], []
        observed_at = None
        retained = False
        failed_reads = 0
        read_failures = {'push_error_read_unavailable': 1, 'verification_read_unavailable': 2}.get(fault, 0)

        def factory(*args, **kwargs):
            lease = real_lease(*args, **dict(kwargs, clock=lambda: clock[0]))
            owners.append(lease)
            return lease

        def push(api, root, *arguments, **options):
            nonlocal failed_reads
            if arguments[0] == 'ls-remote' and len(claims) == 1 and failed_reads < read_failures:
                failed_reads += 1
                error = leases.Rejected('Disposable fixture could not read the claim ref')
                error.remote_read = True
                raise error
            if arguments[:2] != ('push', 'origin'):
                return real_transport(api, root, *arguments, **options)
            self.assertEqual(options['timeout'], leases.CLAIM_PUSH_TIMEOUT)
            claims.append(arguments[2].split(':')[0])
            if len(claims) == 1:
                result = real_transport(api, root, *arguments, **options)
                if fault == 'push_timeout':
                    clock[0] += leases.CLAIM_PUSH_TIMEOUT
                    raise subprocess.TimeoutExpired('git push claim', options['timeout'])
                if fault.startswith('push_error'):
                    raise leases.Rejected('Disposable fixture lost the push acknowledgement')
                return result
            self.assertIsNotNone(observed_at)
            self.assertGreaterEqual(clock[0] - observed_at, leases.SECONDS)
            return real_transport(api, root, *arguments, **options)

        def wait(_seconds):
            nonlocal retained
            if not retained:
                stage = q.read_json(control / 'state.json')
                self.assertEqual(stage['state'], 'waiting_for_owner')
                self.assertNotIn('request', stage)
                self.assertEqual(q.entries(self.repository, 'origin')[0][0], request_before)
                self.assertEqual(q.remote_ref(self.repository, 'origin', 'refs/heads/main'), self.base)
                self.assertEqual(q.remote_ref(self.repository, 'origin', q.LOCK), claims[0])
                self.assertRaises(leases.LeaseError, owners[0].advance)
                retained = True
            clock[0] += 1
            self.assertLess(clock[0], 1000, 'Publisher did not recover through its bounded observation window')

        def process(*args, **kwargs):
            nonlocal observed_at
            try:
                result = real_process(*args, **kwargs)
            except leases.Contended:
                if observed_at is None:
                    observed_at = clock[0]
                raise
            if result['state'] == 'integrated':
                q.durable(control / 'stop.json', dict(schema=1))
            return result

        with mock.patch.object(leases, 'Lease', side_effect=factory), mock.patch.object(real_lease, 'start'), \
                mock.patch.object(leases, 'transport', side_effect=push), mock.patch.object(q, 'process_once', side_effect=process), \
                mock.patch.object(q.time, 'sleep', side_effect=wait):
            q.serve(self.repository)
        self.assertEqual(len(claims), 2)
        self.assertNotEqual(claims[0], claims[1])
        kind = 'claim_timeout' if fault == 'push_timeout' else 'claim_unconfirmed'
        proof = q.read_json(control / (kind + '_' + claims[0] + '.json'))
        self.assertEqual(proof['owner'], owners[0].owner)
        self.assertEqual(proof['state'], 'outcome_uncertain')
        self.assertEqual(proof['attempted'], claims[0])
        self.assertEqual(proof['phase'], fault)
        if fault == 'push_error_exact_child':
            self.assertEqual(proof['observed'], claims[0])
        if fault == 'verification_read_unavailable':
            self.assertTrue(proof['verification']['retryable_read_failure'])
            self.assertEqual(len(proof['verification']['read_failures']), 2)
        self.assertEqual(failed_reads, read_failures)
        self.assertNotEqual(owners[0].owner, owners[-1].owner)
        delivered = q.entries(self.repository, 'origin')[0][2]
        self.assertEqual(delivered['id'], request['id'])
        self.assertEqual(delivered['source'], request['source'])
        self.assertEqual(delivered['state'], 'integrated')
        self.assertEqual(len(delivered['attempts']), 1)
        self.assertEqual(delivered['version'], '1.0.1')

    def service_case(self, tamper=False):
        value = self.source()
        real_lease = leases.Lease
        real_transport = leases.transport
        real_gate = q.execute_gate
        real_process = q.process_once
        clock = [0.0]
        owners = []
        failures = []
        calls = []
        def factory(*args, **kwargs):
            owner = real_lease(*args, **dict(kwargs, clock=lambda: clock[0]))
            owners.append(owner)
            return owner
        def broken_ref_read(api, root, *arguments, **options):
            if arguments[0] == 'ls-remote':
                failures.append(arguments)
                raise leases.Rejected('Injected heartbeat verification ref read failure')
            return real_transport(api, root, *arguments, **options)
        def gate(*args, **kwargs):
            calls.append(args[3])
            if len(calls) == 1:
                with mock.patch.object(leases, 'transport', side_effect=broken_ref_read):
                    leases.ACTIVE.get().advance()
            return real_gate(*args, **kwargs)
        interrupted = []
        preserved = []
        def wait(seconds):
            clock[0] += leases.SECONDS / 30
            if tamper and interrupted and not preserved:
                workspace = self.workspace_root / 'Workspace'
                (workspace / 'feature.txt').write_bytes(b'concurrent staged source\r\n')
                preserved.append(True)
                q.git(workspace, 'add', 'feature.txt')
        def process(*args, **kwargs):
            if interrupted and interrupted[-1] == 'ownership':
                interrupted.append('access')
                error = q.QueueError('Injected unavailable Git read')
                error.remote_read = True
                raise error
            try:
                result = real_process(*args, **kwargs)
            except q.OwnershipRecovery:
                interrupted.append('ownership')
                raise
            if result['state'] == 'integrated':
                q.durable(q.common(self.repository) / 'gameforge_queue' / 'stop.json', dict(schema=1))
            return result
        with mock.patch.object(leases, 'Lease', side_effect=factory), mock.patch.object(real_lease, 'start'), \
                mock.patch.object(q, 'execute_gate', side_effect=gate), mock.patch.object(q, 'process_once', side_effect=process), \
                mock.patch.object(q.time, 'sleep', side_effect=wait), mock.patch.object(q, 'entries', wraps=q.entries) as reads:
            q.serve(self.repository)
        self.assertTrue(reads.call_args_list)
        expected_read = mock.call(self.repository, 'origin', [value['id']])
        self.assertTrue(all(call == expected_read for call in reads.call_args_list))
        integrated = q.entries(self.repository, 'origin')[0][2]
        self.assertEqual(integrated['id'], value['id'])
        if tamper:
            self.assertEqual(integrated['state'], 'validating')
            self.assertEqual(q.remote_ref(self.repository, 'origin', 'refs/heads/main'), self.base)
            self.assertEqual((self.workspace_root / 'Workspace/feature.txt').read_bytes(), b'concurrent staged source\r\n')
            self.assertEqual(len(calls), 1)
            state = q.read_json(q.common(self.repository) / 'gameforge_queue/state.json')
            self.assertEqual(state['state'], 'blocked')
            self.assertIn('Candidate/index changed', state['detail'])
            return
        self.assertEqual(integrated['state'], 'integrated')
        self.assertEqual(integrated['version'], '1.0.1')
        self.assertEqual(len(integrated['attempts']), 2)
        self.assertEqual(len(set(calls)), 1)
        self.assertEqual(len(failures), 2)
        self.assertEqual(interrupted, ['ownership', 'access'])
        self.assertTrue(owners[0].closed)
        self.assertTrue(owners[0].failure)
        self.assertNotEqual(owners[0].owner, owners[-1].owner)
        self.assertGreaterEqual(clock[0], leases.SECONDS)
        self.assertRaises(leases.LeaseError, owners[0].advance)
        self.assertTrue(q.ancestor(self.repository, value['source'], integrated['main_commit']))
        self.assertTrue(list((q.common(self.repository) / 'gameforge_queue').glob('ownership_recovered_*.json')))

    def test_service_survives_failed_heartbeat_reads_and_access_loss_then_delivers_original(self):
        self.service_case()

    def test_changed_index_stops_automatic_continuation_and_preserves_source(self):
        self.service_case(tamper=True)

    def interrupted_validation(self, *, stage_unrelated_edit=False, before_push=False):
        request = self.source()
        lease_type = leases.Lease
        publish = lease_type.publish

        def interrupt_publication(lease, root, remote, refspecs):
            child, reference = refspecs[0].split(':', 1)
            if before_push and reference.startswith(q.PREFIX) and q.read_request(root, child)['state'] == 'validating':
                raise SystemExit
            return publish(lease, root, remote, refspecs)

        with mock.patch.object(lease_type, 'start'), mock.patch.object(lease_type, 'close'), \
                mock.patch.object(lease_type, 'publish', interrupt_publication), \
                mock.patch.object(q, 'execute_gate', side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                q.process_once(self.repository, recover_interrupted=True)
        identity, _, original = q.entries(self.repository, 'origin')[0]
        previous_lease, owner = leases.snapshot(q, self.repository, 'origin')
        if before_push:
            self.assertEqual(original['state'], 'preparing')
            checkpoint = q.read_json(q.common(self.repository) / 'gameforge_queue' / 'validation-interruption.json')
            self.assertEqual(checkpoint['parent'], identity)
            proposed = checkpoint['control']
            self.assertNotEqual(proposed, identity)
            original = q.read_request(self.repository, proposed)
        self.assertEqual(original['state'], 'validating')
        workspace = self.workspace_root / 'Workspace'
        if stage_unrelated_edit:
            (workspace / 'feature.txt').write_bytes(b'Unrelated local edit\n')
            q.git(workspace, 'add', 'feature.txt')
        clock = [0.0]
        with mock.patch.object(leases, 'Lease', side_effect=lambda *args: lease_type(*args, clock=lambda: clock[0])):
            with self.assertRaises(leases.Contended):
                q.process_once(self.repository, recover_interrupted=True)
            self.assertEqual(leases.snapshot(q, self.repository, 'origin')[0], previous_lease)
            self.assertEqual(q.remote_ref(self.repository, 'origin', 'refs/heads/main'), self.base)
            clock[0] += owner['lease_seconds']
            if stage_unrelated_edit:
                with self.assertRaisesRegex(q.QueueError, 'HEAD or index changed'):
                    q.process_once(self.repository, recover_interrupted=True)
                self.assertEqual(q.entries(self.repository, 'origin')[0][0], identity)
                self.assertEqual(q.remote_ref(self.repository, 'origin', 'refs/heads/main'), self.base)
                self.assertEqual(q.git(workspace, 'diff', '--staged', '--name-only'), 'feature.txt')
                self.assertEqual((workspace / 'feature.txt').read_bytes(), b'Unrelated local edit\n')
                return
            resumed = q.process_once(self.repository, recover_interrupted=True)
        self.assertEqual(resumed['id'], request['id'])
        self.assertEqual(resumed['state'], 'integrated')
        self.assertEqual(resumed['main_commit'], original['candidate'])
        self.assertEqual(resumed['version'], original['version'])
        self.assertEqual(len(resumed['attempts']), 1)
        if before_push:
            delivered, _, _ = q.entries(self.repository, 'origin')[0]
            self.assertTrue(q.ancestor(self.repository, proposed, delivered))
        gate, = resumed['receipt']['checks']
        result = q.read_json(Path(gate['folder']) / 'result.json')
        self.assertEqual((result['warnings'], result['errors']), (0, 0))

    def interrupted_native_version(self, *, tamper=None):
        from GitFlowLocalUnityPackages import COMPATIBILITY, LOCK, MANIFEST
        from GitFlowProcess import child_process

        settings = 'ProjectSettings.asset'
        original_settings = b'bundleVersion: 1.0.0\r\n'
        package = 'com.unity.ugui'
        revision = 'f' * 40
        prepared = self.root / 'Prepared'
        prepared.mkdir()
        q.durable(prepared / 'package.json', dict(name=package, version='2.6.1'))
        profile = self.root / 'profile.json'
        q.durable(profile, dict(schema=1, compatibility_revision=revision, packages={
            package: dict(path=str(prepared), original_version='2.6.0', prepared_version='2.6.1')}))
        (self.repository / 'Packages').mkdir()
        q.durable(self.repository / MANIFEST, dict(dependencies={
            package: '2.6.0', COMPATIBILITY: 'https://example.invalid/compatibility.git#' + revision}))
        q.durable(self.repository / LOCK, dict(dependencies={
            package: dict(version='2.6.0', source='registry'),
            COMPATIBILITY: dict(hash=revision, source='git')}))
        (self.repository / settings).write_bytes(original_settings)
        q.git(self.repository, 'add', '--', settings, MANIFEST, LOCK)
        q.git(self.repository, 'commit', '-m', 'Configure the prepared package fixture')
        q.git(self.repository, 'push', 'origin', 'main')
        main = q.git(self.repository, 'rev-parse', 'HEAD')
        baseline = {name: (self.repository / name).read_bytes() for name in (MANIFEST, LOCK)}
        started = self.root / 'native-started'
        helper = self.root / 'GitFlowUnity.py'
        helper.write_text(
            'import json, sys, time\n'
            'from pathlib import Path\n'
            'mode, evidence, first, second = sys.argv[1:]\n'
            'manifest = json.loads(Path("Packages/manifest.json").read_bytes())["dependencies"]\n'
            'lock = Path("Packages/packages-lock.json")\n'
            'resolved = json.loads(lock.read_bytes())\n'
            'resolved["dependencies"]["com.unity.ugui"].update('
            'source="local", version=manifest["com.unity.ugui"])\n'
            'lock.write_text(json.dumps(resolved), encoding="utf-8")\n'
            'if mode == "synchronize-version":\n'
            '    Path("ProjectSettings.asset").write_bytes(("bundleVersion: " + first + "\\r\\n").encode())\n'
            '    pending = Path(second + ".pending")\n'
            '    if not Path(second).exists():\n'
            '        pending.write_text("ready", encoding="utf-8")\n'
            '        pending.replace(second)\n'
            '        time.sleep(60)\n'
            'else:\n'
            '    report = dict(run=second, candidate=first, status="passed", warnings=0, errors=0, skipped=0)\n'
            '    (Path(evidence) / "result.json").write_text(json.dumps(report), encoding="utf-8")\n',
            encoding='utf-8')
        version_command = [sys.executable, str(helper), 'synchronize-version', '{evidence}', '{version}', str(started)]
        compilation = dict(self.policy['checks'][0], command=[
            sys.executable, str(helper), 'compile-project', '{evidence}', '{candidate}', '{run}'])
        policy = dict(self.policy, checks=[compilation], native_version_command=version_command,
                      native_version_outputs=[settings], local_unity_packages=dict(profile=str(profile), sha256=q.file_digest(profile)))
        control_dir = q.common(self.repository) / 'gameforge_queue'
        config = dict(q.configuration(self.repository), policy=policy, policy_hash=q.digest(policy))
        q.durable(control_dir / 'configuration.json', config)
        q.durable(self.workspace_root / 'ownership.json', config)
        request = self.source()
        workspace = self.workspace_root / 'Workspace'
        driver = 'import sys; sys.path.insert(0, sys.argv[1]); import GitFlowQueue as q; q.process_once(sys.argv[2], recover_interrupted=True)'
        arguments = [sys.executable, '-B', '-c', driver, str(Path(q.__file__).parent), str(self.repository)]

        with child_process(arguments, cwd=self.repository, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as publisher:
            deadline = time.monotonic() + 35
            while not started.is_file():
                self.assertIsNone(publisher.poll(), 'The disposable publisher exited before native changes.')
                self.assertLess(time.monotonic(), deadline, 'The native fixture never mutated its worktree.')
                time.sleep(0.1)
            checkpoint = q.read_json(control_dir / 'validation-interruption.json')
            self.assertEqual(checkpoint['phase'], 'native_version')
            self.assertEqual(set(checkpoint['session_outputs']), {MANIFEST, LOCK, settings, 'version.txt'})
            self.assertEqual(q.git(workspace, 'rev-parse', 'HEAD'), checkpoint['candidate'])
            for name, data in baseline.items():
                self.assertNotEqual((workspace / name).read_bytes(), data)

        identity, reference, original = q.entries(self.repository, 'origin')[0]
        self.assertEqual(original['state'], 'preparing')
        self.assertEqual(checkpoint['control'], identity)
        self.assertEqual(q.remote_ref(self.repository, 'origin', 'refs/heads/main'), main)
        previous_lease, owner = leases.snapshot(q, self.repository, 'origin')
        dirty = {name: (workspace / name).read_bytes() for name in (*baseline, settings)}
        evidence = self.workspace_root / 'Evidence' / request['id']
        if tamper == 'staged':
            (workspace / 'feature.txt').write_bytes(b'Unrelated staged source\n')
            q.git(workspace, 'add', 'feature.txt')
        if tamper == 'receipt':
            location = evidence / checkpoint['gate'] / 'invocation.json'
            location.write_bytes(location.read_bytes() + b' ')

        clock = [0.0]
        lease_type = leases.Lease
        with mock.patch.object(leases, 'Lease', side_effect=lambda *args: lease_type(*args, clock=lambda: clock[0])):
            with self.assertRaises(leases.Contended):
                q.process_once(self.repository, recover_interrupted=True)
            self.assertEqual(leases.snapshot(q, self.repository, 'origin')[0], previous_lease)
            clock[0] += owner['lease_seconds']
            if tamper:
                match = 'HEAD or index changed' if tamper == 'staged' else 'invocation no longer matches'
                with self.assertRaisesRegex(q.QueueError, match):
                    q.process_once(self.repository, recover_interrupted=True)
                self.assertEqual(q.remote_ref(self.repository, 'origin', reference), identity)
                self.assertEqual(q.remote_ref(self.repository, 'origin', 'refs/heads/main'), main)
                for name, data in dirty.items():
                    self.assertEqual((workspace / name).read_bytes(), data)
                if tamper == 'staged':
                    self.assertEqual(q.git(workspace, 'diff', '--cached', '--name-only'), 'feature.txt')
                return
            result = q.process_once(self.repository, recover_interrupted=True)

        self.assertEqual((result['id'], result['version'], result['state']), (request['id'], '1.0.1', 'integrated'))
        self.assertEqual(len(result['attempts']), 1)
        self.assertTrue(q.ancestor(self.repository, checkpoint['candidate'], result['main_commit']))
        self.assertTrue(q.ancestor(self.repository, identity, q.remote_ref(self.repository, 'origin', reference)))
        recovery, = list(evidence.glob('interrupted_*'))
        receipt = q.read_json(recovery / 'session-restoration.json')
        self.assertEqual(set(receipt['restored']), set(dirty))
        for name, data in dirty.items():
            self.assertEqual((recovery / receipt['failed_outputs'][name]['artifact']).read_bytes(), data)
        self.assertEqual((workspace / settings).read_bytes(), b'bundleVersion: 1.0.1\r\n')
        for name, data in baseline.items():
            self.assertEqual((workspace / name).read_bytes(), data)
        gate, = result['receipt']['checks']
        proof = q.read_json(Path(gate['folder']) / 'result.json')
        self.assertEqual((proof['candidate'], proof['warnings'], proof['errors']), (result['main_commit'], 0, 0))

    def test_abandoned_native_version_recovers_same_request_after_the_full_lease_window(self):
        self.interrupted_native_version()

    def test_abandoned_native_version_preserves_unrelated_staging(self):
        self.interrupted_native_version(tamper='staged')

    def test_abandoned_native_version_rejects_changed_invocation_evidence(self):
        self.interrupted_native_version(tamper='receipt')

    def joined_case(self, *, failure=None):
        import GitFlowUnity as unity
        from GitFlowJoinedValidation import SETTINGS, VERSION
        from GitFlowLocalUnityPackages import COMPATIBILITY, LOCK, MANIFEST

        package = 'com.unity.ugui'
        revision = 'f' * 40
        editor = self.root / 'Unity.exe'
        editor.touch()
        version_path = self.repository / VERSION
        version_path.parent.mkdir()
        version_path.write_bytes(b'1.0.0\n')
        (self.repository / SETTINGS).write_bytes(b'PlayerSettings:\n  bundleVersion: 1.0.0\n')
        (self.repository / 'Packages').mkdir()
        q.durable(self.repository / MANIFEST, dict(dependencies={
            package: '2.6.0', COMPATIBILITY: 'https://example.invalid/compatibility.git#' + revision}))
        q.durable(self.repository / LOCK, dict(dependencies={
            package: dict(version='2.6.0', source='registry'),
            COMPATIBILITY: dict(hash=revision, source='git')}))
        q.git(self.repository, 'add', '--', VERSION, SETTINGS, MANIFEST, LOCK)
        q.git(self.repository, 'commit', '-m', 'Set up the joined Unity policy fixture')
        q.git(self.repository, 'push', 'origin', 'main')
        base = q.git(self.repository, 'rev-parse', 'HEAD')
        original = {name: (self.repository / name).read_bytes() for name in (MANIFEST, LOCK)}
        package_dir = self.root / 'Prepared'
        package_dir.mkdir()
        q.durable(package_dir / 'package.json', dict(name=package, version='2.6.1'))
        profile = self.root / 'profile.json'
        q.durable(profile, dict(schema=1, compatibility_revision=revision, packages={
            package: dict(path=str(package_dir), original_version='2.6.0', prepared_version='2.6.1')}))

        adapter = self.root / 'GitFlowUnity.py'
        adapter.write_text(
            'import argparse,json,sys\n'
            'from pathlib import Path\n'
            'p=argparse.ArgumentParser()\n'
            'p.add_argument("--repository"); p.add_argument("--unity"); p.add_argument("--evidence")\n'
            'p.add_argument("--candidate"); p.add_argument("--run")\n'
            'a=p.parse_args(sys.argv[2:]); assert sys.argv[1]=="compile-project"\n'
            'manifest=json.loads(Path("Packages/manifest.json").read_bytes())["dependencies"]\n'
            'lock=Path("Packages/packages-lock.json"); data=json.loads(lock.read_bytes())\n'
            'data["dependencies"]["com.unity.ugui"].update(source="local",version=manifest["com.unity.ugui"])\n'
            'lock.write_text(json.dumps(data),encoding="utf-8")\n'
            'report=dict(run=a.run,candidate=a.candidate,status="passed",warnings=0,errors=0,skipped=0)\n'
            '(Path(a.evidence)/"result.json").write_text(json.dumps(report),encoding="utf-8")\n',
            encoding='utf-8')
        shared = ['--repository', '{repository}', '--unity', str(editor), '--evidence', '{evidence}']
        compiler = dict(self.policy['checks'][0], command=[
            sys.executable, str(adapter), 'compile-project', *shared, '--run', '{run}', '--candidate', '{candidate}'])
        final = dict(self.policy['checks'][0], name='final_probe', kind='final')
        policy = dict(self.policy, version_file=VERSION, native_version_outputs=[SETTINGS], checks=[compiler, final],
                      native_version_command=[sys.executable, str(adapter), 'synchronize-version', *shared, '--version', '{version}'],
                      local_unity_packages=dict(profile=str(profile), sha256=q.file_digest(profile)),
                      documentation_only=False)
        control = q.common(self.repository) / 'gameforge_queue'
        config = dict(q.configuration(self.repository), policy=policy, policy_hash=q.digest(policy))
        q.durable(control / 'configuration.json', config)
        q.durable(self.workspace_root / 'ownership.json', config)
        activation = q.set_joined_native_validation(self.repository, q.digest(config), True)
        selected = q.configuration(self.repository)
        self.assertEqual(q.digest(selected), activation['configuration_identity'])
        self.assertEqual(selected['policy'], dict(policy, joined_native_validation=True))
        request = self.source()
        workspace = self.workspace_root / 'Workspace'
        joined_commits = []

        def fake_unity(arguments, *, prepare_candidate, timeout, cancelled):
            self.assertEqual(timeout, compiler['timeout_seconds'])
            self.assertFalse(cancelled.is_set())
            self.assertEqual(arguments.unity, str(editor))
            (workspace / SETTINGS).write_bytes(b'PlayerSettings:\n  bundleVersion: 1.0.1\n')
            manifest = q.read_json(workspace / MANIFEST)['dependencies']
            dependencies = q.read_json(workspace / LOCK)
            dependencies['dependencies'][package].update(source='local', version=manifest[package])
            q.durable(workspace / LOCK, dependencies)
            prior = q.git(workspace, 'rev-parse', 'HEAD')
            stamp = prepare_candidate(time.monotonic() + 10)
            joined_commits.append(stamp)
            self.assertEqual(q.git(workspace, 'rev-parse', 'HEAD'), prior)
            proof = q.read_json(control / 'validation-interruption.json')
            self.assertEqual((proof['candidate'], proof['joined_candidate']), (prior, stamp))
            if failure == 'interruption':
                raise SystemExit()
            if failure == 'warning':
                raise unity.QueueError('Joined fixture compiler warning')
            q.durable(Path(arguments.evidence) / 'result.json', dict(
                run=arguments.run, candidate=stamp, status='passed', warnings=0, errors=0))

        lease_type = leases.Lease
        if failure in ('interruption', 'replay_interruption'):
            # Simulate a dead publisher without leaving its heartbeat thread in the test process.
            with mock.patch.object(unity, 'execute', side_effect=fake_unity), \
                    mock.patch.object(lease_type, 'start'), mock.patch.object(lease_type, 'close'):
                with self.assertRaises(SystemExit):
                    q.process_once(self.repository, recover_interrupted=True)
            previous, owner = leases.snapshot(q, self.repository, 'origin')
            clock = [0.0]
            with mock.patch.object(leases, 'Lease', side_effect=lambda *args: lease_type(*args, clock=lambda: clock[0])):
                with self.assertRaises(leases.Contended):
                    q.process_once(self.repository, recover_interrupted=True)
                self.assertEqual(leases.snapshot(q, self.repository, 'origin')[0], previous)
                self.assertEqual(q.remote_ref(self.repository, 'origin', 'refs/heads/main'), base)
                clock[0] += owner['lease_seconds']
                result = q.process_once(self.repository, recover_interrupted=True)
        elif failure == 'warning':
            with mock.patch.object(unity, 'execute', side_effect=fake_unity):
                with self.assertRaises(q.QueueError):
                    q.process_once(self.repository, recover_interrupted=True)
            self.assertEqual(q.remote_ref(self.repository, 'origin', 'refs/heads/main'), base)
            failed, = q.entries(self.repository, 'origin')
            self.assertEqual(failed[2]['state'], 'validation_failed')
            self.assertEqual(failed[2]['attempts'][0]['candidate'], joined_commits[0])
            self.assertEqual(q.clean(workspace, return_head=True), joined_commits[0])
            return
        else:
            with mock.patch.object(unity, 'execute', side_effect=fake_unity):
                result = q.process_once(self.repository, recover_interrupted=True)

        self.assertEqual((result['id'], result['state'], result['version']), (request['id'], 'integrated', '1.0.1'))
        self.assertEqual(joined_commits, [result['main_commit']])
        gate, final_gate = result['receipt']['checks']
        self.assertEqual(gate['name'], 'compile_project')
        self.assertEqual(final_gate['name'], 'final_probe')
        for check in (gate, final_gate):
            self.assertEqual(q.read_json(Path(check['folder']) / 'result.json')['candidate'], joined_commits[0])
        overlay = q.read_json(Path(gate['folder']) / 'local-unity-packages.json')
        self.assertEqual(overlay['candidate'], joined_commits[0])
        self.assertNotIn(str(package_dir), json.dumps(overlay))
        for name, original_bytes in original.items():
            self.assertEqual((workspace / name).read_bytes(), original_bytes)
        receipt, = q.entries(self.repository, 'origin')
        q.verify_published_evidence(self.repository, receipt[0], receipt[2])

    def test_joined_gate_publishes_only_after_the_same_candidate_passes_remaining_checks(self):
        self.joined_case()

    def test_joined_compiler_failure_preserves_candidate_and_blocks_publication(self):
        self.joined_case(failure='warning')

    def test_joined_crash_recovers_the_recorded_version_commit_under_fresh_ownership(self):
        self.joined_case(failure='interruption')

    def test_joined_version_runs_the_standard_lfs_post_commit_hook(self):
        from GitFlowJoinedValidation import history_mode

        q.git(self.repository, 'lfs', 'install', '--local')
        hooks = Path(q.git(self.repository, 'rev-parse', '--path-format=absolute', '--git-path', 'hooks'))
        self.assertEqual(history_mode(q, self.repository), 'lfs_commit')
        hook = hooks / 'post-commit'
        standard = hook.read_bytes()
        hook.write_bytes(standard + b'\n# Custom hook addition\n')
        self.assertIsNone(history_mode(q, self.repository))
        hook.write_bytes(standard)
        trace = []
        process = q.process_run

        def observe(arguments, **options):
            if arguments[:3] != ['git', 'commit', '--only']:
                return process(arguments, **options)
            options['env']['GIT_TRACE'] = '1'
            result = process(arguments, **options)
            trace.append(result.stderr.decode('utf-8', 'replace'))
            return result

        with mock.patch.object(q, 'process_run', side_effect=observe):
            self.joined_case()
        self.assertEqual(len(trace), 1)
        self.assertRegex(trace[0], r'\bgit(?:-| )lfs post-commit\b')

    def test_interrupted_lfs_version_commit_recovers_the_exact_joined_candidate(self):
        q.git(self.repository, 'lfs', 'install', '--local')
        git = q.git
        interrupted = []

        def interrupt(workspace, *arguments, **options):
            if arguments[:2] == ('commit', '--only') and not interrupted:
                interrupted.append(workspace)
                raise SystemExit()
            return git(workspace, *arguments, **options)

        with mock.patch.object(q, 'git', side_effect=interrupt):
            self.joined_case(failure='replay_interruption')
        self.assertEqual(interrupted, [self.workspace_root / 'Workspace'])

    def test_replacement_validates_exact_interrupted_candidate_after_full_lease_observation(self):
        self.interrupted_validation()

    def test_replacement_preserves_staged_changes_during_interrupted_validation(self):
        self.interrupted_validation(stage_unrelated_edit=True)

    def test_replacement_recovers_prepared_validation_commit_before_push(self):
        self.interrupted_validation(before_push=True)

    def test_prepared_validation_preserves_unrelated_staged_edits(self):
        self.interrupted_validation(stage_unrelated_edit=True, before_push=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
