# IMPORTANT: This script must comply with GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsTechnicalTechnique.md
# and folder placement rules in GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsFolderStructureTechnique.md.
"""GitFlow's deterministic, strict integration host. No validation bypass.

One shared Git object store, one exclusively owned reusable worktree, immutable
requests and candidate-bound gate evidence. Project adapters own native behavior.
"""
import argparse
from contextlib import contextmanager
import datetime
import hashlib
from itertools import islice
import json
import math
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time
import uuid

import GitFlowLease as leases
from GitFlowPushGuard import require_installed as require_push_guard
from GitFlowStorage import inspect_storage
from GitFlowProcess import process_run

LOCK = 'refs/heads/gameforge/integration-lease'
REQUEST = 'request.json'
PREFIX = 'refs/heads/gameforge/queue/'
SUBMISSION_WAKE = 'submission-wake.json'
FIRST_REMOTE_READ_RETRY_SECONDS = 15
SCHEMA = 1
MAXIMUM_BYTES = 1024 * 1024
BLOB_BATCH_BYTES = 8 * 1024 * 1024
BLOB_BATCH_OBJECTS = 128


class QueueError(RuntimeError):
    """An actionable blocker; never treated as a successful integration."""


class LocalUnityProfileUnavailable(QueueError):
    """A publisher-side dependency preflight failed before any shared claim."""
    def __init__(self, request, error):
        super().__init__(str(error))
        self.request = request


class OwnershipRecovery(QueueError):
    """The old owner stopped; only a fresh fenced lease may continue this candidate."""
    def __init__(self, continuation):
        super().__init__('Heartbeat verification reads failed; waiting for fresh ownership of the preserved candidate.')
        self.continuation = continuation


class FinalizationUnconfirmed(leases.LeaseError):
    """The final push fenced the owner; local sync still requires an exact integrated receipt."""
    def __init__(self, value, error):
        super().__init__(str(error))
        self.delivery = {'id': value['id'], 'main_commit': value['main_commit']}


class GateFailure(QueueError):
    """Retains a bounded diagnostic location for an independently guarded source repair."""
    def __init__(self, message, folder):
        super().__init__(message)
        self.folder = str(folder)


def encoded(value):
    return json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + '\n'


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else encoded(value).encode()).hexdigest()


def hash_stream(source, destination=None):
    """Hash a binary stream and optionally retain the exact same bytes."""
    checksum = hashlib.sha256()
    while chunk := source.read(256 * 1024):
        checksum.update(chunk)
        if destination is not None:
            destination.write(chunk)
    return checksum.hexdigest()


def file_digest(path):
    with Path(path).open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest() if hasattr(hashlib, 'file_digest') else hash_stream(source)


def utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def failure_diagnostic(error, stage, folder=None, check_name=None):
    """Record actionable fixed causes and owner evidence without copying raw error text."""
    recorded = getattr(error, 'diagnostic', None)
    if isinstance(recorded, dict):
        return dict(recorded)
    if stage not in {'command', 'processor', 'dependencies', 'workspace_preparation', 'merge', 'version_assignment', 'required_check',
                     'prepublication_verification', 'publication', 'synchronization', 'published_evidence_verification', 'receipt_publication', 'push_guard'}:
        stage = 'unknown'
    message = str(error)
    underlying = error
    for _ in range(4):
        if underlying.__cause__ is None:
            break
        underlying = underlying.__cause__
    code, cause = 'operation_failed', 'The operation failed; inspect the retained owner evidence for the specific cause.'
    match = re.match(r'^Required gate ([a-z]+(?:_[a-z]+)*) failed with exit (-?[0-9]+);', message)
    git_failure = re.match(r'^git failed \((-?[0-9]+)\):', message)
    from GitFlowFolderMetadata import Blocked as MetadataBlocked
    if isinstance(error, MetadataBlocked):
        code, cause = 'native_folder_metadata_unproven', 'Folder metadata lacks matching native ownership, GUID or source proof; preserve the files for review.'
    elif match:
        code, cause = 'required_check_exit', 'A required validation command returned a failing exit code.'
    elif isinstance(underlying, subprocess.TimeoutExpired):
        code, cause = 'command_timeout', 'The command exceeded its configured deadline; its outcome needs reconciliation.'
    elif isinstance(underlying, FileNotFoundError):
        code, cause = 'required_file_missing', 'A required executable or evidence file was not found.'
    elif isinstance(error, json.JSONDecodeError):
        code, cause = 'invalid_evidence_json', 'The evidence could not be parsed as JSON.'
    elif message == 'Gate lacks a successful exact-candidate report with zero warnings/errors/skips.':
        code, cause = 'report_rejected', 'The required report has a wrong run/candidate/status or nonzero warnings, errors or skips.'
    elif message.startswith(('Gate changed candidate HEAD.', 'Checkout contains uncommitted/untracked work')):
        code, cause = 'candidate_changed', 'Validation changed the candidate or left uncommitted work; preserve it before continuation.'
    elif message.startswith('Main moved during validation.'):
        code, cause = 'main_changed', 'Remote main changed during validation; the retained candidate needs one reviewed continuation.'
    elif isinstance(error, leases.LeaseError):
        code, cause = 'ownership_uncertain', 'Shared ownership was lost or could not be verified; this owner must perform no further writes.'
    elif message.startswith('Automatic repair is disabled;'):
        code, cause = 'repair_disabled', 'Automatic source repair is disabled; the retained candidate needs owner review.'
    elif git_failure:
        code, cause = 'git_command_failed', 'Git returned a failure; inspect owner evidence and reconcile any uncertain write before retrying.'
    elif message.startswith(('Advertised control object is not a commit:', 'Missing or malformed control blob', 'Remote control record exceeds', 'Malformed or duplicate advertised queue')):
        code, cause = 'control_record_rejected', 'A queue control object has an invalid type, identity, shape or size; preserve the exact record for owner review.'
    value = dict(schema=1, state='failed', stage=stage, cause_code=code, cause=cause,
                 exception_type=type(error).__name__, root_exception_type=type(underlying).__name__, observed_utc=utc(),
                 next_action='Preserve the exact request/candidate and evidence. Review the cause and required gate; do not resubmit, bypass checks or restart an uncertain owner.')
    if match:
        value.update(check_name=match[1], exit_code=int(match[2]))
    elif git_failure:
        value['exit_code'] = int(git_failure[1])
    if check_name and re.fullmatch('[a-z]+(?:_[a-z]+)*', check_name):
        value['check_name'] = check_name
    if isinstance(error, json.JSONDecodeError):
        value.update(line=error.lineno, column=error.colno)
    if folder and re.fullmatch(r'[a-z]+(?:_[a-z]+)*_[0-9a-f]{32}', Path(folder).name):
        names = ['failure.json', 'invocation.json', 'output.log']
        qualification = 'compiler-qualification-diagnostics.json'
        if (Path(folder) / qualification).is_file():
            names.append(qualification)
        value.update(evidence=[Path(folder).name + '/' + name for name in names],
                     evidence_scope='Relative to the configured workspace Evidence/request directory; local owner files, not independently verified remote artifacts.')
    return value


def console_options():
    return {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}


def run(arguments, root, data=None, timeout=300, environment=None):
    """Never invokes a shell or interactive credential flow; transports have a finite deadline."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never', GIT_OPTIONAL_LOCKS='0')
    if environment:
        env.update(environment)
    try:
        result = process_run([str(item) for item in arguments], cwd=root, env=env,
                                input=data, capture_output=True, timeout=timeout, **console_options())
    except (OSError, subprocess.TimeoutExpired) as error:
        failure = QueueError(type(error).__name__ + ': ' + str(arguments[0]) + '; inspect the retained candidate before resuming.')
        failure.remote_read = str(arguments[0]) == 'git' and len(arguments) > 1 and arguments[1] in {'fetch', 'ls-remote'}
        raise failure from error
    if result.returncode:
        failure = QueueError(str(arguments[0]) + ' failed (' + str(result.returncode) + '): ' +
                         (result.stderr + result.stdout).decode('utf-8', 'replace')[-4000:])
        failure.remote_read = str(arguments[0]) == 'git' and len(arguments) > 1 and arguments[1] in {'fetch', 'ls-remote'}
        raise failure
    return result.stdout


def git(root, *arguments, env=None):
    return run(['git', *arguments], root, environment=env).decode('utf-8').rstrip('\r\n')


def plain(path):
    """Validate every existing ancestor before creating a task-owned descendant."""
    return plain_with_stat(path)[0]


def plain_with_stat(path):
    """Validate the path and retain the leaf metadata from the same no-follow check."""
    path = Path(os.path.abspath(path))
    if len(str(path)) > 259:
        raise QueueError('Path exceeds 259 characters: ' + str(path))
    leaf = None
    for index, current in enumerate((path, *path.parents)):
        try:
            state = current.lstat()
        except (FileNotFoundError, NotADirectoryError):
            # A future output may not exist, but its existing parents still matter.
            continue
        if stat.S_ISLNK(state.st_mode) or getattr(state, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise QueueError('Reparse/link path is not an owned ordinary directory: ' + str(current))
        if index == 0:
            leaf = state
    return path, leaf


def durable(path, value):
    """Flush then atomically replace one local control record; retain unknown files elsewhere."""
    path = plain(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.pending')
    with temporary.open('xb') as output:
        output.write(encoded(value).encode())
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, path)


def read_json(path):
    path = plain(path)
    return json.loads(path.read_text(encoding='utf-8-sig'))


def reviewed_policy(path, expected):
    """Bind a selected policy to one bounded raw read; changed review bytes never reach setup."""
    path = plain(path)
    with path.open('rb') as source:
        content = source.read()
    if expected and (not re.fullmatch('[0-9a-f]{64}', expected) or digest(content) != expected):
        raise QueueError('Reviewed policy bytes changed. Preserve existing state and review the policy again.')
    return json.loads(content.decode('utf-8-sig'))


def common(root):
    return plain(Path(root) / git(root, 'rev-parse', '--git-common-dir'))


@contextmanager
def exclusive(path):
    """OS ownership is authoritative; stale PID/status files cannot grant ownership."""
    path = plain(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as handle:
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            if path.stat().st_size == 0:
                handle.write(b'0')
                handle.flush()
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise QueueError('Another local owner is using this repository/workspace.') from error
        else:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise QueueError('Another local owner is using this repository/workspace.') from error
        try:
            yield
        finally:
            if os.name == 'nt':
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def write_control_blob_batch(root, payloads):
    """Write sealed bytes through Git using only generated scratch filenames."""
    git_dir = common(root)
    with tempfile.TemporaryDirectory(prefix='gitflow-blobs-', dir=git_dir) as temporary:
        scratch = Path(temporary)
        names = []
        for index, payload in enumerate(payloads):
            name = str(index)
            (scratch / name).write_bytes(payload)
            names.append(name)
        supplied = ('\n'.join(names) + '\n').encode('ascii')
        return run(['git', '--git-dir', git_dir, '--work-tree', scratch,
                    'hash-object', '-w', '--no-filters', '--stdin-paths'],
                   scratch, data=supplied).decode('ascii').splitlines()


def write_control_blobs(root, payloads):
    if len(payloads) > 2:
        try:
            return write_control_blob_batch(root, payloads)
        except OSError:
            # The direct stdin route also works where local scratch files cannot be used.
            pass
    return [run(['git', 'hash-object', '-w', '--stdin'], root, data=payload).decode('ascii').strip()
            for payload in payloads]


def object_commit(root, parent, value, message, artifacts=None, inherited=None):
    """Create a control commit without changing HEAD, index, worktree or FETCH_HEAD."""
    files = {REQUEST: encoded(value).encode(), **(artifacts or {})}
    names = sorted(files)
    if any(not re.fullmatch(r'[A-Za-z0-9_.-]+', name) for name in names):
        raise QueueError('Control artifact names must be flat and predictable.')
    written = write_control_blobs(root, [files[name] for name in names])
    if len(written) != len(names) or any(not re.fullmatch(r'[0-9a-f]{40}', oid) for oid in written):
        raise QueueError('Git did not return an exact blob identity for every control artifact.')
    blobs = dict(inherited or {})
    blobs.update(zip(names, written, strict=True))
    rows = ['100644 blob ' + blob + '\t' + name + '\n' for name, blob in sorted(blobs.items())]
    tree = run(['git', 'mktree'], root, data=''.join(rows).encode()).decode().strip()
    return git(root, 'commit-tree', tree, '-p', parent, '-m', message)


def read_request(root, identity):
    data = run(['git', 'show', identity + ':' + REQUEST], root)
    return json.loads(data)


def commit_objects(root, remote, identities):
    """Reuse exact local commits; fetch all absent advertised objects in one transport."""
    identities = list(dict.fromkeys(identities))
    if not identities:
        return
    if any(not re.fullmatch('[0-9a-f]{40}', identity) for identity in identities):
        raise QueueError('Only exact SHA-1 control commits are supported by protocol 1.')
    supplied = ('\n'.join(identities) + '\n').encode('ascii')

    def missing_objects():
        rows = run(['git', 'cat-file', '--batch-check'], root, data=supplied,
                   environment={'GIT_NO_REPLACE_OBJECTS': '1'}).decode('ascii').splitlines()
        if len(rows) != len(identities):
            raise QueueError('Incomplete local control-object verification.')
        missing = []
        for identity, row in zip(identities, rows):
            if row == identity + ' missing':
                missing.append(identity)
            elif not re.fullmatch(re.escape(identity) + r' commit [0-9]+', row):
                raise QueueError('Advertised control object is not a commit: ' + identity)
        return missing

    missing = missing_objects()
    if missing:
        # stdin avoids Windows command-line limits without one transport per ref.
        run(['git', 'fetch', '--no-tags', '--no-write-fetch-head', '--stdin', remote], root,
            data=('\n'.join(missing) + '\n').encode('ascii'))
        if missing_objects():
            raise QueueError('Advertised control commits remain unavailable after fetch.')


def read_blob_group(root, objects, headers, exact):
    supplied = ''.join(objects).encode('ascii')
    output = run(['git', 'cat-file', '--batch'], root, data=supplied, environment=exact)
    position = 0
    for expected, size in headers:
        end = output.find(b'\n', position)
        if end < 0 or output[position:end] != expected.encode('ascii'):
            raise QueueError('Control blob changed during batch verification.')
        position = end + 1
        content = output[position:position + size]
        position += size
        if len(content) != size or output[position:position + 1] != b'\n':
            raise QueueError('Truncated control blob batch.')
        position += 1
        yield content
    if position != len(output):
        raise QueueError('Unexpected trailing control blob output.')


def verified_blobs(root, expressions):
    """Preflight immutable blob identities and lengths before reading bounded payload groups."""
    if not expressions:
        return
    exact = {'GIT_NO_REPLACE_OBJECTS': '1'}
    objects = [expression + '\n' for expression in expressions]
    headers = run(['git', 'cat-file', '--batch-check'], root, data=''.join(objects).encode('ascii'), environment=exact)
    rows = headers.decode('ascii').splitlines()
    if len(rows) != len(objects) or any(not re.fullmatch(r'[0-9a-f]{40} blob [0-9]+', row) for row in rows):
        raise QueueError('Missing or malformed control blob in batch.')
    sizes = [(row, int(row.rsplit(' ', 1)[1])) for row in rows]
    start, total = 0, 0
    for index, (_, size) in enumerate(sizes):
        # Large individual artifacts remain readable in their own group.
        if index > start and (index - start == BLOB_BATCH_OBJECTS or total + size > BLOB_BATCH_BYTES):
            yield from read_blob_group(root, objects[start:index], sizes[start:index], exact)
            start, total = index, 0
        total += size
    yield from read_blob_group(root, objects[start:], sizes[start:], exact)


def read_requests(root, identities):
    return [json.loads(content) for content in verified_blobs(root, [identity + ':' + REQUEST for identity in identities])]


def remote_ref(root, remote, reference):
    rows = git(root, 'ls-remote', '--refs', remote, reference).splitlines()
    if not rows:
        return None
    if len(rows) != 1 or rows[0].split()[1] != reference:
        raise QueueError('Ambiguous remote reference: ' + reference)
    identity = rows[0].split()[0]
    if not re.fullmatch('[0-9a-f]{40}', identity):
        raise QueueError('Only SHA-1 Git repositories are supported by protocol 1.')
    commit_objects(root, remote, [identity])
    return identity


def ancestor(root, before, after):
    return git(root, 'merge-base', before, after) == before


def unchanged_publisher_files(root, records, status_args):
    """Recheck worktree-only stat changes against Git without updating the index."""
    if records[-1]:
        return False
    names, blobs = [], []
    for record in records[:-1]:
        if record.startswith('# '):
            continue
        fields = record.split(' ', 8)
        if len(fields) != 9:
            return False
        kind, change, submodule, head_mode, index_mode, worktree_mode, head_blob, index_blob, name = fields
        if (kind != '1' or change != '.M' or submodule != 'N...'
                or not (head_mode == index_mode == worktree_mode and head_mode in {'100644', '100755'})
                or head_blob != index_blob or not re.fullmatch('[0-9a-f]{40}', index_blob)):
            return False
        relative = Path(name)
        if relative.anchor or '..' in relative.parts:
            return False
        _, metadata = plain_with_stat(Path(root) / relative)
        if metadata is None or not stat.S_ISREG(metadata.st_mode):
            return False
        names.append(name)
        blobs.append(index_blob)
    for offset in range(0, len(names), 64):
        selected = names[offset:offset + 64]
        if git(root, 'hash-object', '--', *selected).splitlines() != blobs[offset:offset + 64]:
            return False
    return git(root, *status_args).split('\0') == records


def clean(root, *, merge_head=None, return_head=False):
    """Require a clean checkout and optionally return its exact HEAD."""
    commit = None
    if return_head and merge_head is not None:
        status_args = ('status', '--porcelain=v2', '-z', '--branch', '--no-ahead-behind', '--untracked-files=all')
        records = git(root, *status_args).split('\0')
        if (any(record and not record.startswith('# ') for record in records)
                and not unchanged_publisher_files(root, records, status_args)):
            raise QueueError('Checkout contains uncommitted/untracked work; preserve it: ' + str(root))
        identities = [record.removeprefix('# branch.oid ') for record in records if record.startswith('# branch.oid ')]
        if records[-1] or len(identities) != 1 or not re.fullmatch(r'[0-9a-f]{40}', identities[0]):
            raise QueueError('Unable to read the exact publisher workspace HEAD from Git status.')
        commit = identities[0]
    else:
        if git(root, 'status', '--porcelain', '--untracked-files=all'):
            status_args = ('status', '--porcelain=v2', '-z', '--untracked-files=all')
            if not return_head or not unchanged_publisher_files(
                    root, git(root, *status_args).split('\0'), status_args):
                raise QueueError('Checkout contains uncommitted/untracked work; preserve it: ' + str(root))
        if return_head:
            fields = git(root, 'rev-parse', '--path-format=absolute', '--git-path', 'MERGE_HEAD', 'HEAD').splitlines()
            if len(fields) != 2 or not re.fullmatch(r'[0-9a-f]{40}', fields[1]):
                raise QueueError('Unable to read the exact candidate HEAD and merge marker.')
            merge_head, commit = fields
        elif merge_head is None:
            merge_head = git(root, 'rev-parse', '--path-format=absolute', '--git-path', 'MERGE_HEAD')
    if Path(merge_head).exists():
        raise QueueError('An unresolved merge remains in the owned workspace.')
    return commit


def entries(root, remote, request_ids=None):
    """Observe refs once, fetch missing commits once and batch-read exact request objects."""
    return read_entries(root, remote, request_refs(root, remote, request_ids))


def request_refs(root, remote, request_ids=None, *, include_main=False):
    if request_ids is not None and (not isinstance(request_ids, (list, tuple)) or any(not isinstance(value, str) or not re.fullmatch('request_[0-9a-f]{40}', value) for value in request_ids)):
        raise QueueError('Dependency reads require exact request identities.')
    patterns = list(dict.fromkeys(PREFIX + value for value in request_ids)) if request_ids is not None else [PREFIX + '*']
    main_ref = 'refs/heads/main'
    if include_main:
        patterns.append(main_ref)
    if not patterns:
        return []
    advertised = []
    references = set()
    for row in git(root, 'ls-remote', '--refs', remote, *patterns).splitlines():
        fields = row.split()
        if len(fields) != 2:
            raise QueueError('Malformed or duplicate advertised queue reference.')
        identity, reference = fields
        allowed_main = include_main and reference == main_ref
        if (not re.fullmatch(r'[0-9a-f]{40}', identity) or reference in references
                or not (reference.startswith(PREFIX) or allowed_main)
                or request_ids is not None and reference not in patterns):
            raise QueueError('Malformed or duplicate advertised queue reference.')
        references.add(reference)
        advertised.append((identity, reference))
    return advertised


def read_entries(root, remote, advertised, *, required_commits=()):
    """Read request objects together with any other exact commits required by the caller."""
    identities = [identity for identity, _ in advertised]
    commit_objects(root, remote, [*required_commits, *identities] if required_commits else identities)
    values = []
    for (identity, reference), value in zip(advertised, read_requests(root, identities)):
        if not isinstance(value, dict) or value.get('schema') != SCHEMA or reference != PREFIX + value.get('id', ''):
            raise QueueError('Unknown/malformed queue request: ' + reference)
        values.append((identity, reference, value))
    return sorted(values, key=lambda row: (row[2]['submitted_utc'], row[2]['id']))


def submit(root, remote, title, size, summary, dependencies=(), scopes=None, committed_only=False):
    """Commit saved local work by default, then submit its exact source identity once."""
    root = plain(root)
    if size not in {'patch', 'minor', 'major'} or not title.strip() or not summary.strip():
        raise QueueError('Supply title, summary and patch/minor/major scope.')
    if committed_only:
        clean(root)
        return submit_source(root, remote, git(root, 'rev-parse', 'HEAD'), title, size, summary, dependencies)
    from GitFlowCapture import commit_local
    captured = commit_local(sys.modules[__name__], root, scopes, title)
    return submit_source(root, remote, captured['source'], title, size, summary, dependencies, capture=captured)


def submission_references(root, remote, reference):
    """Read the legacy guards and both current submission refs in one advertisement."""
    main = 'refs/heads/main'
    legacy_lock = 'refs/heads/codex/integration-lock'
    legacy_queue = 'refs/heads/codex/queue/'
    rows = git(root, 'ls-remote', '--refs', remote, legacy_lock, legacy_queue + '*', reference, main)
    found = {}
    for row in rows.splitlines():
        fields = row.split()
        if len(fields) != 2:
            raise QueueError('Malformed advertised submission reference.')
        identity, advertised = fields
        if advertised == legacy_lock or advertised.startswith(legacy_queue):
            raise QueueError('A legacy queue exists. Use its existing submission route until an explicit migration is completed.')
        if advertised not in (reference, main) or advertised in found:
            raise QueueError('Unexpected or duplicate advertised submission reference.')
        found[advertised] = identity
    return found.get(reference), found.get(main)


def notify_local_publisher(root, remote):
    """Request an early normal poll after a new remote submission has been verified."""
    try:
        control = common(root) / 'gameforge_queue'
        config = read_json(control / 'configuration.json')
        if isinstance(config, dict) and config.get('remote') == remote:
            durable(control / SUBMISSION_WAKE, dict(generation=uuid.uuid4().hex))
    except (OSError, ValueError, QueueError):
        # The remote receipt is already verified. Ordinary polling covers an unavailable local hint.
        pass


def submission_wake(control):
    try:
        with (control / SUBMISSION_WAKE).open('rb') as marker:
            return marker.read(128)
    except OSError:
        return None


def submit_source(root, remote, source, title, size, summary, dependencies=(), capture=None):
    """Submit an exact committed source, including a separately captured dirty-checkout snapshot."""
    if not re.fullmatch('[0-9a-f]{40}', source):
        raise QueueError('Submission requires an exact full source commit.')
    git(root, 'cat-file', '-e', source + '^{commit}')
    identifier = 'request_' + source
    reference = PREFIX + identifier
    existing, main = submission_references(root, remote, reference)
    if existing:
        commit_objects(root, remote, [existing])
        value = read_request(root, existing)
        if value.get('schema') != SCHEMA or value.get('source') != source:
            raise QueueError('Existing source request identity is incompatible.')
        return value
    if size not in {'patch', 'minor', 'major'} or not title.strip() or not summary.strip():
        raise QueueError('Supply title, summary and patch/minor/major scope.')
    if not main:
        raise QueueError('Remote main is missing.')
    commit_objects(root, remote, [main])
    base = git(root, 'merge-base', main, source)
    if base == source:
        raise QueueError('This source is already on main; no new delivery was queued.')
    for dependency in dependencies:
        if not re.fullmatch('request_[0-9a-f]{40}', dependency) or not remote_ref(root, remote, PREFIX + dependency):
            raise QueueError('Dependency must identify an existing exact request.')
    value = dict(schema=SCHEMA, id=identifier, source=source, base=base, title=title, summary=summary,
                 size=size, dependencies=list(dependencies), submitted_utc=utc(), state='queued', attempts=[])
    if capture is not None:
        value['capture'] = capture
    child = object_commit(root, source, value, 'Submit ' + identifier)
    try:
        git(root, 'push', remote, child + ':' + reference)
    except QueueError:
        # Reconcile once after ambiguity; never resend an uncertain write.
        current = remote_ref(root, remote, reference)
        reconciled = read_request(root, current) if current else None
        if not reconciled or reconciled.get('source') != source:
            raise
        if reconciled.get('state') == 'queued':
            notify_local_publisher(root, remote)
        return reconciled
    if remote_ref(root, remote, reference) != child:
        raise QueueError('Submission response is uncertain; inspect the deterministic request ID before any retry: ' + identifier)
    notify_local_publisher(root, remote)
    return value


def queue_local_changes(root, remote, scopes, title, size, summary, snapshot_only=False):
    """Commit saved scoped work before queueing; detached snapshots require an explicit opt-in."""
    from GitFlowCapture import capture, commit_local
    snapshot = (capture(sys.modules[__name__], plain(root), scopes) if snapshot_only else
                commit_local(sys.modules[__name__], plain(root), scopes, title))
    return submit_source(root, remote, snapshot['source'], title, size, summary, capture=snapshot)


def validate_policy(policy):
    if policy.get('schema') != SCHEMA:
        raise QueueError('Unsupported integration policy schema.')
    for key in ('version_file',):
        value = policy.get(key, '')
        if not value or value.startswith(('/', '\\')) or ':' in value or '..' in Path(value).parts:
            raise QueueError('Policy requires a safe repository-relative ' + key)
    checks = policy.get('checks', [])
    if not checks or not any(item.get('kind') == 'compilation' for item in checks):
        raise QueueError('At least one required compilation gate must be configured.')
    names = set()
    for check in checks:
        if not re.fullmatch('[a-z]+(?:_[a-z]+)*', check.get('name', '')) or check['name'] in names:
            raise QueueError('Gate names must be unique full-word identifiers.')
        names.add(check['name'])
        if 'code_only' in check and type(check['code_only']) is not bool:
            raise QueueError('code_only must be a reviewed boolean, never a filename filter.')
        if check.get('kind') not in {'compilation', 'final', 'specialist'}:
            raise QueueError('Every check must be a required compilation/final/specialist gate.')
        if not check.get('command') or not all(isinstance(arg, str) and arg for arg in check['command']):
            raise QueueError('Gate commands require nonempty argument arrays.')
        if not check.get('inputs') or any(p != '.' and (p.startswith(('/', '\\')) or ':' in p or '..' in Path(p).parts) for p in check['inputs']):
            raise QueueError('Declare every gate input path, using . when uncertain.')
        if type(check.get('timeout_seconds')) is not int or not 1 <= check['timeout_seconds'] <= 7200:
            raise QueueError('Gate timeout must be between 1 and 7200 seconds.')
        from GitFlowSession import validate as validate_session
        validate_session(sys.modules[__name__], check.get('session_outputs', []))
    if 'documentation_only' in policy and type(policy['documentation_only']) is not bool:
        raise QueueError('documentation_only must be a boolean.')
    if 'joined_native_validation' in policy and type(policy['joined_native_validation']) is not bool:
        raise QueueError('joined_native_validation must be a reviewed boolean.')
    if policy.get('joined_native_validation'):
        from GitFlowJoinedValidation import editor_for
        if not editor_for(policy):
            raise QueueError('Joined validation requires the matching standard Unity version and first compilation commands.')
    repair = policy.get('repair', {})
    if 'native_folder_metadata' in repair and type(repair['native_folder_metadata']) is not bool:
        raise QueueError('native_folder_metadata must be a boolean.')
    if 'follow_codex_desktop' in repair and type(repair['follow_codex_desktop']) is not bool:
        raise QueueError('follow_codex_desktop must be a reviewed boolean.')
    if repair.get('follow_codex_desktop'):
        from GitFlowModels import desktop_package_identity
        if not isinstance(repair.get('executable'), str) or desktop_package_identity(repair['executable']) is None:
            raise QueueError('Desktop recovery requires the configured Microsoft Store Codex executable.')
    if 'native_script_metadata' in repair and type(repair['native_script_metadata']) is not bool:
        raise QueueError('native_script_metadata must be a boolean.')
    from GitFlowRepair import conflict_paths
    try:
        conflict_paths(repair)
    except ValueError as error:
        raise QueueError(str(error)) from error
    if repair.get('enabled'):
        if repair.get('window_seconds') != 10800 or not all(repair.get(key) for key in ('executable', 'model', 'effort')):
            raise QueueError('Authorized automatic repair requires a selected local Codex model/effort and a three-hour window.')
    from GitFlowLocalUnityPackages import validate as validate_local_unity_packages
    validate_local_unity_packages(sys.modules[__name__], policy)
    return policy


def publisher_base(root, remote, version_file):
    """Verify the committed version seed for an explicitly requested publisher setup."""
    branches = git(root, 'ls-remote', '--refs', remote, 'refs/heads/main',
                   'refs/heads/codex/integration-lock', 'refs/heads/codex/queue/*')
    if any(line.split()[1].startswith('refs/heads/codex/') for line in branches.splitlines()):
        raise QueueError('A legacy queue exists. Explicit migration is required; a second queue cannot be installed beside it.')
    main = next((line.split()[0] for line in branches.splitlines() if line.split()[1] == 'refs/heads/main'), None)
    if not main:
        raise QueueError('Publish the reviewed initial project commit to remote main before configuring its queue.')
    commit_objects(root, remote, [main])
    seed = git(root, 'ls-tree', main, '--', version_file)
    if not re.fullmatch(r'100644 blob [0-9a-f]{40}\t' + re.escape(version_file), seed):
        raise QueueError('Remote main must contain an ordinary committed version record at ' + version_file +
                         '. In Unity, use Create initial project version record before the setup commit.')
    version = git(root, 'show', main + ':' + version_file).strip()
    try:
        next_version(version, 'patch')
    except QueueError as error:
        raise QueueError('Set ' + version_file + ' on remote main to a three-part project version.') from error
    return version


def configure(root, remote, workspace_root, policy, *, push_guard_required=False):
    """Operator setup reserves a single new root; an existing reservation is never overwritten."""
    from GitFlowPublisher import validate_workspace
    root = plain(root)
    validate_policy(policy)
    workspace_root = validate_workspace(sys.modules[__name__], root, workspace_root)
    control = common(root) / 'gameforge_queue'
    with exclusive(control / 'configuration.lock'):
        if (control / 'configuration.json').exists():
            raise QueueError('This repository already reserves a processor root. Reuse its existing configuration.')
        publisher_base(root, remote, policy['version_file'])
        workspace_root.mkdir()
        from GitFlowDeployment import deploy, bind_native
        deployment = deploy(sys.modules[__name__], workspace_root)
        policy = json.loads(encoded(policy))
        bind_native(policy, {Path(__file__).resolve().parent}, Path(deployment['runner']).parent)
        validate_policy(policy)
        config = dict(schema=SCHEMA, repository=str(root), remote=remote, workspace_root=str(workspace_root),
                      remote_url=git(root, 'remote', 'get-url', remote), policy=policy, policy_hash=digest(policy),
                      **deployment, created_utc=utc())
        if push_guard_required:
            config['push_guard_required'] = True
        durable(workspace_root / 'ownership.json', config)
        durable(control / 'configuration.json', config)
        return config


def runner_hash():
    return digest({path.name: digest(path.read_bytes()) for path in Path(__file__).parent.glob('GitFlow*.py')})


def configuration(root, *, common_dir=None):
    common_dir = common(root) if common_dir is None else common_dir
    config = read_json(common_dir / 'gameforge_queue/configuration.json')
    if config.get('schema') != SCHEMA or config.get('policy_hash') != digest(config.get('policy')):
        raise QueueError('Damaged or unsupported processor configuration; preserve its bytes.')
    from GitFlowDeployment import current
    if not current(sys.modules[__name__], config):
        raise QueueError('Configured runner differs. A stopped-owner reviewed upgrade is required.')
    owner = read_json(plain(config['workspace_root']) / 'ownership.json')
    if owner != config:
        raise QueueError('Workspace ownership marker does not match the repository reservation.')
    validate_policy(config['policy'])
    if git(root, 'remote', 'get-url', config['remote']) != config['remote_url']:
        raise QueueError('Configured remote changed; operator reconciliation required.')
    return config


def upgrade_runner(root, expected_configuration):
    """An explicit stopped-owner action adopts this installed runner without updating any package or resetting work."""
    control = common(root) / 'gameforge_queue'
    with exclusive(control / 'service.lock'), exclusive(control / 'processor.lock'), exclusive(control / 'configuration.lock'):
        path = control / 'configuration.json'
        prior = read_json(path)
        if digest(prior) != expected_configuration or prior.get('schema') != SCHEMA:
            raise QueueError('Configuration changed. Inspect it again before a reviewed runner upgrade.')
        root_owner = plain(prior['workspace_root']) / 'ownership.json'
        if read_json(root_owner) != prior or prior['policy_hash'] != digest(prior['policy']):
            raise QueueError('Ownership/configuration mismatch; preserve both records for reconciliation.')
        if git(root, 'remote', 'get-url', prior['remote']) != prior['remote_url']:
            raise QueueError('Remote identity changed; upgrade cannot proceed.')
        owner = inspect_owner(root, prior['remote'])
        if owner['state'] not in {'released', 'not_configured'}:
            raise QueueError('Shared owner is not verifiably released. A stale or unknown observation is not upgrade authorization.')
        revised = dict(prior)
        revised['policy'] = json.loads(encoded(prior['policy']))
        from GitFlowDeployment import deploy, bind_native
        deployment = deploy(sys.modules[__name__], plain(prior['workspace_root']))
        old_folders = {Path(prior['runner']).parent, Path(prior.get('runner_source', prior['runner'])).parent,
                       Path(__file__).resolve().parent}
        bind_native(revised['policy'], old_folders, Path(deployment['runner']).parent)
        validate_policy(revised['policy'])
        revised.update(**deployment, policy_hash=digest(revised['policy']), upgraded_utc=utc())
        revised['runner_history'] = [*prior.get('runner_history', []), dict(runner=prior['runner'], runner_hash=prior['runner_hash'], policy_hash=prior['policy_hash'])]
        journal = control / ('upgrade_' + uuid.uuid4().hex + '.json')
        durable(journal, dict(state='prepared', prior=prior, revised=revised))
        durable(root_owner, revised)
        durable(path, revised)
        durable(journal, dict(state='completed', prior=prior, revised=revised))
        return dict(state='runner_adopted', detail='Existing installed runner adopted explicitly. No package was installed or updated. Restart separately; candidate, requests, repair start and evidence were preserved.')


def set_repair_conflict_paths(root, expected_configuration, paths):
    """Explicit stopped-owner configuration of exact conflict exceptions; preserve gates and request history."""
    control = common(root) / 'gameforge_queue'
    with exclusive(control / 'service.lock'), exclusive(control / 'processor.lock'), exclusive(control / 'configuration.lock'):
        prior = configuration(root)
        if digest(prior) != expected_configuration:
            raise QueueError('Configuration changed; review it before changing conflict scope.')
        if inspect_owner(root, prior['remote'])['state'] not in {'released', 'not_configured'}:
            raise QueueError('Shared owner must be verifiably released before changing conflict scope.')
        revised = json.loads(encoded(prior))
        revised['policy'].setdefault('repair', {})['conflict_paths'] = paths
        validate_policy(revised['policy'])
        protected = {revised['policy']['version_file'], *revised['policy'].get('native_version_outputs', []), *revised['policy'].get('protected_paths', [])}
        for check in revised['policy']['checks']:
            protected.update(check['command'])
        if any(name == item or name.startswith(item.rstrip('/') + '/') for name in paths for item in protected):
            raise QueueError('Conflict scope cannot override an independent gate, native version output or protected path.')
        revised['policy_hash'] = digest(revised['policy'])
        revised['updated_utc'] = utc()
        journal = control / ('conflict_scope_' + uuid.uuid4().hex + '.json')
        durable(journal, dict(state='prepared', prior=prior, revised=revised))
        durable(plain(prior['workspace_root']) / 'ownership.json', revised)
        durable(control / 'configuration.json', revised)
        durable(journal, dict(state='completed', prior=prior, revised=revised))
        return dict(state='repair_conflict_scope_updated', paths=paths, configuration_identity=digest(revised))


def set_repair_model(root, expected_configuration, model, effort, codex_executable=None, enable_repair=False, follow_codex_desktop=None):
    """Explicit stopped-owner selection; preserve gates, fallback order and original repair clocks."""
    control = common(root) / 'gameforge_queue'
    with exclusive(control / 'service.lock'), exclusive(control / 'processor.lock'), exclusive(control / 'configuration.lock'):
        prior = configuration(root)
        if digest(prior) != expected_configuration:
            raise QueueError('Configuration changed; review it before selecting repair reasoning.')
        if inspect_owner(root, prior['remote'])['state'] not in {'released', 'not_configured'}:
            raise QueueError('Shared owner must be verifiably released before selecting repair reasoning.')
        from GitFlowModels import desktop_package_identity, discover, executable, repair_executable
        settings = prior['policy'].get('repair', {})
        selected_program = codex_executable if codex_executable is not None else settings.get('executable')
        if not selected_program:
            raise QueueError('Supply the installed Codex executable before selecting its repair model.')
        if follow_codex_desktop is None:
            follow_codex_desktop = codex_executable is None and settings.get('follow_codex_desktop') is True
        if follow_codex_desktop and desktop_package_identity(selected_program) is None:
            raise QueueError('Select the installed Microsoft Store Codex executable before enabling desktop recovery.')
        if follow_codex_desktop:
            program = repair_executable(dict(executable=selected_program, follow_codex_desktop=True))
        else:
            program = executable(selected_program) if codex_executable is not None else selected_program
        catalogue = discover(program)
        if catalogue['account_state'] != 'signed_in' or not any(
                item['model'] == model and effort in item['efforts'] for item in catalogue['models']):
            raise QueueError('Select an available signed-in repair model and reasoning effort; no automatic substitution.')
        revised = json.loads(encoded(prior))
        revised_settings = revised['policy'].setdefault('repair', {})
        revised_settings.update(model=model, effort=effort)
        if codex_executable is not None or follow_codex_desktop:
            revised_settings['executable'] = program
        if follow_codex_desktop:
            revised_settings['follow_codex_desktop'] = True
        else:
            revised_settings.pop('follow_codex_desktop', None)
        if enable_repair:
            revised_settings.update(enabled=True, window_seconds=10800)
        validate_policy(revised['policy'])
        revised.update(policy_hash=digest(revised['policy']), updated_utc=utc())
        journal = control / ('repair_model_' + uuid.uuid4().hex + '.json')
        durable(journal, dict(state='prepared', prior=prior, revised=revised))
        durable(plain(prior['workspace_root']) / 'ownership.json', revised)
        durable(control / 'configuration.json', revised)
        durable(journal, dict(state='completed', prior=prior, revised=revised))
        return dict(state='repair_model_updated', model=model, effort=effort,
                    automatic_repair=revised_settings.get('enabled') is True, configuration_identity=digest(revised))


def set_native_session_outputs(root, expected_configuration, check_name, paths):
    """Bind exact native-owner session outputs while the configured publisher is stopped."""
    control = common(root) / 'gameforge_queue'
    with exclusive(control / 'service.lock'), exclusive(control / 'processor.lock'), exclusive(control / 'configuration.lock'):
        prior = configuration(root)
        if digest(prior) != expected_configuration:
            raise QueueError('Configuration changed; review it before declaring native session outputs.')
        if inspect_owner(root, prior['remote'])['state'] not in {'released', 'not_configured'}:
            raise QueueError('Shared owner must be verifiably released before changing native session outputs.')
        from GitFlowSession import validate
        validate(sys.modules[__name__], paths)
        revised = json.loads(encoded(prior))
        checks = [check for check in revised['policy']['checks'] if check['name'] == check_name]
        if len(checks) != 1:
            raise QueueError('Select one existing native gate by its exact name.')
        checks[0]['session_outputs'] = paths
        validate_policy(revised['policy'])
        revised.update(policy_hash=digest(revised['policy']), updated_utc=utc())
        journal = control / ('native_session_' + uuid.uuid4().hex + '.json')
        durable(journal, dict(state='prepared', prior=prior, revised=revised))
        durable(plain(prior['workspace_root']) / 'ownership.json', revised)
        durable(control / 'configuration.json', revised)
        durable(journal, dict(state='completed', prior=prior, revised=revised))
        return dict(state='native_session_outputs_updated', check=check_name, paths=paths, configuration_identity=digest(revised))


def set_documentation_checks(root, expected_configuration, names):
    """Review applicability only while the publisher and shared owner are stopped."""
    control = common(root) / 'gameforge_queue'
    with exclusive(control / 'service.lock'), exclusive(control / 'processor.lock'), exclusive(control / 'configuration.lock'):
        prior = configuration(root)
        if digest(prior) != expected_configuration:
            raise QueueError('Configuration changed; review documentation applicability again.')
        if inspect_owner(root, prior['remote'])['state'] not in {'released', 'not_configured'}:
            raise QueueError('Shared owner must be verifiably released before changing applicability.')
        if not set(names) <= {check['name'] for check in prior['policy']['checks']}:
            raise QueueError('Select existing required checks by exact name.')
        revised = json.loads(encoded(prior))
        for check in revised['policy']['checks']:
            check['code_only'] = check['name'] in names
        validate_policy(revised['policy'])
        revised.update(policy_hash=digest(revised['policy']), updated_utc=utc())
        journal = control / ('documentation_checks_' + uuid.uuid4().hex + '.json')
        durable(journal, dict(state='prepared', prior=prior, revised=revised))
        durable(plain(prior['workspace_root']) / 'ownership.json', revised)
        durable(control / 'configuration.json', revised)
        durable(journal, dict(state='completed', prior=prior, revised=revised))
        return dict(state='documentation_checks_updated', checks=names, configuration_identity=digest(revised))


def set_joined_native_validation(root, expected_configuration, enabled):
    """Select the matched native invocation policy between requests."""
    control = common(root) / 'gameforge_queue'
    with exclusive(control / 'service.lock'), exclusive(control / 'processor.lock'), exclusive(control / 'configuration.lock'):
        prior = configuration(root)
        if digest(prior) != expected_configuration:
            raise QueueError('Configuration changed; review it before changing native validation.')
        remote = prior['remote']
        if inspect_owner(root, remote)['state'] not in {'released', 'not_configured'}:
            raise QueueError('Shared ownership must be verifiably released before changing native validation.')
        if any(value['state'] in {'preparing', 'validating'} for _, _, value in pending_requests(root, remote)):
            raise QueueError('Resume the interrupted request under its original configuration before changing native validation.')
        revised = json.loads(encoded(prior))
        revised['policy']['joined_native_validation'] = enabled
        validate_policy(revised['policy'])
        revised.update(policy_hash=digest(revised['policy']), updated_utc=utc())
        journal = control / ('joined_native_validation_' + uuid.uuid4().hex + '.json')
        durable(journal, dict(state='prepared', prior=prior, revised=revised))
        durable(plain(prior['workspace_root']) / 'ownership.json', revised)
        durable(control / 'configuration.json', revised)
        durable(journal, dict(state='completed', prior=prior, revised=revised))
        return dict(state='joined_native_validation_updated', enabled=enabled, configuration_identity=digest(revised))


def set_local_unity_packages(root, expected_configuration, selection):
    """Bind an explicitly reviewed local profile without changing any required gate."""
    from GitFlowLocalUnityPackages import profile
    control = common(root) / 'gameforge_queue'
    with exclusive(control / 'service.lock'), exclusive(control / 'processor.lock'), exclusive(control / 'configuration.lock'):
        prior = configuration(root)
        if digest(prior) != expected_configuration:
            raise QueueError('Configuration changed; review it before selecting local Unity packages.')
        if inspect_owner(root, prior['remote'])['state'] not in {'released', 'not_configured'}:
            raise QueueError('Shared owner must be verifiably released before selecting local Unity packages.')
        revised = json.loads(encoded(prior))
        if selection is None:
            revised['policy'].pop('local_unity_packages', None)
        else:
            revised['policy']['local_unity_packages'] = selection
        validate_policy(revised['policy'])
        if selection is not None:
            profile(sys.modules[__name__], selection)
        revised.update(policy_hash=digest(revised['policy']), updated_utc=utc())
        journal = control / ('local_unity_packages_' + uuid.uuid4().hex + '.json')
        durable(journal, dict(state='prepared', prior=prior, revised=revised))
        durable(plain(prior['workspace_root']) / 'ownership.json', revised)
        durable(control / 'configuration.json', revised)
        durable(journal, dict(state='completed', prior=prior, revised=revised))
        return dict(state='local_unity_packages_updated', configuration_identity=digest(revised))


def changed_files(workspace, before, after):
    """Read exact paths and modes without rename heuristics or Git path quoting."""
    fields = run(['git', 'diff-tree', '-r', '--no-commit-id', '--raw', '--no-abbrev',
                  '--no-renames', '-z', before, after], workspace).decode('utf-8').split('\0')
    return [(fields[index].split(), fields[index + 1]) for index in range(0, len(fields) - 1, 2)]


def documentation_scope(workspace, base, source, candidate, policy, version):
    """Fail closed: only ordinary text outside imported roots, plus a proven version stamp."""
    if not policy.get('documentation_only', True):
        return None
    changes = changed_files(workspace, base, source)
    if not changes:
        return None
    markers = {}
    blobs = set()
    for fields, path in changes:
        if fields[0] not in {':100644', ':000000'} or fields[1] not in {'100644', '000000'}:
            return None
        parts = path.split('/')
        if parts[0].lower() in {'assets', 'packages', 'projectsettings', 'library', 'temp', 'usersettings', 'obj', 'build', 'builds', '.git'}:
            return None
        # A nested Unity project is recognized from its tracked native project marker.
        if len(parts) > 2 and parts[1] in {'Docs', 'Documentation~'}:
            marker = parts[0] + '/ProjectSettings/ProjectVersion.txt'
            for ref in (base, source):
                if (ref, marker) not in markers:
                    markers[ref, marker] = git(workspace, 'ls-tree', ref, '--', marker)
            if not all(markers[ref, marker] for ref in (base, source)):
                return None
            parts = parts[1:]
        if not (parts[0] in {'Docs', 'Documentation~'} and len(parts) > 1 and
                Path(parts[-1]).suffix.lower() in {'.md', '.txt'} or
                len(parts) == 1 and parts[0] in {'README.md', 'CHANGELOG.md'}):
            return None
        for identity, mode in ((fields[2], fields[0][1:]), (fields[3], fields[1])):
            if mode != '000000':
                blobs.add(identity)
    identities = sorted(blobs)
    for offset in range(0, len(identities), 64):
        selected = identities[offset:offset + 64]
        output = run(['git', 'cat-file', '--batch'], workspace, data=('\n'.join(selected) + '\n').encode('ascii'))
        position = 0
        for identity in selected:
            end = output.find(b'\n', position)
            header = output[position:end].decode('ascii').split()
            if end < 0 or len(header) != 3 or header[:2] != [identity, 'blob'] or not header[2].isdigit():
                raise QueueError('Documentation blob batch is incomplete or malformed.')
            size = int(header[2])
            raw = output[end + 1:end + 1 + size]
            position = end + 1 + size
            if len(raw) != size or output[position:position + 1] != b'\n':
                raise QueueError('Documentation blob batch was truncated.')
            position += 1
            try:
                raw.decode('utf-8-sig')
            except UnicodeDecodeError:
                return None
            if b'\0' in raw:
                return None
        if position != len(output):
            raise QueueError('Unexpected trailing documentation blob data.')
    allowed = {policy['version_file'], *policy.get('native_version_outputs', [])}
    if git(workspace, 'show', candidate + ':' + policy['version_file']).strip() != version:
        return None
    stamps = changed_files(workspace, source, candidate)
    for fields, path in stamps:
        if path not in allowed or fields[0] != ':100644' or fields[1] != '100644':
            return None
        if any(part.lower() in {'assets', 'packages'} for part in path.split('/')):
            return None
        before = run(['git', 'show', source + ':' + path], workspace)
        after = run(['git', 'show', candidate + ':' + path], workspace)
        if path == policy['version_file']:
            if (Path(path).suffix != '.txt' or any(part.lower() in {'assets', 'packages'} for part in path.split('/')) or
                    after.decode('utf-8-sig').strip() != version):
                return None
        elif path.endswith('/ProjectSettings/ProjectSettings.asset'):
            # Native authoring owns serialization. Only its bundleVersion field is irrelevant here.
            pattern = rb'(?m)^  bundleVersion: [^\r\n]+'
            if (len(re.findall(pattern, before)) != 1 or len(re.findall(pattern, after)) != 1 or
                    re.findall(pattern, after)[0] != b'  bundleVersion: ' + version.encode() or
                    re.sub(pattern, b'  bundleVersion: VERSION', before) != re.sub(pattern, b'  bundleVersion: VERSION', after)):
                return None
        else:
            return None
    if candidate != source and not stamps:
        return None
    return dict(base_main=base, documentation_candidate=source, candidate=candidate,
                paths=[path for _, path in changes], version=version,
                version_outputs=sorted(allowed), policy=policy)


def documentation_gate(workspace, evidence_root, check, candidate, scope):
    """Retain truthful portable applicability evidence; never claim a compiler ran."""
    folder = plain(evidence_root / (check['name'] + '_' + uuid.uuid4().hex))
    folder.mkdir(parents=True)
    durable(folder / 'scope.json', scope)
    durable(folder / 'result.json', dict(candidate=candidate, status='not_applicable',
            reason='Only non-imported documentation and verified version metadata changed.'))
    return dict(name=check['name'], kind=check['kind'], candidate=candidate,
                applicability='not_applicable', status='not_applicable', folder=str(folder), reused=False,
                artifacts={path.name: file_digest(path) for path in folder.iterdir()})


def input_key(workspace, check, policy_hash, environment):
    """Relevant Git objects, exact command and declared environment define reusable evidence."""
    objects = {path: git(workspace, 'ls-tree', '-r', 'HEAD', '--', path) if path != '.' else
               git(workspace, 'rev-parse', 'HEAD^{tree}') for path in check['inputs']}
    return digest(dict(objects=objects, check=check, policy=policy_hash, environment=environment))


def gate_environment(workspace, check):
    return dict(python=sys.version, platform=sys.platform, host=socket.gethostname(),
                git=git(workspace, '--version'), declared=check.get('environment', {}),
                tools={arg: file_digest(arg) for arg in check['command'] if Path(arg).is_absolute() and Path(arg).is_file()})


def accept_gate(workspace, folder, check, identity, candidate, key, environment, started):
    """Bind a complete zero-warning result and every portable artifact to the exact candidate."""
    if clean(workspace, return_head=True) != candidate:
        raise QueueError('Gate changed candidate HEAD.')
    result = read_json(folder / 'result.json')
    if (result.get('run') != identity or result.get('candidate') != candidate or result.get('status') != 'passed'
            or result.get('warnings') != 0 or result.get('errors') != 0 or result.get('skipped', 0) != 0):
        raise QueueError('Gate lacks a successful exact-candidate report with zero warnings/errors/skips.')
    artifacts = {}
    for path in folder.iterdir():
        plain(path)
        if not path.is_file():
            raise QueueError('Gate artifacts must be regular flat files; unsupported evidence was retained.')
        artifacts[path.name] = file_digest(path)
    return dict(name=check['name'], kind=check['kind'], candidate=candidate, evidence_candidate=candidate, key=key,
                environment=environment, started_utc=started, completed_utc=utc(), folder=str(folder), artifacts=artifacts,
                reused=False)


def execute_gate(workspace, evidence_root, check, candidate, policy_hash, cache, policy=None, base_main=None,
                 interruption_checkpoint=None):
    """Mandatory final gates always run. Specialist reuse requires existing matching bytes."""
    environment = gate_environment(workspace, check)
    key = input_key(workspace, check, policy_hash, environment)
    specialist = check['kind'] == 'specialist'
    cached = cache.get(key) if specialist and cache is not None else None
    if cached:
        folder = plain(cached['folder'])
        if all(plain(folder / name).is_file() and digest((folder / name).read_bytes()) == value
               for name, value in cached['artifacts'].items()):
            return dict(cached, reused=True, candidate=candidate, evidence_candidate=cached.get('evidence_candidate', cached['candidate']))
    identity = uuid.uuid4().hex
    folder = plain(evidence_root / (check['name'] + '_' + identity))
    folder.mkdir(parents=True)
    arguments = [arg.replace('{repository}', str(workspace)).replace('{evidence}', str(folder))
                 .replace('{run}', identity).replace('{candidate}', candidate).replace('{python}', sys.executable)
                 for arg in check['command']]
    started = utc()
    durable(folder / 'invocation.json', dict(run=identity, candidate=candidate, inputs=key,
            command=arguments, environment=environment, started_utc=started))
    from GitFlowFolderMetadata import prepare, environment as metadata_environment, harvest, Recovered, Blocked
    metadata_plan = prepare(sys.modules[__name__], workspace, folder, policy or {}, base_main=base_main)
    try:
        active = leases.ACTIVE.get()
        from GitFlowLocalUnityPackages import inputs
        with inputs(sys.modules[__name__], workspace, folder, policy, arguments, check.get('session_outputs', []),
                    checkpoint=interruption_checkpoint) as verify_resolution:
            with (folder / 'output.log').open('wb') as output:
                result_process = process_run(arguments, cwd=workspace, stdout=output, stderr=output,
                    timeout=check['timeout_seconds'], cancelled=active.stop if active else None,
                    env=dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never', **metadata_environment(folder, metadata_plan)))
            if not result_process.returncode:
                verify_resolution()
        metadata_recovery = harvest(sys.modules[__name__], workspace, folder, metadata_plan)
        if metadata_recovery:
            raise Recovered(metadata_recovery)
        if result_process.returncode:
            raise QueueError('Required gate ' + check['name'] + ' failed with exit ' + str(result_process.returncode) + '; full output retained at ' + str(folder))
        value = accept_gate(workspace, folder, check, identity, candidate, key, environment, started)
        if specialist and cache is not None:
            cache[key] = value
        return value
    except (Recovered, Blocked):
        raise
    except Exception as error:
        diagnostic = failure_diagnostic(error, 'required_check', folder, check['name'])
        durable(folder / 'failure.json', dict(run=identity, candidate=candidate, diagnostic=diagnostic, error=type(error).__name__ + ': ' + str(error)))
        failure = GateFailure(str(error), folder)
        failure.diagnostic = diagnostic
        raise failure from error


def next_version(current, size):
    if not re.fullmatch(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)', current):
        raise QueueError('Version evidence is not a supported semantic version.')
    numbers = list(map(int, current.split('.')))
    position = {'major': 0, 'minor': 1, 'patch': 2}[size]
    numbers[position] += 1
    for index in range(position + 1, 3):
        numbers[index] = 0
    return '.'.join(map(str, numbers))


def stamp_version(workspace, policy, version, evidence_root, metadata_callback=None, base_main=None,
                  interruption_checkpoint=None):
    """Stamp the version and return the exact candidate HEAD."""
    path = plain(workspace / policy['version_file'])
    old = path.read_bytes()
    if old.decode('utf-8-sig').strip() == version:
        # Same-ID continuation retains its already assigned unpublished version.
        return git(workspace, 'rev-parse', 'HEAD')
    if policy.get('native_version_command'):
        folder = plain(evidence_root / ('version_' + uuid.uuid4().hex))
        folder.mkdir(parents=True, exist_ok=False)
        command = [arg.replace('{repository}', str(workspace)).replace('{version}', version).replace('{evidence}', str(folder)) for arg in policy['native_version_command']]
        from GitFlowFolderMetadata import prepare, environment, harvest
        from GitFlowLocalUnityPackages import inputs, native
        outputs = policy.get('native_version_outputs', [])
        plan = prepare(sys.modules[__name__], workspace, folder, policy, outputs, base_main)
        from GitFlowSession import Snapshot, validate
        validate(sys.modules[__name__], outputs)
        if interruption_checkpoint:
            from GitFlowInterruptedValidation import version_session_outputs
            outputs = version_session_outputs(policy)
        existing_outputs = [name for name in outputs if plain(workspace / name).is_file()]
        session = None
        if existing_outputs:
            overlays = policy.get('local_unity_packages') and native(command, 'synchronize-version')
            originals = folder
            if interruption_checkpoint or overlays:
                originals = folder / 'version-originals'
                originals.mkdir()
            session = Snapshot(sys.modules[__name__], workspace, originals, existing_outputs)
        if interruption_checkpoint:
            if session is None or policy['version_file'] not in existing_outputs:
                raise QueueError('Native version interruption recovery requires the tracked version record.')
            durable(folder / 'invocation.json', dict(run=folder.name.removeprefix('version_'), candidate=session.head,
                    index=digest(session.index_before), version=version, session_outputs=existing_outputs))
            interruption_checkpoint(folder, existing_outputs)
        native_failure = None
        try:
            with inputs(sys.modules[__name__], workspace, folder, policy, command) as verify_resolution:
                run(command, workspace, timeout=7200, environment=environment(folder, plan))
                verify_resolution()
        except QueueError as error:
            durable(folder / 'failure.json', dict(version=version, error=str(error)))
            if session:
                session.restore(retain_failed_outputs=True)
            native_failure = error
        recovered = harvest(sys.modules[__name__], workspace, folder, plan)
        if recovered and metadata_callback:
            metadata_callback(recovered)
        if native_failure:
            raise GateFailure(str(native_failure), folder) from native_failure
    path.write_bytes((version + ('\r\n' if b'\r\n' in old else '\n')).encode())
    allowed = [policy['version_file'], *policy.get('native_version_outputs', [])]
    changed = git(workspace, 'diff', '--name-only').splitlines()
    if any(path not in allowed for path in changed):
        raise QueueError('Version adapter changed unowned source; preserve the candidate.')
    git(workspace, 'add', '--', *allowed)
    git(workspace, 'commit', '-m', 'Assign integration version ' + version)
    return clean(workspace, return_head=True)


def state_file(root):
    return common(root) / 'gameforge_queue/state.json'


def update_state(root, *, control_dir=None, **value):
    active = leases.ACTIVE.get()
    if active is not None:
        active.work = dict(value)
    record = state_file(root) if control_dir is None else control_dir / 'state.json'
    durable(record, dict(updated_utc=utc(), pid=os.getpid(), **value))


def publish_record(root, remote, lease, previous, reference, value, artifacts=None, targets=(), *,
                   before_publication=None, release=False):
    # Keep portable evidence in every later state, including a post-push pull failure or restart.
    inherited = {}
    for row in git(root, 'ls-tree', previous).splitlines():
        header, name = row.split('\t', 1)
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', name) or header.split()[1] != 'blob':
            raise QueueError('Malformed queue control artifact tree.')
        inherited[name] = header.split()[2]
    child = object_commit(root, previous, value, 'Queue ' + value['state'] + ' ' + value['id'], artifacts, inherited)
    if before_publication is not None:
        before_publication(child)
    refspec = child + ':' + reference
    if release:
        if targets or value['state'] != 'integrated':
            raise QueueError('Lease release can accompany only the final integrated request record.')
        lease.close(final_updates=(refspec,))
    else:
        lease.publish(root, remote, [refspec, *targets])
    return child


def verify_published_evidence(root, identity, value):
    """A resumed publication must retain its exact portable receipt and every referenced artifact."""
    if not re.fullmatch(r'[0-9a-f]{40}', identity):
        raise QueueError('Published evidence requires an exact control commit identity.')
    receipt = value.get('receipt')
    if (not isinstance(receipt, dict) or receipt.get('source') != value['source']
            or receipt.get('main_commit') != value['main_commit'] or not receipt.get('checks')):
        raise QueueError('Published receipt is missing or differs from the exact delivery.')
    expressions = [identity + ':receipt.json']
    native_names = ('native-request.json', 'native-result.json')
    scene_proof = receipt.get('native_scene_recovery')
    asset_proof = receipt.get('native_derived_asset')
    if scene_proof:
        expressions.extend(identity + ':scene-recovery-' + name for name in native_names)
    if asset_proof:
        expressions.extend(identity + ':derived-asset-' + name for name in native_names)
    gates = []
    for index, check in enumerate(receipt['checks']):
        if check.get('candidate') != value['main_commit'] or not check.get('artifacts'):
            raise QueueError('Published gate evidence does not identify the delivered candidate.')
        proof_files = ('scope.json', 'result.json') if check.get('applicability') == 'not_applicable' else ()
        names = list(dict.fromkeys((*check['artifacts'], *proof_files)))
        for name in names:
            if not re.fullmatch(r'[A-Za-z0-9_.-]+', name):
                raise QueueError('Malformed portable evidence path.')
        prefix = identity + ':' + str(index) + '-'
        expressions.extend(prefix + name for name in names)
        gates.append((check, names, proof_files))

    contents = verified_blobs(root, expressions)
    if json.loads(next(contents)) != receipt:
        raise QueueError('Published receipt is missing or differs from the exact delivery.')

    def native_files():
        return dict(zip(native_names, islice(contents, len(native_names)), strict=True))

    if scene_proof:
        from GitFlowSceneRecovery import proof_artifacts, verify_scene
        if (scene_proof != value.get('native_scene_recovery') or scene_proof.get('source') != value['source']
                or scene_proof.get('request') != value['id']):
            raise QueueError('Published scene recovery proof is not bound to this request.')
        verify_scene(sys.modules[__name__], root, scene_proof, value['main_commit'])
        proof_artifacts(sys.modules[__name__], scene_proof, native_files().__getitem__)
    if asset_proof or value.get('native_derived_asset'):
        from GitFlowDerivedAssets import proof_artifacts, verify_asset
        if not asset_proof or asset_proof != value.get('native_derived_asset'):
            raise QueueError('Published derived asset proof differs from the exact request.')
        verify_asset(sys.modules[__name__], root, asset_proof, value['main_commit'], value['source'])
        proof_artifacts(sys.modules[__name__], asset_proof, native_files().__getitem__)
    for check, names, proof_files in gates:
        artifacts = check['artifacts']
        proof_contents = {}
        for name, content in zip(names, islice(contents, len(names)), strict=True):
            if name in artifacts and digest(content) != artifacts[name]:
                raise QueueError('Published validation artifact checksum differs.')
            if name in proof_files:
                proof_contents[name] = content
        if proof_files:
            scope = json.loads(proof_contents['scope.json'])
            policy = scope['policy']
            validate_policy(policy)
            declared = next((item for item in policy['checks'] if item['name'] == check['name']), {})
            result = json.loads(proof_contents['result.json'])
            if (digest(policy) != receipt['policy'] or declared.get('kind') != check['kind'] or
                    result.get('status') != 'not_applicable' or result.get('candidate') != value['main_commit'] or
                    not declared.get('code_only', declared.get('kind') == 'compilation') or scope['version'] != receipt['version'] or
                    scope['base_main'] != receipt['base_main'] or scope['candidate'] != value['main_commit'] or
                    documentation_scope(root, scope['base_main'], scope['documentation_candidate'],
                                        scope['candidate'], policy, scope['version']) != scope):
                raise QueueError('Documentation applicability proof does not match the delivered source/policy.')
    # Complete the iterator so the last Git batch also verifies its output boundary.
    if next(contents, None) is not None:
        raise QueueError('Unexpected portable evidence data.')


def workspace_for(root, config, main, *, common_dir=None):
    workspace = plain(Path(config['workspace_root']) / 'Workspace')
    if not workspace.exists():
        git(root, 'worktree', 'add', '--detach', str(workspace), main)
        return workspace
    location = git(workspace, 'rev-parse', '--path-format=absolute', '--show-toplevel',
                   '--git-common-dir', '--git-path', 'MERGE_HEAD').splitlines()
    if common_dir is None:
        common_dir = common(root)
    if len(location) != 3 or plain(location[0]) != workspace or plain(location[1]) != common_dir:
        raise QueueError('Workspace Git identity differs from its reserved repository.')
    head = clean(workspace, merge_head=location[2], return_head=True)
    if head == main:
        return workspace
    if not ancestor(workspace, head, main):
        raise QueueError('Retained candidate requires explicit same-request continuation; no replacement workspace will be created.')
    git(workspace, 'merge', '--ff-only', main)
    return workspace


def synchronize(root, config, workspace, value):
    """Complete the original publication without assigning a second version or rerunning checks."""
    remote = config['remote']
    main = remote_ref(root, remote, 'refs/heads/main')
    # Any commit reachable from either receipt tip but absent from main disproves containment.
    if not main or git(root, 'rev-list', '--max-count=1', '--end-of-options',
                       value['main_commit'], value['source'], '^' + main):
        raise QueueError('Remote main does not contain the recorded exact delivery/source.')

    tracking = 'refs/remotes/' + remote + '/main'
    expected_refs = [f'{main} HEAD', f'{main} {tracking}']

    def update_checkout(checkout):
        clean(checkout)
        if git(checkout, 'show-ref', '--head', tracking).splitlines() != expected_refs:
            git(checkout, 'pull', '--ff-only', remote, 'main')

    update_checkout(workspace)
    original = 'not_on_main'
    if git(root, 'branch', '--show-current') == 'main':
        update_checkout(root)
        original = 'passed'
    return dict(publisher='passed', original=original, verified_main=main)


def pending_requests(root, remote, integrated=None, *, advertised=None):
    """Reuse terminal control identities within one publisher, with a fresh ref advertisement on every pass."""
    if integrated is None:
        rows = entries(root, remote) if advertised is None else read_entries(root, remote, advertised)
        return [row for row in rows if row[2]['state'] != 'integrated']
    if advertised is None:
        advertised = request_refs(root, remote)

    confirmed = {}
    unread = []
    for identity, reference in advertised:
        if integrated.get(reference) == identity:
            confirmed[reference] = identity
        else:
            unread.append((identity, reference))

    pending = []
    for identity, reference, value in read_entries(root, remote, unread):
        if value['state'] == 'integrated':
            confirmed[reference] = identity
        else:
            pending.append((identity, reference, value))
    integrated.clear()
    integrated.update(confirmed)
    return pending


def reviewed_priority(rows, control_commit, expected_request):
    """Select a reviewed waiting request without stepping over unresolved work."""
    selected = next((row for row in rows if row[0] == control_commit), None)
    if selected is None:
        raise QueueError('The reviewed priority control commit is no longer pending.')
    if any(row[0] != control_commit and row[2]['state'] != 'queued' for row in rows):
        raise QueueError('Finish the existing active or blocked request before prioritizing waiting work.')
    if selected[2]['state'] == 'queued':
        if expected_request is not None:
            raise QueueError('A waiting priority request must begin with its normal merge and validation.')
    elif expected_request != control_commit:
        raise QueueError('An attempted priority request requires exact same-request continuation.')
    return selected


def process_priority(root, control_commit, expected_configuration, expected_request=None, expected_candidate=None):
    """Run one explicitly selected request while the background service is stopped."""
    root = plain(root)
    control = common(root) / 'gameforge_queue'
    with exclusive(control / 'service.lock'):
        marker = control / 'stop.json'
        if not marker.is_file() or read_json(marker).get('schema') != SCHEMA:
            raise QueueError('Record a graceful stop and verify the background owner has exited before prioritizing.')
        if digest(configuration(root)) != expected_configuration:
            raise QueueError('The reviewed publisher configuration changed. Review it again before prioritizing.')
        if expected_request is not None and expected_request != control_commit:
            raise QueueError('Priority continuation must name the same exact control commit.')
        return process_once(root, expected_request, expected_candidate, priority_control=control_commit)


def process_once(root, expected_request=None, expected_candidate=None, *, priority_control=None, integrated=None,
                 observe_idle_main=False, recover_interrupted=False, service_common=None):
    """Drain the oldest request by default, or one guarded priority selection."""
    root = plain(root)
    common_dir = common(root) if service_common is None else service_common
    control = common_dir / 'gameforge_queue'
    with exclusive(control / 'processor.lock'):
        hooks_path = None
        if service_common is not None:
            locations = git(root, 'rev-parse', '--path-format=absolute', '--git-common-dir', '--git-path', 'hooks').splitlines()
            if len(locations) != 2 or plain(locations[0]) != common_dir:
                raise QueueError('The controller Git directory changed while the service was running.')
            hooks_path = locations[1]
        config = configuration(root, common_dir=common_dir)
        require_push_guard(sys.modules[__name__], root, config, common_dir=common_dir, hooks_path=hooks_path)
        remote = config['remote']
        advertised = None
        idle_main = None
        if observe_idle_main:
            advertised = []
            for identity, reference in request_refs(root, remote, include_main=True):
                if reference == 'refs/heads/main':
                    idle_main = (remote, identity)
                else:
                    advertised.append((identity, reference))
        rows = pending_requests(root, remote, integrated, advertised=advertised)
        if priority_control is not None:
            previous, reference, value = reviewed_priority(rows, priority_control, expected_request)
        elif rows:
            previous, reference, value = rows[0]
        else:
            update_state(root, control_dir=control, state='idle')
            return {'state': 'idle', 'observed_main': idle_main} if idle_main else {'state': 'idle'}
        interruption = interrupted = interrupted_version = prepared = None
        if recover_interrupted:
            from GitFlowInterruptedValidation import Checkpoint
            interruption = Checkpoint(sys.modules[__name__], control)
            if not expected_request:
                interrupted = interruption.select(config, previous, value)
                if interrupted is None and (prepared := interruption.select_prepared(root, config, previous, value)):
                    interrupted, _ = prepared
                if interrupted is None:
                    interrupted_version = interruption.select_version(config, previous, value)
                restoration = interrupted or interrupted_version
                if restoration:
                    expected_request, expected_candidate = previous, restoration['candidate']
        if value['state'] not in {'queued', 'published'} and not expected_request:
            update_state(root, control_dir=control, state='blocked', request=value['id'],
                         detail='Explicit same-request continuation required; no automatic retry.')
            return value
        if expected_request and expected_request != previous:
            raise QueueError('Request changed or is not the oldest blocked request. Review it again.')
        policy = config['policy']
        selection = policy.get('local_unity_packages')
        if (selection and value['state'] != 'published'
                and (policy.get('native_version_command') or not policy.get('documentation_only', True))):
            from GitFlowLocalUnityPackages import require_available
            try:
                require_available(sys.modules[__name__], selection)
            except (OSError, ValueError, QueueError) as error:
                raise LocalUnityProfileUnavailable(value['id'], error) from error
        lease = leases.Lease(sys.modules[__name__], root, remote)
        workspace = plain(Path(config['workspace_root']) / 'Workspace')
        evidence_root = plain(Path(config['workspace_root']) / 'Evidence' / value['id'])
        lease.acquire(observe_main=True)
        main = lease.base_main
        lease.start()
        try:
            restoration = interrupted or interrupted_version
            if restoration:
                if main != restoration['base_main'] or remote_ref(root, remote, reference) != previous:
                    raise QueueError('Main or the original request changed after interrupted validation. Preserve the candidate.')
                if interrupted_version:
                    base_version = git(root, 'show', main + ':' + policy['version_file']).strip()
                    if (interrupted_version['version'] != next_version(base_version, value['size'])
                            or not ancestor(workspace, main, expected_candidate)
                            or not ancestor(workspace, value['source'], expected_candidate)):
                        raise QueueError('Interrupted native version has a different assigned version or source ancestry.')
                from GitFlowInterruptedValidation import restore
                restore(sys.modules[__name__], restoration, workspace, evidence_root, lease)
                if interrupted_version and interrupted_version.get('joined_candidate'):
                    expected_candidate = interrupted_version['joined_candidate']
                if prepared:
                    proposed_control = interrupted['control']
                    proposed = prepared[1]
                    candidate = interrupted['candidate']
                    base_version = git(root, 'show', main + ':' + policy['version_file']).strip()
                    version = git(workspace, 'show', candidate + ':' + policy['version_file']).strip()
                    if (version != proposed['version'] or version != next_version(base_version, value['size'])
                            or not ancestor(workspace, main, candidate) or not ancestor(workspace, value['source'], candidate)):
                        raise QueueError('Saved validation candidate has a different version or source ancestry.')
                    lease.publish(root, remote, [proposed_control + ':' + reference])
                    previous, value = proposed_control, proposed
            # Only our remote tracking main is updated; observation fetches leave FETCH_HEAD alone.
            git(root, 'update-ref', 'refs/remotes/' + remote + '/main', main)
        except Exception:
            lease.close()
            raise
        if priority_control is not None:
            try:
                reviewed_priority(pending_requests(root, remote), priority_control, expected_request)
                if remote_ref(root, remote, 'refs/heads/main') != main:
                    raise QueueError('Main moved before the priority request acquired ownership. Review it again.')
            except Exception:
                lease.close()
                raise
        ownership_token = leases.ACTIVE.set(lease)
        artifacts = {}
        stage = 'dependencies'
        try:
            if value['state'] == 'published':
                stage = 'published_evidence_verification'
                verify_published_evidence(root, previous, value)
                stage = 'synchronization'
                value['pulls'] = synchronize(root, config, workspace, value)
                value['state'] = 'integrated'
                if isinstance(value.get('diagnostic'), dict):
                    value['diagnostic'] = dict(value['diagnostic'], state='resolved')
                stage = 'receipt_publication'
                publish_record(root, remote, lease, previous, reference, value, release=True)
                update_state(root, control_dir=control, state='integrated', request=value['id'])
                return value
            all_rows = {row[2]['id']: row[2] for row in entries(root, remote, value['dependencies'])} if value['dependencies'] else {}
            for dependency in value['dependencies']:
                dependency_value = all_rows.get(dependency)
                if not dependency_value or dependency_value['state'] != 'integrated' or not ancestor(root, dependency_value['source'], main):
                    raise QueueError('Dependency is not verifiably integrated: ' + dependency)
            stage = 'workspace_preparation'
            if expected_request:
                clean(workspace)
                head = git(workspace, 'rev-parse', 'HEAD')
                if head != expected_candidate or not ancestor(workspace, value['source'], head):
                    raise QueueError('Continuation requires the reviewed clean candidate with original source ancestry.')
                if not ancestor(workspace, main, head):
                    git(workspace, 'merge', '--no-ff', '--no-edit', main)
                candidate = git(workspace, 'rev-parse', 'HEAD')
                if value['state'] in {'validation_failed', 'blocked'} and value['attempts'] and candidate == value['attempts'][-1].get('candidate'):
                    raise QueueError('Unchanged failed inputs are not retried. Supply a reviewed source correction.')
            else:
                workspace = workspace_for(root, config, main, common_dir=common_dir)
            if not interrupted:
                if not interrupted_version:
                    value['state'] = 'preparing'
                    previous = publish_record(root, remote, lease, previous, reference, value)
                update_state(root, control_dir=control, state='preparing', request=value['id'])
            def mark_validation(control_commit, *, parent=None):
                interruption.arm(config, control_commit, value, attempt, workspace, lease.owner, parent=parent)

            def checkpoint(evidence=None, *, validating=False):
                nonlocal previous
                if validating and interruption:
                    previous = publish_record(root, remote, lease, previous, reference, value, evidence,
                                              before_publication=lambda control: mark_validation(control, parent=previous))
                else:
                    previous = publish_record(root, remote, lease, previous, reference, value, evidence)

            def metadata_recovered(proof):
                lease.guard()
                value.setdefault('native_folder_metadata_recoveries', []).append(proof)
                checkpoint()

            def repair_failure(failure, native_asset=None):
                from GitFlowRepair import repair
                value['diagnostic'] = failure_diagnostic(failure, stage)
                value['diagnostic']['automatic_repair'] = config['policy'].get('repair', {}).get('enabled') is True
                update_state(root, control_dir=control, state='repairing', request=value['id'],
                             diagnostic=value['diagnostic'], detail=str(failure))
                return repair(sys.modules[__name__], workspace, value, config['policy'], failure, evidence_root, checkpoint, lease,
                              native_asset=native_asset)

            if not expected_request:
                stage = 'merge'
                try:
                    git(workspace, 'merge', '--no-ff', '--no-edit', value['source'])
                except QueueError as error:
                    from GitFlowSceneRecovery import try_merge
                    scene_recovery = try_merge(sys.modules[__name__], workspace, value, config['policy'], evidence_root, lease)
                    if scene_recovery:
                        proof, folder = scene_recovery
                        from GitFlowSceneRecovery import proof_artifacts
                        value['native_scene_recovery'] = proof
                        checkpoint(proof_artifacts(sys.modules[__name__], proof, lambda name: plain(folder/name).read_bytes()))
                    else:
                        from GitFlowDerivedAssets import merge_plan, proof_artifacts, save
                        native_asset = merge_plan(sys.modules[__name__], workspace, value['source'], config['policy'])
                        if native_asset and native_asset['conflicts'] == [native_asset['relative']]:
                            proof, folder = save(sys.modules[__name__], workspace, native_asset, config['policy'], evidence_root, lease)
                            git(workspace, 'commit', '-m', 'Recover derived Unity asset in ' + value['id'])
                            clean(workspace)
                            value['native_derived_asset'] = proof
                            checkpoint(proof_artifacts(sys.modules[__name__], proof, lambda name: (folder / name).read_bytes()))
                        else:
                            repair_failure(error, native_asset)
            stage = 'version_assignment'
            joined_result = joined_error = None
            if interrupted:
                candidate, version = interrupted['candidate'], interrupted['version']
                attempt = value['attempts'][-1]
                documentation = None
                mark_validation(previous)
            else:
                main_version = git(root, 'show', main + ':' + policy['version_file']).strip()
                version = next_version(main_version, value['size'])
                documentation_source = git(workspace, 'rev-parse', 'HEAD') if policy.get('documentation_only', True) else None

                def mark_native_version(folder, names, *, joined=False):
                    lease.guard()
                    interruption.arm_version(config, previous, value, workspace, lease.owner, main, version,
                                             folder, names, joined=joined)

                version_options = {'interruption_checkpoint': mark_native_version} if interruption else {}
                joined = None
                if interruption and not interrupted_version and policy.get('joined_native_validation'):
                    from GitFlowJoinedValidation import execute as execute_joined, may_use
                    joined_setup = may_use(sys.modules[__name__], workspace, policy)
                    looks_documentation_only = joined_setup and documentation_source and documentation_scope(
                        workspace, main, documentation_source, documentation_source, policy,
                        git(workspace, 'show', documentation_source + ':' + policy['version_file']).strip())
                    if joined_setup and not looks_documentation_only:
                        def mark_joined_candidate(stamp):
                            interruption.joined_candidate(stamp)
                            update_state(root, control_dir=control, state='validating', request=value['id'], candidate=stamp)

                        try:
                            joined = execute_joined(sys.modules[__name__], workspace, evidence_root, config, joined_setup,
                                                   main, version, lease, mark_native_version,
                                                   mark_joined_candidate)
                        except GateFailure as error:
                            documentation_source = None
                            repair_failure(error)
                if joined:
                    candidate, joined_result, joined_error = joined
                else:
                    while True:
                        try:
                            candidate = stamp_version(workspace, policy, version, evidence_root, metadata_recovered,
                                                      base_main=main, **version_options)
                            break
                        except GateFailure as error:
                            documentation_source = None  # A repaired candidate requires normal full validation.
                            repair_failure(error)
                documentation = (documentation_scope(workspace, main, documentation_source, candidate, policy, version)
                                 if documentation_source else None)
                attempt = dict(candidate=candidate, base_main=main, version=version, started_utc=utc(), policy=config['policy_hash'])
                value['attempts'].append(attempt)
                value.update(state='validating', candidate=candidate, version=version)
                checkpoint(validating=True)

            def validating():
                update_state(root, control_dir=control, state='validating', request=value['id'], candidate=candidate)

            validating()
            cache_path = Path(config['workspace_root']) / 'evidence_cache.json'
            cache = None
            gate_options = {'interruption_checkpoint': interruption.gate} if interruption else {}
            from GitFlowFolderMetadata import Recovered
            while True:
                checks = []
                stage = 'required_check'
                try:
                    for check in policy['checks']:
                        lease.guard()
                        if joined_error:
                            failure, joined_error = joined_error, None
                            raise failure
                        if joined_result:
                            checks.append(joined_result)
                            joined_result = None
                            continue
                        if documentation and check.get('code_only', check['kind'] == 'compilation'):
                            result = documentation_gate(workspace, evidence_root, check, candidate, documentation)
                        else:
                            specialist = check['kind'] == 'specialist'
                            if specialist and cache is None:
                                cache = read_json(cache_path) if cache_path.exists() else {}
                            result = execute_gate(workspace, evidence_root, check, candidate, config['policy_hash'], cache, policy,
                                                  base_main=main, **gate_options)
                            if specialist and not result['reused']:
                                durable(cache_path, cache)
                        checks.append(result)
                    break
                except Recovered as recovered:
                    # These native outputs are source progress, never a compiler pass or a paid repair.
                    if interruption:
                        interruption.disarm()
                    documentation = None
                    attempt.update(outcome='native_metadata_recovered_requires_validation', finished_utc=utc())
                    candidate = recovered.proof['candidate']
                    value['candidate'] = candidate
                    metadata_recovered(recovered.proof)
                    attempt = dict(candidate=candidate, base_main=main, version=version, started_utc=utc(), policy=config['policy_hash'])
                    value['attempts'].append(attempt)
                    checkpoint(validating=True)
                    validating()
                except QueueError as error:
                    if interruption:
                        interruption.disarm()
                    documentation = None
                    diagnostic = failure_diagnostic(error, 'required_check')
                    attempt.update(failure=diagnostic['cause_code'] + ': ' + diagnostic['cause'], diagnostic=diagnostic, finished_utc=utc())
                    checkpoint()
                    candidate = repair_failure(error)
                    value['candidate'] = candidate
                    attempt = dict(candidate=candidate, base_main=main, version=version, started_utc=utc(), policy=config['policy_hash'])
                    value['attempts'].append(attempt)
                    checkpoint(validating=True)
                    validating()
            stage = 'prepublication_verification'
            if clean(workspace, return_head=True) != candidate:
                raise QueueError('Candidate changed while validation was running.')
            if remote_ref(root, remote, 'refs/heads/main') != main:
                raise QueueError('Main moved during validation. Candidate/evidence retained; review one explicit continuation.')
            # Evidence lives in the request commit, outside source and the source fingerprint.
            for index, check in enumerate(checks):
                for name, expected in check['artifacts'].items():
                    content = plain(Path(check['folder']) / name).read_bytes()
                    if digest(content) != expected:
                        raise QueueError('Validation artifact changed before publication.')
                    artifacts[str(index) + '-' + name] = content
            receipt = dict(schema=SCHEMA, request=value['id'], source=value['source'], main_commit=candidate,
                           version=version, base_main=main, checks=checks, policy=config['policy_hash'], completed_utc=utc())
            if value.get('native_scene_recovery'):
                from GitFlowSceneRecovery import proof_artifacts, verify_scene
                proof = value['native_scene_recovery']
                verify_scene(sys.modules[__name__], workspace, proof, candidate)
                proof_artifacts(sys.modules[__name__], proof, lambda name: run(['git','show',previous+':scene-recovery-'+name],root))
                receipt['native_scene_recovery'] = proof
            if value.get('native_derived_asset'):
                from GitFlowDerivedAssets import proof_artifacts, verify_asset
                proof = value['native_derived_asset']
                verify_asset(sys.modules[__name__], workspace, proof, candidate, value['source'])
                proof_artifacts(sys.modules[__name__], proof, lambda name: run(['git', 'show', previous + ':derived-asset-' + name], root))
                receipt['native_derived_asset'] = proof
            artifacts['receipt.json'] = encoded(receipt).encode()
            if common(root) != common_dir:
                error = QueueError('The controller Git directory changed before publication.')
                lease.failed(error)
                raise error
            require_push_guard(sys.modules[__name__], root, config, common_dir=common_dir)
            value.update(state='published', main_commit=candidate, receipt=receipt)
            update_state(root, control_dir=control, state='publishing', request=value['id'], candidate=candidate)
            stage = 'publication'
            previous = publish_record(root, remote, lease, previous, reference, value, artifacts,
                                      [candidate + ':refs/heads/main'])
            stage = 'synchronization'
            value['pulls'] = synchronize(root, config, workspace, value)
            value['state'] = 'integrated'
            if isinstance(value.get('diagnostic'), dict):
                value['diagnostic'] = dict(value['diagnostic'], state='resolved')
            stage = 'receipt_publication'
            # The verified published commit already owns these evidence blobs.
            publish_record(root, remote, lease, previous, reference, value, release=True)
            update_state(root, control_dir=control, state='integrated', request=value['id'])
            return value
        except Exception as error:
            detail = type(error).__name__ + ': ' + (str(error) or 'No error details supplied')
            diagnostic = failure_diagnostic(error, stage)
            if diagnostic['cause_code'] == 'repair_disabled' and isinstance(value.get('diagnostic'), dict):
                diagnostic = dict(value['diagnostic'], automatic_repair=False)
            if stage in {'synchronization', 'published_evidence_verification'}:
                diagnostic.update(stage='synchronization', cause_code='synchronization_pending',
                                  cause='The request reports publication, but required receipt/ancestry/pull verification did not complete.',
                                  next_action='Reconcile this original request, published commit, receipt and version; do not publish or assign a second version.')
            if lease.failure:
                diagnostic.update(state='uncertain', cause_code='ownership_uncertain',
                                  cause='Ownership or publication verification is uncertain; the current owner is fenced from further writes.')
            value['diagnostic'] = diagnostic
            evidence_root.mkdir(parents=True, exist_ok=True)
            failure_name = 'failure_' + uuid.uuid4().hex + '.json'
            diagnostic['owner_failure_file'] = failure_name
            durable(evidence_root / failure_name, dict(request=value['id'], state=value['state'], diagnostic=diagnostic, error=detail, utc=utc()))
            # An uncertain write must never be followed by another write from that owner.
            if not lease.failure:
                if value['state'] != 'published':
                    value['state'] = ('validation_failed' if value['state'] == 'validating'
                                      and diagnostic['cause_code'] != 'push_guard_unverified' else 'blocked')
                value['failure'] = diagnostic['cause_code'] + ': ' + diagnostic['cause']
                try:
                    publish_record(root, remote, lease, previous, reference, value)
                except Exception as failure:
                    detail += '; result publication: ' + str(failure)
            if lease.failure:
                diagnostic.update(state='uncertain', cause_code='ownership_uncertain',
                                  cause='Ownership or publication verification is uncertain; the current owner is fenced from further writes.')
            durable(evidence_root / 'diagnostic.json', dict(request=value['id'], source=value['source'], candidate=value.get('candidate'), diagnostic=diagnostic))
            if stage == 'receipt_publication' and lease.closed and lease.failure:
                update_state(root, control_dir=control, state='blocked', request=value['id'], candidate=value['main_commit'],
                             diagnostic=diagnostic, detail=detail)
                unconfirmed = FinalizationUnconfirmed(value, detail)
                unconfirmed.diagnostic = diagnostic
                raise unconfirmed from error
            update_state(root, control_dir=control, state='blocked', request=value['id'], diagnostic=diagnostic, detail=detail)
            failure = QueueError(detail)
            failure.diagnostic = diagnostic
            raise failure from error
        finally:
            if lease.failure:
                durable(control / 'lease_failure.json', dict(owner=lease.owner, held=lease.oid,
                        attempted=lease.attempted_oid, targets=lease.attempted_targets,
                        verification=lease.verification, error=lease.failure, utc=utc()))
            try:
                lease.close()
            except leases.LeaseError as close_error:
                # This exception is raised only after the gate's child containment and
                # native session restoration have unwound. Never revive the old lease.
                verification = lease.verification or {}
                if (lease.closed and (not lease.thread or not lease.thread.is_alive())
                        and lease.last_operation == 'heartbeat' and verification.get('outcome') == 'failed'
                        and verification.get('retryable_read_failure')
                        and value['state'] == 'validating' and value.get('candidate')):
                    clean(workspace)
                    if git(workspace, 'rev-parse', 'HEAD') == value['candidate']:
                        index = Path(git(workspace, 'rev-parse', '--path-format=absolute', '--git-path', 'index'))
                        continuation = dict(schema=SCHEMA, request=value['id'], control=previous,
                                            source=value['source'], candidate=value['candidate'], index=file_digest(index),
                                            configuration=digest(config), failed_owner=lease.owner,
                                            attempted=lease.attempted_oid, verification=verification, utc=utc())
                        durable(control / ('ownership_recovery_' + lease.owner + '.json'), continuation)
                        raise OwnershipRecovery(continuation) from close_error
                raise
            finally:
                leases.ACTIVE.reset(ownership_token)


def inspect_owner(root, remote):
    """One verified shared-ref observation, never a liveness test or takeover decision."""
    observed = utc()
    try:
        identity, value = leases.snapshot(sys.modules[__name__], root, remote)
        if not identity:
            return dict(state='not_configured', summary='No shared GitFlow lease was observed.', observed_utc=observed, process_health='unknown')
        leases.validate(value)
        if remote_ref(root, remote, LOCK) != identity:
            return dict(state='changed_during_read', summary='Shared owner changed during refresh. Refresh again; ownership is unknown.',
                        observed_utc=observed, process_health='unknown')
        state = 'released' if value['state'] == 'released' else 'recorded_owned'
        summary = 'Available — last owner released the lease.' if state == 'released' else (
            'Recorded owner: ' + value['host'] + ' | stage: ' + str(value.get('stage') or 'unknown') +
            ' | request: ' + str(value.get('request') or 'none recorded'))
        return dict(state=state, summary=summary, observed_utc=observed, control_commit=identity,
                    last_recorded_renewal=value['updated_utc'], owner=value['owner'], machine=value['host'],
                    recorded_process_id=value.get('process_id'), request=value.get('request'), stage=value.get('stage'),
                    process_health='unknown', detail='Exact ref/object observed. A PID or audit timestamp does not prove health, progress or expiry.')
    except Exception as error:
        return dict(state='unknown', summary='Shared ownership unavailable: ' + type(error).__name__ + ': ' + str(error),
                    observed_utc=observed, process_health='unknown')


def refresh_consumer(root, config, path, recent=None, *, idle_main=None):
    from GitFlowCheckoutSync import sync
    try:
        sync(sys.modules[__name__], root, config, path, recent, idle_main=idle_main)
    except (QueueError, OSError, ValueError) as error:
        # A failure to store an optional local sync result cannot fence the publisher.
        print('Local main synchronization result unavailable: ' + str(error), file=sys.stderr, flush=True)


def serve(root, expected_configuration=None, consumer_checkout=None):
    """One background owner; narrowly proven heartbeat interruptions retain a continuation."""
    configuration(root)
    common_dir = common(root)
    control = common_dir / 'gameforge_queue'
    with exclusive(control / 'service.lock'):
        config = configuration(root)
        if expected_configuration is not None and digest(config) != expected_configuration:
            raise QueueError('The reviewed publisher configuration changed. Review it again before starting.')
        if (control / 'stop.json').exists():
            update_state(root, state='stopped', detail='A graceful stop is recorded. Explicit operator resume is required.')
            return
        require_push_guard(sys.modules[__name__], root, config)
        recovery = None
        recover_interrupted = os.name == 'nt' and expected_configuration is not None
        integrated = {}
        remote_access_interrupted = False
        if consumer_checkout is not None:
            from GitFlowCheckoutSync import selected_worktree
            if expected_configuration is None:
                raise QueueError('Starting with a local main worktree requires the reviewed configuration identity.')
            consumer_config = config
            consumer_checkout = selected_worktree(sys.modules[__name__], root, consumer_config, consumer_checkout)
            refresh_consumer(root, consumer_config, consumer_checkout)
        while not (control / 'stop.json').exists():
            wake_before_poll = submission_wake(control) if recovery is None else None
            wake_while_idle = False
            observation_remaining = None
            retry_remote_access_early = False
            try:
                if recovery:
                    config = configuration(root)
                    if digest(config) != recovery['configuration']:
                        raise QueueError('Configuration changed during ownership recovery; preserve the candidate.')
                    rows = entries(root, config['remote'], [recovery['request']])
                    if not rows:
                        raise QueueError('Original interrupted request disappeared; recovery refused.')
                    original, = rows
                    if original[2]['state'] == 'integrated':
                        recovery = None
                        remote_access_interrupted = False
                        continue
                    if original[0] != recovery['control']:
                        raise QueueError('Interrupted request changed during recovery; preserve it for review.')
                    workspace = Path(config['workspace_root']) / 'Workspace'
                    index = Path(git(workspace, 'rev-parse', '--path-format=absolute', '--git-path', 'index'))
                    if file_digest(index) != recovery['index'] or git(workspace, 'rev-parse', 'HEAD') != recovery['candidate']:
                        raise QueueError('Candidate/index changed during ownership recovery; originals retained.')
                    result = process_once(root, recovery['control'], recovery['candidate'], integrated=integrated,
                                          recover_interrupted=recover_interrupted, service_common=common_dir)
                else:
                    result = process_once(root, integrated=integrated, observe_idle_main=consumer_checkout is not None,
                                          recover_interrupted=recover_interrupted, service_common=common_dir)
                if result['state'] not in {'integrated', 'idle'}:
                    return
                remote_access_interrupted = False
                if result['state'] == 'integrated':
                    if recovery:
                        durable(control / ('ownership_recovered_' + recovery['failed_owner'] + '.json'),
                                dict(request=recovery['request'], candidate=result.get('main_commit'), state='integrated', utc=utc()))
                        recovery = None
                    if consumer_checkout is not None:
                        refresh_consumer(root, consumer_config, consumer_checkout, result)
                    continue
                if consumer_checkout is not None:
                    refresh_consumer(root, consumer_config, consumer_checkout, idle_main=result.get('observed_main'))
                wake_while_idle = recovery is None
            except OwnershipRecovery as error:
                recovery = error.continuation
                update_state(root, state='waiting_for_owner', request=recovery['request'],
                             detail=str(error) + ' The unchanged remote lease must satisfy its normal monotonic observation interval; no failed-owner writes or model calls.')
            except leases.ClaimUnconfirmed as error:
                update_state(root, state='waiting_for_owner', detail=str(error) +
                             ' Reobserve the remote with a fresh owner and honor any recorded lease window.')
            except leases.Contended as error:
                observation_remaining = error.observation_remaining
                update_state(root, state='waiting_for_owner', detail='Another owner holds the renewable lease; observing with bounded backoff.')
            except LocalUnityProfileUnavailable as error:
                update_state(root, state='waiting_for_local_unity_packages', request=error.request, detail=str(error))
            except FinalizationUnconfirmed as error:
                delivery = error.delivery
                # The blocked state is already recorded. Read back the exact request
                # through the ordinary checkout verifier without reviving this owner.
                if consumer_checkout is not None:
                    refresh_consumer(root, consumer_config, consumer_checkout, delivery)
                return
            except Exception as error:
                cause = error
                while cause is not None and not getattr(cause, 'remote_read', False):
                    cause = cause.__cause__
                if cause is not None:
                    leases.OBSERVED.clear()
                    retry_remote_access_early = not remote_access_interrupted
                    remote_access_interrupted = True
                    update_state(root, state='waiting_for_access', detail=type(error).__name__ + ': ' + str(error))
                else:
                    update_state(root, state='blocked', diagnostic=failure_diagnostic(error, 'processor'), detail=type(error).__name__ + ': ' + str(error))
                    return
            poll_seconds = leases.RECOVERY_BACKOFF if recovery else 60
            if retry_remote_access_early and recovery is None:
                poll_seconds = FIRST_REMOTE_READ_RETRY_SECONDS
            if observation_remaining is not None:
                poll_seconds = min(poll_seconds, math.ceil(observation_remaining))
            for _ in range(poll_seconds):
                if (control / 'stop.json').exists():
                    break
                if wake_while_idle:
                    wake = submission_wake(control)
                    if wake is not None and wake != wake_before_poll:
                        break
                time.sleep(1)
        update_state(root, state='stopped', detail='Graceful stop completed between requests.')


def resume_service(root, expected_configuration=None):
    """Remove only a proven stopped-owner request; never clear a live service lock."""
    configuration(root)
    control = common(root) / 'gameforge_queue'
    with exclusive(control / 'service.lock'), exclusive(control / 'processor.lock'):
        config = configuration(root)
        if expected_configuration is not None and digest(config) != expected_configuration:
            raise QueueError('The reviewed publisher configuration changed. The existing stop marker is preserved.')
        require_push_guard(sys.modules[__name__], root, config)
        path = plain(control / 'stop.json')
        if path.exists():
            if read_json(path).get('schema') != SCHEMA:
                raise QueueError('Unknown stop marker; preserve it for operator review.')
            path.unlink()
    return {'state': 'ready_to_start', 'detail': 'Preserved configuration and workspace. Blocked requests still require exact continuation.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', required=True)
    parser.add_argument('--remote', default='origin')
    subcommands = parser.add_subparsers(dest='command', required=True)
    submission = subcommands.add_parser('submit')
    submission.add_argument('--title', required=True)
    submission.add_argument('--summary', required=True)
    submission.add_argument('--size', choices=['patch', 'minor', 'major'], required=True)
    submission.add_argument('--dependency', action='append', default=[])
    submission.add_argument('--scope', action='append')
    submission.add_argument('--committed-only', action='store_true')
    capture = subcommands.add_parser('queue-local-changes')
    capture.add_argument('--scope', action='append', required=True)
    capture.add_argument('--title', default='Saved Unity project changes')
    capture.add_argument('--summary', default='Capture the saved first-party changes in the configured task scope.')
    capture.add_argument('--size', choices=['patch', 'minor', 'major'], default='patch')
    capture.add_argument('--snapshot-only', action='store_true')
    preview = subcommands.add_parser('preview-local-changes')
    preview.add_argument('--scope', action='append', required=True)
    setup = subcommands.add_parser('configure')
    setup.add_argument('--workspace-root', required=True)
    setup.add_argument('--policy', required=True)
    setup.add_argument('--policy-sha256')
    setup.add_argument('--operator', action='store_true', required=True)
    unity_setup = subcommands.add_parser('configure-unity', help='Set up the required native Unity policy without starting the publisher.')
    unity_setup.add_argument('--workspace-root', required=True)
    unity_setup.add_argument('--unity', required=True)
    unity_setup.add_argument('--operator', action='store_true', required=True)
    unity_setup.add_argument('--test-filter', default='')
    unity_setup.add_argument('--joined-native-validation', action='store_true',
                             help='Use the single-launch route with a matching GitFlow package and reviewed Windows service.')
    unity_setup.add_argument('--require-push-guard', action='store_true',
                             help='Require verified local main protection before starting or publishing.')
    unity_setup.add_argument('--enable-repair', action='store_true')
    unity_setup.add_argument('--codex-executable', default='')
    unity_setup.add_argument('--follow-codex-desktop', action='store_true',
                             help='Recover a missing selected Microsoft Store Codex executable from matching local registration.')
    unity_setup.add_argument('--model', default='')
    unity_setup.add_argument('--effort', default='')
    push_guard = subcommands.add_parser('install-push-guard', help='Install the local GitFlow pre-push guard and preserve any existing hook.')
    push_guard.add_argument('--operator', action='store_true', required=True)
    push_guard.add_argument('--expected-configuration', required=True)
    processing = subcommands.add_parser('process')
    processing.add_argument('--operator', action='store_true', required=True)
    processing.add_argument('--expected-request')
    processing.add_argument('--expected-candidate')
    processing.add_argument('--prefer-control', help='Process this exact waiting request control commit once, as a stopped operator.')
    processing.add_argument('--expected-configuration', help='Required with --prefer-control.')
    observation = subcommands.add_parser('inspect')
    observation.add_argument('--offset', type=int, default=0)
    observation.add_argument('--limit', type=int, default=16)
    defaults = subcommands.add_parser('publisher-settings')
    defaults.add_argument('--unity', default='')
    subcommands.add_parser('storage')
    checkout = subcommands.add_parser('sync-checkout', help='Fast-forward a separate local main worktree to an exact integrated delivery.')
    checkout.add_argument('--operator', action='store_true', required=True)
    checkout.add_argument('--worktree', required=True)
    checkout.add_argument('--expected-configuration', required=True)
    checkout.add_argument('--acknowledge-preservation', help='Archive an explicitly reviewed local sync journal by exact identity.')
    for name in ('serve', 'request-stop', 'resume-service'):
        command = subcommands.add_parser(name)
        command.add_argument('--operator', action='store_true', required=True)
        if name in ('serve', 'resume-service'):
            command.add_argument('--expected-configuration')
        if name == 'serve':
            command.add_argument('--sync-checkout', help='Keep this exact separate local main worktree updated after integrated deliveries.')
    for name in ('install-windows-publisher-task', 'windows-task-run'):
        command = subcommands.add_parser(name)
        command.add_argument('--operator', action='store_true', required=True)
        command.add_argument('--expected-configuration', required=True)
        command.add_argument('--sync-checkout')
        if name == 'install-windows-publisher-task':
            command.add_argument('--start', action='store_true', help='Dispatch the task after verifying its registration.')
    upgrade = subcommands.add_parser('upgrade-runner')
    upgrade.add_argument('--operator', action='store_true', required=True)
    upgrade.add_argument('--expected-configuration', required=True)
    scope = subcommands.add_parser('set-repair-conflict-paths')
    scope.add_argument('--operator', action='store_true', required=True)
    scope.add_argument('--expected-configuration', required=True)
    scope.add_argument('--path', action='append', default=[])
    model = subcommands.add_parser('set-repair-model')
    model.add_argument('--operator', action='store_true', required=True)
    model.add_argument('--expected-configuration', required=True)
    model.add_argument('--model', required=True)
    model.add_argument('--effort', required=True)
    model.add_argument('--codex-executable', help='Explicitly select an installed Codex executable.')
    model.add_argument('--enable-repair', action='store_true', help='Explicitly authorize the existing bounded source-repair policy.')
    codex_selection = model.add_mutually_exclusive_group()
    codex_selection.add_argument('--follow-codex-desktop', action='store_true', default=None,
                                 help='Follow updates to the configured Microsoft Store Codex package.')
    codex_selection.add_argument('--pin-codex-executable', dest='follow_codex_desktop', action='store_false',
                                 help='Require the configured exact executable path.')
    joined = subcommands.add_parser('set-joined-native-validation')
    joined.add_argument('--operator', action='store_true', required=True)
    joined.add_argument('--expected-configuration', required=True)
    joined.add_argument('--mode', choices=['enabled', 'disabled'], required=True)
    documentation = subcommands.add_parser('set-documentation-checks')
    documentation.add_argument('--operator', action='store_true', required=True)
    documentation.add_argument('--expected-configuration', required=True)
    documentation.add_argument('--check', action='append', default=[])
    local_packages = subcommands.add_parser('set-local-unity-packages')
    local_packages.add_argument('--operator', action='store_true', required=True)
    local_packages.add_argument('--expected-configuration', required=True)
    profile_action = local_packages.add_mutually_exclusive_group(required=True)
    profile_action.add_argument('--profile')
    profile_action.add_argument('--clear', action='store_true')
    local_packages.add_argument('--profile-sha256')
    arguments = parser.parse_args()
    root = plain(arguments.repository)
    from GitFlowDeployment import forward
    if forward(sys.modules[__name__], root, arguments.command):
        return
    if arguments.command == 'submit':
        result = submit(root, arguments.remote, arguments.title, arguments.size, arguments.summary, arguments.dependency,
                        scopes=arguments.scope, committed_only=arguments.committed_only)
    elif arguments.command == 'queue-local-changes':
        result = queue_local_changes(root, arguments.remote, arguments.scope, arguments.title, arguments.size, arguments.summary,
                                     snapshot_only=arguments.snapshot_only)
    elif arguments.command == 'preview-local-changes':
        from GitFlowCapture import inventory
        result = dict(state='preview', **inventory(sys.modules[__name__], root, arguments.scope))
    elif arguments.command == 'configure':
        result = configure(root, arguments.remote, arguments.workspace_root, reviewed_policy(arguments.policy, arguments.policy_sha256))
        result = dict(result, configuration_identity=digest(result))
    elif arguments.command == 'configure-unity':
        from GitFlowPublisher import unity_policy
        repair = dict(enabled=arguments.enable_repair, window_seconds=10800,
                      executable=arguments.codex_executable, model=arguments.model, effort=arguments.effort)
        if arguments.follow_codex_desktop:
            repair['follow_codex_desktop'] = True
        policy = unity_policy(sys.modules[__name__], root, arguments.unity, arguments.test_filter, repair)
        if arguments.joined_native_validation:
            policy['joined_native_validation'] = True
        result = configure(root, arguments.remote, arguments.workspace_root, policy,
                           push_guard_required=arguments.require_push_guard)
        result = dict(result, configuration_identity=digest(result))
    elif arguments.command == 'publisher-settings':
        from GitFlowPublisher import settings
        result = settings(sys.modules[__name__], root, arguments.remote, arguments.unity)
    elif arguments.command == 'install-push-guard':
        from GitFlowPushGuard import install
        result = install(sys.modules[__name__], root, arguments.expected_configuration)
    elif arguments.command == 'process':
        if arguments.prefer_control is not None:
            if arguments.expected_configuration is None:
                raise QueueError('--prefer-control requires --expected-configuration.')
            result = process_priority(root, arguments.prefer_control, arguments.expected_configuration,
                                      arguments.expected_request, arguments.expected_candidate)
        else:
            if arguments.expected_configuration is not None:
                raise QueueError('Use --expected-configuration with --prefer-control.')
            result = process_once(root, arguments.expected_request, arguments.expected_candidate)
    elif arguments.command == 'serve':
        serve(root, arguments.expected_configuration, arguments.sync_checkout)
        return
    elif arguments.command == 'install-windows-publisher-task':
        from GitFlowWindowsTask import install
        result = install(sys.modules[__name__], root, arguments.remote, arguments.expected_configuration,
                         arguments.sync_checkout, arguments.start)
    elif arguments.command == 'windows-task-run':
        from GitFlowWindowsTask import run
        run(sys.modules[__name__], root, arguments.remote, arguments.expected_configuration, arguments.sync_checkout)
        return
    elif arguments.command == 'sync-checkout':
        from GitFlowCheckoutSync import sync
        config = configuration(root)
        if digest(config) != arguments.expected_configuration:
            raise QueueError('The reviewed publisher configuration changed. Review it again before synchronization.')
        result = sync(sys.modules[__name__], root, config, arguments.worktree,
                      acknowledge=arguments.acknowledge_preservation)
        if result['state'] == 'blocked':
            print(encoded({'state': 'blocked', 'detail': 'See gameforge_queue/checkout_sync.json in the common Git directory.'}))
            sys.exit(1)
    elif arguments.command == 'request-stop':
        configuration(root)
        durable(common(root) / 'gameforge_queue/stop.json', dict(schema=SCHEMA, requested_utc=utc()))
        result = {'state': 'stop_requested', 'detail': 'The current owned request finishes before shutdown. This is not stopped-owner proof.'}
    elif arguments.command == 'resume-service':
        result = resume_service(root, arguments.expected_configuration)
    elif arguments.command == 'set-repair-model':
        result = set_repair_model(root, arguments.expected_configuration, arguments.model, arguments.effort,
                                  arguments.codex_executable, arguments.enable_repair, arguments.follow_codex_desktop)
    elif arguments.command == 'set-joined-native-validation':
        result = set_joined_native_validation(root, arguments.expected_configuration, arguments.mode == 'enabled')
    elif arguments.command == 'set-documentation-checks':
        result = set_documentation_checks(root, arguments.expected_configuration, arguments.check)
    elif arguments.command == 'set-local-unity-packages':
        if arguments.clear and arguments.profile_sha256:
            raise QueueError('Clear does not accept a profile hash.')
        selection = None if arguments.clear else dict(profile=arguments.profile, sha256=arguments.profile_sha256)
        result = set_local_unity_packages(root, arguments.expected_configuration, selection)
    elif arguments.command == 'upgrade-runner':
        result = upgrade_runner(root, arguments.expected_configuration)
    elif arguments.command == 'set-repair-conflict-paths':
        result = set_repair_conflict_paths(root, arguments.expected_configuration, arguments.path)
    elif arguments.command == 'storage':
        config = configuration(root)
        result = inspect_storage([config['workspace_root'], common(root)])
    else:
        from GitFlowObserve import observe
        result = observe(sys.modules[__name__], root, arguments.remote, arguments.offset, arguments.limit)
    print(encoded(result))


if __name__ == '__main__':
    try:
        main()
    except (QueueError, leases.LeaseError, OSError, ValueError) as failure:
        print(encoded({'state': 'blocked', 'diagnostic': failure_diagnostic(failure, 'command'),
                       'error': 'Operation blocked. Raw diagnostics are withheld; inspect the owning retained evidence.'}))
        sys.exit(1)
