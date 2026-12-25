"""Concurrent preparation, rollback and explicit recovery must keep ownership."""
import errno
import os
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

from test_harness_tools import harness_state, harness_transaction as transaction


class TransactionConcurrencyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / 'project'
        self.root.mkdir()
        patch = mock.patch.dict(os.environ, {'HARNESS_LOCK_HOME': str(self.root.parent / 'locks')})
        patch.start()
        self.addCleanup(patch.stop)

    def prepare(self, *names):
        outputs = {f'.agents/skills/{name}/SKILL.md': name for name in names}
        return transaction.prepare_transaction(self.root, outputs, dict.fromkeys(outputs, 'create'),
                                               {}, {}, dict.fromkeys(outputs, 0o644), [])

    def test_shared_project_journal_reservation_preserves_a_competing_writer(self):
        """Simulate another host winning the journal race after our local checks."""
        original = transaction._write_journal
        path = transaction.journal_path(self.root)
        def claim_first(root, journal):
            """Reserve the project between preflight and journal creation."""
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b'other writer')
            original(root, journal)
        with mock.patch.object(transaction, '_write_journal', side_effect=claim_first):
            with self.assertRaisesRegex(transaction.TransactionError, 'ownership changed'):
                self.prepare('alpha')
        self.assertEqual(path.read_bytes(), b'other writer')
        self.assertFalse((self.root / '.harness/transactions').exists())

    def test_prepared_recovery_never_claims_an_identical_external_file(self):
        """A staging hash cannot establish ownership before application starts."""
        journal = self.prepare('alpha')
        target = self.root / journal['operations'][0]['path']
        target.parent.mkdir(parents=True)
        target.write_bytes(b'alpha')
        with self.assertRaisesRegex(transaction.TransactionError, 'before application began'):
            transaction.recover_transaction(self.root)
        self.assertEqual(target.read_bytes(), b'alpha')
        self.assertEqual(transaction.load_journal(self.root), journal)

    def test_manual_and_automatic_recovery_leave_unattempted_creates_alone(self):
        """Matching bytes never authorize deleting a later unattempted target."""
        for manual in (False, True):
            journal = self.prepare('alpha', 'beta', 'gamma')
            first = self.root / journal['operations'][0]['path']
            last = self.root / journal['operations'][-1]['path']
            last.parent.mkdir(parents=True, exist_ok=True)
            if manual:
                transaction._write_journal(self.root, {**journal, 'state': 'applying'})
                last.write_bytes(b'gamma')
                self.assertEqual(transaction.recover_transaction(self.root)['removed'], 0)
            else:
                write = harness_state.atomic_write_bytes
                def fail(path, data, **options):
                    """Simulate a competing writer just as the first publication fails."""
                    if path == first:
                        last.write_bytes(b'gamma')
                        raise OSError('first write failed')
                    return write(path, data, **options)
                with mock.patch.object(harness_state, 'atomic_write_bytes', side_effect=fail):
                    with self.assertRaisesRegex(transaction.TransactionError, 'rolled back.*removed=0'):
                        transaction.apply_transaction(self.root, journal)
            self.assertEqual(last.read_bytes(), b'gamma')
            last.unlink()

    def test_unrecorded_legacy_create_requires_review(self):
        """An older journal cannot distinguish a successful first write from someone else's file."""
        journal = self.prepare('alpha')
        del journal['publications']
        transaction._write_journal(self.root, {**journal, 'state': 'applying'})
        path = self.root / journal['operations'][0]['path']
        path.parent.mkdir(parents=True)
        path.write_bytes(b'alpha')
        with self.assertRaisesRegex(transaction.TransactionError, 'ownership is unconfirmed'):
            transaction.recover_transaction(self.root)
        self.assertEqual(path.read_bytes(), b'alpha')
        self.assertTrue(transaction.journal_path(self.root).exists())

    def test_journal_progress_must_match_state_and_order(self):
        """Reject missing, rearranged, premature or impossible progress before cleanup."""
        journal = self.prepare('alpha', 'beta')
        first, second = [item['path'] for item in journal['operations']]
        stage = self.root / journal['operations'][0]['stage']
        for state, applied in (('committed', []), ('committed', [first]), ('prepared', [first]),
                               ('preparing', [first]), ('applying', [second]), ('recovery-required', [second, first])):
            with self.subTest(state=state):
                invalid = {**journal, 'state': state, 'applied': applied}
                del invalid['publications']
                transaction.journal_path(self.root).write_text(json.dumps(invalid))
                with self.assertRaises(transaction.TransactionError):
                    transaction.recover_transaction(self.root)
                self.assertEqual(transaction.inspect_transaction(self.root)['state'], 'invalid')
                self.assertEqual(stage.read_bytes(), b'alpha')
        with self.assertRaisesRegex(transaction.TransactionError, 'progress'):
            transaction.validate_journal(self.root, {**journal, 'state': 'applying', 'publications': [[1, 2], [1, 3]]})

    def test_false_terminal_state_never_discards_a_matching_original_backup(self):
        """Retain the backup when journal progress disagrees with the target bytes."""
        target = self.root / 'AGENTS.md'
        target.write_bytes(b'original')
        modes = {target.name: harness_state.current_mode(target)}
        journal = transaction.prepare_transaction(self.root, {target.name: 'replacement'}, {target.name: 'update'},
            {target.name: harness_state.digest_bytes(target.read_bytes())}, modes, modes, [])
        backup = self.root / journal['operations'][0]['backup']
        progress = dict(journal, state='committed', applied=[target.name], publications=[harness_state.file_identity(target)])
        transaction.journal_path(self.root).write_text(json.dumps(progress))
        with self.assertRaisesRegex(transaction.TransactionError, 'committed target'):
            transaction.recover_transaction(self.root)
        target.write_bytes(b'replacement')
        for state in ('preparing', 'rolled-back'):
            transaction.journal_path(self.root).write_text(json.dumps({**journal, 'state': state}))
            with self.assertRaisesRegex(transaction.TransactionError, 'original target'):
                transaction.recover_transaction(self.root)
            self.assertEqual(backup.read_bytes(), b'original')

    def test_prepared_apply_preserves_backups_after_external_loss_or_edit(self):
        """A pre-apply refusal must not destroy an irreplaceable original."""
        target = self.root / 'AGENTS.md'
        for changed in (None, b'external edit'):
            with self.subTest(changed=changed):
                target.write_bytes(b'original')
                modes = {target.name: harness_state.current_mode(target)}
                journal = transaction.prepare_transaction(self.root, {target.name: 'new'}, {target.name: 'update'},
                    {target.name: harness_state.digest_bytes(target.read_bytes())}, modes, modes, [])
                backup = self.root / journal['operations'][0]['backup']
                if changed is None:
                    target.unlink()
                else:
                    target.write_bytes(changed)
                with self.assertRaisesRegex(transaction.TransactionError, 'Automatic cleanup refused.*--recover'):
                    transaction.apply_transaction(self.root, journal)
                self.assertEqual(backup.read_bytes(), b'original')
                self.assertEqual(transaction.load_journal(self.root), journal)
                with self.assertRaisesRegex(transaction.TransactionError, 'before application began'):
                    transaction.recover_transaction(self.root)
                self.assertEqual(target.read_bytes() if target.exists() else None, changed)
                target.write_bytes(backup.read_bytes())
                self.assertTrue(transaction.recover_transaction(self.root)['cleaned'])

    def test_cleanup_preserves_unknown_notes_and_changed_backups(self):
        """Keep all recovery data until unknown or changed workspace files are resolved."""
        target = self.root / 'AGENTS.md'
        target.write_bytes(b'instructions')
        modes = {target.name: harness_state.current_mode(target)}
        journal = transaction.prepare_transaction(self.root, {target.name: 'updated'}, {target.name: 'update'},
            {target.name: harness_state.digest_bytes(target.read_bytes())}, modes, modes, [])
        backup = self.root / journal['operations'][0]['backup']
        note = backup.parent / 'notes.txt'
        note.write_bytes(b'outside')
        with self.assertRaisesRegex(transaction.TransactionError, 'unlisted'):
            transaction.apply_transaction(self.root, journal)
        self.assertEqual(note.read_bytes(), b'outside')
        self.assertEqual(backup.read_bytes(), b'instructions')
        note.unlink()
        backup.write_bytes(b'edited backup')
        with self.assertRaisesRegex(transaction.TransactionError, 'before cleanup'):
            transaction.recover_transaction(self.root)
        self.assertEqual(backup.read_bytes(), b'edited backup')
        backup.write_bytes(b'instructions')
        self.assertTrue(transaction.recover_transaction(self.root)['cleaned'])

    def test_orphan_cleanup_does_not_delete_unlisted_files(self):
        """Orphans lack proof of ownership, including under nested empty directories."""
        note = self.root / '.harness/transactions/orphan/notes.txt'
        note.parent.mkdir(parents=True)
        note.write_bytes(b'keep')
        self.assertFalse(transaction.inspect_transaction(self.root)['cleanupAllowed'])
        with self.assertRaisesRegex(transaction.TransactionError, 'unverified'):
            transaction.clean_orphaned_workspace(self.root)
        self.assertEqual(note.read_bytes(), b'keep')

    def test_new_file_cannot_displace_a_concurrent_identical_create(self):
        """A pending publication identifies a different file from an outside create."""
        journal = self.prepare('alpha')
        target = self.root / journal['operations'][0]['path']
        write = transaction._write_journal
        def race(root, current):
            """Create the competing file after write intent is durable."""
            write(root, current)
            if current['state'] == 'applying' and current['publications']:
                target.write_bytes(b'alpha')
        with mock.patch.object(transaction, '_write_journal', side_effect=race):
            with self.assertRaisesRegex(transaction.TransactionError, 'ownership is unconfirmed'):
                transaction.apply_transaction(self.root, journal)
        self.assertEqual(target.read_bytes(), b'alpha')
        self.assertTrue(transaction.journal_path(self.root).exists())

    def test_link_publication_is_exclusive_and_never_falls_back_to_overwrite(self):
        """Exercise real hard links and synthetic unsupported-filesystem behavior."""
        staged = self.root / 'staged'
        staged.write_bytes(b'staged')
        target = self.root / 'new'
        harness_state._publish_link(staged, target)
        self.assertTrue(staged.samefile(target))
        target.unlink()
        target.write_bytes(b'outside')
        with self.assertRaises(FileExistsError):
            harness_state._publish_link(staged, target)
        with mock.patch.object(os, 'link', side_effect=OSError(errno.ENOTSUP, 'unsupported')):
            with self.assertRaisesRegex(ValueError, 'supporting same-directory hard links'):
                harness_state._publish_link(staged, target)
        self.assertEqual(target.read_bytes(), b'outside')
        self.assertEqual(staged.read_bytes(), b'staged')

    def test_project_journal_does_not_require_exchange_support(self):
        """Allow a new project on mounts without atomic replacement of user files."""
        with mock.patch.object(harness_state, '_exchange_file', side_effect=AssertionError('unsupported mount')):
            result = transaction.apply_transaction(self.root, self.prepare('alpha', 'beta'))
        self.assertEqual(result['writes'], 2)
        self.assertIsNone(harness_state.transaction_status(self.root))

    def test_journal_changed_immediately_before_publication_is_not_replaced(self):
        """A late edit must survive internal journal replacement on every platform."""
        journal = self.prepare('alpha')
        path = transaction.journal_path(self.root)
        original = harness_state.atomic_write_bytes
        def edit(target, data, **options):
            """Insert an independent edit during the journal write."""
            if target == path:
                path.write_bytes(b'outside journal')
            original(target, data, **options)
        with mock.patch.object(harness_state, 'atomic_write_bytes', side_effect=edit):
            with self.assertRaisesRegex(transaction.TransactionError, 'changed before replacement'):
                transaction._write_journal(self.root, {**journal, 'state': 'applying'})
        self.assertEqual(path.read_bytes(), b'outside journal')

    def test_update_preserves_an_edit_at_the_atomic_exchange(self):
        """Preserve the displaced file even when a change occurs after the final read."""
        target = self.root / 'AGENTS.md'
        target.write_bytes(b'instructions')
        expected = (harness_state.digest_bytes(target.read_bytes()), harness_state.current_mode(target))
        exchange = harness_state._exchange_file
        def race(staged, path):
            """Write the external revision at the exchange boundary."""
            path.write_bytes(b'outside')
            return exchange(staged, path)
        with mock.patch.object(harness_state, '_exchange_file', side_effect=race):
            with self.assertRaisesRegex(harness_state.StateError, 'displaced file preserved'):
                harness_state.atomic_write_bytes(target, b'planned', expected=expected)
        self.assertIn(b'outside', [path.read_bytes() for path in self.root.iterdir() if path.is_file()])

    def test_a_journal_cannot_claim_its_own_backups_are_orphaned(self):
        """Derive orphaned status from journal absence, never a journal's state field."""
        journal = self.prepare('alpha')
        stage = self.root / journal['operations'][0]['stage']
        path = transaction.journal_path(self.root)
        for state in ('orphaned-workspace', 'orphaned-removal-workspace'):
            path.write_text(json.dumps({**journal, 'state': state}), encoding='utf-8')
            self.assertEqual(harness_state.transaction_status(self.root)['state'], 'invalid')
            self.assertFalse(transaction.inspect_transaction(self.root)['cleanupAllowed'])
            with self.assertRaises(transaction.TransactionError):
                transaction.clean_orphaned_workspace(self.root)
            self.assertEqual(stage.read_bytes(), b'alpha')
        with mock.patch.object(harness_state, 'transaction_status', return_value={'state': 'orphaned-workspace'}):
            self.assertFalse(transaction.inspect_transaction(self.root)['cleanupAllowed'])
            with self.assertRaisesRegex(transaction.TransactionError, 'journal appeared'):
                transaction.clean_orphaned_workspace(self.root)
        self.assertEqual(stage.read_bytes(), b'alpha')

    def test_other_preparation_cannot_replace_journal_during_failed_apply(self):
        first = self.prepare('alpha', 'beta')
        attempted, finished = threading.Event(), threading.Event()
        result, errors = [], []
        def prepare_second():
            attempted.set()
            try:
                result.append(self.prepare('gamma'))
            except Exception as error:
                errors.append(error)
            finally:
                finished.set()
        worker = threading.Thread(target=prepare_second)
        write = harness_state.atomic_write_bytes
        def fail_second(path, data, **kwargs):
            if path == self.root / '.agents/skills/alpha/SKILL.md':
                write(path, data, **kwargs)
                worker.start()
                self.assertTrue(attempted.wait(2))
                self.assertFalse(finished.wait(.15))
                return
            if path == self.root / '.agents/skills/beta/SKILL.md':
                raise OSError('injected second write failure')
            write(path, data, **kwargs)
        try:
            with mock.patch.object(harness_state, 'atomic_write_bytes', side_effect=fail_second):
                with self.assertRaisesRegex(transaction.TransactionError, 'was rolled back.*removed=1'):
                    transaction.apply_transaction(self.root, first)
        finally:
            if worker.ident is not None:
                worker.join(timeout=12)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(result), 1)
        self.assertFalse((self.root / '.agents/skills/alpha/SKILL.md').exists())
        self.assertEqual(transaction.load_journal(self.root)['transactionId'], result[0]['transactionId'])
        transaction.apply_transaction(self.root, result[0])
        self.assertIsNone(harness_state.transaction_status(self.root))

    def test_stale_handle_cannot_apply_recover_or_clean_a_new_transaction(self):
        first = self.prepare('alpha')
        transaction.recover_transaction(self.root)
        second = self.prepare('beta')
        before = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        for action in (lambda: transaction.apply_transaction(self.root, first),
                       lambda: transaction.recover_transaction(self.root, expected_id=first['transactionId']),
                       lambda: transaction._cleanup_transaction(self.root, first),
                       lambda: transaction._write_journal(self.root, first)):
            with self.assertRaisesRegex(transaction.TransactionError, 'ownership changed'):
                action()
            self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
        transaction.apply_transaction(self.root, second)

    def test_recovery_rechecks_later_targets_after_each_restoration(self):
        paths = ['.agents/skills/alpha/SKILL.md', '.agents/skills/beta/SKILL.md']
        for relative in paths:
            target = self.root / relative
            target.parent.mkdir(parents=True)
            target.write_bytes(b'original')
        outputs = dict.fromkeys(paths, 'updated')
        modes = {path: harness_state.current_mode(self.root / path) for path in paths}
        journal = transaction.prepare_transaction(self.root, outputs, dict.fromkeys(paths, 'update'),
            dict.fromkeys(paths, harness_state.digest_bytes(b'original')), modes, modes, [])
        journal['state'] = 'applying'
        for relative in paths:
            (self.root / relative).write_bytes(b'updated')
            journal['applied'].append(relative)
            journal['publications'].append(harness_state.file_identity(self.root / relative))
        transaction._write_journal(self.root, journal)
        write = harness_state.atomic_write_bytes
        def external_edit_after_first_restore(path, data, **kwargs):
            write(path, data, **kwargs)
            if path == self.root / paths[1]:
                (self.root / paths[0]).write_bytes(b'external edit during recovery')
        with mock.patch.object(harness_state, 'atomic_write_bytes', side_effect=external_edit_after_first_restore):
            with self.assertRaisesRegex(transaction.TransactionError, 'changed during recovery'):
                transaction.recover_transaction(self.root)
        self.assertEqual((self.root / paths[0]).read_bytes(), b'external edit during recovery')
        self.assertEqual((self.root / paths[1]).read_bytes(), b'original')
        self.assertEqual(transaction.load_journal(self.root)['transactionId'], journal['transactionId'])
        (self.root / paths[0]).write_bytes(b'updated')
        self.assertEqual(transaction.recover_transaction(self.root)['restored'], 1)
        self.assertIsNone(harness_state.transaction_status(self.root))

    def test_same_id_with_a_changed_contract_cannot_be_overwritten(self):
        journal = self.prepare('alpha')
        path = transaction.journal_path(self.root)
        changed = json.loads(path.read_text())
        changed['operations'][0]['desiredSha256'] = 'f' * 64
        path.write_text(json.dumps(changed))
        before = path.read_bytes()
        with self.assertRaisesRegex(transaction.TransactionError, 'contract changed'):
            transaction._write_journal(self.root, journal)
        self.assertEqual(path.read_bytes(), before)

    def test_default_project_lock_does_not_require_home_writes(self):
        import harness_eval_lock
        from unittest.mock import patch
        environment = {key: value for key, value in os.environ.items() if key != 'HARNESS_LOCK_HOME'}
        with patch.dict(os.environ, environment, clear=True), patch.object(harness_eval_lock.tempfile, 'gettempdir', return_value=str(self.root.parent)):
            with transaction.project_lock(self.root):
                with transaction.project_lock(self.root):
                    self.assertEqual(list(self.root.iterdir()), [])
            self.assertEqual(len(list(self.root.parent.glob('harness-project-locks-*/*.lock'))), 1)

    @unittest.skipUnless(os.name == 'posix', 'native symlink fixture')
    def test_orphan_cleanup_refuses_a_linked_control_parent_or_workspace(self):
        external = self.root.parent / 'external'
        (external / 'transactions').mkdir(parents=True)
        original = external / 'transactions/user-backup.txt'
        original.write_bytes(b'preserve outside backup')
        for linked_parent in (True, False):
            with self.subTest(linked_parent=linked_parent):
                if linked_parent:
                    link = self.root / '.harness'
                    link.symlink_to(external, target_is_directory=True)
                else:
                    (self.root / '.harness').mkdir()
                    link = self.root / '.harness/transactions'
                    link.symlink_to(external / 'transactions', target_is_directory=True)
                try:
                    self.assertFalse(transaction.inspect_transaction(self.root)['cleanupAllowed'])
                    with self.assertRaisesRegex(ValueError, 'symlink or reparse point'):
                        transaction.clean_orphaned_workspace(self.root)
                    self.assertEqual(original.read_bytes(), b'preserve outside backup')
                finally:
                    link.unlink()

    @unittest.skipUnless(os.name == 'posix', 'native symlink fixture')
    def test_apply_rechecks_parent_links_and_defers_rollback_until_the_path_is_restored(self):
        external = self.root.parent / 'external'
        external.mkdir()
        sentinel = external / 'user.txt'
        sentinel.write_bytes(b'preserve outside content')
        journal = self.prepare('alpha', 'beta')
        link = self.root / '.agents/skills/beta'
        write = harness_state.atomic_write_bytes
        def redirect_next_parent(path, data, **kwargs):
            write(path, data, **kwargs)
            if path == self.root / '.agents/skills/alpha/SKILL.md':
                link.symlink_to(external, target_is_directory=True)
        with mock.patch.object(harness_state, 'atomic_write_bytes', side_effect=redirect_next_parent):
            with self.assertRaisesRegex(transaction.TransactionError, 'automatic recovery failed.*symlink or reparse point'):
                transaction.apply_transaction(self.root, journal)
        self.assertEqual(list(external.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b'preserve outside content')
        pending = json.loads((self.root / '.harness/transaction.json').read_text())
        self.assertEqual(pending['state'], 'recovery-required')
        link.unlink()
        self.assertEqual(transaction.recover_transaction(self.root)['removed'], 1)
        self.assertFalse((self.root / '.agents/skills/alpha/SKILL.md').exists())
        self.assertFalse((external / 'SKILL.md').exists())

    @unittest.skipUnless(os.name == 'posix', 'native symlink fixture')
    def test_recovery_rechecks_parent_links_after_each_restoration(self):
        paths = ['.agents/skills/alpha/SKILL.md', '.agents/skills/beta/SKILL.md']
        for relative in paths:
            target = self.root / relative
            target.parent.mkdir(parents=True)
            target.write_bytes(b'original')
        external = self.root.parent / 'external'
        external.mkdir()
        (external / 'SKILL.md').write_bytes(b'updated')
        modes = {path: harness_state.current_mode(self.root / path) for path in paths}
        journal = transaction.prepare_transaction(self.root, dict.fromkeys(paths, 'updated'), dict.fromkeys(paths, 'update'),
            dict.fromkeys(paths, harness_state.digest_bytes(b'original')), modes, modes, [])
        journal['state'] = 'applying'
        for relative in paths:
            (self.root / relative).write_bytes(b'updated')
            journal['applied'].append(relative)
            journal['publications'].append(harness_state.file_identity(self.root / relative))
        transaction._write_journal(self.root, journal)
        parent = (self.root / paths[0]).parent
        saved = parent.with_name('saved-alpha')
        write = harness_state.atomic_write_bytes
        def redirect_next_parent(path, data, **kwargs):
            write(path, data, **kwargs)
            if path == self.root / paths[1]:
                parent.rename(saved)
                parent.symlink_to(external, target_is_directory=True)
        with mock.patch.object(harness_state, 'atomic_write_bytes', side_effect=redirect_next_parent):
            with self.assertRaisesRegex(ValueError, 'symlink or reparse point'):
                transaction.recover_transaction(self.root)
        self.assertEqual((external / 'SKILL.md').read_bytes(), b'updated')
        self.assertTrue((self.root / '.harness/transaction.json').is_file())
        parent.unlink()
        saved.rename(parent)
        self.assertEqual(transaction.recover_transaction(self.root)['restored'], 1)
        self.assertEqual((self.root / paths[0]).read_bytes(), b'original')


if __name__ == '__main__':
    unittest.main()
