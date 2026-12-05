"""Resolve proven Unity scene reference changes through native serialization."""
import json
from pathlib import Path
import re
import subprocess
import uuid

from GitFlowLocalUnityPackages import inputs
from GitFlowSession import Snapshot

REFERENCE = re.compile(rb'  (?P<field>[A-Za-z_][A-Za-z_0-9]*): \{fileID: (?P<fileid>-?[1-9][0-9]*), guid: (?P<guid>[a-f0-9]{32}), type: [23]\}')
HOTSPOT = re.compile(rb'  (?P<name>[A-Za-z_][A-Za-z_0-9]*): \{x: (?P<x>[0-9]{1,4}), y: (?P<y>[0-9]{1,4})\}')
COMPONENT = re.compile(rb'^--- !u!114 &(-?[1-9][0-9]*)$', re.M)
BLOCK = re.compile(rb'^<<<<<<< [^\n]+\n(?P<ours>.*?)(?:^\|\|\|\|\|\|\| [^\n]+\n.*?)?^=======\n(?P<theirs>.*?)^>>>>>>> [^\n]+\n', re.M | re.S)
CONFLICT = re.compile(rb'^(?:<<<<<<< |=======\s*$|>>>>>>> |\|\|\|\|\|\|\| )', re.M)
HELPER_SOURCE = r"""
#if UNITY_EDITOR
using System;
using System.Globalization;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace Geurts.GameForge.GitFlow.NativeRecovery
{
    public static class SceneReference
    {
        [Serializable]
        private class Request
        {
            public string scene = "", component = "", field = "", guid = "", fileid = "", token = "", hotspotField = "";
            public int hotspotX = 0, hotspotY = 0;
            public bool removeFields = false;
        }
        public static void Save()
        {
            try
            {
                if (!Application.isBatchMode) throw new InvalidOperationException("Expected a batch Editor.");
                var args = Environment.GetCommandLineArgs();
                var index = Array.IndexOf(args, "-gitFlowSceneRecoveryRequest");
                if (index < 0 || index + 1 >= args.Length) throw new InvalidOperationException("Missing exact recovery input.");
                var input = new Request();
                EditorJsonUtility.FromJsonOverwrite(File.ReadAllText(args[index + 1]), input);
                ulong component = unchecked((ulong)long.Parse(input.component, CultureInfo.InvariantCulture));
                if (input.removeFields)
                {
                    var removal = EditorSceneManager.OpenScene(input.scene, OpenSceneMode.Single);
                    VerifyRemoved(Find(removal, component), input);
                    removal = SaveAndReopen(removal, input.scene);
                    VerifyRemoved(Find(removal, component), input);
                    Debug.Log("GITFLOW_NATIVE_SCENE_RECOVERY_PASS:" + input.token);
                    EditorApplication.Exit(0);
                    return;
                }
                long fileId = long.Parse(input.fileid, CultureInfo.InvariantCulture);
                var assetPath = AssetDatabase.GUIDToAssetPath(input.guid);
                if (!assetPath.StartsWith("Assets/", StringComparison.Ordinal))
                    throw new InvalidOperationException("Artwork must be an existing project asset.");
                var asset = AssetDatabase.LoadAllAssetsAtPath(assetPath).Single(item =>
                    AssetDatabase.TryGetGUIDAndLocalFileIdentifier(item, out var guid, out long id) &&
                    guid == input.guid && id == fileId);
                var scene = EditorSceneManager.OpenScene(input.scene, OpenSceneMode.Single);
                var target = Find(scene, component);
                var obj = new SerializedObject(target);
                var property = obj.FindProperty(input.field);
                if (property == null || property.propertyType != SerializedPropertyType.ObjectReference || property.objectReferenceValue)
                    throw new InvalidOperationException("The reviewed field isn't a vacant serialized object reference.");
                Undo.RecordObject(target, "Recover queued scene reference");
                if (!string.IsNullOrEmpty(input.hotspotField))
                {
                    var hotspot = obj.FindProperty(input.hotspotField);
                    if (asset is not Texture2D texture || hotspot == null || hotspot.propertyType != SerializedPropertyType.Vector2 ||
                        hotspot.vector2Value != Vector2.zero || input.hotspotX < 0 || input.hotspotY < 0 ||
                        input.hotspotX >= texture.width || input.hotspotY >= texture.height)
                        throw new InvalidOperationException("The cursor hotspot is not a vacant in-bounds Vector2.");
                    hotspot.vector2Value = new Vector2(input.hotspotX, input.hotspotY);
                }
                property.objectReferenceValue = asset;
                if (!obj.ApplyModifiedProperties() || property.objectReferenceValue != asset)
                    throw new InvalidOperationException("Unity refused the exact typed reference.");
                scene = SaveAndReopen(scene, input.scene);
                var reopened = new SerializedObject(Find(scene, component));
                if (reopened.FindProperty(input.field).objectReferenceValue != asset ||
                    (!string.IsNullOrEmpty(input.hotspotField) &&
                     reopened.FindProperty(input.hotspotField).vector2Value != new Vector2(input.hotspotX, input.hotspotY)))
                    throw new InvalidOperationException("The authored fields did not survive reopening the scene.");
                Debug.Log("GITFLOW_NATIVE_SCENE_RECOVERY_PASS:" + input.token);
                EditorApplication.Exit(0);
            }
            catch (Exception error) { Debug.LogException(error); EditorApplication.Exit(1); }
        }

        private static Scene SaveAndReopen(Scene scene, string path)
        {
            EditorSceneManager.MarkSceneDirty(scene);
            if (!EditorSceneManager.SaveScene(scene))
                throw new IOException("Unity could not save the scene.");
            return EditorSceneManager.OpenScene(path, OpenSceneMode.Single);
        }

        private static void VerifyRemoved(MonoBehaviour component, Request input)
        {
            var serialized = new SerializedObject(component);
            if (serialized.FindProperty(input.field) != null || serialized.FindProperty(input.hotspotField) != null)
                throw new InvalidOperationException("The compiled component still owns one of the retired serialized fields.");
        }

        private static MonoBehaviour Find(Scene scene, ulong id) => scene.GetRootGameObjects()
            .SelectMany(root => root.GetComponentsInChildren<MonoBehaviour>(true))
            .Single(item => item && GlobalObjectId.GetGlobalObjectIdSlow(item).targetObjectId == id);
    }
}
#endif
"""


def normalized(data):
    return data.replace(b'\r\n', b'\n')


def unique_component(data, component):
    owner = re.compile(rb'^--- !u!114 &' + component + rb'$', re.M)
    start = owner.search(data)
    if not start or owner.search(data, start.end()):
        return b''
    next_component = re.compile(rb'^--- !u!',re.M).search(data,start.end())
    return data[start.start():next_component.start() if next_component else len(data)]


def plan(base, ours, theirs, conflict, additions):
    """Require one additive reference, or a texture reference and its cursor hotspot."""
    base, ours, theirs, conflict = map(normalized, (base, ours, theirs, conflict))
    blocks = list(BLOCK.finditer(conflict))
    if len(blocks) != 1 or len(CONFLICT.findall(conflict)) not in (3, 4):
        return None
    match = blocks[0]
    lines = match['theirs'].splitlines()
    if not match['theirs'].endswith(b'\n') or len(lines) not in (1, 2):
        return None
    line = lines[0]
    ref = REFERENCE.fullmatch(line)
    hotspot = HOTSPOT.fullmatch(lines[1]) if len(lines) == 2 else None
    if not ref or (len(lines) == 2 and (not hotspot or ref['field'] == hotspot['name'])):
        return None
    prefix, suffix = conflict[:match.start()], conflict[match.end():]
    if prefix + match['ours'] + suffix != ours or any(not row.startswith(b'+') for row in additions):
        return None
    previous = list(COMPONENT.finditer(prefix))
    if not previous or b'\n--- !u!' in prefix[previous[-1].end():]:
        return None
    component = previous[-1][1]
    ancestor, current, incoming = [unique_component(tree, component) for tree in (base, ours, theirs)]
    if not all((ancestor, current, incoming)):
        return None
    fields = [ref['field']] + ([hotspot['name']] if hotspot else [])
    existing = (ancestor + current).splitlines()
    for field, incoming_line in zip(fields, lines):
        if (incoming.splitlines().count(incoming_line) != 1 or additions.count(b'+' + incoming_line) != 1 or
                any(row.startswith(b'  ' + field + b':') for row in existing)):
            return None
    for item in additions:
        if item[1:] not in lines and (item[1:] not in current.splitlines() or item[1:] not in incoming.splitlines()):
            return None
    request = dict(component=component.decode(), field=ref['field'].decode(), guid=ref['guid'].decode(),
                   fileid=ref['fileid'].decode())
    if hotspot and theirs.replace(match['theirs'],b'',1) != base:
        return None
    if hotspot:
        request.update(hotspotField=hotspot['name'].decode(), hotspotX=int(hotspot['x']), hotspotY=int(hotspot['y']))
    return request, prefix + match['ours'] + match['theirs'] + suffix


def plan_removed_cursor_fields(base, ours, theirs, conflict, changes):
    """Prove that the incoming scene exclusively removes one adjacent cursor field pair."""
    if len(changes) != 2 or any(not row.startswith(b'-') for row in changes):
        return None
    reference = REFERENCE.fullmatch(changes[0][1:])
    hotspot = HOTSPOT.fullmatch(changes[1][1:])
    if not reference or not hotspot or hotspot['name'] != reference['field'] + b'Hotspot':
        return None
    base, ours, theirs, conflict = map(normalized, (base, ours, theirs, conflict))
    removed = b''.join(row[1:] + b'\n' for row in changes)
    if base.count(removed) != 1 or base.replace(removed, b'', 1) != theirs or ours.count(removed) != 1:
        return None
    blocks = list(BLOCK.finditer(conflict))
    if len(blocks) != 1 or len(CONFLICT.findall(conflict)) not in (3, 4):
        return None
    match, = blocks
    prefix, suffix = conflict[:match.start()], conflict[match.end():]
    if prefix + match['ours'] + suffix != ours or match['ours'].count(removed) != 1 or match['theirs']:
        return None
    preceding = list(COMPONENT.finditer(prefix))
    if not preceding or b'\n--- !u!' in prefix[preceding[-1].end():]:
        return None
    component = preceding[-1][1]
    ancestor, current, incoming = [unique_component(tree, component) for tree in (base, ours, theirs)]
    if not all((ancestor, current, incoming)) or ancestor.count(removed) != 1 or current.count(removed) != 1:
        return None
    fields = (reference['field'], hotspot['name'])
    for field in fields:
        start = b'  ' + field + b':'
        if (sum(row.startswith(start) for row in ancestor.splitlines()) != 1
                or sum(row.startswith(start) for row in current.splitlines()) != 1
                or any(row.startswith(start) for row in incoming.splitlines())):
            return None
    request = dict(component=component.decode(), field=fields[0].decode(), hotspotField=fields[1].decode(), removeFields=True)
    return request, ours.replace(removed, b'', 1)


def cursor_code_merge(q, workspace, folder, path, request, lease):
    """Join sibling additions only when the new script fields match the native scene plan."""
    q.plain(workspace/path)
    staged = q.run(['git','ls-files','-u','-z','--',path],workspace).split(b'\0')[:-1]
    headers = [row.split(b'\t',1)[0].split() for row in staged]
    if len(headers) != 3 or any(row[0] != b'100644' or row[2] != str(i).encode() for i,row in enumerate(headers,1)):
        return None
    source_paths = []
    for stage, name in ((2, 'published'), (1, 'base'), (3, 'queued')):
        source = folder/(name+'.cs')
        source.write_bytes(q.run(['git','show',f':{stage}:{path}'],workspace))
        source_paths.append(str(source))
    command = ['git','merge-file','--diff3','-p','-L','published','-L','base','-L','queued',*source_paths]
    result = q.process_run(command,cwd=workspace,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                           timeout=30,cancelled=lease.stop,**q.console_options())
    if result.returncode != 1:
        return None
    data = normalized(result.stdout)
    block = re.compile(rb'^<<<<<<< published\n(?P<ours>.*?)^\|{7} base\n^=======\n(?P<theirs>.*?)^>>>>>>> queued\n', re.M | re.S)
    matches = list(block.finditer(data))
    if len(matches) != 1 or len(CONFLICT.findall(data)) != 4 or not matches[0]['ours'].strip():
        return None
    match = matches[0]
    lines = [row.strip() for row in match['theirs'].splitlines() if row.strip()]
    fields = [b'private Texture2D ' + request['field'].encode() + b' = null;',
              b'private Vector2 ' + request['hotspotField'].encode() + b' = Vector2.zero;']
    if (len(lines) != 4 or lines[1::2] != fields or
            any(not re.fullmatch(rb'\[SerializeField(?:, [^\[\];]+)?\]', row) for row in lines[::2]) or
            any(re.search(rb'\b' + re.escape(request[key].encode()) + rb'\b', match['ours']) for key in ('field','hotspotField'))):
        return None
    return data[:match.start()] + match['ours'] + match['theirs'] + data[match.end():]


def try_merge(q, workspace, value, policy, evidence_root, lease):
    names = q.run(['git','diff','--name-only','--diff-filter=U','-z'],workspace).decode().split('\0')[:-1]
    if not any(Path(name).suffix.lower() == '.unity' for name in names):
        return None
    def refuse(reason, code='native_scene_recovery_unproven'):
        error = q.QueueError('Unity scene merge requires native operator recovery: ' + reason)
        error.diagnostic = dict(schema=1,state='failed',stage='merge',cause_code=code,cause=reason,
                                observed_utc=q.utc(), next_action='Preserve the original merge. Use a licensed native Unity save and resume this exact request.')
        raise error
    scenes = [name for name in names if Path(name).suffix == '.unity']
    if len(scenes) != 1 or len(names) > 2:
        refuse('multiple scenes or unsupported mixed conflicts; original inputs retained.')
    relative = scenes[0]
    code_path = next((name for name in names if name != relative), None)
    if relative in policy.get('protected_paths', []) or relative in policy.get('native_version_outputs', []):
        refuse('the scene is protected by policy.')
    parts = relative.split('/')
    if parts.count('Assets') != 1 or len(parts) < 2:
        refuse('the scene does not belong to one Unity project.')
    asset = parts.index('Assets')
    project = q.plain(workspace.joinpath(*parts[:asset]))
    path = q.plain(workspace / relative)
    if not (project/'ProjectSettings/ProjectVersion.txt').is_file():
        refuse('cannot establish the exact Unity project.')
    commands = [policy.get('native_version_command', []), *[entry['command'] for entry in policy['checks']]]
    editors = {command[command.index('--unity')+1] for command in commands if '--unity' in command}
    if len(editors) != 1:
        refuse('configure one explicit Unity Editor in the required native commands.')
    editor = q.plain(editors.pop())
    version = re.search(r'^m_EditorVersion: (\S+)\s*$', (project/'ProjectSettings/ProjectVersion.txt').read_text(), re.M)
    if not version or editor.parent.parent.name != version[1] or not editor.is_file():
        refuse('the configured Editor does not match the Unity project revision.')
    stage_rows = q.run(['git','ls-files','-u','-z','--',relative],workspace).split(b'\0')[:-1]
    specs = [row.split(b'\t',1)[0].split() for row in stage_rows]
    if len(specs) != 3 or any(row[0] != b'100644' or row[2] != str(i).encode() for i,row in enumerate(specs,1)):
        refuse('expected a regular file on all three merge stages.')
    hashes = [row[1].decode() for row in specs]
    original = path.read_bytes()
    blobs = [q.run(['git','cat-file','blob',blob],workspace) for blob in hashes]
    delta = q.run(['git','diff','--no-ext-diff','--no-textconv','--unified=0',hashes[0],hashes[2]],workspace)
    changes = [row for row in delta.splitlines() if row.startswith((b'+',b'-')) and not row.startswith((b'+++',b'---'))]
    planned = plan(*blobs,original,changes)
    if planned is None and not code_path:
        planned = plan_removed_cursor_fields(*blobs, original, changes)
    if planned is None:
        refuse('the conflict is outside the proven typed-reference and retired cursor-field scopes; the scene was preserved.')
    request, expected = planned
    project_prefix = '/'.join(parts[:asset])
    code_prefix = (project_prefix + '/' if project_prefix else '') + 'Assets/_Project/'
    if code_path and (not request.get('hotspotField') or not code_path.startswith(code_prefix) or
                      Path(code_path).suffix != '.cs' or code_path in policy.get('protected_paths', []) or
                      {part.casefold() for part in code_path.split('/')} & {'thirdparty', '_thirdparty', 'plugins', 'vendor'}):
        refuse('the other conflict is not an eligible first-party cursor field script.')
    evidence_root.mkdir(parents=True,exist_ok=True)
    folder = q.plain(evidence_root / ('scene_recovery_' + uuid.uuid4().hex))
    folder.mkdir()
    request.update(scene='/'.join(parts[asset:]),token=uuid.uuid4().hex)
    q.durable(folder/'native-request.json',request)
    (folder/'conflict.unity').write_bytes(original)
    code = cursor_code_merge(q, workspace, folder, code_path, request, lease) if code_path else None
    if code_path and code is None:
        refuse('C# conflict changes more than the two matching additive cursor fields.')
    session_paths = sorted({name for check in policy['checks'] for name in check.get('session_outputs',[])})
    helper = q.plain(project/'Assets/GitFlowQueueNativeSceneRecovery.cs')
    meta = helper.with_suffix('.cs.meta')
    build_settings = q.plain(project/'ProjectSettings/EditorBuildSettings.asset')
    build_settings_before = build_settings.read_bytes() if build_settings.is_file() else None
    if helper.exists() or meta.exists():
        refuse('temporary native helper path is occupied.')
    if q.git(workspace,'rev-parse','MERGE_HEAD') != value['source']:
        refuse('merge inputs changed before native authoring.')
    lease.guard()
    created = successful = False
    session = None
    index = Path(q.git(workspace, 'rev-parse', '--path-format=absolute', '--git-path', 'index'))
    original_index = index.read_bytes()
    original_code = (workspace/code_path).read_bytes() if code_path else None
    staged_index = original_index
    if code_path:
        if b'\r\n' in original_code:
            code = code.replace(b'\n', b'\r\n')
        (folder/'conflict.cs').write_bytes(original_code)
        (folder/'original-index.bin').write_bytes(original_index)
    try:
        if code_path:
            (workspace/code_path).write_bytes(code)
            q.git(workspace,'add','--',code_path)
            staged_index = index.read_bytes()
            q.git(workspace,'diff','--cached','--check','--',code_path)
        q.git(workspace,'checkout','--ours','--',relative)
        if code_path:
            staged_index = index.read_bytes()
        if q.run(['git','ls-files','-u','-z','--',relative],workspace).split(b'\0')[:-1] != stage_rows:
            refuse('Git changed the retained stages during the native preflight.')
        # Checkout of the baseline refreshes index bookkeeping while keeping the
        # conflict stages. Bind the native session snapshot after this own Git write.
        session = Snapshot(q,workspace,folder,session_paths)
        with helper.open('xb') as stream:
            created = True
            stream.write(HELPER_SOURCE.encode())
        log = folder/'Unity.log'
        args = [str(editor),'-batchmode','-nographics','-nosound','-disable-audio','-projectPath',str(project),
                '-logFile',str(log),'-executeMethod','Geurts.GameForge.GitFlow.NativeRecovery.SceneReference.Save',
                '-gitFlowSceneRecoveryRequest',str(folder/'native-request.json')]
        package_command = next((command for command in commands if 'compile-project' in command), [])
        packages_folder = folder/'package-session'
        packages_folder.mkdir()
        with inputs(q,workspace,packages_folder,policy,package_command) as verify_resolution:
            with (folder/'process.log').open('xb') as out:
                result = q.process_run(args,cwd=project,stdout=out,stderr=out,timeout=900,cancelled=lease.stop,**q.console_options())
            if result.returncode == 0:
                verify_resolution()
        text = log.read_text(encoding='utf-8-sig',errors='replace') if log.is_file() else ''
        if result.returncode or 'GITFLOW_NATIVE_SCENE_RECOVERY_PASS:' + request['token'] not in text:
            if re.search(r'com\.unity\.editor\.headless|Licensing::.*(?:timed.out|refused)|no valid Unity Editor license',text,re.I):
                refuse('The configured publisher cannot obtain a Unity Editor licence.', 'native_scene_licence_unavailable')
            refuse('the Editor did not prove save and reopen; see ' + str(log))
        if normalized(path.read_bytes()) != expected:
            refuse('Unity saved additional scene changes; no scene was staged.')
        successful = True
    except (OSError,subprocess.TimeoutExpired) as error:
        refuse(type(error).__name__ + '; see ' + str(folder))
    finally:
        if created:
            helper.unlink(missing_ok=True)
            meta.unlink(missing_ok=True)
        try:
            if session:
                session.restore()
            if build_settings_before is not None:
                if not build_settings.is_file():
                    refuse('Unity removed EditorBuildSettings.asset; the original is retained without restoration.')
                current = build_settings.read_bytes()
                if current != build_settings_before:
                    (folder/'EditorBuildSettings.original').write_bytes(build_settings_before)
                    if normalized(current) != normalized(build_settings_before):
                        refuse('Unity changed Editor build settings beyond line endings; review the retained output.')
                    build_settings.write_bytes(build_settings_before)
        finally:
            if (not successful and path.is_file() and session is not None
                    and q.git(workspace,'rev-parse','HEAD') == session.head and session.index.read_bytes() == session.index_before):
                (folder/'native-failed.unity').write_bytes(path.read_bytes())
                path.write_bytes(original)
            if (not successful and code_path and index.read_bytes() == staged_index and
                    q.git(workspace,'rev-parse','MERGE_HEAD') == value['source'] and (workspace/code_path).read_bytes() == code):
                (workspace/code_path).write_bytes(original_code)
                index.write_bytes(original_index)
    lease.guard()
    if set(q.git(workspace,'diff','--name-only').splitlines()) != {relative} or q.git(workspace,'ls-files','--others','--exclude-standard'):
        refuse('native run left unexpected worktree changes; review the retained bytes.')
    q.git(workspace,'add','--',relative)
    if q.git(workspace,'ls-files','--unmerged'):
        refuse('a merge stage remains unresolved.')
    log_hash = q.file_digest(log)
    q.durable(folder/'native-result.json',dict(protocol=1,status='saved_and_reopened',token=request['token'],
                                              unity=version[1],log_sha256=log_hash))
    proof = dict(protocol=1,request=value['id'],source=value['source'],path=relative,stages=hashes,
                 scene_blob=q.git(workspace,'rev-parse',':'+relative),scene_sha256=q.file_digest(path),
                 request_sha256=q.file_digest(folder/'native-request.json'),native_log_sha256=log_hash,
                 result_sha256=q.file_digest(folder/'native-result.json'),unity=version[1],model_invoked=False)
    if code_path:
        proof.update(code_path=code_path, code_blob=q.git(workspace,'rev-parse',':'+code_path))
    if request.get('removeFields'):
        proof['removed_fields_authoring'] = dict(main=session.head, tree=q.git(workspace, 'write-tree'),
            version_outputs=sorted({policy['version_file'], *policy.get('native_version_outputs', [])}))
    q.durable(folder/'native-proof.json',proof)
    q.git(workspace,'commit','-m','Reconcile queued Unity scene through native serialization')
    q.clean(workspace)
    return proof, folder


def verify_scene(q, workspace, proof, candidate):
    if proof.get('protocol') != 1 or q.git(workspace,'rev-parse',candidate+':'+proof['path']) != proof['scene_blob']:
        raise q.QueueError('The scene no longer matches the native recovery proof.')
    if 'code_path' in proof and q.git(workspace,'rev-parse',candidate+':'+proof['code_path']) != proof.get('code_blob'):
        raise q.QueueError('The cursor script no longer matches the native recovery proof.')
    if 'removed_fields_authoring' in proof:
        from GitFlowDerivedAssets import verify_authoring_tree
        authoring = proof['removed_fields_authoring']
        verify_authoring_tree(q, workspace, candidate, authoring['main'], authoring['tree'], authoring['version_outputs'])


def proof_artifacts(q, proof, read):
    result = {}
    for name, key in [('native-request.json', 'request_sha256'), ('native-result.json', 'result_sha256')]:
        data = read(name)
        if q.digest(data) != proof[key]:
            raise q.QueueError('A native scene recovery artifact changed.')
        result['scene-recovery-'+name] = data
    removal = json.loads(result['scene-recovery-native-request.json']).get('removeFields') is True
    if removal != ('removed_fields_authoring' in proof):
        raise q.QueueError('A retired scene field proof requires its compiled authoring tree.')
    return result
