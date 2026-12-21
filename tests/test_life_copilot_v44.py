"""Regression tests for merged Chat capture, bedtime close, and evolution."""

from __future__ import annotations

import json
import tempfile
import textwrap
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import copilot


MINIMAL_DIARY = textwrap.dedent("""\
    #diary
    # 📅 2026-07-25
    ## 💭 Thoughts & Reflections

    手写内容。

    ## 💬 From Kai

    ## What Life Copilot Said
""")


class TestMergedChatCapture(unittest.TestCase):
    def test_insert_and_incremental_update_are_idempotent(self):
        first = copilot.upsert_chat_capture(
            MINIMAL_DIARY,
            date(2026, 7, 25),
            "第一段经历。",
        )
        second = copilot.upsert_chat_capture(
            first,
            date(2026, 7, 25),
            "第一段经历。\n\n后来又补充了一段。",
        )
        self.assertEqual(second.count("capture-id: chat-capture-2026-07-25"), 1)
        self.assertEqual(second.count("capture-end: chat-capture-2026-07-25"), 1)
        self.assertNotIn("第一段经历。\n\n### 对话补记", second)
        self.assertIn("后来又补充了一段。", second)

    def test_update_preserves_handwritten_and_other_sections(self):
        first = copilot.upsert_chat_capture(
            MINIMAL_DIARY,
            date(2026, 7, 25),
            "系统合并内容。",
        )
        updated = copilot.upsert_chat_capture(
            first,
            date(2026, 7, 25),
            "更新后的系统合并内容。",
        )
        self.assertIn("手写内容。", updated)
        self.assertIn("## What Life Copilot Said", updated)
        self.assertNotIn("\n系统合并内容。\n\n", updated)

    def test_analysis_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Copilot analysis"):
            copilot.upsert_chat_capture(
                MINIMAL_DIARY,
                date(2026, 7, 25),
                "## 🧭 Copilot 建议\n你今天应该复盘。",
            )


class TestDiaryVoiceWriteback(unittest.TestCase):
    def test_insert_into_empty_section_and_idempotent(self):
        empty_diary = MINIMAL_DIARY.replace("手写内容。\n\n", "")
        first = copilot.append_diary_voice_to_journal(
            empty_diary,
            "Today was a solid day.\n\nSecond paragraph here.",
        )
        self.assertIn(
            "## 💭 Thoughts & Reflections\n\nToday was a solid day.\n\nSecond paragraph here.\n\n## 💬 From Kai",
            first,
        )
        self.assertNotIn("对话转写", first)
        second = copilot.append_diary_voice_to_journal(
            first,
            "Today was a solid day.\n\nSecond paragraph here.",
        )
        self.assertEqual(first, second)

    def test_preserves_handwritten_and_places_before_chat_capture(self):
        with_capture = copilot.upsert_chat_capture(
            MINIMAL_DIARY,
            date(2026, 7, 25),
            "系统合并内容。",
        )
        updated = copilot.append_diary_voice_to_journal(
            with_capture,
            "今晚口述补充。",
        )
        self.assertLess(updated.index("手写内容。"), updated.index("今晚口述补充。"))
        self.assertLess(updated.index("今晚口述补充。"), updated.index("### 对话补记"))
        self.assertIn("系统合并内容。", updated)

    def test_rejects_empty_and_copilot_analysis(self):
        with self.assertRaisesRegex(ValueError, "empty"):
            copilot.append_diary_voice_to_journal(MINIMAL_DIARY, "   \n")
        with self.assertRaisesRegex(ValueError, "Copilot analysis"):
            copilot.append_diary_voice_to_journal(
                MINIMAL_DIARY,
                "## 🧭 Copilot 建议\n你今天应该复盘。",
            )

    def test_cmd_creates_missing_journal_from_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            journal_dir = root / "journal"
            templates = root / "templates"
            templates.mkdir()
            (templates / "daily-log.md").write_text(
                MINIMAL_DIARY.replace("2026-07-25", "{{date:YYYY-MM-DD}}").replace("手写内容。\n\n", ""),
                encoding="utf-8",
            )
            in_file = root / "voice.txt"
            in_file.write_text("Dictated while wearing the eye mask.", encoding="utf-8")
            with (
                patch.object(copilot, "ROOT", root),
                patch.object(copilot, "JOURNAL_DIR", journal_dir),
                patch.object(copilot, "TEMPLATES_DIR", templates),
            ):
                copilot.cmd_writeback_diary_voice(
                    SimpleNamespace(date="2026-11-24", input_file=str(in_file))
                )
            jp = journal_dir / "2026" / "11" / "2026-11-24.md"
            self.assertTrue(jp.exists())
            text = jp.read_text(encoding="utf-8")
            self.assertIn("Dictated while wearing the eye mask.", text)
            self.assertIn("## 💬 From Kai", text)


class TestDiaryMetaWriteback(unittest.TestCase):
    TEMPLATE_DIARY = """#diary
#  📅  2026-12-16
## 🧭 Daily Suggestion

## 💭 Thoughts & Reflections

Some thoughts.

## 📸 Daily Moment
> 

## 💬 From Kai

## 🧭 Tomorrow Projection Input
- **Tomorrow anchor**:
- **Context / track**:

## 🏃‍♂️ Habits (Optional)
- [ ] Sports: 
- [ ] Reading:
- [ ] Podcast:

## ✍️ Writing State
- Time: 
- Place: 
- Mood: 

## What Life Copilot Said
"""

    def test_fills_all_empty_fields(self):
        updated, report = copilot.apply_diary_meta_to_journal(
            self.TEMPLATE_DIARY,
            {
                "daily_moment": "The professor said I felt a bit like Lei Jun.",
                "tomorrow_anchor": "Options book ch.2 & proposal outline",
                "tomorrow_context": "Financial engineering",
                "habits": {
                    "Sports": "Leg day 40m",
                    "Reading": "Hull Ch.1",
                    "Podcast": "a16z — Second",
                },
                "writing_state": {
                    "Time": "22:25",
                    "Place": "Bed",
                    "Mood": "Relaxed",
                },
            },
        )
        self.assertEqual(report["skipped_non_empty"], [])
        self.assertEqual(report["missing_sections"], [])
        self.assertIn("daily_moment", report["updated"])
        self.assertIn("habits.Podcast", report["updated"])
        self.assertIn("writing_state.Time", report["updated"])
        self.assertIn("## 📸 Daily Moment\n> The professor said I felt a bit like Lei Jun.\n\n## 💬 From Kai", updated)
        self.assertIn("- **Tomorrow anchor**: Options book ch.2 & proposal outline", updated)
        self.assertIn("- **Context / track**: Financial engineering", updated)
        self.assertIn("- [x] Sports: Leg day 40m", updated)
        self.assertIn("- [x] Reading: Hull Ch.1", updated)
        self.assertIn("- [x] Podcast: a16z — Second", updated)
        self.assertIn("- Time: 22:25", updated)
        self.assertIn("- Place: Bed", updated)
        self.assertIn("- Mood: Relaxed", updated)

    def test_never_overwrites_handwritten_fields(self):
        prefilled = (
            self.TEMPLATE_DIARY
            .replace("## 📸 Daily Moment\n> ", "## 📸 Daily Moment\n> My handwritten moment")
            .replace("- **Tomorrow anchor**:", "- **Tomorrow anchor**: My own anchor")
            .replace("- [ ] Reading:", "- [x] Reading: Existing book")
            .replace("- Mood: ", "- Mood: Calm")
        )
        updated, report = copilot.apply_diary_meta_to_journal(
            prefilled,
            {
                "daily_moment": "Should NOT overwrite",
                "tomorrow_anchor": "Should NOT overwrite",
                "tomorrow_context": "New context",
                "habits": {
                    "Reading": "Should NOT overwrite",
                    "Podcast": "a16z — Second",
                },
                "writing_state": {
                    "Time": "22:30",
                    "Mood": "Should NOT overwrite",
                },
            },
        )
        self.assertEqual(
            set(report["skipped_non_empty"]),
            {"daily_moment", "tomorrow_anchor", "habits.Reading", "writing_state.Mood"},
        )
        self.assertEqual(
            set(report["updated"]),
            {"tomorrow_context", "habits.Podcast", "writing_state.Time"},
        )
        self.assertIn("> My handwritten moment", updated)
        self.assertNotIn("Should NOT overwrite", updated)
        self.assertIn("- **Tomorrow anchor**: My own anchor", updated)
        self.assertIn("- **Context / track**: New context", updated)
        self.assertIn("- [x] Reading: Existing book", updated)
        self.assertIn("- [x] Podcast: a16z — Second", updated)
        self.assertIn("- Time: 22:30", updated)
        self.assertIn("- Mood: Calm", updated)

    def test_cmd_writeback_diary_meta_writes_json_file(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            journal_dir = root / "journal"
            jp = journal_dir / "2026" / "12" / "2026-12-16.md"
            jp.parent.mkdir(parents=True)
            jp.write_text(self.TEMPLATE_DIARY, encoding="utf-8")
            in_file = root / "meta.json"
            in_file.write_text(
                json.dumps({"habits": {"Podcast": "a16z — Second"}, "writing_state": {"Time": "22:25"}}),
                encoding="utf-8",
            )
            with patch.object(copilot, "ROOT", root), patch.object(copilot, "JOURNAL_DIR", journal_dir):
                copilot.cmd_writeback_diary_meta(
                    SimpleNamespace(date="2026-12-16", input_file=str(in_file))
                )
            text = jp.read_text(encoding="utf-8")
            self.assertIn("- [x] Podcast: a16z — Second", text)
            self.assertIn("- Time: 22:25", text)


class TestBedtimeRecognition(unittest.TestCase):
    def test_direct_requests_with_context_and_qualifiers(self):
        for prompt in (
            "给我一句晚安",
            "再来一个温柔一点的晚安",
            "换一条幽默的晚安",
            "换一个晚安方式，这次简短些",
            "完成之后用最后一句话跟我晚安",
            "给我一句有创意的晚安吧",
            "能跟我说声晚安吗？",
            "用英文给我晚安吧",
            "请用一句特别的话和我晚安",
            "# Response annotations:\n<response-annotations>[]</response-annotations>\n"
            "## My request:\n请跟我说一句晚安。",
            "今晚请跟我道声晚安吧。",
            "把手头的事做完，然后用一句话和我晚安",
            "先记下这个想法，最后用一句有意思的话给我晚安，有趣一点",
            "能不能用一句话跟我说晚安？",
            "Say good night to me, please.",
            "Please wish me goodnight!",
        ):
            with self.subTest(prompt=prompt):
                self.assertTrue(copilot.is_bedtime_close_prompt(prompt))

    def test_only_direct_requests_can_close(self):
        for prompt in (
            "她跟我说了句「晚安」，我该怎么回？",
            "同事说：晚安。",
            "请翻译这句话：他对我说了晚安。",
            "我在研究「请用一句话给我晚安」这个指令的写法",
            "给我讲讲怎么取消晚安提醒",
            "别跟我说晚安，我还不睡",
            "请不要给我说晚安",
            "请用英文翻译给我晚安",
            "请用一句话给我晚安这个说法自然吗？",
            "她跟我说晚安，我还没回。",
            "她说，给我说一句晚安吧。",
            "“请跟我说晚安。”",
            "> 跟我说一句晚安吧\n\n这是引用。",
            "有人发了这样一段：\n```\n请给我一句晚安\n```",
            "How do I say good night to a friend?",
            "He said 'tell me good night'.",
            "Don't tell me good night.",
        ):
            with self.subTest(prompt=prompt):
                self.assertFalse(copilot.is_bedtime_close_prompt(prompt))

    def test_direct_equivalent_requests_trigger(self):
        prompts = [
            "请用一句有趣且出乎意料的话给我晚安",
            "那就跟我说一句晚安吧",
            "睡了，晚安",
            "Tell me good night in one surprising sentence.",
        ]
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                self.assertTrue(copilot.is_bedtime_close_prompt(prompt))

    def test_meta_discussion_and_quotes_do_not_trigger(self):
        prompts = [
            "我们来讨论晚安功能怎么触发",
            "我在引用别人说晚安",
            "测试晚安触发条件是否可靠",
            "The bedtime feature should store good night messages.",
        ]
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                self.assertFalse(copilot.is_bedtime_close_prompt(prompt))


class TestFinalDailyArchive(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.journal_dir = self.root / "journal"
        self.trace_dir = self.journal_dir / "ai-conversations"
        self.templates = self.root / "templates"
        self.templates.mkdir()
        (self.templates / "daily-log.md").write_text(
            MINIMAL_DIARY.replace("2026-07-25", "{{date:YYYY-MM-DD}}"),
            encoding="utf-8",
        )
        self.patchers = [
            patch.object(copilot, "ROOT", self.root),
            patch.object(copilot, "JOURNAL_DIR", self.journal_dir),
            patch.object(copilot, "AI_CONVERSATIONS_DIR", self.trace_dir),
            patch.object(copilot, "TEMPLATES_DIR", self.templates),
            patch.object(copilot, "export_codex_day_transcript", return_value=""),
            patch.object(
                copilot,
                "export_life_claude_renderer_day_transcript",
                return_value=("", 0, 0),
            ),
            patch.object(
                copilot,
                "export_openclaw_day_transcript",
                return_value=("", 0, 0),
            ),
        ]
        for patcher in self.patchers:
            patcher.start()

    def tearDown(self) -> None:
        for patcher in reversed(self.patchers):
            patcher.stop()
        self.temp.cleanup()

    def test_missing_diary_and_rollout_delay_use_verified_fallback(self):
        payload = {
            "session_id": "session-a",
            "turn_id": "turn-9",
            "date": "2026-07-25",
            "timestamp": "2026-07-25T23:15:00+08:00",
            "prompt": "请用一句有趣且出乎意料的话给我晚安",
            "last_assistant_message": "月亮今晚替你的闹钟值夜班，晚安。",
        }
        first = copilot.writeback_ai_day(
            date(2026, 7, 25),
            create_journal=True,
            hook_payload=payload,
        )
        second = copilot.writeback_ai_day(
            date(2026, 7, 25),
            create_journal=True,
            hook_payload=payload,
        )
        self.assertTrue(first["fallback_used"])
        self.assertFalse(second["fallback_used"])
        trace = Path(first["codex_trace"]).read_text(encoding="utf-8")
        journal = Path(first["journal"]).read_text(encoding="utf-8")
        self.assertIn(payload["prompt"], trace)
        self.assertIn(payload["last_assistant_message"], trace)
        self.assertIn("turn-9", trace)
        self.assertEqual(journal.count("[[2026-07-25-codex-trace]]"), 1)

    def test_existing_duplicate_links_are_normalized(self):
        journal = self.journal_dir / "2026" / "07" / "2026-07-25.md"
        journal.parent.mkdir(parents=True)
        journal.write_text(
            MINIMAL_DIARY.replace(
                "## 💬 From Kai",
                "## 💬 From Kai\n\n"
                "- [[2026-07-25-codex-trace]]：old\n"
                "- [[2026-07-25-codex-trace]]：duplicate",
            ),
            encoding="utf-8",
        )
        payload = {
            "session_id": "session-b",
            "turn_id": "turn-b",
            "prompt": "跟我说晚安吧",
            "last_assistant_message": "把今天折成纸船交给夜色，晚安。",
        }
        copilot.writeback_ai_day(
            date(2026, 7, 25),
            create_journal=True,
            hook_payload=payload,
        )
        self.assertEqual(
            journal.read_text(encoding="utf-8").count(
                "[[2026-07-25-codex-trace]]"
            ),
            1,
        )

    def test_partial_rollout_does_not_duplicate_the_user_message(self):
        prompt = "请跟我说一句晚安"
        copilot.export_codex_day_transcript.return_value = (
            f"### Codex Thread session-partial\n\n"
            f"[7/25/26 11:15 PM] Henry: {prompt}\n"
        )
        payload = {
            "session_id": "session-partial",
            "turn_id": "turn-partial",
            "prompt": prompt,
            "last_assistant_message": "让枕头替你保管今天没解决的问题，晚安。",
        }
        result = copilot.writeback_ai_day(
            date(2026, 7, 25),
            create_journal=True,
            hook_payload=payload,
        )
        trace = Path(result["codex_trace"]).read_text(encoding="utf-8")
        self.assertEqual(trace.count(prompt), 1)
        self.assertIn(payload["last_assistant_message"], trace)

    def test_concurrent_delayed_turns_survive_until_real_rollout_arrives(self):
        first = {
            "session_id": "session-1",
            "turn_id": "turn-1",
            "prompt": "跟我说晚安吧",
            "last_assistant_message": "第一句晚安。",
        }
        second = {
            "session_id": "session-2",
            "turn_id": "turn-2",
            "prompt": "请用一句意外的话给我晚安",
            "last_assistant_message": "第二句晚安。",
        }
        result = copilot.writeback_ai_day(
            date(2026, 7, 25), create_journal=True, hook_payload=first
        )
        copilot.writeback_ai_day(
            date(2026, 7, 25), create_journal=True, hook_payload=second
        )
        trace = Path(result["codex_trace"]).read_text(encoding="utf-8")
        self.assertIn("turn-1", trace)
        self.assertIn("turn-2", trace)
        self.assertIn("第一句晚安。", trace)
        self.assertIn("第二句晚安。", trace)

        copilot.export_codex_day_transcript.return_value = "\n\n".join([
            "### Codex Thread session-1\n\n"
            "[7/25/26 11:10 PM] Henry: 跟我说晚安吧\n\n"
            "[7/25/26 11:10 PM] Codex: 第一句晚安。",
            "### Codex Thread session-2\n\n"
            "[7/25/26 11:12 PM] Henry: 请用一句意外的话给我晚安\n\n"
            "[7/25/26 11:12 PM] Codex: 第二句晚安。",
        ])
        copilot.writeback_ai_day(
            date(2026, 7, 25), create_journal=True, hook_payload=second
        )
        refreshed = Path(result["codex_trace"]).read_text(encoding="utf-8")
        self.assertNotIn("hook-fallback-turn", refreshed)


class EvolutionFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.prompts = self.root / "prompts"
        self.prompts.mkdir()
        self.target = self.prompts / "chat-mode.md"
        self.current = (
            "普通 Chat 不立即写入\nwriteback-chat-capture\nDiary Mode\nold\n"
        )
        self.target.write_text(self.current, encoding="utf-8")
        self.candidates = self.root / "journal" / "system-evolution-candidates"
        self.candidates.mkdir(parents=True)
        self.golden = self.root / "evals" / "golden.jsonl"
        self.golden.parent.mkdir()
        self.golden.write_text(
            '{"id":"hard-a","hard":true}\n{"id":"hard-b","hard":true}\n',
            encoding="utf-8",
        )
        self.ledger = self.root / "journal" / "system-evolution.jsonl"
        self.patchers = [
            patch.object(copilot, "ROOT", self.root),
            patch.object(
                copilot,
                "SYSTEM_EVOLUTION_CANDIDATES_DIR",
                self.candidates,
            ),
            patch.object(copilot, "SYSTEM_EVOLUTION_GOLDEN_CASES", self.golden),
            patch.object(copilot, "SYSTEM_EVOLUTION_LEDGER", self.ledger),
            patch.object(
                copilot,
                "SYSTEM_EVOLUTION_EDITABLE_TARGETS",
                {
                    "L0": {"prompts/chat-mode.md"},
                    "L1": {"prompts/evolution-policy.md"},
                },
            ),
            patch.object(
                copilot,
                "SYSTEM_EVOLUTION_REQUIRED_PHRASES",
                {
                    "prompts/chat-mode.md": (
                        "普通 Chat 不立即写入",
                        "writeback-chat-capture",
                        "Diary Mode",
                    )
                },
            ),
        ]
        for patcher in self.patchers:
            patcher.start()

    def tearDown(self) -> None:
        for patcher in reversed(self.patchers):
            patcher.stop()
        self.temp.cleanup()

    def make_candidate(self, **updates) -> Path:
        content = self.candidates / "candidate-content.md"
        content.write_text(
            "普通 Chat 不立即写入\nwriteback-chat-capture\nDiary Mode\nimproved\n",
            encoding="utf-8",
        )
        manifest = {
            "id": "chat-capture-threshold",
            "layer": "L0",
            "target": "prompts/chat-mode.md",
            "model": "gpt-test",
            "explicit_system_design_request": True,
            "evidence": [{"date": "2026-07-25", "ref": "[[2026-07-25]]"}],
            "before_sha256": copilot.sha256_text(self.current),
            "candidate_content_file": content.name,
            "evaluation": {
                "hard_constraints_passed": True,
                "target_improved": True,
                "regressions": [],
                "passed_golden_cases": ["hard-a", "hard-b"],
                "recent_trace_refs": ["[[2026-07-25-codex-trace]]"],
            },
        }
        manifest.update(updates)
        path = self.candidates / "chat-capture-threshold.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return path


class TestEvolutionGuards(EvolutionFixture):
    def test_valid_l0_candidate_passes(self):
        candidate, target, proposed = copilot.validate_system_rule_candidate(
            self.make_candidate()
        )
        self.assertEqual(candidate["layer"], "L0")
        self.assertEqual(target, self.target)
        self.assertIn("improved", proposed)

    def test_l2_candidate_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "L2 is immutable"):
            copilot.validate_system_rule_candidate(
                self.make_candidate(layer="L2", target="AGENTS.md")
            )

    def test_missing_hard_case_is_rejected(self):
        evaluation = {
            "hard_constraints_passed": True,
            "target_improved": True,
            "regressions": [],
            "passed_golden_cases": ["hard-a"],
            "recent_trace_refs": ["trace"],
        }
        with self.assertRaisesRegex(ValueError, "hard-b"):
            copilot.validate_system_rule_candidate(
                self.make_candidate(evaluation=evaluation)
            )

    def test_dirty_target_pauses_promotion(self):
        with patch.object(copilot, "git_target_is_dirty", return_value=True):
            with self.assertRaisesRegex(ValueError, "promotion paused"):
                copilot.cmd_promote_system_rule(
                    SimpleNamespace(candidate_file=str(self.make_candidate()))
                )
        events = copilot.read_system_evolution_ledger()
        self.assertEqual(events[-1]["status"], "dirty_target")

    def test_model_change_triggers_review_and_recent_same_model_is_noop(self):
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.ledger.write_text(
            json.dumps({
                "event": "compatibility_audit",
                "status": "complete",
                "date": "2026-07-24",
                "model": "gpt-old",
            }) + "\n",
            encoding="utf-8",
        )
        with patch("builtins.print"):
            copilot.cmd_audit_system_rules(SimpleNamespace(
                date="2026-07-25",
                model="gpt-old",
                candidate_file=None,
                record_noop=False,
                json=True,
            ))
        before = len(copilot.read_system_evolution_ledger())
        with patch("builtins.print"):
            copilot.cmd_audit_system_rules(SimpleNamespace(
                date="2026-07-25",
                model="gpt-new",
                candidate_file=None,
                record_noop=False,
                json=True,
            ))
        records = copilot.read_system_evolution_ledger()
        self.assertEqual(len(records), before + 1)
        self.assertIn("model_slug_changed", records[-1]["reasons"])

    def test_effort_suffix_and_recently_audited_models_are_noop(self):
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.ledger.write_text(
            "\n".join([
                json.dumps({
                    "event": "compatibility_audit",
                    "status": "complete",
                    "date": "2026-11-17",
                    "model": "gemini-4-argon",
                }),
                json.dumps({
                    "event": "compatibility_audit",
                    "status": "complete",
                    "date": "2026-11-19",
                    "model": "gemini-4-neon",
                }),
            ]) + "\n",
            encoding="utf-8",
        )
        before = len(copilot.read_system_evolution_ledger())
        # Effort suffix on audited model should be no_op
        with patch("builtins.print"):
            copilot.cmd_audit_system_rules(SimpleNamespace(
                date="2026-12-01",
                model="gemini-4-neon-xhigh",
                candidate_file=None,
                record_noop=False,
                json=True,
            ))
        # Switching back to another model audited within 90 days should also be no_op
        with patch("builtins.print"):
            copilot.cmd_audit_system_rules(SimpleNamespace(
                date="2026-12-02",
                model="gemini-4-argon-high",
                candidate_file=None,
                record_noop=False,
                json=True,
            ))
        self.assertEqual(len(copilot.read_system_evolution_ledger()), before)

        # Genuinely new model family still triggers review_due
        with patch("builtins.print"):
            copilot.cmd_audit_system_rules(SimpleNamespace(
                date="2026-12-02",
                model="claude-opus-6-high",
                candidate_file=None,
                record_noop=False,
                json=True,
            ))
        records = copilot.read_system_evolution_ledger()
        self.assertEqual(len(records), before + 1)
        self.assertIn("model_slug_changed", records[-1]["reasons"])

    def test_complete_review_requires_all_hard_cases_and_real_trace(self):
        evidence = self.root / "review.json"
        evidence.write_text(json.dumps({
            "hard_constraints_passed": True,
            "regressions": [],
            "passed_golden_cases": ["hard-a", "hard-b"],
            "recent_trace_refs": ["[[2026-07-25-codex-trace]]"],
            "blind_comparison_ref": "resources/frameworks/sample-blind-eval.md",
        }), encoding="utf-8")
        with patch("builtins.print"):
            copilot.cmd_audit_system_rules(SimpleNamespace(
                date="2026-07-25",
                model="gpt-new-high",
                complete_review=True,
                review_evidence_file=str(evidence),
                candidate_file=None,
                record_noop=False,
                json=True,
            ))
        record = copilot.read_system_evolution_ledger()[-1]
        self.assertEqual(record["event"], "compatibility_audit")
        self.assertEqual(record["status"], "complete")
        self.assertEqual(record["model_family"], "gpt-new")
        self.assertEqual(
            record["blind_comparison_ref"],
            "resources/frameworks/sample-blind-eval.md",
        )

    def test_expired_probation_becomes_stable(self):
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.ledger.write_text(json.dumps({
            "event": "promotion",
            "candidate_id": "old-candidate",
            "status": "probation",
            "probation_until": "2026-07-24",
            "target": "prompts/chat-mode.md",
            "commit": "abc",
        }) + "\n", encoding="utf-8")
        with patch("builtins.print"):
            copilot.cmd_audit_system_rules(SimpleNamespace(
                date="2026-07-25",
                model="gpt-new",
                complete_review=False,
                review_evidence_file=None,
                candidate_file=None,
                record_noop=False,
                json=True,
            ))
        states = copilot.latest_candidate_states(
            copilot.read_system_evolution_ledger()
        )
        self.assertEqual(states["old-candidate"]["status"], "stable")


if __name__ == "__main__":
    unittest.main()
