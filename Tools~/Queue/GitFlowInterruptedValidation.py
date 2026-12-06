# IMPORTANT: This script must comply with GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsTechnicalTechnique.md
# and folder placement rules in GeurtsGameForgeCommandments/GeurtsTechniques/GeurtsFolderStructureTechnique.md.
"""Checkpoint and resume an exact Windows validation after its owning process exits."""
from pathlib import Path
import re
import uuid

from GitFlowSession import Snapshot, validate


def workspace_identity(q, workspace):
    index, merge, head = q.git(workspace, 'rev-parse', '--path-format=absolute', '--git-path',
                               'index', '--git-path', 'MERGE_HEAD', 'HEAD').splitlines()
    if q.plain(merge).exists():
        raise q.QueueError('Interrupted validation has an unresolved merge. Preserve the workspace.')
    return head, q.file_digest(q.plain(index))


class Checkpoint:
    def __init__(self, q, control):
        self.q = q
        self.path = q.plain(control / 'validation-interruption.json')
        self.value = None

    def arm(self, config, control_commit, request, attempt, workspace, owner):
        head, index = workspace_identity(self.q, workspace)
        if head != request['candidate'] or head != attempt['candidate']:
            raise self.q.QueueError('The exact candidate changed before writing the interruption checkpoint.')
        self.value = dict(schema=1, control=control_commit, request=request['id'], source=request['source'],
                          candidate=head, index=index, base_main=attempt['base_main'], version=attempt['version'],
                          configuration=self.q.digest(config), owner=owner, written_utc=self.q.utc())
        self.q.durable(self.path, self.value)

    def gate(self, folder, names):
        self.value.update(gate=folder.name, session_outputs=names)
        self.q.durable(self.path, self.value)

    def disarm(self):
        self.path.unlink(missing_ok=True)
        self.value = None

    def select(self, config, control_commit, request):
        if request['state'] != 'validating' or not self.path.is_file():
            return None
        record = self.q.read_json(self.path)
        if not isinstance(record, dict) or record.get('schema') != 1:
            return None
        attempts = request.get('attempts', [])
        if not attempts or attempts[-1].get('finished_utc'):
            return None
        exact = dict(control=control_commit, request=request['id'], source=request['source'],
                     candidate=request['candidate'], version=request['version'], base_main=attempts[-1]['base_main'],
                     configuration=self.q.digest(config))
        return record if all(record.get(key) == value for key, value in exact.items()) else None


def restore(q, record, workspace, evidence_root, lease):
    """Under a fresh lease restore only the interrupted gate's declared outputs."""
    head, index = workspace_identity(q, workspace)
    if (head, index) != (record['candidate'], record['index']):
        raise q.QueueError('Interrupted validation HEAD or index changed; all original work was preserved.')
    folder = None
    names = record.get('session_outputs', [])
    validate(q, names)
    if 'gate' in record:
        if not re.fullmatch(r'[a-zA-Z0-9_.-]+_[0-9a-f]{32}', record['gate']):
            raise q.QueueError('Interrupted validation gate identity is malformed.')
        folder = q.plain(evidence_root / record['gate'])
        invocation = q.read_json(folder / 'invocation.json')
        if invocation['candidate'] != head or not folder.name.endswith('_' + invocation['run']):
            raise q.QueueError('Interrupted gate invocation differs from the candidate.')
        if (folder / 'failure.json').exists():
            raise q.QueueError('Interrupted gate recorded a validation failure; explicit continuation is required.')
    status = q.git(workspace, 'status', '--porcelain', '-z', '--untracked-files=all').split('\0')
    if any(item and (not item.startswith(' M ') or item[3:] not in names) for item in status):
        raise q.QueueError('Interrupted gate left changes outside its declared outputs; the workspace was preserved.')
    recovered = q.plain(evidence_root / ('interrupted_' + uuid.uuid4().hex))
    recovered.mkdir(parents=True)
    q.durable(recovered / 'checkpoint.json', dict(record, replacement_owner=lease.owner))
    if any(status):
        if folder is None:
            raise q.QueueError('Interrupted native changes have no bound session evidence.')
        snapshot = Snapshot.reopen(q, workspace, folder, names, head, index)
        snapshot.folder = recovered
        lease.guard()
        snapshot.restore(retain_failed_outputs=True)
    if q.clean(workspace, return_head=True) != head:
        raise q.QueueError('Interrupted validation could not restore the exact candidate.')
    q.durable(recovered / 'recovery.json', dict(candidate=head, state='restored_for_new_validation'))
