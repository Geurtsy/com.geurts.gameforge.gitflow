"""Resolve declared Unity scalar outputs from compiled source under publisher ownership."""
import json
from pathlib import PurePosixPath
import re
import subprocess
import uuid

from GitFlowLocalUnityPackages import inputs
from GitFlowSession import Snapshot


MANIFEST = 'ProjectSettings/GitFlowDerivedIntegerAssets.json'
IDENTIFIER = re.compile(r'[A-Za-z_][A-Za-z_0-9]*\Z')
INTEGER = re.compile(rb'-?(?:0|[1-9][0-9]{0,9})\Z')
KEYS = {'asset', 'array', 'key', 'keyValue', 'field', 'assembly', 'constantType', 'constantField', 'minimum', 'maximum'}
HELPER = r'''
#if UNITY_EDITOR
using System;
using System.IO;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEngine;

namespace Geurts.GameForge.GitFlow.NativeRecovery
{
    public static class DerivedIntegerAsset
    {
        [Serializable]
        private sealed class Request
        {
            public string asset = "", array = "", key = "", field = "", assembly = "";
            public string constantType = "", constantField = "", token = "", result = "";
            public int keyValue = 0, minimum = 0, maximum = 0, original = 0;
        }

        [Serializable]
        private sealed class Result
        {
            public string token = "";
            public int value;
        }

        public static void Save()
        {
            try
            {
                var arguments = Environment.GetCommandLineArgs();
                int index = Array.IndexOf(arguments, "-gitFlowDerivedAssetRequest");
                if (!Application.isBatchMode || index < 0 || index + 1 >= arguments.Length)
                    throw new InvalidOperationException("Expected an owner-supplied batch recovery request.");
                var request = new Request();
                EditorJsonUtility.FromJsonOverwrite(File.ReadAllText(arguments[index + 1]), request);
                var assembly = AppDomain.CurrentDomain.GetAssemblies().Single(candidate => candidate.GetName().Name == request.assembly);
                var type = assembly.GetType(request.constantType, throwOnError: true);
                var field = type.GetField(request.constantField, BindingFlags.DeclaredOnly | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
                if (field == null || !field.IsLiteral || field.FieldType != typeof(int) || field.GetRawConstantValue() is not int value ||
                    value < request.minimum || value > request.maximum)
                    throw new InvalidOperationException("The registered field is not an in-range compiled integer constant.");

                var asset = AssetDatabase.LoadMainAssetAtPath(request.asset) as ScriptableObject;
                if (asset == null)
                    throw new InvalidOperationException("The registered asset is not a loadable ScriptableObject.");
                var view = new SerializedObject(asset);
                var property = Find(view, request);
                if (property.intValue != request.original)
                    throw new InvalidOperationException("The registered scalar differs from its reviewed baseline.");
                if (value != request.original)
                {
                    property.intValue = value;
                    if (!view.ApplyModifiedPropertiesWithoutUndo())
                        throw new InvalidOperationException("Unity refused to apply the compiled value.");
                    AssetDatabase.SaveAssetIfDirty(asset);
                }
                AssetDatabase.ImportAsset(request.asset, ImportAssetOptions.ForceSynchronousImport | ImportAssetOptions.ForceUpdate);
                var reopened = AssetDatabase.LoadMainAssetAtPath(request.asset) as ScriptableObject;
                if (reopened == null || Find(new SerializedObject(reopened), request).intValue != value)
                    throw new InvalidOperationException("The saved scalar did not survive reimport.");
                File.WriteAllText(request.result, JsonUtility.ToJson(new Result { token = request.token, value = value }));
                EditorApplication.Exit(0);
            }
            catch (Exception error)
            {
                Debug.LogException(error);
                EditorApplication.Exit(1);
            }
        }

        private static SerializedProperty Find(SerializedObject view, Request request)
        {
            var array = view.FindProperty(request.array);
            if (array == null || !array.isArray || array.propertyType == SerializedPropertyType.String)
                throw new InvalidOperationException("The registered serialized array is missing.");
            SerializedProperty found = null;
            for (int index = 0; index < array.arraySize; index++)
            {
                var row = array.GetArrayElementAtIndex(index);
                var key = row.FindPropertyRelative(request.key);
                if (key == null || key.propertyType != SerializedPropertyType.Integer || key.intValue != request.keyValue)
                    continue;
                if (found != null)
                    throw new InvalidOperationException("The registered serialized key was ambiguous.");
                found = row.FindPropertyRelative(request.field);
                if (found == null || found.propertyType != SerializedPropertyType.Integer)
                    throw new InvalidOperationException("The registered field is not a serialized integer.");
            }
            return found ?? throw new InvalidOperationException("The registered serialized key was not found.");
        }
    }
}
#endif
'''


def valid_binding(binding):
    if not isinstance(binding, dict) or set(binding) != KEYS:
        return False
    asset = binding['asset']
    if not isinstance(asset, str) or not re.fullmatch(r'Assets/_Project/[A-Za-z_0-9 /.-]+\.asset', asset) or len(asset) > 200:
        return False
    parts = asset.split('/')
    if any(part in {'', '.', '..'} or part != part.strip() or part.endswith('.') for part in parts):
        return False
    if {part.casefold() for part in parts} & {'vendor', 'plugins', 'thirdparty', '_thirdparty', '_generated'}:
        return False
    identifiers = (binding[name] for name in ('array', 'key', 'field', 'constantField'))
    if not all(isinstance(value, str) and IDENTIFIER.fullmatch(value) for value in identifiers):
        return False
    assembly, constant_type = binding['assembly'], binding['constantType']
    if not isinstance(assembly, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9.-]*', assembly):
        return False
    if not isinstance(constant_type, str) or not all(IDENTIFIER.fullmatch(part) for part in constant_type.split('.')):
        return False
    key, lower, upper = (binding[name] for name in ('keyValue', 'minimum', 'maximum'))
    return (all(type(value) is int for value in (key, lower, upper))
            and all(-(2 ** 31) <= value < 2 ** 31 for value in (key, lower, upper))
            and lower <= upper and binding['key'] != binding['field'])


def registered_bindings(q, workspace, base, prefix):
    """Use only the registration already present at the verified published base."""
    relative = prefix + MANIFEST
    row = q.git(workspace, 'ls-tree', base, '--', relative)
    if not row:
        return {}
    tracked = re.fullmatch(r'100644 blob ([0-9a-f]{40})\t' + re.escape(relative), row)
    if not tracked:
        raise q.QueueError('The native derived asset registry must be an ordinary tracked file.')
    original = q.run(['git', 'show', base + ':' + relative], workspace)
    selected = q.plain(workspace / relative)
    if (not selected.is_file() or selected.read_bytes().replace(b'\r\n', b'\n') != original
            or q.git(workspace, 'rev-parse', ':' + relative) != tracked[1]):
        raise q.QueueError('The published native derived asset registry changed in the candidate.')
    try:
        record = json.loads(original)
    except (ValueError, UnicodeError) as error:
        raise q.QueueError('The published native derived asset registry is malformed.') from error
    if not isinstance(record, dict) or set(record) != {'schema', 'assets'} or type(record['schema']) is not int or record['schema'] != 1:
        raise q.QueueError('Unsupported native derived asset registry schema.')
    assets = record['assets']
    if not isinstance(assets, list) or not 1 <= len(assets) <= 16 or not all(valid_binding(binding) for binding in assets):
        raise q.QueueError('The native derived asset registry requires valid first-party scalar bindings.')
    if len({binding['asset'].casefold() for binding in assets}) != len(assets):
        raise q.QueueError('The native derived asset registry contains duplicate assets.')
    return {binding['asset']: binding for binding in assets}


def one_integer_line(blobs, binding):
    """Require identical serialization except one registered field on the same keyed row."""
    base, ours, theirs = (blob.splitlines(keepends=True) for blob in blobs)
    if not base or not (len(base) == len(ours) == len(theirs)) or not all(blob.startswith(b'%YAML 1.1\n') for blob in blobs):
        return None
    different = [index for index, sides in enumerate(zip(base, ours, theirs)) if len(set(sides)) != 1]
    if len(different) != 1:
        return None
    index, = different
    field = b'    ' + binding['field'].encode() + b': '
    numbers = []
    for lines in (base, ours, theirs):
        line = lines[index]
        if not line.startswith(field) or not line.endswith(b'\n') or not INTEGER.fullmatch(line[len(field):-1]):
            return None
        numbers.append(int(line[len(field):-1]))
    if not all(binding['minimum'] <= number <= binding['maximum'] for number in numbers):
        return None
    array = b'  ' + binding['array'].encode() + b':\n'
    key = b'  - ' + binding['key'].encode() + b': ' + str(binding['keyValue']).encode() + b'\n'
    row = next((item for item in range(index - 1, -1, -1) if not ours[item].startswith(b'    ')), None)
    if row is None or ours[row] != key:
        return None
    header = next((item for item in range(row - 1, -1, -1)
                   if not ours[item].startswith((b'    ', b'  - '))), None)
    if header is None or ours[header] != array:
        return None
    before = b''.join(ours[:index]) + field
    after = b'\n' + b''.join(ours[index + 1:])
    return before, after, numbers[1]


def merge_plan(q, workspace, source, policy):
    """Return one verified asset conflict and leave every original working/index byte in place."""
    rows = q.run(['git', 'ls-files', '-u', '-z'], workspace).split(b'\0')[:-1]
    conflicts = {}
    for row in rows:
        info, name = row.split(b'\t', 1)
        conflicts.setdefault(name.decode(), []).append(info.split())
    declared = []
    bindings = {}
    base = None
    for relative, stages in conflicts.items():
        parts = PurePosixPath(relative).parts
        if parts.count('Assets') != 1 or not relative.endswith('.asset'):
            continue
        start = parts.index('Assets')
        asset = '/'.join(parts[start:])
        if not asset.startswith('Assets/_Project/'):
            continue
        prefix = '/'.join(parts[:start]) + '/' if start else ''
        if '../' in prefix or '\n' in prefix or '\\' in prefix or prefix.startswith('/'):
            continue
        if prefix not in bindings:
            if base is None:
                base = q.git(workspace, 'rev-parse', 'HEAD')
            bindings[prefix] = registered_bindings(q, workspace, base, prefix)
        binding = bindings[prefix].get(asset)
        if binding is not None:
            declared.append((relative, prefix, base, binding, stages))
    if not declared:
        return None
    if len(declared) != 1:
        raise q.QueueError('Native recovery currently requires one declared derived asset conflict.')
    relative, prefix, base, binding, stages = declared[0]
    from GitFlowRepairWorkspace import is_protected
    if is_protected(relative, policy) or q.git(workspace, 'rev-parse', 'MERGE_HEAD') != source:
        raise q.QueueError('The declared native asset is protected or the source changed.')
    if (len(stages) != 3 or any(len(row) != 3 or row[0] != b'100644' or row[2] != str(index).encode()
                               for index, row in enumerate(stages, 1))):
        raise q.QueueError('The declared native asset requires three ordinary merge stages.')
    hashes = [row[1].decode() for row in stages]
    blobs = [q.run(['git', 'cat-file', 'blob', identity], workspace) for identity in hashes]
    expected = one_integer_line(blobs, binding)
    if expected is None:
        raise q.QueueError('The declared native asset conflict includes changes outside its registered scalar.')
    # The existing typed script identity is part of the preserved original byte layout.
    return dict(relative=relative, prefix=prefix, main=base, source=source, binding=binding, stages=hashes,
                original=q.plain(workspace / relative).read_bytes(), expected=expected, baseline=blobs[1],
                conflicts=sorted(conflicts))


def editor_for(q, project, policy):
    commands = [policy.get('native_version_command', []), *[check['command'] for check in policy['checks']]]
    editors = {command[command.index('--unity') + 1] for command in commands if '--unity' in command}
    version = q.plain(project / 'ProjectSettings/ProjectVersion.txt')
    if not version.is_file() or len(editors) != 1:
        raise q.QueueError('Native derived asset recovery requires one configured Unity project and Editor.')
    editor = q.plain(editors.pop())
    declared = re.search(r'^m_EditorVersion: (\S+)\s*$', version.read_text(), re.M)
    if not declared or editor.parent.parent.name != declared[1] or not editor.is_file():
        raise q.QueueError('The configured Editor does not match the derived asset project revision.')
    package_command = next((command for command in commands if 'compile-project' in command), [])
    return editor, declared[1], package_command


def save(q, workspace, plan, policy, evidence_root, lease, maximum_seconds=900):
    """Use the owner Editor only after all non-derived merge conflicts have cleared."""
    if maximum_seconds <= 0:
        raise q.QueueError('The original repair window expired before native derived asset authoring.')
    relative, binding = plan['relative'], plan['binding']
    current = merge_plan(q, workspace, plan['source'], policy)
    if current != dict(plan, conflicts=[relative]):
        raise q.QueueError('The original native asset stages changed or other conflicts remain.')
    project = q.plain(workspace / plan['prefix'])
    path = q.plain(workspace / relative)
    editor, version, package_command = editor_for(q, project, policy)
    helper = q.plain(project / 'Assets/GitFlowQueueDerivedIntegerAsset.cs')
    meta = helper.with_suffix('.cs.meta')
    if helper.exists() or meta.exists():
        raise q.QueueError('The native derived asset helper path is occupied.')
    lease.guard()
    folder = q.plain(evidence_root / ('derived_asset_' + uuid.uuid4().hex))
    folder.mkdir(parents=True)
    before, after, original_number = plan['expected']
    output = folder / 'native-result.json'
    request = dict(binding, token=uuid.uuid4().hex, original=original_number, result=str(output),
                   source=plan['source'], main=plan['main'], stages=plan['stages'])
    request_path = folder / 'native-request.json'
    q.durable(request_path, request)
    (folder / 'original-conflict.asset').write_bytes(plan['original'])
    log = folder / 'Unity.log'
    session_paths = sorted({name for check in policy['checks'] for name in check.get('session_outputs', [])})
    session = Snapshot(q, workspace, folder, session_paths)
    created = False
    saved = False
    stable = False
    try:
        path.write_bytes(plan['baseline'])
        with helper.open('xb') as stream:
            created = True
            stream.write(HELPER.encode())
        arguments = [str(editor), '-batchmode', '-nographics', '-nosound', '-disable-audio', '-projectPath', str(project),
                     '-logFile', str(log), '-executeMethod', 'Geurts.GameForge.GitFlow.NativeRecovery.DerivedIntegerAsset.Save',
                     '-gitFlowDerivedAssetRequest', str(request_path)]
        package_folder = folder / 'package-session'
        package_folder.mkdir()
        with inputs(q, workspace, package_folder, policy, package_command) as verify_resolution:
            with (folder / 'process.log').open('xb') as process_log:
                result = q.process_run(arguments, cwd=project, stdout=process_log, stderr=process_log,
                                       timeout=maximum_seconds, cancelled=lease.stop, **q.console_options())
            if result.returncode == 0:
                verify_resolution()
        if result.returncode or not output.is_file() or not log.is_file():
            raise q.QueueError('The owner Unity Editor could not prove the derived asset save; see ' + str(log))
        record = q.read_json(output)
        number = record.get('value')
        if (record.get('token') != request['token'] or type(number) is not int
                or not binding['minimum'] <= number <= binding['maximum']
                or path.read_bytes() != before + str(number).encode() + after):
            raise q.QueueError('The native save changed bytes outside the registered scalar or returned invalid proof.')
        saved = True
    except (OSError, subprocess.TimeoutExpired) as error:
        raise q.QueueError('Native derived asset authoring did not complete; see ' + str(folder)) from error
    finally:
        try:
            if created:
                helper.unlink(missing_ok=True)
                meta.unlink(missing_ok=True)
            session.restore()
            stable = set(q.git(workspace, 'diff', '--name-only').splitlines()) == {relative} and not q.git(
                workspace, 'ls-files', '--others', '--exclude-standard')
        finally:
            if not (saved and stable) and session.index.read_bytes() == session.index_before and q.git(
                    workspace, 'rev-parse', 'HEAD') == session.head and path.is_file():
                (folder / 'native-failed.asset').write_bytes(path.read_bytes())
                path.write_bytes(plan['original'])
    if not stable:
        raise q.QueueError('The owner Editor changed other worktree files; preserve the native artifacts.')
    lease.guard()
    q.git(workspace, 'add', '--', relative)
    if q.git(workspace, 'ls-files', '--unmerged'):
        raise q.QueueError('Another merge stage remains unresolved after native asset authoring.')
    version_outputs = sorted({policy['version_file'], *policy.get('native_version_outputs', [])})
    proof = dict(protocol=1, path=relative, main=plan['main'], source=plan['source'], stages=plan['stages'],
                 unity=version, value=number, asset=q.digest(path.read_bytes()),
                 request=q.file_digest(request_path), result=q.file_digest(output),
                 native_log_sha256=q.file_digest(log), authoring_tree=q.git(workspace, 'write-tree'),
                 version_outputs=version_outputs)
    return proof, folder


def proof_artifacts(q, proof, read):
    artifacts = {}
    for key in ('request', 'result'):
        name = 'native-' + key + '.json'
        content = read(name)
        if q.digest(content) != proof[key]:
            raise q.QueueError('Native derived asset proof bytes changed.')
        artifacts['derived-asset-' + name] = content
    request, result = (json.loads(artifacts['derived-asset-native-' + key + '.json']) for key in ('request', 'result'))
    binding = {key: request.get(key) for key in KEYS}
    if (not valid_binding(binding) or not proof['path'].endswith(binding['asset'])
            or any(request.get(key) != proof[key] for key in ('main', 'source', 'stages'))
            or not request.get('token') or result.get('token') != request['token']
            or type(result.get('value')) is not int or result['value'] != proof['value']
            or not binding['minimum'] <= result['value'] <= binding['maximum']):
        raise q.QueueError('Native derived asset proof does not bind the exact request and saved result.')
    return artifacts


def verify_authoring_tree(q, workspace, candidate, main, tree, version_outputs):
    """Native results that depend on compiled source must retain their exact authoring tree."""
    if (not all(isinstance(value, str) and re.fullmatch(r'[0-9a-f]{40}', value) for value in (main, tree))
            or not isinstance(version_outputs, list) or not all(isinstance(name, str) for name in version_outputs)
            or not q.ancestor(workspace, main, candidate)):
        raise q.QueueError('The native authoring proof does not bind the candidate ancestry.')
    known_trees = q.git(workspace, 'log', '--format=%T', main + '..' + candidate).splitlines()
    if tree not in known_trees:
        raise q.QueueError('The Unity-authored source tree is missing from the candidate history.')
    changed = q.run(['git', 'diff', '--name-only', '--no-renames', '-z', tree, candidate, '--'], workspace)
    if set(changed.decode().split('\0')[:-1]) - set(version_outputs):
        raise q.QueueError('Compiled inputs changed after native authoring.')


def verify_asset(q, workspace, proof, candidate, source):
    """Recheck the delivered blob after the independent gates and during receipt recovery."""
    path = proof.get('path')
    if (proof.get('protocol') != 1 or proof.get('source') != source
            or not isinstance(path, str) or not path.endswith('.asset') or not q.ancestor(workspace, source, candidate)):
        raise q.QueueError('The native derived asset proof does not bind the candidate ancestry.')
    verify_authoring_tree(q, workspace, candidate, proof.get('main'), proof.get('authoring_tree'), proof.get('version_outputs'))
    if path in proof['version_outputs']:
        raise q.QueueError('The native derived asset cannot be an allowed version output.')
    asset = q.run(['git', 'show', candidate + ':' + path], workspace)
    if q.digest(asset) != proof.get('asset'):
        raise q.QueueError('The committed derived asset differs from the licensed native save.')
