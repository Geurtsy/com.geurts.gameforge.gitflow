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
                self.assertRaises(leases.Contended, observer.acquire)
                clock[0] = min(leases.SECONDS, duration) - 0.01
                self.assertRaises(leases.Contended, observer.acquire)
                clock[0] = duration - 0.01
                self.assertRaises(leases.Contended, observer.acquire)
                clock[0] = duration
                observer.acquire()
                record = q.read_request(self.repository, observer.oid)
                self.assertEqual(record['lease_seconds'], 600)
                observer.close()
                parent = observer.oid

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


if __name__ == '__main__':
    unittest.main(verbosity=2)
