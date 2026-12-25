"""Host-local retrieval choices and revocation fence optional external work."""
import shutil
from pathlib import Path
import tempfile
from unittest import mock
import unittest

from harness_cli import graft, graft_setup, graft_sources, jev, main, workspace_context
from integration import verify_graft_retrieval
from test_cli_jev import CANDIDATES, QUESTION, response
import test_graft_sources as source_fixtures

REPO = source_fixtures.REPO


class RetrievalSmokeSnapshotTests(unittest.TestCase):
    def test_snapshot_prunes_legacy_and_host_runtimes_but_keeps_graph_receipts(self):
        with tempfile.TemporaryDirectory() as directory:
            storage = Path(directory)
            ignored = ['.runtime/node', 'hosts/host-a/.runtime/node/bin/node',
                       'hosts/host-b/.runtime/package/node_modules/index.js',
                       'project/hosts/host-a/graph/.sync.lock']
            retained = ['project/hosts/host-a/graph/graph.json',
                        'project/hosts/host-a/settings.json', 'project/hosts/host-a/jev/state.json']
            for name in ignored + retained:
                path = storage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(name.encode())
            expected = {storage / name: ((storage / name).read_bytes(), (storage / name).stat().st_mtime_ns)
                        for name in retained}
            original = Path.read_bytes
            def read(path):
                self.assertNotIn('.runtime', path.parts)
                return original(path)
            with mock.patch.object(Path, 'read_bytes', read):
                self.assertEqual(verify_graft_retrieval.graph_snapshot(storage), expected)


class RetrievalLifecycleTests(unittest.TestCase):
    setUp = source_fixtures.ExternalSourcesTests.setUp
    execute = source_fixtures.ExternalSourcesTests.execute

    def test_missing_skill_pauses_retrieval_until_explicit_enable(self):
        """Keep a surviving settings record from silently restoring deleted project files."""
        skill = self.root / graft.SKILL_PATH
        skill.unlink()
        with mock.patch.object(graft, '_invoke', side_effect=AssertionError('No retrieval')):
            self.assertFalse(self.execute('status')['ready'])
            self.assertEqual(graft.automatic(self.root, REPO)['state'], 'disabled')
            with self.assertRaisesRegex(ValueError, 'skill missing'):
                self.execute('query', QUESTION)
            skill.write_bytes(b'User changes')
            with self.assertRaisesRegex(ValueError, 'modified'):
                self.execute('rebuild')
        self.assertEqual(skill.read_bytes(), b'User changes')

    def test_replaced_project_requires_separate_graft_and_jev_opt_ins(self):
        """Keep external sources, executable choices and Jev consent with the original directory."""
        parser = main.build_parser(REPO)
        jev.execute(parser.parse_args(['jev', 'enable', '--project', str(self.root)]), REPO)
        self.execute('add', str(self.external / 'model.py'), '--name', 'shared')
        previous = graft.storage(self.root)
        self.root.rename(self.base / 'archived')
        self.root.mkdir()
        self.assertNotEqual(graft.storage(self.root), previous)
        with mock.patch.object(jev, '_request', side_effect=AssertionError('No external advice')), \
             mock.patch.object(graft, '_invoke', side_effect=AssertionError('No retrieval')):
            self.assertFalse(self.execute('status')['enabled'])
            self.assertEqual(self.execute('status')['externalSources'], {})
            self.assertEqual(graft.automatic(self.root, REPO)['state'], 'disabled')
            self.assertEqual(jev.advise(self.root, QUESTION, CANDIDATES)['state'], 'disabled')
            with self.assertRaisesRegex(ValueError, 'disabled'):
                self.execute('query', QUESTION)
        with mock.patch.object(graft.shutil, 'which', return_value='/node'), mock.patch.object(graft, '_invoke', return_value={}):
            self.execute('enable', '--package', str(self.base / 'fresh'))
        self.assertEqual(self.execute('status')['externalSources'], {})
        self.assertEqual(jev.automatic(self.root, REPO)['mode'], 'off')
        self.assertIn('shared', graft._load(previous / 'settings.json')['externalSources'])

    def test_old_path_only_host_state_is_preserved_but_not_used_for_external_work(self):
        """Migration must not infer project identity from a stored path alone."""
        self.execute('add', str(self.external / 'model.py'), '--name', 'shared')
        old = graft.host_storage(self.root)
        old.parent.mkdir(parents=True)
        graft.storage(self.root).rename(old)
        before = (old / 'settings.json').read_bytes()
        self.assertFalse(self.execute('status')['enabled'])
        self.assertEqual(graft.automatic(self.root, REPO)['state'], 'disabled')
        with mock.patch.object(graft.shutil, 'which', return_value='/node'), mock.patch.object(graft, '_invoke', return_value={}):
            self.execute('enable', '--package', str(self.base / 'fresh'))
        self.assertEqual(self.execute('status')['externalSources'], {})
        self.assertEqual(jev.automatic(self.root, REPO)['mode'], 'off')
        self.assertEqual((old / 'settings.json').read_bytes(), before)

    def test_renamed_workspace_during_query_cannot_receive_external_results(self):
        """Recheck the folder after potentially slow index refreshes."""
        self.execute('add', str(self.external / 'model.py'), '--name', 'shared')
        def replace(*args, **kwargs):
            """Swap the directory just before returning primary results."""
            self.root.rename(self.base / 'archived')
            self.root.mkdir()
            return {'text': 'primary', 'hits': 6, 'candidates': CANDIDATES}
        with mock.patch.object(graft, '_invoke', side_effect=replace), \
             mock.patch.object(graft_sources, 'query', side_effect=AssertionError('No external follow-up')):
            with self.assertRaisesRegex(ValueError, 'directory changed'):
                self.execute('query', QUESTION)

    def test_skill_edit_during_primary_search_stops_all_follow_up_work(self):
        """Keep local results without reading external files or calling Jev."""
        parser = main.build_parser(REPO)
        jev.execute(parser.parse_args(['jev', 'enable', '--project', str(self.root)]), REPO)
        self.execute('add', str(self.external), '--name', 'shared')
        def finish(*args, **kwargs):
            """Simulate the user changing the skill while the local index is busy."""
            (self.root / graft.SKILL_PATH).write_bytes(b'User changes')
            return {'text': 'Primary results', 'hits': 6, 'candidates': CANDIDATES}
        with mock.patch.object(graft, '_invoke', side_effect=finish), \
             mock.patch.object(jev, 'resolve', return_value='fixture-key'), \
             mock.patch.object(jev, '_request', side_effect=AssertionError('No API')), \
             mock.patch.object(graft_sources, 'query', side_effect=AssertionError('No external index')):
            result = self.execute('query', QUESTION)
        self.assertTrue(result['text'].startswith('Primary results'))
        self.assertIn('changed', result['externalWarning'])
        self.assertEqual(result['jev']['state'], 'preferences-changed')
        self.assertEqual(jev._read(jev._path(self.root))['callsToday'], 0)

    def test_skill_removal_after_budget_reservation_cancels_jev_without_charge(self):
        """Recheck the skill at the last local step before the transport."""
        parser = main.build_parser(REPO)
        jev.execute(parser.parse_args(['jev', 'enable', '--project', str(self.root)]), REPO)
        save = jev._save
        def remove(path, value):
            """Remove the skill during the first reservation write."""
            save(path, value)
            if value['callsToday']:
                (self.root / graft.SKILL_PATH).unlink()
        with mock.patch.object(jev, '_save', side_effect=remove), \
             mock.patch.object(jev, 'resolve', return_value='fixture-key'), \
             mock.patch.object(jev, '_request', side_effect=AssertionError('No API')):
            self.assertEqual(jev.advise(self.root, QUESTION, CANDIDATES)['state'], 'preferences-changed')
        state = jev._read(jev._path(self.root))
        self.assertEqual(state['callsToday'], 0)
        self.assertEqual(state['metrics']['calls'], 0)

    def test_replaced_project_does_not_charge_original_jev_budget(self):
        """Cancel only the original reservation when a directory is replaced."""
        parser = main.build_parser(REPO)
        jev.execute(parser.parse_args(['jev', 'enable', '--daily-calls', '1', '--project', str(self.root)]), REPO)
        original = jev._path(self.root)
        save = jev._save
        def replace(path, value):
            """Put another project at the same path after reservation."""
            save(path, value)
            if value['callsToday']:
                self.root.rename(self.base / 'previous')
                self.root.mkdir()
        with mock.patch.object(jev, '_save', side_effect=replace), \
             mock.patch.object(jev, 'resolve', return_value='fixture-key'), \
             mock.patch.object(jev, '_request', side_effect=AssertionError('No API')):
            self.assertEqual(jev.advise(self.root, QUESTION, CANDIDATES)['state'], 'preferences-changed')
        self.assertFalse(jev._path(self.root).exists())
        self.assertEqual(jev._read(original)['callsToday'], 0)
        self.assertEqual(jev._read(original)['metrics']['calls'], 0)

    def test_changed_jev_state_survives_reservation_check(self):
        """Do not send or overwrite an opt-out saved during the budget write."""
        parser = main.build_parser(REPO)
        jev.execute(parser.parse_args(['jev', 'enable', '--project', str(self.root)]), REPO)
        save = jev._save
        def disable(path, value):
            """Simulate a concurrent preference edit."""
            save(path, dict(value, mode='off'))
        with mock.patch.object(jev, '_save', side_effect=disable), \
             mock.patch.object(jev, 'resolve', return_value='fixture-key'), \
             mock.patch.object(jev, '_request', side_effect=AssertionError('No API')):
            self.assertEqual(jev.advise(self.root, QUESTION, CANDIDATES)['state'], 'preferences-changed')
        self.assertFalse(jev.enabled(self.root))

    def test_invalidated_retrieval_settings_do_not_consume_jev_budget(self):
        """Cancel a reserved request if the settings disappear or become invalid."""
        parser = main.build_parser(REPO)
        jev.execute(parser.parse_args(['jev', 'enable', '--project', str(self.root)]), REPO)
        save = jev._save
        settings = graft.storage(self.root) / 'settings.json'
        def invalidate(path, value):
            """Simulate a concurrent editor leaving the settings incomplete."""
            save(path, value)
            if value['callsToday']:
                settings.write_bytes(b'{')
        with mock.patch.object(jev, '_save', side_effect=invalidate), \
             mock.patch.object(jev, 'resolve', return_value='fixture-key'), \
             mock.patch.object(jev, '_request', side_effect=AssertionError('No API')):
            self.assertEqual(jev.advise(self.root, QUESTION, CANDIDATES)['state'], 'preferences-changed')
        self.assertEqual(jev._read(jev._path(self.root))['callsToday'], 0)
        self.assertEqual(settings.read_bytes(), b'{')

    def test_disable_during_primary_query_prevents_a_new_jev_request(self):
        parser = main.build_parser(REPO)
        jev.execute(parser.parse_args(['jev', 'enable', '--project', str(self.root)]), REPO)
        def finish(*args, **kwargs):
            self.assertFalse(self.execute('disable')['enabled'])
            return {'text': 'Original local results', 'hits': 6, 'candidates': CANDIDATES}
        with mock.patch.object(graft, '_invoke', side_effect=finish), \
             mock.patch.object(jev, 'resolve', return_value='fixture-key'), \
             mock.patch.object(jev, '_request', side_effect=response) as request:
            result = self.execute('query', QUESTION)
        request.assert_not_called()
        self.assertEqual(result['text'], 'Original local results')
        self.assertEqual(result['jev']['state'], 'preferences-changed')
        self.assertEqual(jev._read(jev._path(self.root))['callsToday'], 0)

    def test_one_project_hit_still_queries_one_selected_external_hit(self):
        self.execute('add', str(self.external / 'model.py'), '--name', 'library')
        limits = []
        def invoke(source, root, cache, settings, action, **kwargs):
            limits.append(kwargs['limit'])
            return {'text': 'project' if root == self.root else 'library/model.py:1 predict', 'hits': 1}
        with mock.patch.object(graft, '_invoke', side_effect=invoke):
            result = self.execute('query', 'predict', '--limit', '1')
        self.assertEqual(limits, [1, 1])
        self.assertEqual(result['limits']['externalHits'], 1)
        self.assertEqual(result['externalHits'], 1)
        self.assertIn(str(self.external / 'model.py'), result['text'])

    def test_new_jev_request_holds_the_disable_fence_until_completion(self):
        parser = main.build_parser(REPO)
        jev.execute(parser.parse_args(['jev', 'enable', '--project', str(self.root)]), REPO)
        settings_lock = graft._settings_lock
        def bounded_lock(folder):
            lock = settings_lock(folder)
            lock.timeout = .05
            return lock
        def reply(payload):
            with self.assertRaisesRegex(OSError, 'timed out'):
                self.execute('disable')
            self.assertTrue(self.execute('status')['enabled'])
            return response(payload)
        with mock.patch.object(graft, '_settings_lock', side_effect=bounded_lock), \
             mock.patch.object(graft, '_invoke', return_value={'text': 'local', 'hits': 6, 'candidates': CANDIDATES}), \
             mock.patch.object(jev, 'resolve', return_value='fixture-key'), \
             mock.patch.object(jev, '_request', side_effect=reply):
            self.assertEqual(self.execute('query', QUESTION)['jev']['state'], 'observed')
        self.assertFalse(self.execute('disable')['enabled'])

    def test_full_output_skips_external_reads_and_indexing(self):
        self.execute('add', str(self.external / 'model.py'), '--name', 'library')
        with mock.patch.object(graft, '_invoke', return_value={'text': 'P' * 512, 'hits': 6}) as invoke, \
             mock.patch.object(graft_sources, 'collect', side_effect=AssertionError('No hidden retrieval work')):
            result = self.execute('query', 'predict', '--max-chars', '512')
        invoke.assert_called_once()
        self.assertEqual(result['text'], 'P' * 512)
        self.assertEqual(result['externalSkipped'], 'output-budget-exhausted')
        self.assertFalse(result['externalDisplayed'])
        self.assertNotIn('externalHits', result)

    def test_shared_home_and_same_project_path_do_not_share_host_choices(self):
        with mock.patch.object(workspace_context, 'probe', return_value='not-applicable'):
            workspace_context.refresh(self.root, ['codex'])
        graft._record_skill(self.root)
        self.execute('add', str(self.external / 'model.py'), '--name', 'library')
        original = graft.storage(self.root)
        before = (original / 'settings.json').read_bytes()
        with mock.patch.object(graft, 'host_key', return_value='new-host'):
            self.assertNotEqual(graft.storage(self.root), original)
            self.assertFalse(self.execute('status')['enabled'])
            with mock.patch.object(graft.shutil, 'which', return_value='/new-node'), \
                 mock.patch.object(graft, '_invoke', return_value={}) as invoke:
                self.execute('enable', '--package', str(self.base / 'new-package'))
            settings = invoke.call_args.args[3]
            self.assertEqual(settings['node'], '/new-node')
            self.assertEqual(settings['package'], str(self.base / 'new-package'))
            self.assertNotIn('externalSources', settings)
            self.execute('disable')
            self.assertEqual(graft.automatic(self.root, REPO)['state'], 'disabled')
        self.assertEqual((original / 'settings.json').read_bytes(), before)
        self.assertTrue(self.execute('status')['enabled'])

    def test_legacy_opt_out_survives_without_importing_executables_or_sources(self):
        self.execute('add', str(self.external / 'model.py'), '--name', 'library')
        self.execute('disable')
        current = graft.storage(self.root)
        legacy = graft.legacy_storage(self.root) / 'settings.json'
        legacy.write_bytes((current / 'settings.json').read_bytes())
        before = legacy.read_bytes(), legacy.stat().st_mtime_ns
        shutil.rmtree(current)
        with mock.patch.object(graft, '_invoke', side_effect=AssertionError('No implicit enable')):
            self.assertEqual(graft.automatic(self.root, REPO)['state'], 'disabled')
        with mock.patch.object(graft.shutil, 'which', return_value='/new-node'), \
             mock.patch.object(graft, '_invoke', return_value={}) as invoke:
            self.execute('enable', '--package', str(self.base / 'new-package'))
        settings = invoke.call_args.args[3]
        self.assertNotIn('externalSources', settings)
        self.assertEqual(settings['node'], '/new-node')
        self.assertEqual((legacy.read_bytes(), legacy.stat().st_mtime_ns), before)

    def test_automatic_runtime_packages_are_prepared_separately_per_host(self):
        with mock.patch.object(workspace_context, 'probe', return_value='not-applicable'):
            workspace_context.refresh(self.root, ['codex'])
        graft._record_skill(self.root)
        homes = []
        def prepare(home, version):
            homes.append(home)
            return home / 'node', home / 'package'
        with mock.patch.object(graft_setup, 'prepare', side_effect=prepare), \
             mock.patch.object(graft.shutil, 'which', side_effect=lambda value: str(value)), \
             mock.patch.object(graft, '_invoke', return_value={}):
            for host in ('host-a', 'host-b'):
                with mock.patch.object(graft, 'host_key', return_value=host):
                    graft.automatic(self.root, REPO)
        self.assertEqual(homes, [graft.home() / 'hosts' / host for host in ('host-a', 'host-b')])
        self.assertNotEqual(homes[0], homes[1])

    def test_legacy_jev_opt_out_does_not_reenable_during_init(self):
        parser = main.build_parser(REPO)
        for action in ('enable', 'disable'):
            jev.execute(parser.parse_args(['jev', action, '--project', str(self.root)]), REPO)
        current = jev._path(self.root)
        legacy = graft.legacy_storage(self.root) / 'jev/state.json'
        legacy.parent.mkdir()
        legacy.write_bytes(current.read_bytes())
        before = legacy.read_bytes(), legacy.stat().st_mtime_ns
        shutil.rmtree(current.parent)
        with mock.patch.object(jev, '_request', side_effect=AssertionError('No API')):
            self.assertEqual(jev.automatic(self.root, REPO)['mode'], 'off')
        self.assertFalse(current.exists())
        self.assertEqual((legacy.read_bytes(), legacy.stat().st_mtime_ns), before)
        jev.execute(parser.parse_args(['jev', 'enable', '--project', str(self.root)]), REPO)
        self.assertEqual(jev._read(current)['mode'], 'shadow')


if __name__ == '__main__':
    unittest.main()
