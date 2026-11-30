# Life Copilot v4.10 RFC

> Status: implemented 2026-11-30
> Date: 2026-11-30
> Extends: [[life-copilot-v4.9-rfc]]

## Problem

**`journal/memory.md` became the only must-read file blowing past the read budget.** By 2026-11-30 every other standing must-read file fit inside 24 KB (`life-board.md` 15.8 KB, `AGENTS.md` 21.5 KB, all prompts under 24 KB), while `journal/memory.md` stood at **120 KB (400% of cap, 6 reads every night)** — with **96 KB (80%) inside `Active Hypotheses (Last 30 Days)`** across 67 entries.

**Three structural cracks caused the bloat and silent link loss:**

1. **Permanent object routes lived inside a 30-day expiring scratchpad.** After v4.5 introduced people pages (`journal/people/`) and v4.6 added book pages (`journal/books/`), non-person, non-book recurring threads (health logs like eyes/rhinitis/allergy/dental/swim/strength, cognitive/behavioral standing notes in `journal/*.md`, and proxy/network docs) still had no unified index or alias-driven discovery. Agents left "graduated pointer" entries inside `Active Hypotheses` (18 pointers by 2026-11-30, including redundant pointers for people pages that `writeback-ai-day` already auto-discovers). Worse, when `compact-memory` swept entries older than 30 days on 2026-11-17, six October topic/health pointers (`phantom-pain`, `language-shyness`, `appraisal-half-sentence`, `self-disclosure-dose`, `allergy-exposure-log`, `tutoring-log`) were silently archived, orphaning those standing documents.
2. **Rolling expiry depended on a blind monthly cron accidentally fired by Mac reboots.** `com.lifecopilot.compact-memory.plist` ran only on Day 1 at 10:00 plus `RunAtLoad=true`. Frequent reboots in late October / early November made it appear to roll continuously; a 13.5-day uptime streak after 2026-11-17 left 23 entries (>30 days) piled at the top, while the upcoming 2026-12-01 10:00 trigger was about to sweep permanent identity facts, standing topic pointers, low-frequency acquaintance notes, and the 2026-10-29 Canonical confidence review guardrails into `memory-archive.md`.
3. **No structured exit gate between Active, specialized pages, Stable Profile, Canonical, and Archive.** Active entries kept growing verbatim across updates (up to 4.4 KB each), finished one-off events lingered for 30 days, and after the 2026-10-29 Canonical confidence review there was no explicit periodic triage deciding what expires, what graduates, and what meets the promotion bar.

## Decision

### 1. Unify `people / books / topics` as one alias-driven on-demand layer

- **Where**: `journal/topics/00-index.md` is the standing topic & health registry and rule sheet (git-ignored with `journal/`). New graduated topic pages live at `journal/topics/{slug}.md` with YAML frontmatter (`name`, `aliases`, `updated`, optional `question`). Existing health and topic documents stay in place (`journal/*.md`, `resources/health-data/**`, `resources/proxy/**`, `resources/tutoring/**`, etc.) and register their relative `path` + high-precision `aliases` in `journal/topics/00-index.md` — **zero file moves, zero broken wikilinks**.
- **Discovery**: `PAGE_KINDS` adds `"topics"`. `pages_mentioned(target)` scans native `journal/topics/*.md` and registered rows in `journal/topics/00-index.md` using the same Henry-owned text + WeChat scanner and alias length checks as `people` and `books`. Mentioned topic pages appear in `writeback-ai-day` and `check-read-budget --date` (including automatic line-range plans for any file over 24 KB, such as `resources/health-data/eyes/00-index.md`).
- **Maintenance**: `maintain-page --kind topics --slug <slug>` validates YAML frontmatter (`name`, `aliases`, `updated`) and non-empty body, enforces `--base-sha256` compare-and-swap, and archives previous versions to `journal/topics/.history/{slug}/` without forcing rigid people-page sections onto clinical or technical logs.
- **Light people roster**: `journal/people/00-index.md` gains a compact `## 轻档` table for low-frequency acquaintances who do not yet merit a full people page, preventing 30-day memory rollover from erasing them. `pages_mentioned(target)` surfaces a one-line roster reminder when those aliases appear (explicit two-letter all-uppercase initials `^[A-Z]{2}$` in the light roster match case-sensitively on ASCII word boundaries so ordinary English words never false-trigger). Family and other sensitive relationship pages still require Henry's draft review.
- **Kai visibility**: `prompts/telegram-entry.md` adds `life/journal/topics/00-index.md` next to people and book indexes so Kai can jump directly to standing health, career, finance, and network files (including under `life/resources/`, outside OpenClaw's vector index).

### 2. Restore `Active Hypotheses` to concise 30-day working memory

- **No graduated pointers in Active**: once a thread moves into `people/`, `books/`, `topics/00-index.md`, or `life-board.md`, its Active entry is immediately `archive-active`d.
- **Permanent identity facts go to `Stable Profile` atomically**: `maintain-memory` gains a transactional `promote-stable` action (mirroring `promote-canonical`: exact CAS match in Active, archive with provenance, idempotent append to `## Stable Profile`) so permanent identity facts never live in a 30-day rolling section or risk half-applied two-step migrations.
- **Concise Active entries**: target ~200–400 Chinese characters per entry (soft limit `1,200` bytes UTF-8: core hypothesis/context + dated anchors + reusable rule); full narratives stay in diaries, traces, or graduated topic/people pages. Finished one-off events archive upon closure.
- **Prefix hygiene guard**: `maintain-memory` rejects entries whose `content` repeats a leading `[YYYY-MM-DD] ` header.

### 3. Replace blind monthly cron sweeps with script-enforced aging alerts + Sunday triage

- **Disable blind launchd sweep**: unload `com.lifecopilot.compact-memory.plist` (kept as `.disabled` backup). `compact-memory` remains a manual CLI utility with `--dry-run`, validated `--days >= 1`, and explicit `(Archived: ...)` provenance markers.
- **Script-enforced visibility**: new `audit-memory-aging [--date YYYY-MM-DD] [--days 30] [--json]` command (sharing `--days >= 1` validation with `compact-memory`), also printed at the end of `writeback-ai-day` whenever `Active Hypotheses` has expired (`>30d`) entries, lingering graduated pointers, an `Active Hypotheses` section exceeding `24,000` bytes (one read budget — avoiding permanent false alarms from the ~24 KB `Stable Profile` + `Canonical Memories` base), or total `memory.md` exceeding `72,000` bytes; silent when clean.
- **Sunday four-way triage** (in `prompts/diary-mode.md` Step 2, or immediately when overdue):
  1. `archive-active` — one-off context or inactive hypotheses (default exit);
  2. Graduate to `people/` (or light roster), `books/`, or `topics/` (`00-index.md` / `journal/topics/{slug}.md`), then `archive-active`;
  3. `promote-stable` — move durable identity facts atomically into `Stable Profile` (or explicitly renew once if an active falsification window is still open);
  4. `promote-canonical` — only when meeting the post-2026-10-29 confidence bar: (a) an explicit principle/preference owned by Henry, (b) a behavior pattern backed by 3+ independent occasions with explicit non-extrapolation bounds, or (c) a verified collaboration/system rule.

## Interfaces

| Command | Change |
|---|---|
| `maintain-page --kind {people,books,topics}` | adds `topics` kind (`journal/topics/`, flexible body, YAML + alias + CAS + `.history/`) |
| `audit-memory-aging [--date] [--days 30] [--json]` | new (`--days >= 1`); reports expired Active entries, lingering graduated pointers, oversize entries (`>1,200B`), Active section `>24,000B`, and total `>72,000B` |
| `writeback-ai-day`, `check-read-budget --date` | surfaces mentioned `topics` pages (with relative paths) and `light-people` roster (including case-sensitive 2-letter uppercase initials); `writeback-ai-day` prints `Memory aging alert` when non-clean |
| `compact-memory [--days 30] [--dry-run]` | manual safety CLI (`--days >= 1`) with preview and provenance markers; blind launchd job disabled |
| `maintain-memory` | adds atomic `promote-stable` action and rejects duplicated leading `[YYYY-MM-DD] ` prefix inside `content` |

## Rule ownership

- **AGENTS.md** (L2, requested by Henry): version v4.10, file-map row for `topics`, unified read/write rules for `people / books / topics`, `audit-memory-aging`, and graduated-pointer-free Active memory governance.
- **prompts/diary-mode.md** (requested by Henry, kept ≤ 24 KB): read mentioned topic pages and light people roster; graduate without pointers; act on `Memory aging alert` with Sunday four-way triage and post-10-29 Canonical promotion bar.
- **prompts/telegram-entry.md** & **prompts/chat-mode.md**: consult `journal/topics/00-index.md` for standing health/topic context alongside `people/00-index.md` and `books/00-index.md`.

## Migration

1. Unload and disable `~/Library/LaunchAgents/com.lifecopilot.compact-memory.plist` (kept as `.disabled`).
2. Create `journal/topics/00-index.md` registering all 24 existing standing topic/health pages (including rescuing 6 October pages previously orphaned by `compact-memory`), and add `## 轻档` to `journal/people/00-index.md`.
3. Implement `topics` discovery, `audit-memory-aging`, and guards in `scripts/copilot.py`.
4. Back up `journal/memory.md`, move durable identity facts to `Stable Profile`, archive all 18 graduated pointers and triaged expired entries via `maintain-memory`, and confirm `journal/memory.md` shrinks cleanly while `audit-memory-aging` continues flagging the remaining legacy-verbose Active volume (>24 KB) for gradual Sunday slimming.
5. Add unit tests and run the full `tests/` suite (`check-read-budget` passes for all tracked files).
