"""Exercise the registered native derived asset handoff in disposable real Git repositories."""
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest import mock

import GitFlowDerivedAssets as native
import GitFlowQueue as queue
import TestGitFlowQueue as queue_tests


ASSET = 'Assets/_Project/Data/SwimProtocol.asset'
BINDING = dict(asset=ASSET, array='_messages', key='Operation', keyValue=4, field='MaximumBytes',
               assembly='Assembly-CSharp', constantType='Fixture.Protocol', constantField='MaximumSnapshot',
               minimum=1, maximum=65535)


def asset(value):
    return ("%YAML 1.1\n--- !u!114 &11400000\nMonoBehaviour:\n  _messages:\n"
            "  - Operation: 4\n    Lane: 1\n    MaximumBytes: " + str(value) + "\n    Direction: 2\n").encode()


class DerivedAssetRecovery(unittest.TestCase):
    def test_exact_integer_shape_requires_the_declared_row_and_preserves_every_other_byte(self):
        before, after, original = native.one_integer_line((asset(2996), asset(3028), asset(3034)), BINDING)
        self.assertEqual((original, before + b'3066' + after), (3028, asset(3066)))
        self.assertIsNone(native.one_integer_line((asset(2996), asset(3028), asset(3034)), dict(BINDING, keyValue=5)))
        self.assertIsNone(native.one_integer_line((asset(2996), asset(3028), asset(3034).replace(b'Lane: 1', b'Lane: 2')), BINDING))
        self.assertIsNone(native.one_integer_line((asset(2996), asset(3028), asset(3034)), dict(BINDING, maximum=3029)))
        self.assertFalse(native.valid_binding(dict(BINDING, asset='Assets/_Project/../Plugins/unsafe.asset')))

    def test_registered_asset_only_conflict_uses_the_host_without_a_model(self):
        self.replay(mixed=False)

    def test_reviewed_source_conflict_precedes_host_asset_save(self):
        self.replay(mixed=True)

    def replay(self, *, mixed):
        fixture = queue_tests.QueueAcceptance()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        root = fixture.repository
        initial = root / ASSET
        initial.parent.mkdir(parents=True)
        initial.write_bytes(asset(2996))
        registry = root / native.MANIFEST
        registry.parent.mkdir()
        registry.write_text(json.dumps(dict(schema=1, assets=[BINDING])), encoding='utf-8')
        source_path = root / 'Logic.cs'
        source_path.write_bytes(b'class Logic { const int Bound = 2996; }\n')
        queue.git(root, 'add', '.')
        queue.git(root, 'commit', '-m', 'Register a derived data field')
        queue.git(root, 'push', 'origin', 'main')
        queue.git(root, 'switch', '-c', 'incoming')
        initial.write_bytes(asset(3034))
        if mixed:
            source_path.write_bytes(b'class Logic { const int Bound = 3034; }\n')
        queue.git(root, 'add', '.')
        queue.git(root, 'commit', '-m', 'Add overtime scope')
        request = queue.submit(root, 'origin', 'Sack snapshot scope', 'patch', 'Exercise the licensed merged value')
        queue.git(root, 'switch', 'main')
        initial.write_bytes(asset(3028))
        if mixed:
            source_path.write_bytes(b'class Logic { const int Bound = 3028; }\n')
        queue.git(root, 'add', '.')
        queue.git(root, 'commit', '-m', 'Add all adopted trait bits')
        queue.git(root, 'push', 'origin', 'main')
        if mixed:
            config = queue.configuration(root)
            config['policy']['repair'] = dict(enabled=True, executable='disposable-model', model='fixture', effort='high',
                                              window_seconds=10800)
            config['policy_hash'] = queue.digest(config['policy'])
            queue.durable(queue.common(root) / 'gameforge_queue/configuration.json', config)
            queue.durable(fixture.workspace_root / 'ownership.json', config)

        normal_process = queue.process_run
        phases = []

        def native_process(arguments, **options):
            if '-gitFlowDerivedAssetRequest' not in arguments:
                return normal_process(arguments, **options)
            phases.append('native')
            workspace = Path(options['cwd'])
            self.assertEqual((workspace / ASSET).read_bytes(), asset(3028))
            if mixed:
                self.assertIn('3066', (workspace / 'Logic.cs').read_text())
            index = arguments.index('-gitFlowDerivedAssetRequest')
            native_request = queue.read_json(Path(arguments[index + 1]))
            Path(arguments[arguments.index('-logFile') + 1]).write_bytes(b'disposable native fixture log\n')
            (workspace / ASSET).write_bytes(asset(3066))
            queue.durable(Path(native_request['result']), dict(value=3066, token=native_request['token']))
            return SimpleNamespace(returncode=0)

        @contextmanager
        def package_inputs(*args):
            yield lambda: None

        def model(settings, context, workspace, evidence, seconds, review=False):
            self.assertEqual(context['native_derived_asset']['path'], ASSET)
            self.assertIn(ASSET, context['protected_paths'])
            if review:
                phases.append('review')
                return dict(proposal=dict(approved=True))
            self.assertNotIn('source', phases)
            phases.append('source')
            (workspace / 'Logic.cs').write_bytes(b'class Logic { const int Bound = 3066; }\n')
            return dict(proposal=dict(status='changed'))

        with (mock.patch.object(queue, 'process_run', side_effect=native_process),
              mock.patch.object(native, 'editor_for', return_value=(Path('Unity.exe'), '6000.6.10f1', [])),
              mock.patch.object(native, 'inputs', side_effect=package_inputs),
              mock.patch('GitFlowModels.repair_project', side_effect=model)):
            integrated = queue.process_once(root)
        self.assertEqual((integrated['id'], integrated['state']), (request['id'], 'integrated'))
        self.assertEqual(phases, ['source', 'review', 'native'] if mixed else ['native'])
        self.assertEqual(integrated['receipt']['native_derived_asset']['value'], 3066)
        identity, _, value = next(row for row in queue.entries(root, 'origin') if row[2]['id'] == request['id'])
        queue.verify_published_evidence(root, identity, value)
        commit = value['main_commit']
        self.assertEqual(subprocess.check_output(['git', '-C', str(root), 'show', commit + ':' + ASSET]), asset(3066))
        if mixed:
            queue.git(root, 'switch', '--detach', commit)
            source_path.write_bytes(b'class Logic { const int Bound = 3067; }\n')
            queue.git(root, 'add', 'Logic.cs')
            queue.git(root, 'commit', '-m', 'Change the compiled input after authoring')
            with self.assertRaisesRegex(queue.QueueError, 'Compiled inputs changed'):
                native.verify_asset(queue, root, value['native_derived_asset'], queue.git(root, 'rev-parse', 'HEAD'), value['source'])


if __name__ == '__main__':
    unittest.main()
