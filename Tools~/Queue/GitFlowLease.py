# IMPORTANT: This script must comply with GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsTechnicalTechnique.md
# and folder placement rules in GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsFolderStructureTechnique.md.
"""Persistent Git leases: native FF arbitration and atomic publication fencing.

Wall-clock timestamps are audit metadata. Only locally observed, unchanged remote
objects and monotonic elapsed time permit automatic takeover. Never delete refs.
"""
import contextvars
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import uuid

PROTOCOL = 1
SECONDS = 600
COMPATIBLE_SECONDS = frozenset({180, 1800, SECONDS})
HEARTBEAT = 30
HEARTBEAT_PUSH_TIMEOUT = 75
CLAIM_PUSH_TIMEOUT = 75
TRANSPORT_TIMEOUT = 300
COORDINATION_TIMEOUT = 20
RETRIED_REF_READ_TIMEOUT = 45
VERIFICATION_BUDGET = 90
RECOVERY_BACKOFF = 10
ACTIVE = contextvars.ContextVar("integration_lease", default=None)
OBSERVED = {}


class LeaseError(RuntimeError):
    """Ownership is unavailable or lost; preserve candidate and stop publication."""


class Contended(LeaseError):
    """A healthy/unknown owner or its observation window still blocks acquisition."""

    def __init__(self, message, *, observation_remaining=None):
        super().__init__(message)
        self.observation_remaining = observation_remaining


class ClaimUnconfirmed(LeaseError):
    """A fenced initial claim may have landed before request processing began."""


class ClaimPushTimeout(ClaimUnconfirmed):
    """An initial claim push reached its transport deadline."""


class Rejected(LeaseError):
    """A completed Git operation was rejected, distinct from uncertain transport."""


def transport(q, repo, *arguments, timeout=TRANSPORT_TIMEOUT):
    if not 0 < timeout <= TRANSPORT_TIMEOUT:
        raise LeaseError("Invalid bounded lease transport timeout")
    environment = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never",
                       GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1")
    try:
        result = q.process_run(["git", *map(str, arguments)], cwd=repo, env=environment,
                                timeout=timeout, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", **q.console_options())
    except (OSError, subprocess.TimeoutExpired) as error:
        OBSERVED.clear()
        error.remote_read = arguments[0] in {'ls-remote', 'fetch'}
        raise
    if result.returncode:
        OBSERVED.clear()
        error = Rejected("Lease Git " + str(arguments[0]) + " failed: "
                         + ((result.stderr + result.stdout).strip()[-4000:] or f"exit {result.returncode}; no output"))
        error.remote_read = arguments[0] in {'ls-remote', 'fetch'}
        raise error
    return result.stdout.rstrip("\r\n")


def require_commit(read, remote, oid):
    """Validate an exact local Git commit and fetch it only when Git cannot read it."""
    location = "local"
    try:
        kind = read("cat-file", "-t", oid)
    except Rejected:
        read("fetch", "--no-write-fetch-head", remote, oid)
        kind = read("cat-file", "-t", oid)
        location = "fetched"
    if kind != "commit":
        raise LeaseError("Advertised lease object is not a commit")
    return location


def snapshot(q, repo, remote):
    """Observe the remote ref afresh and reuse only its exact immutable commit."""
    oid, value, _ = _snapshot(q, repo, remote)
    return oid, value


def _snapshot(q, repo, remote, *, observe_main=False):
    def read(*arguments):
        return transport(q, repo, *arguments, timeout=COORDINATION_TIMEOUT)

    main_ref = "refs/heads/main"
    refs = (q.LOCK, main_ref) if observe_main else (q.LOCK,)
    advertised = {}
    for row in read("ls-remote", remote, *refs).splitlines():
        fields = row.split()
        if len(fields) != 2:
            raise LeaseError("Invalid remote lease ref advertisement")
        identity, reference = fields
        if reference not in refs or reference in advertised or not re.fullmatch(r"[0-9a-f]{40}", identity):
            raise LeaseError("Invalid or duplicate remote lease ref identity")
        advertised[reference] = identity
    main = advertised.get(main_ref)
    if observe_main and main is None:
        raise LeaseError("Remote main is missing from the lease observation")
    oid = advertised.get(q.LOCK)
    if not oid:
        return None, None, main
    require_commit(read, remote, oid)
    try:
        value = json.loads(read("show", oid + ":" + q.REQUEST))
    except (ValueError, Rejected) as error:
        raise LeaseError("Unreadable lock metadata; preserve it for operator review") from error
    return oid, value, main


def validate(value):
    if not isinstance(value, dict) or "lease_protocol" not in value:
        raise Contended("Legacy lock has no fencing protocol; confirmed-stopped operator migration is required")
    if type(value.get("lease_protocol")) is not int or value["lease_protocol"] != PROTOCOL:
        raise LeaseError("Unsupported/future lock protocol; automatic recovery refused")
    if (not isinstance(value.get("state"), str) or value["state"] not in {"owned", "released"}
            or not isinstance(value.get("owner"), str) or not re.fullmatch(r"[0-9a-f]{32}", value["owner"])
            or not isinstance(value.get("host"), str) or not 1 <= len(value["host"]) <= 128
            or type(value.get("lease_seconds")) is not int or value["lease_seconds"] not in COMPATIBLE_SECONDS
            or not isinstance(value.get("updated_utc"), str)):
        raise LeaseError("Malformed lease metadata; automatic recovery refused")
    try:
        stamp = dt.datetime.fromisoformat(value["updated_utc"])
        if stamp.tzinfo is None:
            raise ValueError("Missing audit timezone")
    except ValueError as error:
        raise LeaseError("Malformed lease audit timestamp") from error
    return value


def verify_child(q, repo, remote, child, released=False, expected_owner=None, *, expected_targets=None):
    """Verify reads only; an exact-parent mismatch gets one bounded fresh observation.

    The bounded coordination verification allowance is shared by every
    local/remote Git read here. One failed remote read may restart verification
    within that same budget. No push, sleep, deadline extension or write retry is
    permitted. An owned lease requires the exact child and every published
    target from the same observation.
    """
    deadline = time.monotonic() + VERIFICATION_BUDGET
    evidence = dict(expected_child=child, expected_owner=expected_owner, released=released,
                    observations=[], read_failures=[], read_budget_seconds=VERIFICATION_BUDGET, phase="initial_ref")
    targets = expected_targets or {}
    references = {q.LOCK, *targets}
    if targets:
        evidence["expected_targets"] = targets
        evidence["target_observations"] = []
    def read(*arguments, timeout_limit=COORDINATION_TIMEOUT):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise LeaseError("Lease verification read budget expired")
        evidence['read_command'] = arguments[0]
        result = transport(q, repo, *arguments, timeout=min(timeout_limit, remaining))
        if time.monotonic() >= deadline:
            raise LeaseError("Lease verification read budget expired")
        return result
    def observed(timeout_limit=COORDINATION_TIMEOUT):
        rows = read("ls-remote", remote, q.LOCK, *targets, timeout_limit=timeout_limit).splitlines()
        refs = {}
        for row in rows:
            parts = row.split()
            if (len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{40}", parts[0])
                    or parts[1] not in references or parts[1] in refs):
                raise LeaseError("Malformed or duplicate advertised publication ref identity")
            refs[parts[1]] = parts[0]
        current = refs.pop(q.LOCK, None)
        evidence["observations"].append(current)
        if targets:
            evidence["target_observations"].append(refs)
        return current, refs
    def exact_targets(refs):
        if refs != targets:
            evidence["phase"] = "target_mismatch"
            raise LeaseError("Published targets differ from the exact atomic ref update")
    def metadata(oid):
        return validate(json.loads(read("show", oid + ":" + q.REQUEST)))
    def verify(ref_read_timeout):
        current, refs = observed(ref_read_timeout)
        evidence["phase"] = "expected_object"
        evidence["expected_object_location"] = require_commit(read, remote, child)
        expected = metadata(child)
        if (expected["state"] != ("released" if released else "owned")
                or expected_owner is not None and expected["owner"] != expected_owner):
            raise LeaseError("Expected lease state/owner differs from the publishing owner")
        if current == child:
            exact_targets(refs)
            evidence.update(phase="complete", matched="exact_child")
            return evidence
        if current is None:
            raise LeaseError("Published lease ref is missing")
        evidence["phase"] = "mismatch_lineage"
        parents = read("rev-list", "--parents", "-n", "1", child).split()
        parent = parents[1] if len(parents) == 2 and parents[0] == child else None
        evidence["expected_parent"] = parent
        if current == parent:
            prior = metadata(parent)
            if not released and prior["state"] == "owned" and prior["owner"] != expected["owner"]:
                raise LeaseError("Observed parent has another owner")
            evidence["phase"] = "parent_ref_refresh"
            current, refs = observed()  # Exactly one READ retry, only for the known direct parent.
            if current == child:
                exact_targets(refs)
                evidence.update(phase="complete", matched="exact_child_after_parent")
                return evidence
            raise LeaseError("Exact parent observation did not resolve to the published child")
        if released:
            require_commit(read, remote, current)
            metadata(current)
            if read("merge-base", child, current) == child:
                exact_targets(refs)
                evidence.update(phase="complete", matched="released_descendant")
                return evidence
        raise LeaseError("Observed ref differs from the exact published lease child")
    try:
        for attempt in range(2):
            try:
                # A timed-out ref query can use more of the bounded allowance on its one retry.
                # Fetch limits, local reads, changed-owner checks and every write keep their original bounds.
                last_failure = evidence['read_failures'][-1] if attempt else None
                slow_ref = (last_failure is not None and last_failure['command'] == 'ls-remote'
                            and last_failure['exception_type'] == 'TimeoutExpired')
                ref_read_timeout = RETRIED_REF_READ_TIMEOUT if slow_ref else COORDINATION_TIMEOUT
                result = verify(ref_read_timeout)
                if evidence['read_failures']:
                    q.durable(q.common(repo) / 'gameforge_queue' / ('verification_' + child + '.json'), result)
                return result
            except (Rejected, OSError, subprocess.TimeoutExpired) as error:
                if evidence['read_command'] not in {'ls-remote', 'fetch'}:
                    raise
                evidence['retryable_read_failure'] = True
                evidence['read_failures'].append(dict(command=evidence['read_command'], exception_type=type(error).__name__, detail=str(error)))
                if attempt or time.monotonic() >= deadline:
                    raise
                evidence['phase'] = 'remote_read_retry'
    except Exception as error:
        # A changed/malformed owner is never classified as a transient read failure.
        evidence['retryable_read_failure'] = isinstance(error, (Rejected, OSError, subprocess.TimeoutExpired)) and evidence.get('read_command') in {'ls-remote', 'fetch'}
        evidence["outcome"] = "failed"
        failure = LeaseError("Exact published lease ref verification failed; ownership is uncertain; "
                             + "expected=" + str(child) + "; observations=" + repr(evidence["observations"])
                             + "; " + type(error).__name__ + ": " + str(error))
        failure.verification = evidence
        raise failure from error


def visible_lock(q, repo, remote):
    oid, value = snapshot(q, repo, remote)
    if not oid:
        return None
    # Unknown/legacy locks remain visible to existing status/viewer consumers.
    try:
        return None if validate(value)["state"] == "released" else oid
    except LeaseError:
        return oid


class Lease:
    def __init__(self, q, repo, remote, clock=None):
        self.q, self.repo, self.remote = q, repo, remote
        self.clock = clock or time.monotonic
        self.identity = (q.git(repo, "remote", "get-url", remote), q.LOCK)
        self.owner = uuid.uuid4().hex
        self.oid, self.deadline, self.failure, self.closed = None, 0, None, False
        self.base_main = None
        self.next_heartbeat = 0
        self.attempted_oid, self.verification = None, None
        self.attempted_targets = {}
        self.last_operation = None
        self.mutex, self.stop = threading.RLock(), threading.Event()
        self.thread = None
        self.work = {}

    def metadata(self, state, operation):
        return dict(lease_protocol=PROTOCOL, state=state, owner=self.owner,
                    host=os.environ.get("COMPUTERNAME", "unknown"), lease_seconds=SECONDS,
                    updated_utc=dt.datetime.now(dt.timezone.utc).isoformat(), operation=operation,
                    process_id=os.getpid(), request=self.work.get("request"), stage=self.work.get("state"))

    def failed(self, error):
        OBSERVED.pop(self.identity, None)
        if getattr(error, "verification", None) is not None:
            self.verification = error.verification
        self.failure = type(error).__name__ + ": " + (str(error) or "no exception message")
        self.stop.set()

    def guard(self, write=False, reserve=None):
        if self.closed:
            raise LeaseError("Released/closed lease owner cannot publish again")
        if self.failure:
            raise LeaseError("Lease owner fenced: " + self.failure)
        if not self.oid or self.clock() >= self.deadline:
            self.failed(LeaseError("Local monotonic ownership deadline expired"))
            raise LeaseError("Lease owner fenced: " + self.failure)
        required = TRANSPORT_TIMEOUT + VERIFICATION_BUDGET if reserve is None else reserve
        if write and self.deadline - self.clock() < required:
            self.failed(LeaseError("Insufficient ownership time for a bounded Git publication"))
            raise LeaseError("Lease owner fenced: " + self.failure)

    def record_verified_renewal(self, child, dispatch):
        """Schedule within the verified lease, reserving time to prepare the next child."""
        self.oid, self.deadline = child, dispatch + SECONDS
        self.guard()
        heartbeat_reserve = HEARTBEAT_PUSH_TIMEOUT + VERIFICATION_BUDGET + COORDINATION_TIMEOUT
        self.next_heartbeat = min(self.clock() + HEARTBEAT, self.deadline - heartbeat_reserve)

    def retain_unconfirmed_claim(self, child, parent, failure, phase, observed=None):
        self.failed(failure)
        kind = 'claim_timeout' if phase == 'push_timeout' else 'claim_unconfirmed'
        evidence = self.q.common(self.repo) / 'gameforge_queue' / (kind + '_' + child + '.json')
        proof = dict(schema=PROTOCOL, attempted=child, parent=parent, owner=self.owner,
                     process_id=os.getpid(), utc=self.q.utc(), state='outcome_uncertain', phase=phase)
        if phase == 'push_timeout':
            proof['timeout_seconds'] = CLAIM_PUSH_TIMEOUT
        if observed is not None:
            proof['observed'] = observed
        if self.verification is not None:
            proof['verification'] = self.verification
        self.q.durable(evidence, proof)
        return evidence.name

    def acquire(self, *, observe_main=False):
        with self.mutex:
            if self.oid or self.failure or self.closed:
                raise LeaseError("A lease instance cannot reacquire after ownership or failure")
            try:
                oid, value, main = _snapshot(self.q, self.repo, self.remote, observe_main=observe_main)
                if oid:
                    validate(value)
                    if value["state"] == "owned":
                        now = self.clock()
                        prior = OBSERVED.get(self.identity)
                        if not prior or prior[0] != oid or now < prior[1]:
                            OBSERVED[self.identity] = (oid, now)
                            raise Contended("Lease is owned; observing its unchanged object for automatic recovery",
                                            observation_remaining=value["lease_seconds"])
                        elapsed = now - prior[1]
                        if elapsed < value["lease_seconds"]:
                            raise Contended("Lease observation window has not expired",
                                            observation_remaining=value["lease_seconds"] - elapsed)
                if main:
                    self.q.commit_objects(self.repo, self.remote, [main])
                parent = oid or main or self.q.git(self.repo, "rev-parse", self.remote + "/main")
                dispatch = self.clock()
                child = self.q.object_commit(self.repo, parent, self.metadata("owned", "claim"), "Integration lease claim")
                self.attempted_oid = child
                try:
                    transport(self.q, self.repo, "push", self.remote, child + ":" + self.q.LOCK, timeout=CLAIM_PUSH_TIMEOUT)
                except subprocess.TimeoutExpired as error:
                    evidence = self.retain_unconfirmed_claim(child, oid, error, 'push_timeout')
                    raise ClaimPushTimeout('Lease claim push timed out. Preserved the attempted claim in ' + evidence) from error
                except Rejected as error:
                    try:
                        current, metadata = snapshot(self.q, self.repo, self.remote)
                    except (Rejected, OSError, subprocess.TimeoutExpired) as observation_error:
                        if not getattr(observation_error, 'remote_read', False):
                            raise
                        evidence = self.retain_unconfirmed_claim(child, oid, observation_error, 'push_error_read_unavailable')
                        raise ClaimUnconfirmed('Claim outcome could not be read after a push error. See ' + evidence) from observation_error
                    if current == child:
                        proof = validate(metadata)
                        if proof['owner'] != self.owner or proof['state'] != 'owned':
                            raise LeaseError('The observed claim metadata does not match the attempted owner') from error
                        evidence = self.retain_unconfirmed_claim(child, oid, error, 'push_error_exact_child', current)
                        raise ClaimUnconfirmed('The remote held the exact claim after a push error. See ' + evidence) from error
                    if current and current != oid:
                        validate(metadata)
                        raise Contended("Another contender won lease acquisition") from None
                    raise
                try:
                    self.verification = verify_child(self.q, self.repo, self.remote, child, expected_owner=self.owner)
                except LeaseError as error:
                    if not getattr(error, 'verification', {}).get('retryable_read_failure'):
                        raise
                    evidence = self.retain_unconfirmed_claim(child, oid, error, 'verification_read_unavailable')
                    raise ClaimUnconfirmed('The initial claim verification could not finish its remote reads. See ' + evidence) from error
                self.record_verified_renewal(child, dispatch)
                self.base_main = main
                OBSERVED.pop(self.identity, None)
                return self
            except (Contended, ClaimUnconfirmed):
                raise
            except Exception as error:
                self.failed(error)
                raise LeaseError("Lease acquisition failed; preserve candidate: " + self.failure) from error

    def advance(self, state="owned", operation="heartbeat", updates=()):
        with self.mutex:
            self.guard()
            updates = tuple(updates)
            expected_targets = {}
            for update in updates:
                identity, reference = update.split(":", 1)
                if reference in expected_targets:
                    raise LeaseError("Duplicate target in an atomic ref update")
                expected_targets[reference] = identity
            timeout = TRANSPORT_TIMEOUT if updates else COORDINATION_TIMEOUT
            if operation == 'heartbeat' and not updates:
                timeout = HEARTBEAT_PUSH_TIMEOUT
            reserve = timeout + VERIFICATION_BUDGET
            if operation != 'heartbeat' and self.deadline - self.clock() < reserve + COORDINATION_TIMEOUT:
                # Renew before constructing the child, so it descends from the
                # newly verified parent. This is no retry of a delivery write.
                self.advance()
            self.last_operation = operation
            self.attempted_oid, self.verification = None, None
            self.attempted_targets = {}
            dispatch = self.clock()
            receipt = None
            try:
                child = self.q.object_commit(self.repo, self.oid, self.metadata(state, operation),
                                             "Integration lease " + operation)
                self.guard(write=True, reserve=reserve)
                # The lease ref and every delivery/control target change together.
                # A successor of our held OID makes our child a rejected sibling.
                self.attempted_oid = child
                self.attempted_targets = expected_targets
                try:
                    transport(self.q, self.repo, "push", "--atomic", self.remote,
                              child + ":" + self.q.LOCK, *updates, timeout=timeout)
                except Rejected as error:
                    # Only a heartbeat has no other publication target to reconcile.
                    # A completed rejection can be read back under the OLD deadline;
                    # timeouts, release and atomic delivery remain permanently fenced.
                    if state != "owned" or operation != "heartbeat" or updates:
                        raise
                    observed, metadata = snapshot(self.q, self.repo, self.remote)
                    self.guard()
                    validate(metadata)
                    if observed not in {self.oid, child} or metadata['owner'] != self.owner or metadata['state'] != 'owned':
                        raise LeaseError('Rejected heartbeat no longer has the exact held owner') from error
                    receipt = dict(owner=self.owner, held=self.oid, child=child, observed=observed,
                                   rejection=str(error), utc=self.q.utc(), retried=observed == self.oid,
                                   state='reconciling')
                    path = self.q.common(self.repo) / 'gameforge_queue' / ('heartbeat_' + child + '.json')
                    self.q.durable(path, receipt)
                    if observed == self.oid:
                        self.guard(write=True, reserve=reserve)
                        # Same immutable child, one normal FF retry, no new deadline.
                        transport(self.q, self.repo, 'push', '--atomic', self.remote,
                                  child + ':' + self.q.LOCK, timeout=timeout)
                self.verification = verify_child(self.q, self.repo, self.remote, child,
                                                 released=state == "released", expected_owner=self.owner,
                                                 expected_targets=expected_targets)
                # A late ACK/verification must not revive the previous ownership.
                # Keep the old deadline until the whole operation proves ownership.
                self.guard()
                if receipt is not None:
                    receipt.update(state='verified', verification=self.verification)
                    self.q.durable(path, receipt)
                    self.guard()
                self.record_verified_renewal(child, dispatch)
                return child
            except Exception as error:
                self.failed(error)
                raise LeaseError("Lease publication fenced; result may need receipt recovery: " + self.failure) from error

    def publish(self, root, remote, refspecs):
        try:
            return self._publish(root, remote, refspecs)
        except Exception as error:
            self.failed(error)
            raise LeaseError("Lease publication fenced: " + self.failure) from error

    def _publish(self, root, remote, refspecs):
        with self.mutex:
            self.guard()
            if self.q.git(root, "remote", "get-url", remote) != self.identity[0]:
                raise LeaseError("Publication remote differs from the owning lease")
            updates = []
            for spec in refspecs:
                source, target = spec.split(":", 1)
                if source.startswith("+") or not target.startswith("refs/heads/") or target == self.q.LOCK:
                    raise LeaseError("Unsafe fenced publication refspec")
                oid = source
                if not re.fullmatch(r"[0-9a-f]{40}", oid):
                    oid = self.q.git(root, "rev-parse", "--verify", "--end-of-options", source)
                    if not re.fullmatch(r"[0-9a-f]{40}", oid):
                        raise LeaseError("Publication source did not resolve to an exact object identity")
                updates.append((oid, target))

            # Compare linked or independent checkouts once for this atomic transaction.
            source_root, owner_root = Path(root).absolute(), Path(self.repo).absolute()
            if updates and source_root != owner_root:
                root_common = (source_root / self.q.git(source_root, "rev-parse", "--git-common-dir")).resolve()
                owner_common = (owner_root / self.q.git(owner_root, "rev-parse", "--git-common-dir")).resolve()
                if root_common != owner_common:
                    reserve = TRANSPORT_TIMEOUT + COORDINATION_TIMEOUT + VERIFICATION_BUDGET
                    for oid, _ in updates:
                        if self.deadline - self.clock() < reserve + COORDINATION_TIMEOUT:
                            self.advance()
                        self.guard(write=True, reserve=reserve)
                        transport(self.q, self.repo, "fetch", "--no-write-fetch-head", str(source_root), oid)
            return self.advance(operation="publish", updates=[oid + ":" + target for oid, target in updates])

    def start(self):
        def beat():
            delay = HEARTBEAT
            while not self.stop.wait(delay):
                try:
                    with self.mutex:
                        if self.stop.is_set():
                            return
                        self.guard()
                        delay = self.next_heartbeat - self.clock()
                        if delay <= 0:
                            self.advance()
                            delay = HEARTBEAT
                except LeaseError:
                    return
        self.thread = threading.Thread(target=beat, name="integration-lease-heartbeat", daemon=True)
        self.thread.start()

    def close(self, *, final_updates=()):
        """Stop heartbeats and release ownership with any final request update."""
        if self.closed:
            if final_updates:
                raise LeaseError("A closed lease cannot publish a final request update")
            return
        self.stop.set()
        if self.thread:
            # An owned heartbeat can push, inspect and fetch its exact child.
            self.thread.join(TRANSPORT_TIMEOUT * 3 + 5)
            if self.thread.is_alive():
                self.failed(LeaseError("Heartbeat failed to stop within its bounded shutdown window"))
        try:
            if self.failure:
                raise LeaseError("Lease owner fenced: " + self.failure)
            self.advance(state="released", operation="release", updates=final_updates)
        finally:
            self.closed = True


def confirmed_release(q, repo, remote, expected):
    """Exact-SHA stopped-owner migration/release; preserve permanent fencing lineage."""
    oid, value = snapshot(q, repo, remote)
    if oid != expected:
        raise LeaseError("Lock changed; recovery refused")
    if isinstance(value, dict) and "lease_protocol" in value:
        validate(value)
    lease = Lease(q, repo, remote)
    child = q.object_commit(repo, oid, lease.metadata("released", "confirmed stopped-owner migration"),
                            "Integration lease confirmed release")
    transport(q, repo, "push", remote, child + ":" + q.LOCK, timeout=COORDINATION_TIMEOUT)
    verify_child(q, repo, remote, child, released=True, expected_owner=lease.owner)
    return child
