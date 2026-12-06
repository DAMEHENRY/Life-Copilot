# Life Copilot

> Version: v4.9 (2026-10-10)
> Runtime: Claude Code / Codex + Obsidian + local files
> Design note: [[life-copilot-v4.9-rfc]]
> Current update: the Telegram entrance (Kai) takes its rules and memory from the vault, and traces are refreshed during the day. Since v4.5: book pages (v4.6), page trails (v4.7) and the day timeline (v4.8)

Life Copilot is Henry's local personal operating system. It is not a task app, not a scheduler, and not a database. It is a small set of files and scripts that help an AI assistant read the right local evidence, preserve provenance, and suggest the smallest useful next step.

## Design Philosophy

> **Do as much as needed, as little as possible.**

This remains the top-level rule in v4.9. The system should do enough to preserve evidence, protect writeback boundaries, and keep active work visible. It should avoid adding rules, files, scripts, or modes just because they might be useful someday.

In practice:

- Keep the evidence layer strict.
- Keep the operating layer light.
- Prefer one clear input route over many clever routes.
- Prefer a conversational projection over a generated schedule unless legacy Quant structure is explicitly needed.
- Let parked ideas stay in `seeds/` instead of forcing them into active projects.

---

## 1. Current Shape

The current system is organized around six surfaces:

| Surface | Path | Role |
|---|---|---|
| Rules | `AGENTS.md` | Runtime instructions for AI agents |
| Active board | `life-board.md` | What Henry is currently working on |
| Diary + memory | `journal/` | Evidence, traces, memory, and daily analysis |
| Seeds | `seeds/` | Valuable ideas that are not active projects yet |
| Scripts | `scripts/copilot.py` | Structural writeback and legacy helpers |
| Recall | `tools/recall/recall.py` | Local semantic search over diaries and AI traces; hits are candidates, not evidence |

The old Quant roadmap still exists, but it is no longer the life-wide source of truth:

| Legacy surface | Path | Current role |
|---|---|---|
| Quant roadmap | `quant/roadmap.md` | Historical reference |
| Quant state | `quant/state.md` | Legacy/manual Quant state |
| Quant schedules | `quant/schedules/` | Legacy generated schedule archive |
| XP artifacts | `quant/arsenal/` | Historical and reusable Quant learning assets |

---

## 2. Daily Operating Loop

The normal v4.9 loop is intentionally small:

1. Read `life-board.md`.
2. Read today's diary if it exists.
3. Check `journal/memory.md` for hot hypotheses.
4. If there are new files in `inbox/`, route them by `inbox/00-readme.md`.
5. If Henry asks for a plan, create a conversational projection from the board.

Default planning is **not** `update-schedule`. It is:

> active track -> next artifact -> today's one useful movement

Scripts are used only when they protect a structure that is easy to damage by hand.

### Diary Mode Completion Contract

When Diary Mode analysis completes for a day, the following six steps are the **default closing actions** (unless Henry says "只调查 / 不要写回 / dry run"). A closing greeting, when one is due, is drafted first from `journal/closing-greetings.md` and travels inside the writebacks below.

1. **Analysis Writeback** — write the relational response to `What Life Copilot Said` via `writeback-journal`. Memory, Board, inbox and tool status stay out of it.
2. **Automatic Memory Maintenance** — decide no-op / add / replace / promote / archive backstage, run `maintain-memory --dry-run`, then apply and reread. When the day's evidence touches someone who has a people page, maintain that page in the same step, as `journal/people/00-index.md` describes.
3. **Life Board Audit Gate** — run `audit-life-board --date YYYY-MM-DD`. If the board is due or the diary explicitly mentions board drift, the final response must include `Proposed Life Board Patch`; do not edit `life-board.md` unless Henry confirms.
4. **Inbox Audit / Inbox Closure Check** — list pending files in `inbox/`, suggest destinations per `inbox/00-readme.md`, but do not move or delete unless Henry explicitly asks. If inbox is empty, briefly note that.
5. **Daily Suggestion Writeback** — write a short direction for the target day to its `## 🧭 Daily Suggestion` via `writeback-daily-suggestion`. The body must use target-day voice (`today`, not `tomorrow`) and should reflect post-inbox-closure state — do not recommend inbox actions for files already moved during the audit.
6. **Final Response** — the relational response first, then the shortest account of the maintenance that really happened, with a read receipt: for each must-read source, the timeline and every trace included, whether it was read in full.

Life Board audit runs before inbox/Daily Suggestion so stale board context is surfaced while keeping board patches out of `What Life Copilot Said` unless the board is the diary topic. Inbox audit runs before Daily Suggestion so the suggestion does not recommend actions already completed during the nightly audit/flush. The sole authoritative contract lives in `prompts/diary-mode.md` §Completion Contract.

---

## 3. Routing

Mode triggers are soft suggestions, not hard gates.

| Mode | When to use | Prompt |
|---|---|---|
| Diary | A specific day, reflection, memory, emotional pattern | `prompts/diary-mode.md` |
| Chat | General discussion, lightweight tasks, thought development | `prompts/chat-mode.md` |
| Study | Non-Quant learning, reading, concepts, practice | `prompts/study-mode.md` |
| Quant | Quant learning, XP artifacts, legacy Quant workflows | `prompts/quant-mode.md` |

Diary analysis uses nearby context plus a default "far objective anchor" pass: for durable themes, it searches older dated journal entries, artifacts, and archived memories to weave 2–4 high-quality anchors (including at least one outside the recent 30 days when available) into a mini timeline. Details: `prompts/diary-mode.md` §远期客观锚点检索.

Before routing, the assistant should usually inspect:

- `life-board.md`
- `journal/memory.md`
- today's diary, if relevant

If a keyword and the actual context disagree, route by context.

---

## 4. Writeback Boundaries

The most important safety rule is that different kinds of text go to different places.

| Content | Destination | Command / method |
|---|---|---|
| Explicit Henry diary continuation (“记一下”) | `Thoughts & Reflections` | `writeback-thought` |
| Consolidated Chat experiences / thoughts | One generated `Thoughts & Reflections` block | `writeback-chat-capture` |
| Copilot's relational response to Henry | `What Life Copilot Said` | `writeback-journal` |
| Target-day direction (action, boundary, permission, or no-new-task) | `Daily Suggestion` (next day's diary) | `writeback-daily-suggestion` |
| Codex / native Claude Code / Life Claude Renderer / Antigravity / DeepSeek Harness / OpenCode / OpenClaw-Kai / zshs Codex, Claude Code and CatPaw / Claude, ChatGPT (incl. Health), DeepSeek, Gemini web daily traces | `journal/ai-conversations/` + diary wikilink index | `writeback-ai-day` |
| The internship period's zshs sessions, kept in one corpus | `journal/ai-conversations/zshs-internship-<start>-to-<end>/` (filtered visible records, manifest with hashes and remote raw paths, index) | `backfill-zshs` |
| Telegram / Kai raw conversation | Diary `From Kai` section | Manual paste |
| The same traces, kept current between diary analyses | `journal/ai-conversations/` (traces and timeline only; the diary is not touched) | `refresh-ai-day`, run by the laptop's sync job |
| Manually selected WeChat share exports | Raw ZIPs in `journal/wechat-imports/`; daily records and attachments in `journal/wechat/`; diary `From WeChat` index | `import-wechat`; also ingested by `writeback-ai-day` and `refresh-ai-day` |
| Durable memory | `journal/memory.md` | `maintain-memory` (`writeback-memory` is low-level append only) |
| Cumulative understanding of one person | `journal/people/{slug}.md` (git-ignored) | `maintain-page` |
| What accumulates about that person, one section a day | `journal/people/{slug}-trail.md` (git-ignored) | `maintain-page --day` |
| Cumulative understanding of one book, with its reading path | `journal/books/{slug}.md` (git-ignored) | `maintain-page --kind books` |
| The day's AI sessions and pasted WeChat chats on one time axis | `journal/ai-conversations/…/YYYY-MM-DD-timeline.md` (derived: an index, not evidence) | rebuilt by `writeback-ai-day`; `day-timeline` for an older day |
| Searchable insight index | `journal/insights.jsonl` | `append-insight` |

Do not use `writeback-thought` for the Copilot response. Do not use `writeback-journal` to imitate Henry's diary voice. The relational response, memory transaction, and target-day direction use separate input files.

For Diary Mode, these closing steps are default unless Henry explicitly says `dry run`, `only investigate`, or `do not write back`: write the person-first response with `writeback-journal`; run autonomous memory maintenance backstage; audit the Life Board and `inbox/`; then write the target-day direction with `writeback-daily-suggestion` using target-day voice (`today`, not `tomorrow`). Memory, Board, inbox, and tool status stay outside `What Life Copilot Said`. The Daily Suggestion input file contains only its body; `writeback-daily-suggestion` adds provenance. Inbox audit runs before Daily Suggestion so completed closure work is not recommended again.

Common commands:

```bash
python3 scripts/copilot.py preview-ai-day --date YYYY-MM-DD
python3 scripts/copilot.py writeback-ai-day --date YYYY-MM-DD
python3 scripts/copilot.py refresh-ai-day
python3 scripts/copilot.py backfill-zshs --since 2026-07-27
python3 scripts/copilot.py import-wechat --dry-run
python3 scripts/copilot.py import-wechat
python3 scripts/copilot.py writeback-chat-capture --date YYYY-MM-DD --input-file /tmp/capture.md
python3 scripts/copilot.py finalize-ai-day --hook-input-file /tmp/hook.json
python3 scripts/copilot.py writeback-journal --date YYYY-MM-DD --input-file /tmp/analysis.md
python3 scripts/copilot.py writeback-thought --date YYYY-MM-DD --title "标题" --input-file /tmp/thought.md
python3 scripts/copilot.py writeback-daily-suggestion --source-date YYYY-MM-DD --input-file /tmp/suggestion.md
python3 scripts/copilot.py maintain-memory --date YYYY-MM-DD --input-file /tmp/memory-operations.json --dry-run
python3 scripts/copilot.py maintain-memory --date YYYY-MM-DD --input-file /tmp/memory-operations.json
python3 scripts/copilot.py maintain-page --slug SLUG --input-file /tmp/page.md --base-sha256 SHA --dry-run
python3 scripts/copilot.py maintain-page --slug SLUG --day YYYY-MM-DD --day-file /tmp/day.md --dry-run
python3 scripts/copilot.py day-timeline --date YYYY-MM-DD
python3 scripts/copilot.py check-read-budget --date YYYY-MM-DD
python3 scripts/copilot.py writeback-memory --date YYYY-MM-DD --kind "pattern" --content "..."
python3 scripts/copilot.py append-insight --date YYYY-MM-DD --kind "pattern" --content "..."
```

`writeback-ai-day` and `preview-ai-day` require the Windows OpenClaw/Kai
source to be reachable over Tailscale SSH. They fail before writing a partial
archive if that source cannot be read. Use `--allow-missing-openclaw` only when
an intentionally incomplete archive has been explicitly accepted.

The internship Windows host (`zshs`) is optional. When it is reachable over
SSH, the same command also writes `YYYY-MM-DD-zshs-codex-trace.md`,
`YYYY-MM-DD-zshs-claude-code-trace.md` and `YYYY-MM-DD-zshs-catpaw-trace.md`
and adds their `From Kai` links. All three daily pulls share a 20-second budget.
Connection, timeout, or data errors produce one line and preserve existing
zshs traces. The host key is pinned to the Tailscale address `100.86.105.53`.
Set `LIFE_ZSHS_SSH_HOST` for a different SSH name. `backfill-zshs --since
2026-07-27 --until YYYY-MM-DD` imports a whole period into one corpus under
`journal/ai-conversations/zshs-internship-<start>-to-<end>/`.
`visible/*.tar.gz` holds visible user and assistant text, image placeholders,
and identifiers for re-rendering. `manifest.json` records sizes, SHA-256
hashes, and the location of the raw records on zshs. `index.md` links the
per-day traces. Re-running a backfill only creates missing output.

Local DeepSeek Harness conversations from `~/.dsh/sessions/` appear in their
own `From Kai` link and timeline entries. The importer reads compressed logs
with `zstd` and keeps visible user and assistant text.

Local OpenCode conversations from `~/.local/share/opencode/opencode.db` are
also imported as an optional source (visible user and assistant text only;
missing or unreadable DB never blocks the archive).

`writeback-ai-day` also syncs ChatGPT web conversations (including ChatGPT
Health), and optional Claude / DeepSeek / Gemini web conversations before
writing `YYYY-MM-DD-{claude,chatgpt,deepseek,gemini}-web-trace.md`. The
sync runs through the Chrome extension in `tools/web-chat-archiver/` using the
existing browser login; if Chrome is closed it is started in the background and
quit afterwards. Each provider syncs separately, so a failure on one side
(for example an expired login) does not keep the others from syncing, and an
optional provider failure only warns and uses the last local archive; required
provider failures still stop the writeback unless `--allow-missing-web-chats`
falls back to the last local archive for the failed side.
`preview-ai-day` reads that archive without syncing, and `finalize-ai-day`
never touches the browser. Setup and troubleshooting:
[tools/web-chat-archiver/00-readme.md](tools/web-chat-archiver/00-readme.md).

After the traces are written, `writeback-ai-day` rebuilds the day's timeline
next to them: every session, and every WeChat chat Henry pasted into the diary,
in time order, with the stretches where nothing ran and the minutes where two
things ran at once. The read plan the command prints names it in front of the
traces. It is read first and replaces none of them. `day-timeline` builds one
for an older day from the traces already on disk.

`refresh-ai-day` keeps the day's traces and timeline current between diary
analyses. The laptop's sync job runs it before each push of the read-only
mirror that Kai, the Telegram entrance, reads; the job runs every minute and
does nothing unless a mirrored file or an AI session changed. The refresh never
touches the diary, never syncs web chats, treats an unreachable Kai as normal,
and writes a trace only when it would differ. `writeback-ai-day` remains the
authoritative archive. Kai's own instructions are `prompts/telegram-entry.md`,
delivered with the mirror; it keeps no memory of its own and writes nothing to
the vault.

A day is first archived when its diary analysis starts, so what is said later
that evening is not in its traces yet. Run for today or yesterday,
`writeback-ai-day` also archives the latest earlier day again and prints how
many messages that added. Rewriting a trace keeps the messages its source no
longer has; dropping them needs `--force` and Henry's explicit approval.

```bash
python3 scripts/copilot.py install-web-chats
python3 scripts/copilot.py sync-web-chats
python3 scripts/copilot.py web-chats-status
```

Life Copilot maintains durable memory autonomously. Diary closeout always performs a backstage memory audit; Chat, Study, and Quant trigger it only when a clear durable signal appears. A no-op is silent. Actual changes are applied through `maintain-memory`, reread for verification, and reported outside the relational response without asking for line-by-line approval.

`maintain-memory` accepts a JSON object with a non-empty `operations` array. Supported actions are `no-op`, `add-active`, `replace-active`, `promote-canonical`, and `archive-active`. Add/replace/promote entries require a dated evidence wikilink; replace/promote/archive use an exact `match` entry and a `reason`, providing compare-and-swap protection. Always run `--dry-run` before the real transaction. `writeback-memory` remains a low-level manual append command, not the default autonomous path.

`append-insight` only writes `journal/insights.jsonl`. Durable memory and the searchable insight index remain distinct surfaces; do not mirror every memory entry into insights automatically.

Low-level Codex transcript commands exist for manual recovery or precise control:

```bash
python3 scripts/copilot.py writeback-codex-thread --date YYYY-MM-DD --thread-id THREAD_ID
python3 scripts/copilot.py writeback-codex-day --date YYYY-MM-DD
python3 scripts/copilot.py export-codex-thread --thread-id THREAD_ID --output-file /tmp/thread.md
python3 scripts/copilot.py export-codex-day --date YYYY-MM-DD --output-file /tmp/day.md
```

For normal diary analysis, prefer `writeback-ai-day`.

The daily importer reads native Claude Code sessions for this vault from its local project history and writes a separate `YYYY-MM-DD-claude-code-trace.md`. It keeps only visible user/assistant text, filters tool/thinking/sidechain/runtime records, and avoids sessions already represented by Claudian or Life Claude Renderer.

Ordinary Chat no longer writes one entry per turn. The complete raw conversation
belongs in the daily trace; Diary entry and an explicit bedtime close update one
stable merged capture. The project hook uses `UserPromptSubmit` plus `Stop` so
the final user request and one-line bedtime answer are included even when the
underlying Codex rollout is still being flushed.

---

## 5. Constrained Rule Evolution

`AGENTS.md` is the immutable L2 kernel. L0 runtime prompts and the L1 evolution
policy may change only through evidence, shadow evaluation, an isolated commit,
and a seven-day rollback window. See `prompts/evolution-policy.md`.

```bash
python3 scripts/copilot.py audit-system-rules --date YYYY-MM-DD --model MODEL
python3 scripts/copilot.py promote-system-rule --candidate-file MANIFEST
python3 scripts/copilot.py rollback-system-rule --candidate-id ID --reason henry-said-worse
```

The append-only ledger is `journal/system-evolution.jsonl`. Automated changes
cannot target L2, scripts, tests, eval floors, hooks, or permissions.

---

## 6. Active Board And Seeds

`life-board.md` is a slow-variable active context map, not a daily planner or todo list. Each track has:

- Active question
- Next artifact
- Stop condition
- Status

Daily projection reads the board but does not update it by default. Board updates are event-driven and evidence-based: next artifact completed, active question answered/expired, seed promoted, track paused/waiting/done/deleted, or repeated diary evidence showing drift.

**Periodic audit**: every diary analysis runs `audit-life-board --date YYYY-MM-DD`. If `life-board.md` is 7+ days stale or the diary explicitly mentions board drift/mechanism/review, Life Copilot must propose minimal patches in the final response. Henry approves; Copilot performs the maintenance through `writeback-life-board`. The audit may propose add/change/delete/pause/done, but does not auto-apply without Henry's confirmation.

Common board commands:

```bash
python3 scripts/copilot.py audit-life-board --date YYYY-MM-DD
python3 scripts/copilot.py writeback-life-board --date YYYY-MM-DD --input-file /tmp/life-board.md
```

`seeds/` is the greenhouse for ideas that are valuable but not active.

A seed can become an active board track only when it has:

- a realistic 2-3 session window
- a concrete next artifact
- a stop condition
- fit with the current board

The board should stay clean. Parked ideas belong in `seeds/00-index.md`, not on the board.

---

## 7. Resources Archive Mechanism

`resources/` is a topical library, not a dumping ground. Inbox flushes should route reference material into the closest stable shelf instead of leaving ordinary files at the root:

- Health/body/medical/nutrition/wearable data -> `resources/health-data/`
- School/enrollment/degree/UIBE administrative material -> `resources/uibe/`
- Reusable procedures and troubleshooting workflows -> `resources/sops/`
- Lifestyle, shopping, grooming, body comfort, or setup references -> `resources/better-life/`
- Film/TV/personal media inventories -> `resources/media/`
- Durable conceptual frameworks or methodology documents -> `resources/frameworks/`
- Family education references -> `resources/family-education/`
- Quant/finance references that are not XP notes -> `resources/finance-quant/`

The root of `resources/` should normally contain only `00-readme.md`, vault-level indexes, or rare cross-folder entrypoints. New resource folders should be created with a `00-index.md`; private resource contents remain covered by `.gitignore`.

---

## 8. Schedule Projection

v4.8 schedules remain projections, not training-era generated plans.

Default path:

1. Read `life-board.md`.
2. Look at active tracks.
3. Pick the next artifact that matters today.
4. Make a lightweight plan in conversation or diary analysis.
5. If the plan includes a next-day suggestion, write it to the target day's `## 🧭 Daily Suggestion` via `writeback-daily-suggestion`, using target-day voice (`today`, not `tomorrow`).

### Tomorrow Projection Input

The `## 🧭 Tomorrow Projection Input` section in the daily template is a low-friction input surface for tomorrow's conversational projection. It is **not** a task list or script gate.

- **Tomorrow anchor** — a fixed event, a minimal artifact, or both; it does not mean tomorrow can only have one thing.
- **Context / track** — natural language like `study`, `quant`, `body`, `family`, `Life Copilot`, `untracked`, or blank. Henry does not need to manually classify against `life-board.md`; Copilot maps it during analysis.
- **Known limits** — known commitments/constraints (NBA game, sleep, deadline, body condition, travel, family call, attention residue). Not a demand to predict tomorrow's energy. `unknown` is acceptable.
- **Do-not-expand** — the active boundary: what this should not turn into (e.g. "read paper but do not write code", "watch game but do not browse forums afterward").

Legacy Quant schedule generation still exists:

```bash
python3 scripts/copilot.py update-schedule --target-date YYYY-MM-DD
```

`update-schedule --date YYYY-MM-DD` only runs when that date's diary contains filled `## 📊 Legacy Quant Feedback`.

The default diary template does **not** include that section. If legacy Quant feedback is explicitly needed, paste the snippet from:

```text
templates/legacy-quant-feedback.md
```

---

## 9. Quant Tools

Quant Mode is now mostly a specialized study/project mode, not the default life loop.

Available Quant helpers:

```bash
python3 scripts/copilot.py quant-mission --xp XP-XX --date YYYY-MM-DD
python3 scripts/copilot.py quant-question-link --question "..." --top 8 --json
python3 scripts/copilot.py sync-quant-state --date YYYY-MM-DD --allow-missing-journal --chat-note "manual override"
python3 scripts/copilot.py sync-roadmap-stats
```

Retired helper commands:

- `quant-note`
- `quant-summary`

Session notes and summaries are maintained manually in `quant/arsenal/`.

---

## 10. File Rules

Naming:

- New folders and ordinary documents use lowercase kebab-case.
- `AGENTS.md` and `CLAUDE.md` stay uppercase.
- `00-index.md` and `00-readme.md` are allowed as directory entry files.
- Do not create new `01-*` sorting prefixes.

Privacy:

- `journal/` is private and gitignored.
- Personal Quant content such as resumes, schedules, projects, and career notes is gitignored.
- `inbox/`, `resources/`, `archives/`, and Obsidian local config are gitignored.
- `tools/recall/data/` holds chunk text and vectors of the private journal and is gitignored.

Before pushing:

```bash
git status --short
python3 -m py_compile scripts/copilot.py tools/recall/recall.py
git diff --check
```

---

## 11. What RFC Means

`RFC` means **Request for Comments**.

In this vault, RFCs live in `docs/rfcs/`. [[life-copilot-v4.8-rfc]] is the current design rationale and migration note; the earlier ones stay as history, and v4.6 to v4.8 are still in their observation weeks. It is not short for "refactor".

Use the RFC when you want to understand why the system changed. Use this README when you want to know how to operate it. `docs/rfcs/00-index.md` says which changes get an RFC and when an RFC stops changing.

---

## 12. Trial Week

Each promoted rule enters a seven-day observation window.

Watch for:

- whether ordinary Chat stays free of fragmented writebacks
- whether Diary entry and bedtime close merge the right user content
- whether direct bedtime requests close reliably without meta-discussion false positives
- whether each daily trace contains the final request and one-line reply
- whether each analysed day has a timeline, and the read receipt names it next to the traces
- whether an evolved rule improves its target without regressing other golden cases

Hard-constraint failure, “变差了”, or two matching soft regressions trigger rollback.

---

*Last updated: [[2026-10-09]]*
