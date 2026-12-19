# Life Copilot v4.11 — Direct Board and Inbox maintenance

Status — implemented 2026-12-19

## Decision

The user explicitly changed the L2 write boundary for two recurring maintenance tasks. A routine board update or a filing decision used to require a second turn, often the following morning. The user also had to scroll through the oldest entries to find the latest filing. Move those decisions into the existing closeout and make the result easy to inspect.

This is a user-directed system revision. The L0/L1 promotion mechanism still cannot change L2. The current entry point is [[AGENTS]], with the closeout sequence in [[diary-mode]].

## Authority

- In Diary Mode or an explicitly requested maintenance task, directly maintain the board and file inbox items within the requested scope. A request for preview or read-only inspection takes precedence.
- Ordinary Chat, capture, daytime refresh and read-only mirrors retain their previous boundaries. No new scheduler or external communication is authorized.
- Preserve user writing, private sources and active commitments. Deletion, unrelated moves, overwriting destination files, force flags, disputed canonical revisions and approval of new long-term rules retain their previous authorization requirements.

## Board

Check global freshness at seven days, individual active or waiting tracks at fourteen days, and the 24 KB read budget. Always check for event-driven changes. Read the current board and use its audit hash. Incorporate supported changes in the affected fields only. A decision the user has not made stays open. Age alone does not establish a project's state.

Use `writeback-life-board` with the audit’s `--base-sha256`. The command checks the structure and size, compares the base, saves the exact prior board under `journal/.history/life-board/`, replaces the board atomically and verifies the result. If the base changed, reread and merge. An explicit preview can still be staged separately. A routine update does not consume it or generate a reminder in Daily Suggestion.

To recover an edit, compare the saved copy with the current board and reapply the intended fields against a fresh audit hash. Keep later user edits intact.

## Inbox

Choose destinations by the purpose of capture and the relevant index. Process clear items independently of ambiguous ones. File useful inactive ideas under seeds. A possible duplicate or an unclear ownership or destination stays in place. Keep protected files, symlinks and public paths out of the move set.

`flush-inbox` accepts a JSON moves list as shown in the README. It checks the entire batch first. Each file moves to an unused path on the same volume. The command verifies content hashes and publishes one dated log section atomically. On an ordinary move or log write failure, it attempts to move the batch back without overwriting anything. After interruption, compare both locations and hashes before retrying. The agent maintains the relevant indexes and current references and verifies the result. Historical diary and conversation text remains intact.

The log retains its preamble and orders complete H2 runs by descending date, with later runs first on a given day. Backfills join the right day. `sort-flush-log` converts an old chronological log, snapshots the original in `journal/.history/inbox/` and leaves an already sorted log alone. Empty audits generate no extra rows.

## Verification

Tests cover guarded board writes, optional previews, recoverable snapshots, content and range preservation, same-day ordering, backfills, idempotence, dry runs, collisions, private routing and rollback on ordinary write failure. Verify the private migration separately by comparing the preamble and every run body against the original, then repeat the sort. Only synthetic fixtures belong in Git.
