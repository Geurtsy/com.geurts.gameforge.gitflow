"""Guard the native planner against silently discarding scene changes."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest import mock

import GitFlowQueue as queue
from GitFlowSceneRecovery import cursor_code_merge, plan, plan_removed_cursor_fields, proof_artifacts, try_merge, verify_scene

START = b'%YAML 1.1\n--- !u!114 &123\nMonoBehaviour:\n  m_Enabled: 1\n'
END = b'  _input: {fileID: 44}\n'
COMMON = b'  _common: {fileID: 0}\n'
LINE = b'  _art: {fileID: 11400000, guid: 1234567890abcdef1234567890abcdef, type: 2}\n'
HOTSPOT = b'  _artHotspot: {x: 12, y: 11}\n'


class SceneRecoveryTest(unittest.TestCase):
    def test_retired_cursor_fields_preserve_adjacent_published_additions(self):
        base = START + LINE + HOTSPOT + END
        ours = START + COMMON + LINE + HOTSPOT + END
        theirs = START + END
        conflict = START + b'<<<<<<< HEAD\n' + COMMON + LINE + HOTSPOT + b'=======\n>>>>>>> incoming\n' + END
        changes = [b'-' + LINE.rstrip(b'\n'), b'-' + HOTSPOT.rstrip(b'\n')]
        request, expected = plan_removed_cursor_fields(base, ours, theirs, conflict, changes)
        self.assertEqual(request, dict(component='123', field='_art', hotspotField='_artHotspot', removeFields=True))
        self.assertEqual(expected, START + COMMON + END)
        self.assertIsNone(plan_removed_cursor_fields(base, ours, theirs + COMMON, conflict, changes))
        self.assertIsNone(plan_removed_cursor_fields(base, ours, theirs, conflict, changes[:1]))
        self.assertIsNone(plan_removed_cursor_fields(base, ours, theirs, conflict.replace(b'=======\n', b'=======\n' + COMMON), changes))
        artifacts = {'native-request.json': json.dumps(request).encode(), 'native-result.json': b'{}'}
        proof = dict(request_sha256=queue.digest(artifacts['native-request.json']),
                     result_sha256=queue.digest(artifacts['native-result.json']))
        with self.assertRaisesRegex(queue.QueueError, 'requires its compiled authoring tree'):
            proof_artifacts(queue, proof, artifacts.__getitem__)

    def test_real_git_merge_keeps_both_parents_in_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def git(*args, check=True):
                return subprocess.run(['git','-C',str(root),*args],capture_output=True,check=check)
            git('init','-b','main')
            git('config','user.name','Fixture')
            git('config','user.email','fixture@example.test')
            git('config','core.autocrlf','false')
            scene = root/'Level.unity'
            scene.write_bytes(START+END)
            git('add','--','Level.unity')
            git('commit','-m','base')
            git('switch','-c','incoming')
            scene.write_bytes(START+COMMON+LINE+END)
            git('commit','-am','add artwork')
            git('switch','main')
            scene.write_bytes(START+COMMON+END)
            git('commit','-am','common field')
            self.assertEqual(git('merge','--no-ff','incoming',check=False).returncode,1)
            stages = [git('show',f':{i}:Level.unity').stdout for i in (1,2,3)]
            edits = [row for row in git('diff','--no-ext-diff','--unified=0','main...incoming').stdout.splitlines()
                     if row.startswith((b'+',b'-')) and not row.startswith((b'+++',b'---'))]
            match = plan(*stages,scene.read_bytes(),edits)
            self.assertIsNotNone(match)
            self.assertEqual(match[0]['component'],'123')
            self.assertEqual(match[1],START+COMMON+LINE+END)

    def test_adjacent_cursor_properties_and_code_preserve_both_parents(self):
        with tempfile.TemporaryDirectory() as directory:
            owner = Path(directory)
            root = owner/'Game'
            root.mkdir()
            def git(*args, check=True):
                return subprocess.run(['git','-C',str(root),*args],capture_output=True,check=check)
            git('init','-b','main')
            git('config','user.name','Fixture')
            git('config','user.email','fixture@example.test')
            git('config','core.autocrlf','false')
            scene_path = 'Assets/_Project/Level.unity'
            script_path = 'Assets/_Project/View.cs'
            scene, script = root/scene_path, root/script_path
            scene.parent.mkdir(parents=True)
            settings = root/'ProjectSettings'
            settings.mkdir()
            (settings/'ProjectVersion.txt').write_text('m_EditorVersion: 6000.6.10f1\n')
            editor = owner/'6000.6.10f1/Editor/Unity.exe'
            editor.parent.mkdir(parents=True)
            editor.touch()
            header, footer = b'class View {\n', b'}\n'
            badges = b'    [SerializeField]\n    private Sprite _badge = null;\n'
            cursor = (b'    [SerializeField, Required]\n    private Texture2D _art = null;\n\n'
                      b'    [SerializeField]\n    private Vector2 _artHotspot = Vector2.zero;\n')
            scene.write_bytes(START+END)
            script.write_bytes(header+footer)
            git('add','.')
            git('commit','-m','base')
            git('switch','-c','incoming')
            scene.write_bytes(START+LINE+HOTSPOT+END)
            script.write_bytes(header+cursor+footer)
            git('commit','-am','cursor settings')
            source = git('rev-parse','HEAD').stdout.decode().strip()
            git('switch','main')
            scene.write_bytes(START+COMMON+END)
            script.write_bytes(header+badges+footer)
            git('commit','-am','badge appearance')
            self.assertEqual(git('merge','--no-ff','incoming',check=False).returncode,1)
            stages = [git('show',f':{i}:{scene_path}').stdout for i in (1,2,3)]
            request, scene_bytes = plan(*stages,scene.read_bytes(),[b'+'+LINE.rstrip(),b'+'+HOTSPOT.rstrip()])
            self.assertEqual(scene_bytes,START+COMMON+LINE+HOTSPOT+END)
            self.assertEqual((request['hotspotField'],request['hotspotX'],request['hotspotY']),('_artHotspot',12,11))
            folder = owner/'Evidence'
            folder.mkdir()
            lease = SimpleNamespace(stop=Event(),guard=lambda: None)
            resolved = cursor_code_merge(queue,root,folder,script_path,request,lease)
            self.assertEqual(resolved,header+badges+cursor+footer)
            self.assertIn(b'<<<<<<<',script.read_bytes())
            output = (b'<<<<<<< published\n' + badges + b'||||||| base\n=======\n' +
                      cursor + b'    private bool _skipInput;\n>>>>>>> queued\n')
            tracked_process = queue.process_run
            def inject_changed_hunk(arguments, **options):
                if arguments[:2] == ['git','merge-file']:
                    return subprocess.CompletedProcess(arguments,1,stdout=output)
                return tracked_process(arguments,**options)
            with mock.patch.object(queue,'process_run',side_effect=inject_changed_hunk):
                self.assertIsNone(cursor_code_merge(queue,root,folder,script_path,request,lease))

            def save_scene(arguments, **options):
                if not arguments or arguments[0] != str(editor):
                    return tracked_process(arguments,**options)
                native_request=Path(arguments[arguments.index('-gitFlowSceneRecoveryRequest')+1])
                native_request_data=json.loads(native_request.read_bytes())
                self.assertEqual(native_request_data['hotspotField'],'_artHotspot')
                self.assertEqual(scene.read_bytes(),START+COMMON+END)
                self.assertEqual(script.read_bytes(),resolved)
                scene.write_bytes(scene_bytes)
                log=Path(arguments[arguments.index('-logFile')+1])
                log.write_text('GITFLOW_NATIVE_SCENE_RECOVERY_PASS:' + native_request_data['token'])
                return subprocess.CompletedProcess(arguments,0)

            policy=dict(checks=[dict(command=['native','--unity',str(editor)])])
            with mock.patch.object(queue,'process_run',side_effect=save_scene):
                proof, native_folder=try_merge(queue,root,dict(source=source,id='request_'+source),policy,folder,lease)
            candidate=git('rev-parse','HEAD').stdout.decode().strip()
            self.assertEqual(proof['code_path'],script_path)
            self.assertTrue((native_folder/'native-result.json').is_file())
            self.assertEqual(git('rev-list','--parents','-1',candidate).stdout.decode().split()[-1],source)
            self.assertEqual(git('status','--porcelain').stdout,b'')
            verify_scene(queue,root,proof,candidate)

    def test_does_not_swallow_unrelated_or_competing_edits(self):
        base, ours = START+END, START+COMMON+END
        theirs = START+COMMON+LINE+END
        conflict = START+COMMON+b'<<<<<<< HEAD\n=======\n'+LINE+b'>>>>>>> incoming\n'+END
        additions = [b'+'+COMMON.strip(b'\n'),b'+'+LINE.strip(b'\n')]
        self.assertIsNone(plan(base,ours,theirs,conflict,additions + [b'-  unrelated: 1']))
        self.assertIsNone(plan(base,ours,theirs,conflict.replace(b'=======',b'  _art: {fileID: 0}\n======='),additions))
        self.assertIsNone(plan(base,ours,theirs,conflict.replace(END,b'  unrelated: 99\n'+END),additions))


if __name__ == '__main__':
    unittest.main()
