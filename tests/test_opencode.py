import io
import json
import sqlite3
from contextlib import redirect_stdout
from datetime import date, datetime, timezone
from pathlib import Path

from scripts import copilot


def _create_opencode_db(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE session_v2 (
            id TEXT PRIMARY KEY,
            parent_id TEXT,
            title TEXT,
            time_created INTEGER NOT NULL,
            time_updated INTEGER NOT NULL
        );
        CREATE TABLE session_message (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            type TEXT NOT NULL,
            seq INTEGER NOT NULL,
            time_created INTEGER NOT NULL,
            time_updated INTEGER NOT NULL,
            data TEXT NOT NULL
        );
        CREATE TABLE session_part (
            message_id TEXT NOT NULL,
            session_id TEXT NOT NULL,
            ordinal INTEGER NOT NULL,
            type TEXT NOT NULL,
            time_created INTEGER NOT NULL,
            time_updated INTEGER NOT NULL,
            data TEXT NOT NULL,
            PRIMARY KEY (message_id, ordinal)
        );
        """
    )
    return conn


def test_opencode_keeps_visible_user_and_assistant_text_and_filters_noise(tmp_path, monkeypatch):
    db = tmp_path / "opencode.db"
    conn = _create_opencode_db(db)
    day = date(2026, 12, 6)
    ts1 = int(datetime(2026, 12, 6, 2, 0, tzinfo=timezone.utc).timestamp() * 1000)
    ts2 = int(datetime(2026, 12, 6, 2, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ts_prev = int(datetime(2026, 12, 5, 2, 0, tzinfo=timezone.utc).timestamp() * 1000)

    conn.execute(
        "INSERT INTO session_v2 VALUES (?, ?, ?, ?, ?)",
        ("ses_abc123_xyz", None, "Local  Chat", ts_prev, ts2),
    )
    conn.execute(
        "INSERT INTO session_v2 VALUES (?, ?, ?, ?, ?)",
        ("ses_child_999", "ses_abc123_xyz", "Subagent", ts1, ts2),
    )
    # Previous day message (must be excluded)
    conn.execute(
        "INSERT INTO session_message VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("msg_prev", "ses_abc123_xyz", "user", 1, ts_prev, ts_prev, json.dumps({"text": "yesterday"})),
    )
    # Target day messages
    conn.execute(
        "INSERT INTO session_message VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            "msg_u1",
            "ses_abc123_xyz",
            "user",
            2,
            ts1,
            ts1,
            json.dumps({"text": "hello local model", "files": [{"filename": "shot.png", "mime": "image/png"}]}),
        ),
    )
    conn.execute(
        "INSERT INTO session_message VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("msg_sys", "ses_abc123_xyz", "system", 3, ts1, ts1, json.dumps({"text": "system notice"})),
    )
    conn.execute(
        "INSERT INTO session_message VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("msg_syn", "ses_abc123_xyz", "synthetic", 4, ts1, ts1, json.dumps({"text": "restarted"})),
    )
    conn.execute(
        "INSERT INTO session_message VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("msg_cmp", "ses_abc123_xyz", "compaction", 5, ts1, ts1, json.dumps({"summary": "hidden"})),
    )
    conn.execute(
        "INSERT INTO session_message VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("msg_idle", "ses_abc123_xyz", "idle", 6, ts1, ts1, json.dumps({"outcome": "succeeded"})),
    )
    # Tool-only assistant message (no text parts -> skipped)
    conn.execute(
        "INSERT INTO session_message VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("msg_a_tool", "ses_abc123_xyz", "assistant", 7, ts1, ts1, json.dumps({})),
    )
    conn.execute(
        "INSERT INTO session_part VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("msg_a_tool", "ses_abc123_xyz", 0, "tool", ts1, ts1, json.dumps({"type": "tool", "name": "bash"})),
    )
    # Assistant message with reasoning + text parts
    conn.execute(
        "INSERT INTO session_message VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("msg_a1", "ses_abc123_xyz", "assistant", 8, ts2, ts2, json.dumps({})),
    )
    conn.execute(
        "INSERT INTO session_part VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("msg_a1", "ses_abc123_xyz", 0, "reasoning", ts2, ts2, json.dumps({"type": "reasoning", "text": "hidden thought"})),
    )
    conn.execute(
        "INSERT INTO session_part VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("msg_a1", "ses_abc123_xyz", 1, "text", ts2, ts2, json.dumps({"type": "text", "text": "visible reply"})),
    )
    # Subagent message (must be excluded)
    conn.execute(
        "INSERT INTO session_message VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("msg_sub", "ses_child_999", "user", 1, ts1, ts1, json.dumps({"text": "subagent prompt"})),
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(copilot, "OPENCODE_DB_PATH", db)
    result = copilot.pull_opencode(day)

    assert result.status == "pulled"
    assert result.session_count == 1
    assert result.message_count == 2
    assert "### OpenCode Session ses_abc123_xyz - Local Chat" in result.transcript
    assert "hello local model" in result.transcript
    assert "[Image: shot.png]" in result.transcript
    assert "visible reply" in result.transcript
    for hidden in ("yesterday", "system notice", "restarted", "hidden thought", "subagent prompt"):
        assert hidden not in result.transcript

    # Underscore session IDs must round-trip through the shared trace parser
    parsed = copilot.parse_trace(result.transcript, (copilot.TRACE_USER, "OpenCode"))
    assert len(parsed) == 1
    assert parsed[0].label == "OpenCode"
    assert parsed[0].session == "ses_abc123_xyz"
    assert parsed[0].title == "Local Chat"


def test_opencode_missing_db_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(copilot, "OPENCODE_DB_PATH", tmp_path / "missing.db")
    result = copilot.pull_opencode(date(2026, 12, 6))
    assert result.status == "empty"
    assert result.transcript == ""


def test_opencode_corrupt_db_is_optional_unavailable(tmp_path, monkeypatch):
    bad_db = tmp_path / "opencode.db"
    bad_db.write_bytes(b"not a sqlite database")
    monkeypatch.setattr(copilot, "OPENCODE_DB_PATH", bad_db)
    out = io.StringIO()
    with redirect_stdout(out):
        result = copilot.pull_opencode(date(2026, 12, 6))
    assert result.status == "unavailable"
    assert result.detail
    assert "warning: OpenCode skipped" in out.getvalue()
