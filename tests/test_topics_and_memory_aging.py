"""Tests for unified topic pages discovery, light people roster, memory aging audit, and v4.10 guards."""

from __future__ import annotations

import hashlib
import io
import json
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
    audit_memory_aging,
    cmd_compact_memory,
    cmd_maintain_memory,
    format_memory_aging,
    format_pages_mentioned,
    maintain_memory_text,
    maintain_people_page,
    pages_mentioned,
    read_budget_paths,
)


class TestTopicsAndLightRoster(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.journal = self.root / "journal"
        self.people = self.journal / "people"
        self.books = self.journal / "books"
        self.topics = self.journal / "topics"
        self.trace_dir = self.journal / "ai-conversations" / "2026" / "11"
        (self.journal / "2026" / "11").mkdir(parents=True)
        self.trace_dir.mkdir(parents=True)
        self.people.mkdir(parents=True)
        self.topics.mkdir(parents=True)
        (self.root / "resources" / "health-data" / "eyes").mkdir(parents=True)
        (self.root / "resources" / "health-data" / "eyes" / "00-index.md").write_text(
            "# 眼睛档案\n\n检查数据。\n", encoding="utf-8"
        )
        (self.topics / "00-index.md").write_text(
            "# Topics\n\n"
            "| slug | name | path | aliases | when |\n"
            "|---|---|---|---|---|\n"
            "| eyes | 眼睛档案 | resources/health-data/eyes/00-index.md | 隐形眼镜, 散光 | 戴镜前读 |\n"
            "| broken | 缺失档案 | resources/health-data/missing.md | 缺失测试 | 测试 |\n"
            "| escape | 越界 | ../outside.md | 越界测试 | 测试 |\n",
            encoding="utf-8",
        )
        (self.people / "00-index.md").write_text(
            "# 人物页\n\n"
            "## 轻档（未建独立页的熟人）\n\n"
            "| 称呼 / 别名 | 关系 | 出处 |\n"
            "|---|---|---|\n"
            "| Alex / 林知远 | 同班同学 | [[2026-10-05]] |\n"
            "| QA | 社团成员 | [[2026-11-18]] |\n"
            "| ZK | 书友 | [[2026-11-19]] |\n",
            encoding="utf-8",
        )
        (self.journal / "2026" / "11" / "2026-11-29.md").write_text(
            "#diary\n今天换了散光隐形眼镜，早上收到 Alex 消息，也讨论了字体排版；"
            "顺便检查了 qa、CQA、QA1 和 class，下午见到 QA，晚饭又和 QA 聊了一会儿。\n",
            encoding="utf-8",
        )
        self.patchers = [
            patch.object(copilot_module, "ROOT", self.root),
            patch.object(copilot_module, "JOURNAL_DIR", self.journal),
            patch.object(copilot_module, "AI_CONVERSATIONS_DIR", self.journal / "ai-conversations"),
            patch.object(copilot_module, "PEOPLE_DIR", self.people),
            patch.object(copilot_module, "BOOKS_DIR", self.books),
            patch.object(copilot_module, "TOPICS_DIR", self.topics),
            patch.object(copilot_module, "LIFE_BOARD_FILE", self.root / "life-board.md"),
            patch.object(copilot_module, "MEMORY_FILE", self.journal / "memory.md"),
        ]
        for p in self.patchers:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self.patchers):
            p.stop()
        self.temp.cleanup()

    def test_maintain_native_topic_page_and_discover_both_native_and_registered(self) -> None:
        page_text = (
            "---\n"
            "name: 视觉统一性\n"
            "aliases:\n"
            "  - 字体\n"
            "  - 排版\n"
            "updated: 2026-11-30\n"
            "---\n\n"
            "# 视觉统一性\n\n## 核心判断\n\n守统一。\n"
        )
        res = maintain_people_page("visual-consistency", page_text, kind="topics", dry_run=False)
        self.assertEqual(res["action"], "created")
        self.assertEqual(res["kind"], "topics")

        # Update with CAS creates history backup
        sha = hashlib.sha256((self.topics / "visual-consistency.md").read_bytes()).hexdigest()
        res2 = maintain_people_page(
            "visual-consistency",
            page_text + "\n补充一条。\n",
            base_sha256=sha,
            kind="topics",
            dry_run=False,
        )
        self.assertEqual(res2["action"], "updated")
        self.assertTrue(Path(str(res2["history"])).is_file())

        found = pages_mentioned(date(2026, 11, 29))
        by_slug = {(item.get("kind"), item["slug"]): item for item in found}

        # Both native topic page and registered external health archive surface
        self.assertIn(("topics", "visual-consistency"), by_slug)
        self.assertIn(("topics", "eyes"), by_slug)
        self.assertEqual(by_slug[("topics", "eyes")]["mentions"], 2)
        self.assertEqual(by_slug[("topics", "eyes")]["relpath"], "resources/health-data/eyes/00-index.md")

        # Missing & path-escape entries report errors cleanly instead of crashing
        self.assertIn("error", by_slug[("topics", "broken")])
        self.assertIn("error", by_slug[("topics", "escape")])

        # Light people roster matches Alex (×1) and standalone uppercase QA (×2),
        # ignoring lowercase qa, substrings CQA/QA1, and unmentioned ZK.
        light = {item["name"]: item["mentions"] for item in found if item.get("kind") == "light-people"}
        self.assertEqual(light, {"Alex / 林知远": 1, "QA": 2})

        formatted = "\n".join(format_pages_mentioned(found))
        self.assertIn("Topic pages mentioned today (read before the analysis):", formatted)
        self.assertIn("eyes (眼睛档案 → resources/health-data/eyes/00-index.md ×2)", formatted)
        self.assertIn("Light people roster mentioned today (see journal/people/00-index.md):", formatted)
        self.assertIn("QA (×2)", formatted)
        self.assertIn("Alex / 林知远 (×1)", formatted)

        # Read budget paths include mentioned topic files without duplicates
        rb_paths = read_budget_paths(date(2026, 11, 29))
        self.assertIn((self.root / "resources/health-data/eyes/00-index.md").resolve(), rb_paths)
        self.assertIn(self.topics / "visual-consistency.md", rb_paths)
        self.assertEqual(len(rb_paths), len(set(map(str, rb_paths))))

    def test_topic_page_rejects_short_alias_and_empty_body(self) -> None:
        bad = "---\nname: 坏页\naliases:\n  - AI\nupdated: 2026-11-30\n---\n"
        with self.assertRaisesRegex(ValueError, "shorter than three characters"):
            maintain_people_page("bad-topic", bad, kind="topics", dry_run=True)


class TestMemoryAgingAndGuards(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.journal = self.root / "journal"
        self.journal.mkdir(parents=True)
        self.memory = self.journal / "memory.md"
        self.archive = self.journal / "memory-archive.md"
        self.patchers = [
            patch.object(copilot_module, "MEMORY_FILE", self.memory),
            patch.object(copilot_module, "MEMORY_ARCHIVE_FILE", self.archive),
        ]
        for p in self.patchers:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self.patchers):
            p.stop()
        self.temp.cleanup()

    def test_audit_memory_aging_clean_is_silent_even_with_large_canonical_base(self) -> None:
        canonical_base = "\n".join(
            f"- [2026-10-29] canonical: Stable principle {i} " + ("内容" * 80) + " [[2026-10-29]]"
            for i in range(55)
        )
        self.memory.write_text(
            "## Stable Profile\n- Identity: tester.\n\n"
            "## Active Hypotheses (Last 30 Days)\n"
            "- [2026-11-25] fresh-hyp: Still active. [[2026-11-25]] 本条已更新两次，再有新证据时移出热区，不再追加。\n\n"
            f"## Canonical Memories\n{canonical_base}\n",
            encoding="utf-8",
        )
        report = audit_memory_aging(date(2026, 11, 30))
        self.assertGreater(int(report["total_bytes"]), 24_000)
        self.assertLessEqual(int(report["active_bytes"]), 24_000)
        self.assertFalse(report["review_due"])
        self.assertEqual(report["expired"], [])
        self.assertEqual(report["graduated_pointers"], [])
        self.assertEqual(format_memory_aging(report), [])

    def test_audit_memory_aging_alerts_when_active_exceeds_budget_with_zero_expired(self) -> None:
        # Regression test: 0 expired, 0 graduated pointers, total < 72KB, but Active > 24KB must alert.
        verbose_entries = "\n".join(
            f"- [2026-11-25] item-{i}: " + ("较长的近期记录" * 80) + " [[2026-11-25]]"
            for i in range(20)
        )
        self.memory.write_text(
            "## Stable Profile\n- Identity: tester.\n\n"
            f"## Active Hypotheses (Last 30 Days)\n{verbose_entries}\n\n"
            "## Canonical Memories\n- [2026-10-29] canonical: Stable. [[2026-10-29]]\n",
            encoding="utf-8",
        )
        report = audit_memory_aging(date(2026, 11, 30))
        self.assertEqual(report["expired"], [])
        self.assertEqual(report["graduated_pointers"], [])
        self.assertTrue(report["active_over_budget"])
        self.assertTrue(report["over_budget"])
        self.assertTrue(report["review_due"])
        lines = format_memory_aging(report)
        self.assertTrue(lines[0].startswith("Memory aging alert (journal/memory.md): Active "))
        self.assertIn("> 24,000 budget", lines[0])
        self.assertIn("20 long entry/entries (>1200B)", lines[0])

    def test_audit_memory_aging_flags_expired_and_graduated_pointers(self) -> None:
        self.memory.write_text(
            "## Stable Profile\n- Identity: tester.\n\n"
            "## Active Hypotheses (Last 30 Days)\n"
            "- [2026-10-18] old-item: Too old. [[2026-10-18]]\n"
            "- [2026-11-26] network-peer: 虚构同伴已从热记忆毕业建为独立人物页 [[journal/people/lin-zhiyuan]]。\n"
            "- [2026-11-28] second-update: 正常第二次更新，再有新证据时移出热区，不再追加。[[2026-11-28]]\n\n"
            "## Canonical Memories\n",
            encoding="utf-8",
        )
        report = audit_memory_aging(date(2026, 11, 30))
        self.assertTrue(report["review_due"])
        self.assertEqual([e["slug"] for e in report["expired"]], ["old-item"])
        self.assertEqual([p["slug"] for p in report["graduated_pointers"]], ["network-peer"])
        lines = format_memory_aging(report)
        self.assertTrue(lines[0].startswith("Memory aging alert (journal/memory.md):"))
        self.assertTrue(any("old-item [2026-10-18, 43d]" in l for l in lines))
        self.assertTrue(any("network-peer [2026-11-26]" in l for l in lines))

    def test_promote_stable_is_atomic_and_idempotent(self) -> None:
        mem = (
            "## Stable Profile\n"
            "- Identity: tester.\n\n"
            "## Active Hypotheses (Last 30 Days)\n"
            "- [2026-10-18] stable-fact: Permanent baseline fact. [[2026-10-18]]\n\n"
            "## Canonical Memories\n"
            "- [2026-10-29] canonical: Existing rule. [[2026-10-29]]\n"
        )
        op = {
            "action": "promote-stable",
            "match": "[2026-10-18] stable-fact: Permanent baseline fact. [[2026-10-18]]",
            "kind": "baseline",
            "content": "Concise permanent fact preserved in Stable Profile. [[2026-10-18]]",
            "reason": "durable identity fact moved out of 30-day rolling section",
        }
        updated, archive, changes = maintain_memory_text(mem, "", {"operations": [op]}, "2026-11-30")
        self.assertTrue(changes[0]["changed"])
        stable_part = updated.split("## Stable Profile", 1)[1].split("## Active Hypotheses", 1)[0]
        active_part = updated.split("## Active Hypotheses", 1)[1].split("## Canonical Memories", 1)[0]
        self.assertIn("[2026-11-30] baseline: Concise permanent fact", stable_part)
        self.assertNotIn("stable-fact", active_part)
        self.assertIn("action=promote-stable", archive)
        self.assertIn("Permanent baseline fact", archive)

        # Idempotent retry changes nothing
        updated2, archive2, changes2 = maintain_memory_text(updated, archive, {"operations": [op]}, "2026-11-30")
        self.assertEqual(updated, updated2)
        self.assertEqual(archive, archive2)
        self.assertFalse(changes2[0]["changed"])

        # Missing target fails atomically without partial edits
        with self.assertRaisesRegex(ValueError, "not found"):
            maintain_memory_text(
                mem,
                "",
                {"operations": [{**op, "match": "[2026-01-01] missing: Nope. [[2026-01-01]]"}]},
                "2026-11-30",
            )

    def test_maintain_memory_rejects_duplicate_date_header_in_content(self) -> None:
        mem = "## Stable Profile\n\n## Active Hypotheses (Last 30 Days)\n\n## Canonical Memories\n"
        with self.assertRaisesRegex(ValueError, "must not repeat a leading"):
            maintain_memory_text(
                mem,
                "",
                {"operations": [{
                    "action": "add-active",
                    "kind": "hypothesis",
                    "content": "[2026-11-24] foo: Bad double prefix [[2026-11-24]].",
                }]},
                "2026-11-24",
            )
        # Wikilink at start [[2026-11-24]] must still be accepted
        updated, _, changes = maintain_memory_text(
            mem,
            "",
            {"operations": [{
                "action": "add-active",
                "kind": "foo",
                "content": "[[2026-11-24]] Valid leading wikilink.",
            }]},
            "2026-11-24",
        )
        self.assertTrue(changes[0]["changed"])
        self.assertIn("- [2026-11-24] foo: [[2026-11-24]] Valid leading wikilink.", updated)

    def test_retention_days_rejects_zero_and_negative_in_audit_and_compact(self) -> None:
        initial = (
            "## Stable Profile\n- Identity: tester.\n\n"
            "## Active Hypotheses (Last 30 Days)\n"
            "- [2020-01-01] ancient: Very old. [[2020-01-01]]\n"
            "- [2099-01-01] future: Keep. [[2099-01-01]]\n\n"
            "## Canonical Memories\n"
        )
        self.memory.write_text(initial, encoding="utf-8")
        self.archive.write_text("## Legacy Stream (Pre-v2)\n", encoding="utf-8")

        for bad in (0, -1, -30):
            with self.subTest(bad_days=bad):
                with self.assertRaisesRegex(ValueError, "--days must be at least 1"):
                    audit_memory_aging(date(2026, 11, 30), retention_days=bad)
                with self.assertRaisesRegex(ValueError, "--days must be at least 1"):
                    cmd_compact_memory(SimpleNamespace(days=bad, dry_run=True))

        # None defaults cleanly to 30 and dry-run does not modify files
        out = io.StringIO()
        with redirect_stdout(out):
            cmd_compact_memory(SimpleNamespace(days=None, dry_run=True))
        self.assertIn("compact dry-run, would archive 1 entries (>30d)", out.getvalue())
        self.assertEqual(self.memory.read_text(encoding="utf-8"), initial)

        out2 = io.StringIO()
        with redirect_stdout(out2):
            cmd_compact_memory(SimpleNamespace(days=30, dry_run=False))
        self.assertIn("compact done, archived 1 entries", out2.getvalue())
        self.assertNotIn("ancient", self.memory.read_text(encoding="utf-8"))
        self.assertIn("future", self.memory.read_text(encoding="utf-8"))
        archived = self.archive.read_text(encoding="utf-8")
        self.assertIn("ancient", archived)
        self.assertIn("action=compact-memory; reason=expired >30d", archived)

    def test_promote_stable_archive_first_and_interruption_replay(self) -> None:
        mem = (
            "## Stable Profile\n"
            "- Identity: tester.\n\n"
            "## Active Hypotheses (Last 30 Days)\n"
            "- [2026-10-18] stable-fact: Permanent baseline fact. [[2026-10-18]]\n\n"
            "## Canonical Memories\n"
            "- [2026-10-29] canonical: Existing rule. [[2026-10-29]]\n"
        )
        manifest_path = self.root / "promote-stable.json"
        op = {
            "action": "promote-stable",
            "match": "[2026-10-18] stable-fact: Permanent baseline fact. [[2026-10-18]]",
            "kind": "baseline",
            "content": "Concise permanent fact preserved in Stable Profile. [[2026-10-18]]",
            "reason": "durable identity fact moved out of 30-day rolling section",
        }
        manifest_path.write_text(json.dumps({"operations": [op]}, ensure_ascii=False), encoding="utf-8")
        self.memory.write_text(mem, encoding="utf-8")

        # 1. Simulate hard kill (BaseException bypasses rollback) between first and second write.
        real_write = copilot_module._write_text_atomic
        written_order: list[Path] = []

        def crash_after_first(path: Path, content: str) -> None:
            written_order.append(path)
            if len(written_order) == 2:
                raise SystemExit("simulated SIGKILL between writes")
            real_write(path, content)

        with patch.object(copilot_module, "_write_text_atomic", side_effect=crash_after_first):
            with self.assertRaises(SystemExit):
                cmd_maintain_memory(SimpleNamespace(date="2026-11-30", input_file=str(manifest_path), dry_run=False))

        # Archive MUST be written first, before hot memory is mutated.
        self.assertEqual(written_order, [self.archive, self.memory])
        self.assertTrue(self.archive.exists())
        self.assertIn("Permanent baseline fact", self.archive.read_text(encoding="utf-8"))
        self.assertIn("stable-fact", self.memory.read_text(encoding="utf-8"))

        # Replay with the exact same input finishes cleanly with 1 copy in each place.
        out = io.StringIO()
        with redirect_stdout(out):
            cmd_maintain_memory(SimpleNamespace(date="2026-11-30", input_file=str(manifest_path), dry_run=False))
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["changed_operations"], 1)
        mem_after = self.memory.read_text(encoding="utf-8")
        arch_after = self.archive.read_text(encoding="utf-8")
        self.assertEqual(mem_after.count("Concise permanent fact preserved in Stable Profile"), 1)
        self.assertNotIn("stable-fact", mem_after)
        self.assertEqual(arch_after.count("Permanent baseline fact"), 1)
        self.assertEqual(arch_after.count("action=promote-stable"), 1)

        # 2. Second replay with intact archive is a true no-op.
        out_noop = io.StringIO()
        with redirect_stdout(out_noop):
            cmd_maintain_memory(SimpleNamespace(date="2026-11-30", input_file=str(manifest_path), dry_run=False))
        self.assertEqual(json.loads(out_noop.getvalue())["changed_operations"], 0)

        # 3. If archive lacks the source entry (never existed or corrupted), MUST raise conflict
        # rather than fabricating an archive record from the caller's match string.
        self.archive.unlink()
        with self.assertRaisesRegex(ValueError, "Memory entry conflict"):
            cmd_maintain_memory(SimpleNamespace(date="2026-11-30", input_file=str(manifest_path), dry_run=False))
        self.assertFalse(self.archive.exists())

    def test_atomic_write_failure_preserves_existing_archive_byte_for_byte(self) -> None:
        original_archive_bytes = ("## Legacy Stream (Pre-v2)\n" + ("- [2025-01-01] keep: " + "x" * 180 + "\n") * 40).encode("utf-8")
        self.archive.write_bytes(original_archive_bytes)
        original_memory = (
            "## Stable Profile\n- Identity: tester.\n\n"
            "## Active Hypotheses (Last 30 Days)\n"
            "- [2020-01-01] old-item: Expired entry. [[2020-01-01]]\n\n"
            "## Canonical Memories\n- [2026-10-29] canonical: Rule. [[2026-10-29]]\n"
        )
        self.memory.write_text(original_memory, encoding="utf-8")
        manifest_path = self.root / "archive-op.json"
        manifest_path.write_text(
            json.dumps({
                "operations": [{
                    "action": "archive-active",
                    "match": "[2020-01-01] old-item: Expired entry. [[2020-01-01]]",
                    "reason": "test write failure",
                }]
            }),
            encoding="utf-8",
        )

        # Fail inside os.fsync (after partial/full temp write, before atomic os.replace).
        with patch.object(copilot_module.os, "fsync", side_effect=OSError("simulated EFBIG")):
            with self.assertRaises(OSError):
                cmd_maintain_memory(SimpleNamespace(date="2026-11-30", input_file=str(manifest_path), dry_run=False))
            with self.assertRaises(OSError):
                cmd_compact_memory(SimpleNamespace(days=30, dry_run=False))

        self.assertEqual(self.archive.read_bytes(), original_archive_bytes)
        self.assertEqual(self.memory.read_text(encoding="utf-8"), original_memory)
        self.assertEqual(list(self.journal.glob("*.tmp")), [])

    def test_audit_memory_aging_counts_multiline_continuation_bytes(self) -> None:
        continuation = "  " + ("x" * 25_000)
        self.memory.write_text(
            "## Stable Profile\n- Identity: tester.\n\n"
            "## Active Hypotheses (Last 30 Days)\n"
            f"- [2026-11-29] multiline-item: Short header. [[2026-11-29]]\n{continuation}\n\n"
            "## Canonical Memories\n- [2026-10-29] canonical: Stable. [[2026-10-29]]\n",
            encoding="utf-8",
        )
        report = audit_memory_aging(date(2026, 11, 30))
        self.assertEqual(report["expired"], [])
        self.assertGreater(int(report["active_bytes"]), 25_000)
        self.assertTrue(report["active_over_budget"])
        self.assertTrue(report["review_due"])
        oversize = report["oversize_entries"]
        self.assertEqual(len(oversize), 1)
        self.assertEqual(oversize[0]["slug"], "multiline-item")
        self.assertGreater(int(oversize[0]["bytes"]), 25_000)

    def test_compact_memory_preserves_compressed_history_and_other_sections_byte_for_byte(self) -> None:
        tail_sections = (
            "## Canonical Memories\n"
            "- [2026-10-29] shared-dated: Identical dated line across sections. [[2026-10-29]]\n\n"
            "## Compressed History\n"
            "- [2026-10-29] shared-dated: Identical dated line across sections. [[2026-10-29]]\n"
            "  - Continuation kept verbatim.\n"
        )
        initial = (
            "## Stable Profile\n- Identity: tester.\n\n"
            "## Active Hypotheses (Last 30 Days)\n"
            "- [2099-01-01] fresh: Keep me. [[2099-01-01]]\n\n"
            + tail_sections
        )
        self.memory.write_text(initial, encoding="utf-8")
        self.archive.write_text("## Legacy Stream (Pre-v2)\n", encoding="utf-8")

        out_dry = io.StringIO()
        with redirect_stdout(out_dry):
            cmd_compact_memory(SimpleNamespace(days=30, dry_run=True))
        self.assertIn("would archive 0 entries", out_dry.getvalue())

        out_real = io.StringIO()
        with redirect_stdout(out_real):
            cmd_compact_memory(SimpleNamespace(days=30, dry_run=False))
        self.assertIn("archived 0 entries", out_real.getvalue())
        self.assertEqual(self.memory.read_text(encoding="utf-8"), initial)

        # Archiving 1 expired multi-line Active entry must NOT touch Canonical or Compressed History.
        with_expired = initial.replace(
            "- [2099-01-01] fresh: Keep me. [[2099-01-01]]",
            "- [2020-01-01] old-multi: First line. [[2020-01-01]]\n  - Continuation detail.\n- [2099-01-01] fresh: Keep me. [[2099-01-01]]",
        )
        self.memory.write_text(with_expired, encoding="utf-8")
        out_multi = io.StringIO()
        with redirect_stdout(out_multi):
            cmd_compact_memory(SimpleNamespace(days=30, dry_run=False))
        self.assertIn("archived 1 entries", out_multi.getvalue())
        after = self.memory.read_text(encoding="utf-8")
        self.assertTrue(after.endswith(tail_sections))
        self.assertEqual(after.count("Identical dated line across sections."), 2)
        self.assertIn("Continuation detail.", self.archive.read_text(encoding="utf-8"))
        self.assertNotIn("old-multi", after)


if __name__ == "__main__":
    unittest.main()
