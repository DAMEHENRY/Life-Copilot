"""Private Inbox routing and newest-first, lossless run history."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import copilot, inbox_flush


class TestLogOrder(unittest.TestCase):
    def test_migration_preserves_whole_runs_and_reverses_legacy_same_day_order(self):
        prefix = "# Log\n\nNotes\n\n---\n\n"
        a = "## 2026-01-02 Partial Flush\n\n- first\n- second\n### More\nnotes"
        b = "## 2026-01-02 Audit\n- next"
        c = "## 2026-01-04 Flush (more)\n- last"
        log = prefix + a + "\n\n\n" + b + "\n\n" + c + "\n"
        ordered = inbox_flush.ordered_log(log)
        self.assertEqual(ordered, prefix + c + "\n\n\n" + b + "\n\n" + a + "\n")
        self.assertEqual(inbox_flush.ordered_log(ordered), ordered)

    def test_same_day_first_and_backfill_goes_in_place(self):
        log = "# Log\n\n## 2026-05-20 Flush\n- item\n\n## 2026-05-10 Audit\n- audit"
        for day, label in [(15, "old"), (15, "new"), (20, "later")]:
            log = inbox_flush.ordered_log(log, f"## 2026-05-{day} Flush\n- {label}")
        self.assertEqual([s for s in log.splitlines() if s.startswith("- ")],
                         ["- later", "- item", "- new", "- old", "- audit"])
        self.assertEqual(log, inbox_flush.ordered_log(log))

    def test_unknown_headings_never_get_folded_into_another_run(self):
        with self.assertRaises(ValueError):
            inbox_flush.ordered_log("## 2026-05-01 Flush\n\n## Heading without a date\n")


class TestInboxFlush(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        root_patch = patch.object(copilot, "ROOT", self.root)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        self.inbox = self.root / "inbox"
        self.inbox.mkdir()
        self.log = self.inbox / "flush-log.md"
        self.original = "# Log\n\n## 2026-02-02 Flush\n- alpha\n\n## 2026-02-07 Audit\n- beta\n"
        self.log.write_text(self.original)
        self.source = self.inbox / "测试 文件.pdf"
        self.source.write_bytes(b"\x00private\xff")
        self.dest = self.root / "resources" / "reading" / "example.pdf"
        self.item = {"source": "inbox/测试 文件.pdf", "destination": "resources/reading/example.pdf",
                     "reason": "course reading"}

    def command(self, *args):
        parsed = copilot.build_parser().parse_args(args)
        with redirect_stdout(io.StringIO()) as output:
            parsed.func(parsed)
        return output.getvalue()

    def flush(self, *moves, dry=False):
        p = self.root / "moves.json"
        p.write_text(json.dumps({"moves": list(moves)}))
        return self.command("flush-inbox", "--date", "2026-02-07", "--input-file", str(p),
                            *(["--dry-run"] if dry else []))

    def test_sort_only_backed_up_and_idempotent(self):
        self.command("sort-flush-log", "--dry-run")
        self.assertEqual(self.log.read_text(), self.original)
        self.assertFalse((self.root / "journal").exists())
        self.command("sort-flush-log")
        self.assertIn("unchanged", self.command("sort-flush-log"))
        snapshots = list((self.root / "journal/.history/inbox").glob("*.md"))
        self.assertEqual([s.read_text() for s in snapshots], [self.original])
        self.assertTrue(self.source.exists())

    def test_dry_run_then_file_and_log_exactly_once(self):
        data = self.source.read_bytes()
        self.assertIn("preview", self.flush(self.item, dry=True))
        self.assertTrue(self.source.exists())
        self.assertFalse(self.dest.parent.exists())
        self.assertEqual(self.log.read_text(), self.original)
        self.flush(self.item)
        self.assertFalse(self.source.exists())
        self.assertEqual(self.dest.read_bytes(), data)
        log = self.log.read_text()
        self.assertLess(log.index("course reading"), log.index("beta"))
        self.assertIn(inbox_flush._file_hash(self.dest), log)
        with self.assertRaises(ValueError):
            self.flush(self.item)
        self.assertEqual(self.log.read_text(), log)

    def test_private_paths_only_and_all_preflight_before_moving(self):
        (self.root / "resources").mkdir()
        (self.root / "resources" / "linked").symlink_to(self.inbox)
        (self.inbox / "00-readme.md").write_text("control")
        for edit in [
            {"source": "inbox/00-readme.md"}, {"source": "inbox/flush-log.md"},
            {"source": "outside/item.md"}, {"source": "inbox/../inbox/测试 文件.pdf"},
            {"destination": "resources/linked/a"}, {"destination": "resources/../a"},
            {"destination": "/tmp/elsewhere"}, {"destination": "prompts/a.md"},
            {"sha256": "wrong"}, {"reason": "bad\n## new section"},
        ]:
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                self.flush(dict(self.item, **edit))
        with self.assertRaises(ValueError):
            self.flush(self.item, self.item)
        self.assertTrue(self.source.exists())
        self.assertEqual(self.log.read_text(), self.original)

    def test_public_quant_path_denied_even_in_an_allowed_tree(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        (self.root / ".gitignore").write_text("resources/\n")
        with self.assertRaisesRegex(ValueError, "git-ignored"):
            self.flush(dict(self.item, destination="quant/public.md"))
        self.flush(self.item)
        self.assertTrue(self.dest.exists())

    def test_existing_destination_and_late_collision_do_not_overwrite(self):
        self.dest.parent.mkdir(parents=True)
        self.dest.write_bytes(b"keep me")
        with self.assertRaises(FileExistsError):
            self.flush(self.item)
        with self.assertRaises(FileExistsError):
            inbox_flush._move(self.source, self.dest)
        self.assertEqual(self.dest.read_bytes(), b"keep me")
        self.assertTrue(self.source.exists())
        self.assertEqual(self.log.read_text(), self.original)

    def test_no_source_loss_if_log_write_fails(self):
        other = self.inbox / "item"
        other.write_text("data")
        with patch.object(copilot, "_write_text_atomic", side_effect=OSError("disk")), self.assertRaises(OSError):
            self.flush(self.item, dict(self.item, source="inbox/item", destination="seeds/item"))
        self.assertFalse(self.dest.exists())
        self.assertTrue(self.source.is_file())
        self.assertEqual(other.read_text(), "data")
        self.assertEqual(self.log.read_text(), self.original)

    def test_source_changed_after_planning_stays_in_inbox(self):
        plan = inbox_flush.plan_moves(self.root, {"moves": [self.item]})
        self.source.write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "changed"):
            inbox_flush.flush(self.root, copilot.parse_date_str("2026-02-07"), plan, copilot._write_text_atomic)
        self.assertFalse(self.dest.exists())
        self.assertEqual(self.source.read_bytes(), b"edited")

    def test_rollback_preserves_new_incoming_file_and_restores_other_sources(self):
        other = self.inbox / "new.md"
        other.write_text("original")

        def incoming_during_write(*args):
            other.write_text("later arrival")
            raise OSError("disk")

        with patch.object(copilot, "_write_text_atomic", side_effect=incoming_during_write):
            with self.assertRaisesRegex(OSError, "incomplete rollback"):
                self.flush(self.item, dict(self.item, source="inbox/new.md", destination="seeds/new.md"))
        self.assertEqual(other.read_text(), "later arrival")
        self.assertEqual((self.root / "seeds/new.md").read_text(), "original")
        self.assertTrue(self.source.exists())
        self.assertFalse(self.dest.exists())
        self.assertEqual(self.log.read_text(), self.original)

    def test_rename_failure_does_not_leave_placeholder(self):
        with patch.object(os, "replace", side_effect=OSError("failure")), self.assertRaises(OSError):
            self.flush(self.item)
        self.assertTrue(self.source.is_file())
        self.assertFalse(self.dest.exists())
