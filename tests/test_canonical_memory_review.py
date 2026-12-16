"""Isolated unit tests for lightweight Canonical Memory weekly/monthly review."""

from __future__ import annotations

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
    audit_canonical_memory,
    audit_memory_aging,
    canonical_section_sha256,
    clear_canonical_pending_diff,
    cmd_audit_canonical_memory,
    complete_canonical_review,
    inspect_canonical_hygiene,
    maintain_memory_text,
    parse_canonical_entries,
    record_incomplete_canonical_review,
    stage_canonical_pending_diff,
)


BASE_MEMORY = """## Memory Governance (v4.10)
- Active Hypotheses (Last 30 Days): concise working memory.
- Canonical Memories: validated long-term judgments.

## Stable Profile
- Identity: fictional tester.

## Active Hypotheses (Last 30 Days)
- [2026-12-18] clarification-note: [[2026-12-18]] Fictional clarification narrowing earlier study scope (see [[2026-11-01]]).

## Canonical Memories
- (promote validated patterns here with evidence links)
- [2026-10-29] canonical: Study rule alpha. Confirmed in [[2026-11-01]] and documented in [[journal/study-notes|Study Notes]].
- [2026-10-29] canonical: Focus rule beta. Checked against [[2026-10-15-focus-sheet]] and [[2026-10-20]].
"""

BASE_ARCHIVE = """## Legacy Stream (Pre-v2)
- [2026-10-01] old-thread: Legacy archive line [[2026-10-01]]. (Archived: [[2026-10-25]]; action=archive-active; reason=expired)
"""


class CanonicalReviewFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.journal = self.root / "journal"
        self.ai_dir = self.journal / "ai-conversations"
        self.people = self.journal / "people"
        self.books = self.journal / "books"
        self.topics = self.journal / "topics"
        self.disconf = self.journal / "disconfirmation"
        for d in (
            self.journal / "2026" / "10",
            self.journal / "2026" / "11",
            self.journal / "2026" / "12",
            self.ai_dir / "2026" / "12",
            self.people,
            self.books,
            self.topics,
            self.disconf,
        ):
            d.mkdir(parents=True, exist_ok=True)

        # Create valid targets for all wikilinks in BASE_MEMORY
        (self.journal / "2026" / "10" / "2026-10-20.md").write_text("#diary\n", encoding="utf-8")
        (self.journal / "2026" / "11" / "2026-11-01.md").write_text("#diary\n", encoding="utf-8")
        (self.journal / "2026" / "12" / "2026-12-18.md").write_text("#diary\nClarification.\n", encoding="utf-8")
        (self.journal / "study-notes.md").write_text("# Study Notes\n\nBaseline from [[2026-11-01]].\n", encoding="utf-8")
        (self.disconf / "2026-10-15-focus-sheet.md").write_text(
            "# Focus Sheet\n\n- Started [[2026-10-15]].\n", encoding="utf-8"
        )
        (self.topics / "00-index.md").write_text(
            "# Topics\n\n"
            "| slug | name | path | aliases | when |\n"
            "|---|---|---|---|---|\n"
            "| study-notes | Study Notes | journal/study-notes.md | Study rule alpha, Study Notes | before review |\n",
            encoding="utf-8",
        )

        self.memory = self.journal / "memory.md"
        self.archive = self.journal / "memory-archive.md"
        self.insights = self.journal / "insights.jsonl"
        self.state_file = self.journal / "canonical-review-state.json"
        self.pending_file = self.journal / "canonical-review-pending.md"

        self.memory.write_text(BASE_MEMORY, encoding="utf-8")
        self.archive.write_text(BASE_ARCHIVE, encoding="utf-8")

        self.patchers = [
            patch.object(copilot_module, "ROOT", self.root),
            patch.object(copilot_module, "JOURNAL_DIR", self.journal),
            patch.object(copilot_module, "AI_CONVERSATIONS_DIR", self.ai_dir),
            patch.object(copilot_module, "MEMORY_FILE", self.memory),
            patch.object(copilot_module, "MEMORY_ARCHIVE_FILE", self.archive),
            patch.object(copilot_module, "INSIGHTS_FILE", self.insights),
            patch.object(copilot_module, "PEOPLE_DIR", self.people),
            patch.object(copilot_module, "BOOKS_DIR", self.books),
            patch.object(copilot_module, "TOPICS_DIR", self.topics),
            patch.object(copilot_module, "DISCONFIRMATION_DIR", self.disconf),
            patch.object(copilot_module, "CANONICAL_REVIEW_STATE_FILE", self.state_file),
            patch.object(copilot_module, "CANONICAL_REVIEW_PENDING_FILE", self.pending_file),
        ]
        for p in self.patchers:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self.patchers):
            p.stop()
        self.temp.cleanup()


class TestCanonicalReviewCoverageAndHygiene(CanonicalReviewFixture):
    def test_zero_expired_active_still_surfaces_recent_clarification_for_canonical(self) -> None:
        # Scenario 1: Active has 0 expired entries, yet recent clarification narrows an old Canonical.
        aging = audit_memory_aging(date(2026, 12, 20))
        self.assertFalse(aging["review_due"])
        self.assertEqual(aging["expired"], [])

        report = audit_canonical_memory(date(2026, 12, 20))  # Sunday
        self.assertTrue(report["due"])
        self.assertEqual(report["mode"], "monthly")
        self.assertFalse(self.state_file.exists())  # read-only audit writes nothing

        changes = report["changes"]
        self.assertEqual([a["slug"] for a in changes["active_updates"]], ["clarification-note"])
        self.assertIn("2026-12-18", changes["window_diaries"])
        candidate_titles = [c["title"] for c in changes["candidate_canonical"]]
        self.assertIn("Study rule alpha", candidate_titles)
        self.assertFalse(report["hygiene"]["has_issues"])

    def test_multi_source_same_day_counts_once_and_hygiene_flags_dups_and_broken_links(self) -> None:
        # Scenario 2: Same event in 3 trace sources on 2026-12-10 yields 1 unique dated anchor;
        # formal hygiene catches duplicates, missing dated links, and broken wikilinks.
        for src in ("codex", "openclaw", "antigravity"):
            (self.ai_dir / "2026" / "12" / f"2026-12-10-{src}-trace.md").write_text(
                "fictional trace\n", encoding="utf-8"
            )
        self.memory.write_text(
            "## Stable Profile\n- Identity: tester.\n\n"
            "## Active Hypotheses (Last 30 Days)\n\n"
            "## Canonical Memories\n"
            "- [2026-12-12] canonical: Single event echoed across three traces [[2026-12-10-codex-trace]] "
            "[[2026-12-10-openclaw-trace]] [[2026-12-10-antigravity-trace]].\n"
            "- [2026-12-12] canonical: Duplicate judgment [[2026-11-01]].\n"
            "- [2026-12-13] canonical: Duplicate judgment [[2026-11-01]].\n"
            "- [2026-12-13] canonical: Undated claim with broken ref [[journal/nonexistent-note]].\n",
            encoding="utf-8",
        )
        entries = parse_canonical_entries(self.memory.read_text(encoding="utf-8"))
        # 3 trace links on the same date deduplicate to 1 date anchor (2026-12-10).
        self.assertEqual(entries[0]["dated_links"], ["2026-12-10"])
        hygiene = inspect_canonical_hygiene(entries)
        self.assertTrue(hygiene["has_issues"])
        self.assertEqual(len(hygiene["duplicate_entries"]), 1)
        self.assertEqual(len(hygiene["missing_dated_links"]), 1)
        self.assertEqual(
            [b["target"] for b in hygiene["broken_links"]],
            ["journal/nonexistent-note"],
        )

    def test_graduated_topic_page_and_closed_disconfirmation_discovered_without_active(self) -> None:
        # Scenario 3: New evidence moved to both native & registered topic pages (and closed disconfirmation)
        # while Active is empty; weekly scan still discovers them. No-change completion leaves memory untouched.
        self.memory.write_text(
            BASE_MEMORY.replace(
                "- [2026-12-18] clarification-note: [[2026-12-18]] Fictional clarification narrowing earlier study scope (see [[2026-11-01]]).\n",
                "",
            )
            + "- [2026-11-15] canonical: Native topic rule gamma about GammaTerm [[2026-11-01]].\n",
            encoding="utf-8",
        )
        # Register completion on Sunday 2026-12-13 (monthly done for 2026-12) so 2026-12-20 is weekly.
        complete_canonical_review(date(2026, 12, 13), outcome="no_changes")

        # Update registered topic file, native topic file, and close disconfirmation sheet during 12-14..12-20.
        (self.journal / "study-notes.md").write_text(
            "# Study Notes\n\n## Update 2026-12-17\n\nNew counterexample found.\n",
            encoding="utf-8",
        )
        (self.topics / "gamma-topic.md").write_text(
            "---\nname: Gamma Topic\naliases:\n  - GammaTerm\nupdated: 2026-12-18\n---\n\n# Gamma\n\nRevised scope.\n",
            encoding="utf-8",
        )
        (self.disconf / "00-readme.md").write_text(
            "# 反证卷\n\n| 卷子 | 写下日期 | 复查节点 | 状态 |\n|---|---|---|---|\n"
            "| [[journal/disconfirmation/2026-10-15-focus-sheet|Focus Sheet]] | 2026-10-15 | 2026-12-19 | 已作废 |\n",
            encoding="utf-8",
        )
        (self.disconf / "2026-10-15-focus-sheet.md").write_text(
            "# Focus Sheet\n\n- 2026-12-19 结论：作废，找到反例。\n",
            encoding="utf-8",
        )
        # Also verify template placeholder is NOT misread as a filled conclusion.
        (self.disconf / "2026-12-18-open-sheet.md").write_text(
            "# Open Sheet\n\n- 观察记录：2026-12-18 新样本。\n- 结论：（到时候填：作废 / 仍成立 / 分不出来）\n",
            encoding="utf-8",
        )

        mem_before = self.memory.read_bytes()
        arch_before = self.archive.read_bytes()

        report = audit_canonical_memory(date(2026, 12, 20))
        self.assertTrue(report["due"])
        self.assertEqual(report["mode"], "weekly")
        self.assertEqual(report["window_start"], "2026-12-14")
        self.assertEqual(report["window_end"], "2026-12-20")

        changes = report["changes"]
        self.assertEqual(changes["active_updates"], [])
        topic_slugs = {t["slug"] for t in changes["changed_topics"]}
        self.assertEqual(topic_slugs, {"study-notes", "gamma-topic"})
        disc_by_slug = {d["slug"]: d for d in changes["changed_disconfirmations"]}
        self.assertEqual(set(disc_by_slug), {"2026-10-15-focus-sheet", "2026-12-18-open-sheet"})
        self.assertIn("已作废", disc_by_slug["2026-10-15-focus-sheet"]["status_signals"])
        self.assertTrue(any("作废" in s for s in disc_by_slug["2026-10-15-focus-sheet"]["status_signals"]))
        # Template placeholder (到时候填) must NOT appear as a closed status signal.
        self.assertEqual(disc_by_slug["2026-12-18-open-sheet"]["status_signals"], [])

        cand_by_title = {c["title"]: c["reasons"] for c in changes["candidate_canonical"]}
        self.assertIn("Study rule alpha", cand_by_title)
        self.assertIn("Focus rule beta", cand_by_title)
        self.assertTrue(any(title.startswith("Native topic rule gamma") for title in cand_by_title))

        # Completing with no_changes does NOT touch memory.md or memory-archive.md,
        # while private state distinguishes ran-with-no-changes from never-ran.
        done = complete_canonical_review(date(2026, 12, 20), outcome="no_changes")
        self.assertTrue(done["changed"])
        self.assertEqual(done["outcome"], "no_changes")
        self.assertEqual(self.memory.read_bytes(), mem_before)
        self.assertEqual(self.archive.read_bytes(), arch_before)
        state = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertEqual(state["last_completed_date"], "2026-12-20")
        self.assertEqual(state["last_outcome"], "no_changes")


class TestCanonicalReviewScheduleStateMachine(CanonicalReviewFixture):
    def test_first_enablement_ordinary_sunday_monthly_catchup_cross_month_rerun(self) -> None:
        # Scenario 4: full calendar and catch-up lifecycle.
        # 1. First enablement on Wednesday 2026-12-16: no fabricated state, not due, skips scan.
        wed = audit_canonical_memory(date(2026, 12, 16))
        self.assertFalse(wed["due"])
        self.assertEqual(wed["status"], "first_enablement_awaiting_sunday")
        self.assertIsNone(wed["changes"])
        self.assertFalse(self.state_file.exists())

        # Refuses accidental --complete or --record-incomplete on non-due weekday without explicit --mode.
        with self.assertRaisesRegex(ValueError, "not due"):
            complete_canonical_review(date(2026, 12, 16), outcome="no_changes")
        with self.assertRaisesRegex(ValueError, "not due"):
            record_incomplete_canonical_review(date(2026, 12, 16), reason="accidental weekday call")

        # 2. First Sunday 2026-12-20: triggers coalesced monthly review (first weekly in 2026-12).
        sun1 = audit_canonical_memory(date(2026, 12, 20))
        self.assertTrue(sun1["due"])
        self.assertEqual(sun1["mode"], "monthly")
        self.assertEqual(sun1["window_start"], "2026-12-14")
        self.assertEqual(len(sun1["canonical_inventory"]), 2)
        # Cannot downgrade a due monthly review to weekly-only.
        with self.assertRaisesRegex(ValueError, "Monthly canonical review is due"):
            complete_canonical_review(date(2026, 12, 20), outcome="no_changes", mode="weekly")

        res1 = complete_canonical_review(date(2026, 12, 20), outcome="no_changes")
        self.assertEqual(res1["mode"], "monthly")
        self.assertEqual(res1["last_completed_month"], "2026-12")

        # 3. Same-day rerun on 2026-12-20: deduped no-op.
        sun1_again = audit_canonical_memory(date(2026, 12, 20))
        self.assertFalse(sun1_again["due"])
        self.assertEqual(sun1_again["status"], "already_completed_today")
        dup_complete = complete_canonical_review(date(2026, 12, 20), outcome="no_changes")
        self.assertFalse(dup_complete["changed"])
        self.assertEqual(dup_complete["status"], "already_completed_today")

        # Backdated historical diary (2026-12-18) is already covered and cannot roll back watermark.
        old_day = audit_canonical_memory(date(2026, 12, 18))
        self.assertFalse(old_day["due"])
        self.assertEqual(old_day["status"], "already_covered")
        with self.assertRaisesRegex(ValueError, "earlier than last_completed_date"):
            complete_canonical_review(date(2026, 12, 18), outcome="no_changes")

        # 4. Ordinary weekday 2026-12-23: quiet no-op, skips scan.
        midweek = audit_canonical_memory(date(2026, 12, 23))
        self.assertFalse(midweek["due"])
        self.assertEqual(midweek["status"], "not_due")
        self.assertIsNone(midweek["changes"])

        # 5. Missed Sunday 2026-12-27 -> Tuesday 2026-12-29 triggers ONE weekly catch-up.
        tue_catchup = audit_canonical_memory(date(2026, 12, 29))
        self.assertTrue(tue_catchup["due"])
        self.assertEqual(tue_catchup["mode"], "weekly")
        self.assertEqual(tue_catchup["missed_sundays"], ["2026-12-27"])
        self.assertEqual(tue_catchup["window_start"], "2026-12-21")
        self.assertEqual(tue_catchup["window_end"], "2026-12-29")
        complete_canonical_review(date(2026, 12, 29), outcome="updated")
        # Next day (2026-12-30) and Jan 1 (Fri) are NOT due yet.
        self.assertFalse(audit_canonical_memory(date(2026, 12, 30))["due"])
        self.assertFalse(audit_canonical_memory(date(2027, 1, 1))["due"])

        # 6. First Sunday of new month (2027-01-03): coalesces monthly + weekly in one pass.
        jan_sun = audit_canonical_memory(date(2027, 1, 3))
        self.assertTrue(jan_sun["due"])
        self.assertEqual(jan_sun["mode"], "monthly")
        self.assertIn("sunday_weekly", jan_sun["reasons"])
        self.assertIn("first_weekly_in_month", jan_sun["reasons"])
        self.assertEqual(jan_sun["window_start"], "2026-12-30")
        complete_canonical_review(date(2027, 1, 3), outcome="no_changes")

        # 7. Cross-month + multi-Sunday gap: miss Jan 10, Jan 17, Jan 24, Jan 31 -> catch up Feb 2 (Tue).
        feb_tue = audit_canonical_memory(date(2027, 2, 2))
        self.assertTrue(feb_tue["due"])
        self.assertEqual(feb_tue["mode"], "monthly")
        self.assertEqual(len(feb_tue["missed_sundays"]), 4)
        self.assertEqual(feb_tue["window_start"], "2027-01-04")
        self.assertEqual(feb_tue["window_end"], "2027-02-02")
        complete_canonical_review(date(2027, 2, 2), outcome="no_changes")
        # Single catch-up closes the entire gap; Feb 3 is not due.
        self.assertFalse(audit_canonical_memory(date(2027, 2, 3))["due"])

    def test_interruption_and_missing_evidence_do_not_advance_watermarks(self) -> None:
        # Establish baseline completed 2026-12-20 (monthly for 2026-12).
        complete_canonical_review(date(2026, 12, 20), outcome="no_changes")

        # On 2027-01-03 (monthly due), missing required trace blocks completion.
        with self.assertRaisesRegex(ValueError, "evidence is missing"):
            complete_canonical_review(
                date(2027, 1, 3),
                outcome="no_changes",
                missing_evidence=["2027-01-03-openclaw-trace"],
            )

        inc = record_incomplete_canonical_review(
            date(2027, 1, 3),
            reason="OpenClaw trace unavailable during closeout",
            missing_evidence=["2027-01-03-openclaw-trace"],
        )
        self.assertEqual(inc["last_completed_date"], "2026-12-20")
        self.assertEqual(inc["last_completed_month"], "2026-12")

        # Next day (Monday 2027-01-04) resumes immediately with original window_start and missing evidence.
        resume = audit_canonical_memory(date(2027, 1, 4))
        self.assertTrue(resume["due"])
        self.assertEqual(resume["mode"], "monthly")
        self.assertIn("incomplete_previous_review", resume["reasons"])
        self.assertEqual(resume["window_start"], "2026-12-21")
        self.assertEqual(resume["incomplete_run"]["missing_evidence"], ["2027-01-03-openclaw-trace"])

        # Clean completion clears incomplete_run and advances watermarks.
        done = complete_canonical_review(date(2027, 1, 4), outcome="no_changes")
        self.assertEqual(done["last_completed_date"], "2027-01-04")
        self.assertEqual(done["last_completed_month"], "2027-01")
        after = audit_canonical_memory(date(2027, 1, 5))
        self.assertFalse(after["due"])
        self.assertIsNone(after["incomplete_run"])


class TestCanonicalPendingDiffAndSafetyGuards(CanonicalReviewFixture):
    def _sample_payload(self, base_sha: str, **item_overrides) -> dict:
        item = {
            "action": "narrow-canonical",
            "match": "[2026-10-29] canonical: Study rule alpha. Confirmed in [[2026-11-01]] and documented in [[journal/study-notes|Study Notes]].",
            "new_evidence": ["[[2026-12-18]]", "[[journal/study-notes]]"],
            "what_changed": "Applies only to closed-book drills, not open research.",
            "proposed_change": "Narrow scope to closed-book drills while keeping 2026-11-01 anchor.",
            "preserve": "Keep original 2026-11-01 context and study-notes provenance.",
            "rationale": "Existing maintain-memory cannot edit an existing Canonical entry.",
        }
        item.update(item_overrides)
        return {"base_canonical_sha256": base_sha, "items": [item]}

    def test_counterevidence_stages_pending_diff_preserving_original_and_provenance(self) -> None:
        # Scenario 5: preserves original text & provenance, idempotent, merges cleanly, never edits memory.md.
        mem_before = self.memory.read_bytes()
        arch_before = self.archive.read_bytes()
        sha = canonical_section_sha256(self.memory.read_text(encoding="utf-8"))

        # Dry-run validates without writing.
        dry = stage_canonical_pending_diff(date(2026, 12, 20), self._sample_payload(sha), dry_run=True)
        self.assertTrue(dry["changed"])
        self.assertFalse(self.pending_file.exists())

        # Cannot complete with outcome=staged_pending before pending file exists.
        with self.assertRaisesRegex(ValueError, "non-empty"):
            complete_canonical_review(date(2026, 12, 20), outcome="staged_pending")

        staged = stage_canonical_pending_diff(date(2026, 12, 20), self._sample_payload(sha), dry_run=False)
        self.assertTrue(staged["changed"])
        self.assertEqual(staged["staged_count"], 1)
        pending_text = self.pending_file.read_text(encoding="utf-8")
        self.assertIn("[2026-10-29] canonical: Study rule alpha. Confirmed in [[2026-11-01]]", pending_text)
        self.assertIn("[[2026-12-18]]", pending_text)
        self.assertEqual(self.memory.read_bytes(), mem_before)
        self.assertEqual(self.archive.read_bytes(), arch_before)

        # Normal Active Hypotheses edits must NOT cause false staleness on pending Canonical diffs.
        updated_active, _, _ = maintain_memory_text(
            self.memory.read_text(encoding="utf-8"),
            self.archive.read_text(encoding="utf-8"),
            {
                "operations": [{
                    "action": "add-active",
                    "kind": "weekday-note",
                    "content": "Routine active update [[2026-12-20]].",
                }]
            },
            "2026-12-20",
        )
        self.memory.write_text(updated_active, encoding="utf-8")
        self.assertFalse(audit_canonical_memory(date(2026, 12, 20))["pending_diff"]["stale"])

        # Repeat staging is idempotent (even after Active edit, because ## Canonical Memories is unchanged).
        repeat = stage_canonical_pending_diff(date(2026, 12, 20), self._sample_payload(sha), dry_run=False)
        self.assertFalse(repeat["changed"])
        self.assertEqual(repeat["staged_count"], 1)

        # Staging a second distinct Canonical item (including supplement-canonical) merges cleanly.
        second_payload = self._sample_payload(
            sha,
            action="supplement-canonical",
            match="[2026-10-29] canonical: Focus rule beta. Checked against [[2026-10-15-focus-sheet]] and [[2026-10-20]].",
            new_evidence=["[[2026-10-15-focus-sheet]] closed on 2026-12-19"],
        )
        merged = stage_canonical_pending_diff(date(2026, 12, 20), second_payload, dry_run=False)
        self.assertTrue(merged["changed"])
        self.assertEqual(merged["staged_count"], 2)

        # Completing with staged_pending now succeeds.
        done = complete_canonical_review(date(2026, 12, 20), outcome="staged_pending")
        self.assertEqual(done["outcome"], "staged_pending")

        # Clearing removes the private pending file cleanly.
        self.assertTrue(clear_canonical_pending_diff())
        self.assertFalse(clear_canonical_pending_diff())

    def test_missing_evidence_stale_version_and_unauthorized_canonical_edits_rejected(self) -> None:
        sha = canonical_section_sha256(self.memory.read_text(encoding="utf-8"))
        mem_before = self.memory.read_bytes()
        arch_before = self.archive.read_bytes()

        # 1. Missing or undated evidence rejected.
        with self.assertRaisesRegex(ValueError, "non-empty new_evidence"):
            stage_canonical_pending_diff(date(2026, 12, 20), self._sample_payload(sha, new_evidence=[]))
        with self.assertRaisesRegex(ValueError, "dated source"):
            stage_canonical_pending_diff(date(2026, 12, 20), self._sample_payload(sha, new_evidence=["undated opinion"]))

        # 2. Stale base_canonical_sha256 rejected without writing.
        with self.assertRaisesRegex(ValueError, "Stale canonical version"):
            stage_canonical_pending_diff(date(2026, 12, 20), self._sample_payload("0" * 64))
        self.assertFalse(self.pending_file.exists())

        # 3. Stage cleanly, then mutate ## Canonical Memories -> audit flags STALE and blocks completion.
        stage_canonical_pending_diff(date(2026, 12, 20), self._sample_payload(sha))
        self.memory.write_text(
            self.memory.read_text(encoding="utf-8") + "- [2026-12-20] canonical: Extra line [[2026-12-20]].\n",
            encoding="utf-8",
        )
        report = audit_canonical_memory(date(2026, 12, 20))
        self.assertTrue(report["pending_diff"]["stale"])
        with self.assertRaisesRegex(ValueError, "stale"):
            complete_canonical_review(date(2026, 12, 20), outcome="staged_pending")

        # 4. If an already-staged Canonical entry is removed/edited, staging another item MUST NOT silently clear staleness.
        edited_mem = self.memory.read_text(encoding="utf-8").replace(
            "- [2026-10-29] canonical: Study rule alpha. Confirmed in [[2026-11-01]] and documented in [[journal/study-notes|Study Notes]].\n",
            "",
        )
        self.memory.write_text(edited_mem, encoding="utf-8")
        new_sha = canonical_section_sha256(edited_mem)
        with self.assertRaisesRegex(ValueError, "stale item"):
            stage_canonical_pending_diff(
                date(2026, 12, 20),
                self._sample_payload(
                    new_sha,
                    action="retract-canonical",
                    match="[2026-10-29] canonical: Focus rule beta. Checked against [[2026-10-15-focus-sheet]] and [[2026-10-20]].",
                ),
            )

        # 5. Unauthorized Canonical mutation via maintain-memory is rejected cleanly.
        self.memory.write_bytes(mem_before)
        with self.assertRaisesRegex(ValueError, "Unsupported memory maintenance action"):
            maintain_memory_text(
                self.memory.read_text(encoding="utf-8"),
                self.archive.read_text(encoding="utf-8"),
                {
                    "operations": [{
                        "action": "replace-canonical",
                        "match": "[2026-10-29] canonical: Study rule alpha. Confirmed in [[2026-11-01]] and documented in [[journal/study-notes|Study Notes]].",
                        "kind": "canonical",
                        "content": "Unauthorized overwrite [[2026-12-20]].",
                        "reason": "unauthorized",
                    }]
                },
                "2026-12-20",
            )
        # Attempting archive-active on a Canonical entry also fails cleanly.
        with self.assertRaisesRegex(ValueError, "not found"):
            maintain_memory_text(
                self.memory.read_text(encoding="utf-8"),
                self.archive.read_text(encoding="utf-8"),
                {
                    "operations": [{
                        "action": "archive-active",
                        "match": "[2026-10-29] canonical: Study rule alpha. Confirmed in [[2026-11-01]] and documented in [[journal/study-notes|Study Notes]].",
                        "reason": "unauthorized delete",
                    }]
                },
                "2026-12-20",
            )
        self.assertEqual(self.memory.read_bytes(), mem_before)
        self.assertEqual(self.archive.read_bytes(), arch_before)

    def test_cli_entry_roundtrip_and_prompt_contract(self) -> None:
        # CLI JSON check on Sunday + stage + complete + clear.
        buf = io.StringIO()
        with redirect_stdout(buf):
            cmd_audit_canonical_memory(SimpleNamespace(
                date="2026-12-20",
                force_scan=False,
                complete=False,
                outcome=None,
                mode=None,
                note="",
                record_incomplete=False,
                reason="",
                missing_evidence=[],
                stage_pending_file=None,
                clear_pending=False,
                dry_run=False,
                json=True,
            ))
        out = json.loads(buf.getvalue())
        self.assertTrue(out["due"])
        self.assertEqual(out["mode"], "monthly")

        # Verify diary-mode.md keeps required L2 phrases and Canonical review contract.
        diary_prompt = (ROOT / "prompts" / "diary-mode.md").read_text(encoding="utf-8")
        for phrase in (
            "Entry Gate",
            "Completion Contract",
            "writeback-chat-capture",
            "audit-canonical-memory",
            "canonical-review-pending.md",
            "--record-incomplete",
            "同事件多源复述只算一场景",
        ):
            self.assertIn(phrase, diary_prompt)

    def test_daytime_sync_and_aging_audit_never_trigger_canonical_review(self) -> None:
        # Running audit_memory_aging or read-only audit_canonical_memory on Sunday never writes state.
        audit_memory_aging(date(2026, 12, 20))
        self.assertFalse(self.state_file.exists())
        self.assertFalse(self.pending_file.exists())

        # Refresh / writeback_ai_day does not touch canonical review state or pending diff.
        diary = self.journal / "2026" / "12" / "2026-12-20.md"
        diary.write_text("#diary\n# 📅 2026-12-20\n## 💭 Thoughts & Reflections\n\nQuiet Sunday.\n\n## 💬 From Kai\n", encoding="utf-8")
        sample_codex = "### Codex Thread test-1\n\n[12/20/26 9:00 AM] Henry: Hi\n\n[12/20/26 9:00 AM] Codex: Hello\n"
        with (
            patch.object(copilot_module, "export_codex_day_transcript", return_value=sample_codex),
            patch.object(copilot_module, "collect_source_results", return_value=({}, {})),
        ):
            copilot_module.writeback_ai_day(
                date(2026, 12, 20),
                update_journal=False,
                pull_openclaw=False,
                web_chats=False,
                pull_zshs=False,
                skip_unchanged=True,
            )
        self.assertFalse(self.state_file.exists())
        self.assertFalse(self.pending_file.exists())


if __name__ == "__main__":
    unittest.main()
