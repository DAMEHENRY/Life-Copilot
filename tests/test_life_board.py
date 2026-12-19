"""Focused unittest coverage for Life Board audit/writeback helpers."""

from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(str(ROOT))

from scripts import copilot as copilot_module
from scripts.copilot import (
    audit_life_board,
    clear_life_board_patch,
    cmd_clear_life_board_patch,
    cmd_stage_life_board_patch,
    cmd_writeback_life_board,
    life_board_pending_patch_path,
    parse_life_board_last_updated,
    stage_life_board_patch,
    validate_life_board_text,
)


def _board_text(
    last_updated: str = "2026-06-04",
    status_line: str | None = "- **Status**: `active`",
) -> str:
    lines = [
        "# Life Board",
        "",
        "> Slow-variable active context map.",
        "",
        "---",
        "",
        "## Study / Reading",
        "",
        "- **Active question**: What does Henry retain from reading?",
        "- **Next artifact**: Write one short reflection.",
        "- **Stop condition**: The reading slot is stable.",
    ]
    if status_line is not None:
        lines.append(status_line)
    lines += [
        "",
        "---",
        "",
        "## Seeds",
        "",
        "Seed inventory lives in [[seeds/00-index|seeds/00-index]].",
        "",
        "---",
        "",
        f"*Last updated: [[{last_updated}]]*",
        "",
    ]
    return "\n".join(lines)


class TestLifeBoard(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.board_path = self.root / "life-board.md"
        self.journal_dir = self.root / "journal"
        self.patchers = [
            patch.object(copilot_module, "LIFE_BOARD_FILE", self.board_path),
            patch.object(copilot_module, "JOURNAL_DIR", self.journal_dir),
        ]
        for patcher in self.patchers:
            patcher.start()

    def tearDown(self) -> None:
        for patcher in reversed(self.patchers):
            patcher.stop()
        self.temp.cleanup()

    def set_board(self, text: str) -> None:
        self.board_path.write_text(text, encoding="utf-8")

    def write_journal(self, target: date, content: str) -> Path:
        path = (
            self.journal_dir
            / target.strftime("%Y")
            / target.strftime("%m")
            / f"{target.isoformat()}.md"
        )
        path.parent.mkdir(parents=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_parse_last_updated_wikilink_date(self):
        self.assertEqual(
            parse_life_board_last_updated(_board_text("2026-06-04")),
            date(2026, 6, 4),
        )

    def test_audit_due_after_seven_days(self):
        self.set_board(_board_text("2026-06-04"))
        result = audit_life_board(date(2026, 6, 11))
        self.assertTrue(result["needs_audit"])
        self.assertTrue(result["due"])
        self.assertEqual(result["last_updated"], "2026-06-04")
        self.assertEqual(result["days_since_update"], 7)
        self.assertIn("last_updated_older_than_7_days", result["reasons"])

    def test_audit_triggers_on_explicit_diary_board_mention(self):
        self.set_board(_board_text("2026-07-05"))
        self.write_journal(
            date(2026, 7, 7),
            "#diary\n\nToday I need to discuss this board 机制 and review.\n",
        )
        result = audit_life_board(date(2026, 7, 7))
        self.assertTrue(result["needs_audit"])
        self.assertFalse(result["due"])
        self.assertTrue(result["explicit_trigger"])
        self.assertIn("journal_explicit_trigger", result["reasons"])

    def test_audit_noop_when_recent_and_no_trigger(self):
        self.set_board(_board_text("2026-07-06"))
        self.write_journal(
            date(2026, 7, 7),
            "#diary\n\n普通一天，没有项目审计。\n",
        )
        result = audit_life_board(date(2026, 7, 7))
        self.assertFalse(result["needs_audit"])
        self.assertFalse(result["due"])
        self.assertFalse(result["explicit_trigger"])
        self.assertEqual(result["reasons"], [])

    def test_invalid_board_missing_status_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "missing field: Status"):
            validate_life_board_text(_board_text(status_line=None))

    def test_writeback_rejects_invalid_board_without_overwriting(self):
        self.set_board(_board_text("2026-06-04"))
        original = self.board_path.read_text(encoding="utf-8")
        input_path = self.root / "replacement.md"
        input_path.write_text(_board_text(status_line=None), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "missing field: Status"):
            cmd_writeback_life_board(
                SimpleNamespace(date="2026-07-07", input_file=str(input_path))
            )
        self.assertEqual(self.board_path.read_text(encoding="utf-8"), original)

    def test_writeback_valid_board_updates_last_updated(self):
        self.set_board(_board_text("2026-06-04"))
        input_path = self.root / "replacement.md"
        input_path.write_text(_board_text("2026-06-04"), encoding="utf-8")
        cmd_writeback_life_board(
            SimpleNamespace(date="2026-07-07", input_file=str(input_path))
        )
        updated = self.board_path.read_text(encoding="utf-8")
        self.assertIn("*Last updated: [[2026-07-07]]*", updated)
        self.assertNotIn("*Last updated: [[2026-06-04]]*", updated)

    def test_audit_catches_stale_active_track_even_when_global_last_updated_is_recent(self):
        board = "\n".join(
            [
                "# Life Board",
                "",
                "---",
                "",
                "## Fresh Track",
                "",
                "- **Active question**: Active fresh?",
                "- **Next artifact**: Keep going.",
                "- **Stop condition**: Done.",
                "- **Status**: `active` — updated [[2026-07-06]].",
                "",
                "---",
                "",
                "## Old Active Track",
                "",
                "- **Active question**: Still valid?",
                "- **Next artifact**: Check.",
                "- **Stop condition**: Closed.",
                "- **Status**: `active` — updated [[2026-06-20]].",
                "",
                "---",
                "",
                "## Old Paused Track",
                "",
                "- **Active question**: Parked.",
                "- **Next artifact**: None.",
                "- **Stop condition**: Reopen later.",
                "- **Status**: `paused` — updated [[2026-05-01]].",
                "",
                "---",
                "",
                "## Seeds",
                "",
                "See [[seeds/00-index]].",
                "",
                "---",
                "",
                "*Last updated: [[2026-07-06]]*",
                "",
            ]
        )
        self.set_board(board)
        result = audit_life_board(date(2026, 7, 7))
        self.assertTrue(result["needs_audit"])
        self.assertFalse(result["due"])
        self.assertIn("stale_active_tracks", result["reasons"])
        stale_titles = [item["title"] for item in result["stale_tracks"]]
        self.assertEqual(stale_titles, ["Old Active Track"])
        self.assertEqual(result["stale_tracks"][0]["days_since_update"], 17)

    def test_audit_flags_board_over_read_budget(self):
        filler = "x" * 25_000
        board = _board_text(
            "2026-07-06",
            status_line=f"- **Status**: `active` — updated [[2026-07-06]]. {filler}",
        )
        self.set_board(board)
        result = audit_life_board(date(2026, 7, 7))
        self.assertTrue(result["needs_audit"])
        self.assertTrue(result["over_size_budget"])
        self.assertIn("board_over_read_budget", result["reasons"])

    def test_routine_update_uses_audit_hash_and_saves_recoverable_copy(self):
        original = _board_text()
        self.set_board(original)
        report = audit_life_board(date(2026, 7, 7))
        candidate = self.root / "proposal.md"
        candidate.write_text(original.replace("Write one short reflection.", "Read the next chapter."))
        args = SimpleNamespace(date="2026-07-07", input_file=str(candidate),
                               base_sha256=report["board_sha256"])
        cmd_writeback_life_board(args)
        current = self.board_path.read_text()
        self.assertIn("Read the next chapter.", current)
        self.assertFalse(life_board_pending_patch_path().exists())
        with self.assertRaisesRegex(ValueError, "changed"):
            cmd_writeback_life_board(args)
        self.assertEqual(self.board_path.read_text(), current)
        copies = list((self.journal_dir / ".history/life-board").glob("*.md"))
        self.assertEqual([p.read_text() for p in copies], [original])

    def test_routine_write_does_not_consume_an_explicit_preview(self):
        self.set_board(_board_text())
        preview = stage_life_board_patch(date(2026, 7, 6), "Optional idea")
        original = preview.read_bytes()
        candidate = self.root / "updated.md"
        candidate.write_text(_board_text())
        cmd_writeback_life_board(SimpleNamespace(
            date="2026-07-07", input_file=str(candidate),
            base_sha256=audit_life_board(date(2026, 7, 7))["board_sha256"]))
        self.assertEqual(preview.read_bytes(), original)

    def test_human_readable_audit_directs_supported_writes_in_both_states(self):
        for updated in ("2026-06-01", "2026-07-06"):
            self.set_board(_board_text(updated))
            with redirect_stdout(io.StringIO()) as output:
                copilot_module.cmd_audit_life_board(SimpleNamespace(date="2026-07-07", json=False))
            self.assertIn("writeback-life-board", output.getvalue())
            self.assertNotIn("stage-life-board-patch", output.getvalue())
            self.assertNotIn("approval", output.getvalue())

    def test_reject_over_budget_replacement_without_touching_board(self):
        self.set_board(_board_text())
        candidate = self.root / "oversize.md"
        candidate.write_text(_board_text() + "x" * 24000)
        with self.assertRaisesRegex(ValueError, "24 KB"):
            cmd_writeback_life_board(SimpleNamespace(date="2026-07-07", input_file=str(candidate)))
        self.assertEqual(self.board_path.read_text(), _board_text())

    def test_stage_audit_and_clear_pending_patch_lifecycle(self):
        self.set_board(_board_text("2026-07-06", status_line="- **Status**: `active` — updated [[2026-07-06]]."))
        patch_input = self.root / "patch.md"
        patch_input.write_text("## Study / Reading\n\n- Update next artifact.\n", encoding="utf-8")

        cmd_stage_life_board_patch(
            SimpleNamespace(date="2026-07-06", input_file=str(patch_input))
        )
        pending_file = life_board_pending_patch_path()
        self.assertTrue(pending_file.exists())

        result = audit_life_board(date(2026, 7, 7))
        self.assertTrue(result["needs_audit"])
        self.assertTrue(result["pending_patch"])
        self.assertEqual(result["pending_patch_date"], "2026-07-06")
        self.assertEqual(result["pending_patch_age_days"], 1)
        self.assertIn("pending_patch_unreviewed", result["reasons"])

        # Applying board writeback clears the pending patch automatically.
        replacement = self.root / "replacement.md"
        replacement.write_text(
            _board_text("2026-07-06", status_line="- **Status**: `active` — updated [[2026-07-07]]."),
            encoding="utf-8",
        )
        cmd_writeback_life_board(
            SimpleNamespace(date="2026-07-07", input_file=str(replacement))
        )
        self.assertFalse(pending_file.exists())

        # Staging and explicitly clearing via clear-life-board-patch also works.
        stage_life_board_patch(date(2026, 7, 7), "Another proposed patch")
        self.assertTrue(pending_file.exists())
        cmd_clear_life_board_patch(SimpleNamespace())
        self.assertFalse(pending_file.exists())
        self.assertFalse(clear_life_board_patch())


if __name__ == "__main__":
    unittest.main()
