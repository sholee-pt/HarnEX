"""Exercise missing ownership and reviewed activation recovery across CLI and helper paths."""

import json
import os
from pathlib import Path
import unittest
from unittest import mock

import test_cli_project as fixtures
from test_harness_tools import harness_apply, harness_state, harness_transaction, minimal_plan


class PointerRecoveryTests(unittest.TestCase):
    setUp = fixtures.ProjectCliTests.setUp
    run_cli = fixtures.ProjectCliTests.run_cli

    def copy_instructions(self, relative="AGENTS.md"):
        """Copy just the visible instruction file from a previously configured workspace."""
        source = self.base / "source"
        source.mkdir()
        harness_apply.apply_application(harness_apply.build_application(source, minimal_plan(source)))
        self.block = harness_state.content_for_entry(source / "AGENTS.md", "managed-block").replace(b"\n", b"\r\n")
        self.before = b"\xef\xbb\xbf# Original instructions\r\n"
        self.after = b"\r\nKeep the original ending."
        self.path = self.root / relative
        self.path.write_bytes(self.before + self.block + self.after)
        self.destination = self.base / "backup outside project"
        self.preview = ("recover-pointer", "--backup-dir", str(self.destination))

    def test_generator_only_with_missing_project_files_fails_before_model_or_writes(self):
        """Report the same conflict across diagnostics, setup and generator removal."""
        self.assertEqual(self.run_cli("init", "--install-only", tty=False)[0], 0)
        self.copy_instructions()
        before = fixtures.snapshot(self.root)
        self.assertIn("AGENTS.md", str(harness_state.status_report(self.root)["errors"]))
        for command in (("status",), ("doctor",), ("init",), ("init", "--install-only"), ("config",),
                        ("reset", "--yes"), ("remove", "--include-generator", "--yes")):
            with self.subTest(command=command):
                status, output, error = self.run_cli(*command)
                self.assertNotEqual(status, 0)
                self.assertIn("AGENTS.md", output + error)
                self.assertIn("recover-pointer", output + error)
                if command == ("status",):
                    self.assertEqual(json.loads(output)["state"], "unowned-artifacts")
        self.codex.assert_not_called()
        self.assertEqual(before, fixtures.snapshot(self.root))

    def test_review_backup_detach_and_reconfigure_preserve_user_bytes(self):
        """Recreate a single owned pointer after moving only the original visible file."""
        self.copy_instructions()
        original = self.path.read_bytes()
        before = fixtures.snapshot(self.root)
        status, output, error = self.run_cli(*self.preview, tty=False)
        self.assertEqual(status, 0, error)
        plan = json.loads(output)
        self.assertEqual(plan["block"].encode(), self.block)
        self.assertFalse(self.destination.exists())
        self.assertEqual(before, fixtures.snapshot(self.root))
        confirmation = (*self.preview, "--confirm", plan["planDigest"])
        status, output, error = self.run_cli(*confirmation, tty=False)
        self.assertEqual(status, 0, error)
        backup = Path(json.loads(output)["backup"])
        self.assertEqual(backup.parent, self.destination)
        self.assertEqual(backup.read_bytes(), original)
        self.assertEqual(self.path.read_bytes(), self.before + self.after)
        self.assertFalse((self.root / ".harness/manifest.json").exists())
        self.assertIsNone(harness_state.transaction_status(self.root))
        self.assertNotEqual(self.run_cli(*confirmation, tty=False)[0], 0)
        os.environ["FAKE_CODEX_MODE"] = "generate"
        status, output, error = self.run_cli("init")
        self.assertEqual(status, 0, output + error)
        self.assertEqual(self.path.read_bytes().count(harness_state.BEGIN_MARKER.encode()), 1)
        self.assertEqual(harness_state.instruction_user_content(self.path.read_bytes()), self.before + self.after)
        self.assertEqual(self.run_cli("doctor")[0], 0)
        self.assertNotEqual(self.run_cli(*self.preview)[0], 0)

    def test_confirmation_binds_source_and_external_destination(self):
        """Prevent reuse of a preview with a changed file or a substituted backup location."""
        self.copy_instructions()
        digest = json.loads(self.run_cli(*self.preview)[1])["planDigest"]
        for destination in (self.root, self.root / "dir", self.base / ".git", self.base / "other"):
            self.assertNotEqual(self.run_cli("recover-pointer", "--backup-dir", str(destination), "--confirm", digest)[0], 0)
        self.path.write_bytes(self.path.read_bytes() + b"\nNew user instructions")
        before = fixtures.snapshot(self.root)
        self.assertNotEqual(self.run_cli(*self.preview, "--confirm", digest)[0], 0)
        self.assertEqual(before, fixtures.snapshot(self.root))
        self.assertFalse(self.destination.exists())

    def test_invalid_or_inactive_markers_and_remaining_files_require_manual_review(self):
        """Reject partial, duplicated, unknown, masked and ambiguous activation blocks."""
        self.copy_instructions()
        begin, end = harness_state.BEGIN_MARKER.encode(), harness_state.END_MARKER.encode()
        for content in (begin, end, end + begin, self.block * 2, begin + b"$project-harness" + end,
                        self.block.replace(b"Maintenance is opt-in", b"Edited")):
            self.path.write_bytes(content)
            self.assertNotEqual(self.run_cli(*self.preview)[0], 0)
            self.assertEqual(self.path.read_bytes(), content)
        self.path.write_bytes(self.block)
        override = self.root / "AGENTS.override.md"
        override.write_text("User override", encoding="utf-8")
        self.assertNotEqual(self.run_cli(*self.preview)[0], 0)
        with self.assertRaisesRegex(harness_apply.PlanError, "AGENTS.md"):
            harness_apply.build_application(self.root, minimal_plan(self.root))
        override.write_bytes(self.block)
        self.assertNotEqual(self.run_cli(*self.preview)[0], 0)
        override.unlink()
        router = self.root / ".agents/skills/project-harness/SKILL.md"
        router.parent.mkdir(parents=True)
        router.write_bytes(b"unowned")
        self.assertNotEqual(self.run_cli(*self.preview)[0], 0)
        self.assertEqual(router.read_bytes(), b"unowned")
        self.assertFalse(self.destination.exists())

    def test_configured_fallback_and_interrupted_recovery(self):
        """Preserve an active fallback on a failed backup or intervening removal journal."""
        self.copy_instructions("GUIDE.md")
        config = self.root / ".codex/config.toml"
        config.parent.mkdir()
        config.write_text('project_doc_fallback_filenames = ["GUIDE.md"]\n', encoding="utf-8")
        plan = json.loads(self.run_cli(*self.preview)[1])
        self.assertEqual(plan["instructionFile"], "GUIDE.md")
        confirmation = (*self.preview, "--confirm", plan["planDigest"])
        before = fixtures.snapshot(self.root)
        with mock.patch("harness_cli.lifecycle.tempfile.NamedTemporaryFile", side_effect=OSError("backup failed")):
            self.assertNotEqual(self.run_cli(*confirmation)[0], 0)
        self.assertEqual(before, fixtures.snapshot(self.root))
        (self.root / ".harness/removals").mkdir(parents=True)
        self.assertNotEqual(self.run_cli(*confirmation)[0], 0)
        self.assertEqual(before, fixtures.snapshot(self.root))

    def test_helper_rechecks_new_ownership_conflicts_after_planning(self):
        """Stop a stale plan even if an unowned lower-priority pointer appears later."""
        (self.root / "AGENTS.override.md").write_bytes(b"User instructions")
        application = harness_apply.build_application(self.root, minimal_plan(self.root))
        self.copy_instructions()
        before = fixtures.snapshot(self.root)
        with self.assertRaisesRegex(harness_apply.PlanError, "AGENTS.md"):
            harness_apply.apply_application(application)
        self.assertEqual(before, fixtures.snapshot(self.root))

    def test_invalid_transaction_metadata_remains_a_conflict(self):
        """Keep non-text or malformed journals for explicit review."""
        path = self.root / ".harness/transaction.json"
        path.parent.mkdir()
        for content in (b"\xff", b'{"state": []}'):
            path.write_bytes(content)
            with self.assertRaises(harness_transaction.TransactionError):
                harness_transaction.load_journal(self.root)
            self.assertNotEqual(self.run_cli("init", "--install-only")[0], 0)
            self.assertEqual(path.read_bytes(), content)

    def test_reset_stops_before_removing_files_when_router_contains_user_notes(self):
        """Keep the current installation intact when a reset cannot finish safely."""
        harness_apply.apply_application(harness_apply.build_application(self.root, minimal_plan(self.root)))
        notes = self.root / ".agents/skills/project-harness/notes.txt"
        notes.write_bytes(b"User notes")
        before = fixtures.snapshot(self.root)
        status, output, error = self.run_cli("reset", "--yes")
        self.assertNotEqual(status, 0)
        self.assertIn("Unowned project router", output + error)
        self.assertEqual(before, fixtures.snapshot(self.root))
        self.codex.assert_not_called()

    def test_late_router_notes_invalidate_the_reset_confirmation(self):
        """Stop if a file appears after reset approval but before removal."""
        from harness_cli import lifecycle
        harness_apply.apply_application(harness_apply.build_application(self.root, minimal_plan(self.root)))
        plan = lifecycle.remove_project(self.root, source_root=fixtures.REPO_ROOT)
        (self.root / ".agents/skills/project-harness/notes.txt").write_bytes(b"Notes")
        before = fixtures.snapshot(self.root)
        with self.assertRaisesRegex(lifecycle.LifecycleError, "changed after the preview"):
            lifecycle.remove_project(self.root, source_root=fixtures.REPO_ROOT, dry_run=False, expected_plan=plan["planDigest"])
        self.assertEqual(before, fixtures.snapshot(self.root))

    def test_reset_refuses_to_expose_a_second_unowned_pointer(self):
        """Detect a dormant orphan before removing the active owned override."""
        override = self.root / "AGENTS.override.md"
        override.write_bytes(b"User override\n")
        harness_apply.apply_application(harness_apply.build_application(self.root, minimal_plan(self.root)))
        self.copy_instructions()
        before = fixtures.snapshot(self.root)
        for command in (("doctor",), ("reset", "--yes"), ("remove", "--yes")):
            status, output, error = self.run_cli(*command)
            self.assertNotEqual(status, 0, command)
            self.assertIn("AGENTS.md", output + error)
        self.assertEqual(before, fixtures.snapshot(self.root))
        self.codex.assert_not_called()

    @unittest.skipIf(os.name == "nt", "Case-sensitive POSIX fallback names")
    def test_lowercase_fallback_is_distinct_on_case_sensitive_filesystems(self):
        """Inspect every configured spelling that can denote a different instruction."""
        self.copy_instructions("agents.md")
        if (self.root / "AGENTS.md").exists():
            self.skipTest("Case-insensitive filesystem")
        config = self.root / ".codex/config.toml"
        config.parent.mkdir()
        config.write_text('project_doc_fallback_filenames = ["agents.md"]\n', encoding="utf-8")
        self.assertEqual(harness_state.marked_instructions(self.root), ["agents.md"])
        self.assertNotEqual(self.run_cli("init", "--install-only")[0], 0)
