"""Real-Git controls for shorter leases with unchanged large-publication allowance."""
import datetime
import subprocess
import unittest
from unittest import mock

import GitFlowQueue as q
import GitFlowLease as leases
from TestGitFlowQueue import QueueAcceptance


class TimingAcceptance(unittest.TestCase):
    setUp = QueueAcceptance.setUp
    tearDown = QueueAcceptance.tearDown

    def owner(self, clock):
        q.git(self.repository, 'update-ref', 'refs/remotes/origin/main', self.base)
        return leases.Lease(q, self.repository, 'origin', clock=lambda: clock[0]).acquire()

    def test_old_record_duration_is_never_shortened_by_new_default(self):
        parent = self.base
        for duration in (1800, 180, leases.SECONDS):
            with self.subTest(recorded_seconds=duration):
                clock = [0.0]
                metadata = dict(lease_protocol=1, state='owned', owner='f'*32, host='OtherHost',
                                lease_seconds=duration, updated_utc='2099-01-01T00:00:00+00:00')
                child = q.object_commit(self.repository, parent, metadata, 'Compatible prior lease')
                q.git(self.repository, 'push', 'origin', child + ':' + q.LOCK)
                observer = leases.Lease(q, self.repository, 'origin', clock=lambda: clock[0])
                with self.assertRaises(leases.Contended) as pending:
                    observer.acquire()
                self.assertEqual(pending.exception.observation_remaining, duration)
                clock[0] = min(leases.SECONDS, duration) - 0.01
                self.assertRaises(leases.Contended, observer.acquire)
                clock[0] = duration - 0.01
                with self.assertRaises(leases.Contended) as pending:
                    observer.acquire()
                self.assertAlmostEqual(pending.exception.observation_remaining, 0.01)
                clock[0] = duration
                observer.acquire()
                record = q.read_request(self.repository, observer.oid)
                self.assertEqual(record['lease_seconds'], 600)
                observer.close()
                parent = observer.oid

    def test_service_rechecks_at_the_end_of_the_observation_window(self):
        for remaining, expected in ((1.2, 2), (120, 60), (None, 60)):
            with self.subTest(remaining=remaining):
                pending = leases.Contended('Fixture owner is still active', observation_remaining=remaining)
                with mock.patch.object(q, 'process_once', side_effect=[pending, {'state': 'blocked'}]) as process, \
                        mock.patch.object(q.time, 'sleep') as sleep:
                    q.serve(self.repository)
                self.assertEqual(process.call_count, 2)
                self.assertEqual(sleep.call_args_list, [mock.call(1)] * expected)

    def test_service_retries_the_first_remote_read_failure_early(self):
        transient = q.QueueError('Fixture remote is unavailable')
        transient.remote_read = True
        outcomes = [transient, transient, {'state': 'idle'}, transient, {'state': 'blocked'}]
        attempted_at = []

        with mock.patch.object(q.time, 'sleep') as sleep:
            def process(*args, **kwargs):
                attempted_at.append(sleep.call_count)
                result = outcomes[len(attempted_at) - 1]
                if isinstance(result, q.QueueError):
                    raise result
                return result

            with mock.patch.object(q, 'process_once', side_effect=process), \
                    mock.patch.object(q, 'update_state', wraps=q.update_state) as state:
                q.serve(self.repository)
            self.assertEqual(attempted_at, [0, 15, 75, 135, 150])
            self.assertEqual(sleep.call_args_list, [mock.call(1)] * 150)
            self.assertEqual([call.kwargs['state'] for call in state.call_args_list], ['waiting_for_access'] * 3)

    def test_healthy_renewal_resets_short_takeover_window_and_old_owner_is_fenced(self):
        clock = [0.0]
        owner = self.owner(clock)
        observed = [0.0]
        contender = leases.Lease(q, self.repository, 'origin', clock=lambda: observed[0])
        self.assertRaises(leases.Contended, contender.acquire)
        observed[0] = 599.9
        self.assertRaises(leases.Contended, contender.acquire)
        owner.advance()
        observed[0] = 600.0
        self.assertRaises(leases.Contended, contender.acquire)
        observed[0] = 1199.9
        self.assertRaises(leases.Contended, contender.acquire)
        observed[0] = 1200.0
        contender.acquire()
        self.assertRaises(leases.LeaseError, owner.advance)
        self.assertEqual(q.remote_ref(self.repository, 'origin', q.LOCK), contender.oid)
        contender.close()

    def test_large_publication_renews_first_and_retains_full_five_minute_transport(self):
        clock = [0.0]
        owner = self.owner(clock)
        clock[0] = 300.0
        real = leases.transport
        writes = []
        target = 'refs/heads/gameforge/timing-fixture'
        def record(api, root, *arguments, **options):
            if arguments[0] == 'push':
                writes.append(dict(arguments=arguments, timeout=options.get('timeout', leases.TRANSPORT_TIMEOUT), remaining=owner.deadline-clock[0]))
            return real(api, root, *arguments, **options)
        with mock.patch.object(leases, 'transport', side_effect=record):
            owner.publish(self.repository, 'origin', [self.base+':'+target])
        self.assertEqual(len(writes), 2)
        self.assertEqual(writes[0]['timeout'], leases.HEARTBEAT_PUSH_TIMEOUT)
        self.assertFalse(any(target in arg for arg in writes[0]['arguments']))
        self.assertEqual(writes[1]['timeout'], 300)
        self.assertGreaterEqual(writes[1]['remaining'], 300+leases.VERIFICATION_BUDGET)
        self.assertEqual(q.remote_ref(self.repository, 'origin', target), self.base)
        owner.close()

    def test_recent_publication_defers_redundant_heartbeat(self):
        clock = [0.0]
        owner = self.owner(clock)
        target = 'refs/heads/gameforge/recent-publication-fixture'
        real = leases.transport
        waits, writes = [], []

        def record(api, root, *arguments, **options):
            if arguments[0] == 'push':
                writes.append((clock[0], any(target in spec for spec in arguments)))
            return real(api, root, *arguments, **options)

        def wait(delay):
            waits.append(delay)
            if len(waits) == 1:
                clock[0] = 20.0
                owner.publish(self.repository, 'origin', [self.base + ':' + target])
                clock[0] = 30.0
                return False
            if len(waits) == 2:
                clock[0] = 50.0
                return False
            return True

        with mock.patch.object(leases.threading, 'Thread') as thread:
            owner.start()
        with mock.patch.object(owner.stop, 'wait', side_effect=wait), mock.patch.object(leases, 'transport', side_effect=record):
            thread.call_args.kwargs['target']()
        self.assertEqual(waits, [30.0, 20.0, 30.0])
        self.assertEqual(writes, [(20.0, True), (50.0, False)])
        self.assertEqual(owner.deadline, 50.0 + leases.SECONDS)
        self.assertEqual(q.remote_ref(self.repository, 'origin', target), self.base)
        self.assertEqual(q.remote_ref(self.repository, 'origin', q.LOCK), owner.oid)
        owner.thread = None
        owner.close()

    def test_slow_initial_claim_has_time_without_extending_ownership(self):
        clock = [0.0]
        real = leases.transport
        pushes = []

        def slow(api, root, *arguments, **options):
            if arguments[0] == 'push':
                timeout = options['timeout']
                pushes.append(timeout)
                clock[0] += min(40, timeout)
                if timeout < 40:
                    raise subprocess.TimeoutExpired('git push claim', timeout)
            return real(api, root, *arguments, **options)

        with mock.patch.object(leases, 'transport', side_effect=slow):
            owner = self.owner(clock)
        self.assertEqual(pushes, [75])
        self.assertEqual(clock[0], 40.0)
        self.assertEqual(owner.deadline, leases.SECONDS)
        self.assertEqual(q.remote_ref(self.repository, 'origin', q.LOCK), owner.oid)
        owner.close()

    def test_slow_heartbeat_push_has_time_and_the_same_original_deadline(self):
        clock = [0.0]
        owner = self.owner(clock)
        original = owner.oid
        deadline = owner.deadline
        real = leases.transport
        pushes = []

        def slow(api, root, *arguments, **options):
            if arguments[0] == 'push':
                pushes.append(options['timeout'])
                delay = 60
                clock[0] += min(delay, options['timeout'])
                if delay > options['timeout']:
                    raise subprocess.TimeoutExpired('git push --atomic', options['timeout'])
                self.assertLess(clock[0], deadline)
            return real(api, root, *arguments, **options)

        with mock.patch.object(leases, 'transport', side_effect=slow):
            owner.advance()
        self.assertEqual(pushes, [leases.HEARTBEAT_PUSH_TIMEOUT])
        self.assertNotEqual(owner.oid, original)
        self.assertEqual(owner.deadline, deadline)
        self.assertEqual(q.remote_ref(self.repository, 'origin', q.LOCK), owner.oid)
        owner.close()

    def test_late_verified_publication_preserves_the_next_heartbeat_reserve(self):
        clock = [0.0]
        owner = self.owner(clock)
        target = 'refs/heads/gameforge/heartbeat-reserve-fixture'
        real_commit = q.object_commit
        real_transport = leases.transport

        def prepare(*args, **kwargs):
            clock[0] += 20.0
            return real_commit(*args, **kwargs)

        def transfer(api, root, *arguments, **options):
            result = real_transport(api, root, *arguments, **options)
            if arguments[0] == 'push':
                clock[0] += 295.0
            elif arguments[0] == 'ls-remote':
                clock[0] += 85.0
            return result

        with mock.patch.object(q, 'object_commit', side_effect=prepare), mock.patch.object(leases, 'transport', side_effect=transfer):
            owner.publish(self.repository, 'origin', [self.base + ':' + target])
        self.assertEqual(clock[0], 400.0)
        self.assertEqual(owner.deadline, 600.0)
        self.assertEqual(owner.next_heartbeat, 415.0)
        self.assertLess(owner.next_heartbeat, clock[0] + leases.HEARTBEAT)
        self.assertEqual(q.remote_ref(self.repository, 'origin', target), self.base)
        clock[0] = owner.next_heartbeat
        owner.advance()
        self.assertEqual(owner.deadline, 1015.0)
        self.assertEqual(q.remote_ref(self.repository, 'origin', q.LOCK), owner.oid)
        owner.close()

    def test_timed_out_heartbeat_push_is_fenced_without_a_second_write(self):
        owner = self.owner([0.0])
        held = owner.oid
        deadline = owner.deadline
        real = leases.transport
        pushes = []

        def uncertain(api, root, *arguments, **options):
            if arguments[0] == 'push':
                pushes.append(arguments)
                raise subprocess.TimeoutExpired('git push --atomic', options['timeout'])
            return real(api, root, *arguments, **options)

        with mock.patch.object(leases, 'transport', side_effect=uncertain):
            self.assertRaises(leases.LeaseError, owner.advance)
            self.assertRaises(leases.LeaseError, owner.advance)
        self.assertEqual(len(pushes), 1)
        self.assertEqual(owner.deadline, deadline)
        self.assertEqual(q.remote_ref(self.repository, 'origin', q.LOCK), held)

    def test_late_delivery_verification_cannot_revive_old_deadline(self):
        clock = [0.0]
        owner = self.owner(clock)
        deadline = owner.deadline
        real = leases.transport
        writes = []
        target = 'refs/heads/gameforge/late-timing-fixture'
        def late(api, root, *arguments, **options):
            result = real(api, root, *arguments, **options)
            if arguments[0] == 'push':
                writes.append(arguments)
            elif arguments[0] == 'ls-remote':
                clock[0] = deadline
            return result
        with mock.patch.object(leases, 'transport', side_effect=late):
            self.assertRaises(leases.LeaseError, owner.publish, self.repository, 'origin', [self.base+':'+target])
        self.assertEqual(len(writes), 1)
        self.assertEqual(owner.deadline, deadline)
        self.assertTrue(owner.failure)
        self.assertRaises(leases.LeaseError, owner.advance)

    def test_atomic_delivery_reads_lease_request_and_main_together(self):
        request = QueueAcceptance.source(self)
        reference = q.PREFIX + request['id']
        previous = q.remote_ref(self.repository, 'origin', reference)
        owner = self.owner([0.0])
        main = 'refs/heads/main'
        real = leases.transport
        advertised = []

        def record(api, root, *arguments, **options):
            if arguments[0] == 'ls-remote':
                advertised.append(arguments[2:])
            return real(api, root, *arguments, **options)

        delivery = dict(request, state='published', main_commit=request['source'])
        with mock.patch.object(leases, 'transport', side_effect=record), mock.patch.object(q, 'remote_ref', wraps=q.remote_ref) as separate:
            child = q.publish_record(self.repository, 'origin', owner, previous, reference, delivery,
                                     targets=[request['source'] + ':' + main])
        separate.assert_not_called()
        self.assertEqual(advertised, [(q.LOCK, reference, main)])
        self.assertEqual(owner.verification['observations'], [owner.oid])
        self.assertEqual(owner.verification['target_observations'], [{reference: child, main: request['source']}])
        self.assertEqual(q.remote_ref(self.repository, 'origin', main), request['source'])
        self.assertEqual(q.remote_ref(self.repository, 'origin', reference), child)
        owner.close()

    def test_atomic_publication_preflight_shares_reads_and_transfers_exact_objects(self):
        owner = self.owner([0.0])
        linked = self.root / 'Linked source'
        q.git(self.repository, 'worktree', 'add', '--detach', str(linked), self.base)

        for label, source, common_reads in (('owner', self.repository, 0), ('linked', linked, 2)):
            with self.subTest(source=label):
                targets = [f'refs/heads/fixture-{label}-{number}' for number in (1, 2)]
                specs = [self.base + ':' + target for target in targets]
                with mock.patch.object(q, 'git', wraps=q.git) as git, \
                        mock.patch.object(leases, 'transport', wraps=leases.transport) as transports:
                    owner.publish(source, 'origin', specs)
                reads = [call.args[1:] for call in git.call_args_list if call.args[1] == 'rev-parse']
                self.assertEqual(reads, [('rev-parse', '--git-common-dir')] * common_reads)
                self.assertFalse(any(call.args[2] == 'fetch' for call in transports.call_args_list))
                self.assertEqual([q.remote_ref(self.repository, 'origin', target) for target in targets], [self.base] * 2)

        clone = self.root / 'Separate source'
        q.git(self.root, 'clone', '--no-local', '--branch', 'main', str(self.remote), str(clone))
        q.git(clone, 'remote', 'set-url', 'origin', owner.identity[0])
        q.git(clone, 'config', 'user.name', 'GitFlow independent fixture')
        q.git(clone, 'config', 'user.email', 'fixture@example.invalid')
        q.git(clone, 'commit', '--allow-empty', '-m', 'First separate source')
        first = q.git(clone, 'rev-parse', 'HEAD')
        q.git(clone, 'commit', '--allow-empty', '-m', 'Second separate source')
        second = q.git(clone, 'rev-parse', 'HEAD')
        fetch_head = q.common(self.repository) / 'FETCH_HEAD'
        fetch_head.write_bytes(b'preserved checkout fetch data\n')
        targets = ['refs/heads/fixture-separate-1', 'refs/heads/fixture-separate-2']
        with mock.patch.object(q, 'git', wraps=q.git) as git, \
                mock.patch.object(leases, 'transport', wraps=leases.transport) as transports:
            owner.publish(clone, 'origin', [first + ':' + targets[0], 'HEAD:' + targets[1]])
        reads = [call.args[1:] for call in git.call_args_list if call.args[1] == 'rev-parse']
        self.assertEqual(reads, [('rev-parse', '--verify', '--end-of-options', 'HEAD'),
                                 ('rev-parse', '--git-common-dir'), ('rev-parse', '--git-common-dir')])
        fetches = [call.args[3:] for call in transports.call_args_list if call.args[2] == 'fetch']
        self.assertEqual(fetches, [('--no-write-fetch-head', str(clone), first),
                                   ('--no-write-fetch-head', str(clone), second)])
        self.assertEqual([q.remote_ref(self.repository, 'origin', target) for target in targets], [first, second])
        self.assertEqual(fetch_head.read_bytes(), b'preserved checkout fetch data\n')
        owner.close()

    def test_atomic_delivery_fences_on_changed_target_after_parent_ref_retry(self):
        owner = self.owner([0.0])
        held, deadline = owner.oid, owner.deadline
        target = 'refs/heads/gameforge/atomic-readback-fixture'
        real = leases.transport
        reads, pushes = [], []

        def delayed(api, root, *arguments, **options):
            result = real(api, root, *arguments, **options)
            if arguments[0] == 'push':
                pushes.append(arguments)
            if arguments[0] == 'ls-remote':
                reads.append(arguments[2:])
                if len(reads) == 1:
                    return f'{held}\t{q.LOCK}\n{self.base}\t{target}'
                return '\n'.join(row for row in result.splitlines() if row.split()[1] != target)
            return result

        with mock.patch.object(leases, 'transport', side_effect=delayed):
            with self.assertRaisesRegex(leases.LeaseError, 'Published targets differ'):
                owner.publish(self.repository, 'origin', [self.base + ':' + target])
            self.assertRaises(leases.LeaseError, owner.advance)
        self.assertEqual(reads, [(q.LOCK, target), (q.LOCK, target)])
        self.assertEqual(len(pushes), 1)
        self.assertEqual(owner.deadline, deadline)
        self.assertEqual(owner.oid, held)
        self.assertEqual(owner.verification['observations'], [held, owner.attempted_oid])
        self.assertEqual(owner.verification['target_observations'], [{target: self.base}, {}])
        self.assertEqual(owner.verification['phase'], 'target_mismatch')
        self.assertFalse(owner.verification['retryable_read_failure'])
        self.assertTrue(owner.stop.is_set())


if __name__ == '__main__':
    unittest.main(verbosity=2)
