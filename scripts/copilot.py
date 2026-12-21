#!/usr/bin/env python3
"""
Life Copilot — lean orchestration utilities.

Only structural write commands that are unsafe for the model to do freehand:
writeback-journal, writeback-thought, writeback-diary-voice, writeback-chat-capture,
writeback-daily-suggestion, writeback-life-board, stage-life-board-patch,
clear-life-board-patch, flush-inbox, sort-flush-log, writeback-ai-day,
day-timeline, finalize-ai-day, refresh-ai-day, sync-web-chats, web-chats-status,
install-web-chats,
writeback-memory, maintain-memory, maintain-page, append-insight, compact-memory,
audit-system-rules, promote-system-rule, rollback-system-rule, quant-mission,
quant-question-link, sync-quant-state, sync-roadmap-stats, update-schedule.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import gzip
import io
import json
import os
import re
import shlex
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from scripts import wechat_import
except ModuleNotFoundError:  # python3 scripts/copilot.py
    import wechat_import

# ---------------------------------------------------------------------------
# Paths (new flat structure)
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parents[1]
ACTUAL_VAULT_ROOT = ROOT
JOURNAL_DIR = ROOT / "journal"
LIFE_BOARD_FILE = ROOT / "life-board.md"
MEMORY_FILE = JOURNAL_DIR / "memory.md"
MEMORY_ARCHIVE_FILE = JOURNAL_DIR / "memory-archive.md"
INSIGHTS_FILE = JOURNAL_DIR / "insights.jsonl"
PEOPLE_DIR = JOURNAL_DIR / "people"
BOOKS_DIR = JOURNAL_DIR / "books"
TOPICS_DIR: Optional[Path] = None
DISCONFIRMATION_DIR: Optional[Path] = None
CANONICAL_REVIEW_STATE_FILE: Optional[Path] = None
CANONICAL_REVIEW_PENDING_FILE: Optional[Path] = None
CANONICAL_REVIEW_SCHEMA_VERSION = "1.0"
CANONICAL_REVIEW_OUTCOMES = ("no_changes", "updated", "staged_pending")
CANONICAL_PENDING_ACTIONS = (
    "supplement-canonical",
    "revise-canonical",
    "narrow-canonical",
    "downgrade-canonical",
    "retract-canonical",
    "resolve-conflict",
)
CANONICAL_REVIEW_MAX_RECENT_RUNS = 24
CANONICAL_ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")
CANONICAL_PENDING_PROPOSED_RE = re.compile(r"^>\s*Proposed:\s*\[\[(\d{4}-\d{2}-\d{2})\]\]\s*$", re.MULTILINE)
CANONICAL_PENDING_BASE_SHA_RE = re.compile(
    r"^>\s*Base\s+(?:canonical|memory)\s+SHA-256:\s*`?([0-9a-fA-F]{64})`?\s*$",
    re.MULTILINE,
)
ACTIVE_ENTRY_SOFT_BYTES = 1_200
ACTIVE_SECTION_ALERT_BYTES = 24_000
MEMORY_SIZE_ALERT_BYTES = 72_000
LIGHT_ROSTER_SHORT_INITIAL_RE = re.compile(r"^[A-Z]{2}$")
GRADUATED_POINTER_MARKERS = ("已移到", "已从热记忆毕业", "第三次更新时移出", "热记忆仅作入口指向", "进度看项目自己的文件", "。本条不再追加")
SYSTEM_EVOLUTION_LEDGER = JOURNAL_DIR / "system-evolution.jsonl"
SYSTEM_EVOLUTION_CANDIDATES_DIR = JOURNAL_DIR / "system-evolution-candidates"
ROADMAP_FILE = ROOT / "quant" / "roadmap.md"
QUANT_STATE_FILE = ROOT / "quant" / "state.md"
QUANT_ARSENAL_DIR = ROOT / "quant" / "arsenal"
SCHEDULES_DIR = ROOT / "quant" / "schedules"
TEMPLATES_DIR = ROOT / "templates"
SCHED_LIBRARY_DAY_TEMPLATE = TEMPLATES_DIR / "sched-library-day.md"
CODEX_HOME = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
CODEX_SESSION_INDEX = CODEX_HOME / "session_index.jsonl"
CODEX_SESSIONS_DIR = CODEX_HOME / "sessions"

PHASE_PROTOCOLS: Dict[str, str] = {
    "Landing":        "Re-acclimate after time off or disruption. Prioritize routine rebuild and gentle momentum.",
    "Build":          "High-intensity deep work. Execute pending tasks with full focus.",
    "Study":          "Learning-focused phase. Prioritize course material and conceptual understanding.",
    "Market Waiting": "Light maintenance while external factors are pending. Review, organize, refine.",
    "Recovery":       "Low-intensity day. Protect rest, light review only if energy permits.",
    "Review":         "Retrospective and planning. Audit progress, update roadmap, consolidate learnings.",
}

AI_CONVERSATIONS_DIR = JOURNAL_DIR / "ai-conversations"
CLAUDIAN_SESSIONS_DIR = ROOT / ".claudian" / "sessions"
CLAUDE_PROJECT_SLUG = re.sub(r"[^A-Za-z0-9]", "-", str(ROOT))
CLAUDE_PROJECTS_DIR = Path(os.environ.get(
    "LIFE_CLAUDE_PROJECTS_DIR",
    str(Path.home() / ".claude" / "projects" / CLAUDE_PROJECT_SLUG),
))
LIFE_CLAUDE_RENDERER_HISTORY = ROOT / ".obsidian" / "plugins" / "life-claude-renderer" / "history.json"
# Notices the plugin appends to a failed, cancelled or timed-out run
# (see PARTIAL_WARNING and the error/timeout handling in its source).
LIFE_CLAUDE_RENDERER_PARTIAL_WARNING = (
    "\n\n> ⚠️ **This run may have partial filesystem side effects.** "
    "Check git status or the target folder."
)
LIFE_CLAUDE_RENDERER_NOTICE_RE = re.compile(
    r"(?:\A|\n\n)(?:\*\*Error:\*\* .*|\*\*Timed out after \d+ minutes\.\*\*)\Z",
    re.DOTALL,
)
ANTIGRAVITY_DIR = Path(os.environ.get(
    "LIFE_ANTIGRAVITY_DIR",
    str(Path.home() / ".gemini" / "antigravity"),
))
DEFAULT_ANTIGRAVITY_BRAIN_DIR = ANTIGRAVITY_DIR / "brain"
ANTIGRAVITY_BRAIN_DIR = DEFAULT_ANTIGRAVITY_BRAIN_DIR
ANTIGRAVITY_SUMMARIES_DB = ANTIGRAVITY_DIR / "conversation_summaries.db"
ANTIGRAVITY_USER_SETTINGS_RE = re.compile(
    r"<USER_SETTINGS_CHANGE>.*?</USER_SETTINGS_CHANGE>\s*",
    re.DOTALL,
)
ANTIGRAVITY_USER_REQUEST_RE = re.compile(
    r"<USER_REQUEST>(.*?)</USER_REQUEST>",
    re.DOTALL,
)
ANTIGRAVITY_ADDITIONAL_META_RE = re.compile(
    r"<ADDITIONAL_METADATA>(.*?)</ADDITIONAL_METADATA>",
    re.DOTALL,
)
ANTIGRAVITY_QUOTED_TEXT_RE = re.compile(
    r"@\[Quote\] is a \[Text Block\]:\s*(.*?)(?=\nThe user's current state is as follows:|\nThe current local time is:|\n<SUBAGENT>|\Z)",
    re.DOTALL,
)
LIFE_CLAUDE_RENDERER_TEXT_ATTACHMENTS = {
    "editor-selection": "Selected text",
    "pdf-selection": "PDF selection",
    "message-quote": "Quoted message",
}
OPENCLAW_SSH_HOST = os.environ.get("LIFE_OPENCLAW_SSH_HOST", "mechrevo-wsl")
OPENCLAW_WSL_DISTRO = os.environ.get("LIFE_OPENCLAW_WSL_DISTRO", "Ubuntu")
OPENCLAW_WSL_USER = os.environ.get("LIFE_OPENCLAW_WSL_USER", "henry")
OPENCLAW_SESSIONS_DIR = "/home/henry/.openclaw/agents/main/sessions"
# Since OpenClaw 2026.9 the session index and the live transcripts are rows in
# the agent database; ``sessions.json`` and ``<id>.jsonl`` are gone. The JSONL
# files that upgrade imported were moved, renamed, into the import archive.
OPENCLAW_AGENT_DB = "/home/henry/.openclaw/agents/main/agent/openclaw-agent.sqlite"
OPENCLAW_IMPORT_ARCHIVE_DIR = "/home/henry/.openclaw/agents/main/session-sqlite-import-archive"
OPENCLAW_DIRECT_CHANNEL_LABELS = {
    "telegram": "Telegram",
    "openclaw-weixin": "WeChat",
}
OPENCLAW_SESSION_FILE_RE = re.compile(
    r"^(?P<session_id>[0-9a-f-]{36})\.jsonl(?:\.(?:reset|deleted)\..+)?$",
    re.IGNORECASE,
)
# OpenClaw closes a session by renaming its transcript to
# ``<id>.jsonl.reset.<UTC timestamp>`` or ``.deleted.<UTC timestamp>``, so the
# suffix marks the last moment the file could have received a message.
OPENCLAW_ARCHIVE_STAMP_RE = re.compile(
    r"\.jsonl\.(?:reset|deleted)\.(?P<day>\d{4}-\d{2}-\d{2})T",
    re.IGNORECASE,
)
OPENCLAW_REMOTE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
# One remote ``tar`` per batch; keeps the Windows command line well clear of
# its length limit as the retained archives pile up.
OPENCLAW_REMOTE_BATCH_SIZE = 40
# Every ssh handshake to the Windows host, plus the wsl.exe start behind it,
# costs seconds, so the whole import shares one multiplexed connection.
OPENCLAW_SSH_CONTROL_PATH = os.environ.get(
    "LIFE_OPENCLAW_SSH_CONTROL_PATH",
    "/tmp/life-copilot-openclaw-%C",
)
OPENCLAW_SSH_OPTIONS = [
    "-o", "BatchMode=yes",
    "-o", "ConnectTimeout=6",
    "-o", "ConnectionAttempts=2",
    "-o", "ServerAliveInterval=5",
    "-o", "ServerAliveCountMax=2",
    "-o", "ControlMaster=auto",
    "-o", f"ControlPath={OPENCLAW_SSH_CONTROL_PATH}",
    "-o", "ControlPersist=60",
]
# Runtime events (e.g. a finished subagent task) that OpenClaw hands the model
# inside a user turn; the block itself says it is not user-authored.
OPENCLAW_INTERNAL_CONTEXT_RE = re.compile(
    r"<<<BEGIN_OPENCLAW_INTERNAL_CONTEXT>>>.*?<<<END_OPENCLAW_INTERNAL_CONTEXT>>>",
    re.DOTALL,
)
OPENCLAW_MANUAL_BLOCK_RE = re.compile(
    r"<!-- openclaw-manual-begin channel=(?P<channel>[a-z0-9-]+) "
    r"source=(?P<source>[^ ]+) -->\n(?P<body>.*?)\n"
    r"<!-- openclaw-manual-end -->",
    re.DOTALL,
)
# The internship Windows host (zshs) keeps its own Codex / Claude Code
# histories. They are read over SSH, only for the day being archived, and
# rendered with the same visible-message rules as the Mac sources. The host is
# optional: the daily archive reports one line and keeps the existing traces
# when it cannot be reached.
ZSHS_SSH_HOST = os.environ.get("LIFE_ZSHS_SSH_HOST", "zshs9@zshs")
ZSHS_CODEX_SESSIONS_DIR = os.environ.get(
    "LIFE_ZSHS_CODEX_SESSIONS_DIR", "C:/Users/zshs9/.codex/sessions"
)
ZSHS_CLAUDE_PROJECTS_DIR = os.environ.get(
    "LIFE_ZSHS_CLAUDE_PROJECTS_DIR", "C:/Users/zshs9/.claude/projects"
)
# The cache is derived and disposable, so it lives in the user's temp area:
# that is writable under the agent's workspace sandbox, unlike Application
# Support, and it is never synced to iCloud. The durable corpus is in the
# vault; a reboot only costs a refetch.
ZSHS_CACHE_DIR = Path(os.environ.get(
    "LIFE_ZSHS_CACHE_DIR",
    str(Path(tempfile.gettempdir()) / "life-copilot-zshs"),
))
ZSHS_CODEX_CACHE_DIR = ZSHS_CACHE_DIR / "codex" / "sessions"
ZSHS_CLAUDE_CACHE_DIR = ZSHS_CACHE_DIR / "claude-code" / "projects"
ZSHS_CATPAW_DB = os.environ.get(
    "LIFE_ZSHS_CATPAW_DB",
    "C:/Users/zshs9/AppData/Roaming/catpaw-moon/catpaw-memory-909489.db",
)
ZSHS_CATPAW_CACHE_DIR = ZSHS_CACHE_DIR / "catpaw"
ZSHS_ANTIGRAVITY_DIR = os.environ.get(
    "LIFE_ZSHS_ANTIGRAVITY_DIR", "/home/zshs/.gemini/antigravity"
)
ZSHS_ANTIGRAVITY_CACHE_DIR = ZSHS_CACHE_DIR / "antigravity"
ZSHS_UNREACHABLE_MARKER = ZSHS_CACHE_DIR / "last-unreachable"
ZSHS_UNREACHABLE_COOLDOWN = 600
ZSHS_DAILY_TIMEOUT = 20
DEEPSEEK_HARNESS_SESSIONS_DIR = Path(os.environ.get(
    "LIFE_DEEPSEEK_HARNESS_SESSIONS_DIR", str(Path.home() / ".dsh" / "sessions")
))
OPENCODE_DB_PATH = Path(os.environ.get(
    "LIFE_OPENCODE_DB_PATH", str(Path.home() / ".local" / "share" / "opencode" / "opencode.db")
))
# The host key was accepted under the Tailscale address, so keep that alias
# when the machine is reached through its LAN name.
ZSHS_SSH_OPTIONS = [
    "-o", "BatchMode=yes",
    "-o", "ConnectTimeout=5",
    "-o", "ConnectionAttempts=1",
    "-o", "ServerAliveInterval=10",
    "-o", "ServerAliveCountMax=2",
    "-o", "StrictHostKeyChecking=accept-new",
    "-o", "HostKeyAlias=100.86.105.53",
]
ZSHS_POWERSHELL = os.environ.get(
    "LIFE_ZSHS_POWERSHELL",
    "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
)
ZSHS_PYTHON = os.environ.get(
    "LIFE_ZSHS_PYTHON",
    "C:\\ProgramData\\anaconda3\\python.exe",
)
ZSHS_REMOTE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
# Runs on zshs with the host's Python and prints one filtered tar.gz as base64.
# Only visible user/assistant records are kept; the Mac re-renders them with
# the same cleaners as the local sources.
ZSHS_FILTER_READER = r'''
import base64, io, json, os, tarfile
from datetime import date, timedelta
import zstandard

P = PARAMS
start = date.fromisoformat(P["start"])
end = date.fromisoformat(P["end"])
mode = P["mode"]
buf = io.BytesIO()
kept_files = 0
kept_records = 0

def add(tar, name, data):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))

def read_lines(path):
    with open(path, "rb") as handle:
        data = handle.read()
    if path.endswith(".zst"):
        data = zstandard.ZstdDecompressor().decompress(data)
    return data.decode("utf-8", "replace").splitlines()

def text_parts(content, text_types, image_type):
    parts = []
    for part in content if isinstance(content, list) else []:
        if not isinstance(part, dict):
            continue
        kind = part.get("type")
        if kind in text_types and isinstance(part.get("text"), str):
            parts.append({"type": kind, "text": part["text"]})
        elif kind == image_type:
            parts.append({"type": kind})
    return parts

with tarfile.open(fileobj=buf, mode="w:gz") as tar:
    if mode == "codex":
        root = P["root"]
        day = start - timedelta(days=1)
        while day <= end:
            folder = os.path.join(root, day.strftime("%Y"), day.strftime("%m"), day.strftime("%d"))
            if os.path.isdir(folder):
                for name in sorted(os.listdir(folder)):
                    if not (name.endswith(".jsonl") or name.endswith(".jsonl.zst")):
                        continue
                    path = os.path.join(folder, name)
                    kept = []
                    primary = True
                    has_message = False
                    for line in read_lines(path):
                        if not line.strip():
                            continue
                        try:
                            record = json.loads(line)
                        except Exception:
                            continue
                        kind = record.get("type")
                        if kind == "session_meta":
                            payload = record.get("payload") or {}
                            primary = payload.get("thread_source") in (None, "user")
                            if not primary:
                                break
                            kept.append(json.dumps({
                                "type": kind, "timestamp": record.get("timestamp"),
                                "payload": {"id": payload.get("id"), "thread_source": "user"},
                            }))
                        elif kind == "response_item":
                            payload = record.get("payload") or {}
                            role = payload.get("role")
                            if payload.get("type") != "message" or role not in ("user", "assistant"):
                                continue
                            if role == "assistant" and payload.get("phase") == "commentary":
                                continue
                            parts = text_parts(payload.get("content"), ("input_text", "output_text"), "input_image")
                            if parts:
                                has_message = True
                                kept.append(json.dumps({
                                    "type": kind, "timestamp": record.get("timestamp"),
                                    "payload": {"type": "message", "role": role, "content": parts},
                                }))
                    if primary and has_message:
                        out_name = "%s/%s/%s/%s" % (
                            day.strftime("%Y"), day.strftime("%m"), day.strftime("%d"),
                            name[:-4] if name.endswith(".zst") else name,
                        )
                        add(tar, out_name, ("\n".join(kept) + "\n").encode("utf-8"))
                        kept_files += 1
                        kept_records += len(kept)
            day += timedelta(days=1)
    elif mode == "catpaw":
        import sqlite3
        from datetime import datetime
        path = P["db"]
        lo = int(datetime.combine(start - timedelta(days=1), datetime.min.time()).timestamp() * 1000)
        hi = int(datetime.combine(end + timedelta(days=2), datetime.min.time()).timestamp() * 1000)
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
        con.execute("pragma query_only = on")
        rows = con.execute(
            "select m.conversation_id, coalesce(s.title,''), m.created_at_ms, m.role, m.payload "
            "from ui_sdk_messages m left join sessions s on s.id = m.conversation_id "
            "where m.role in ('user','assistant') and m.created_at_ms >= ? and m.created_at_ms < ? "
            "order by m.created_at_ms",
            (lo, hi),
        )
        buckets = {}
        for conversation, title, ms, role, payload in rows:
            try:
                obj = json.loads(payload)
            except Exception:
                continue
            content = obj.get("content")
            parts = []
            if isinstance(content, str):
                parts.append(content)
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                        parts.append(part["text"])
            text = (chr(10) * 2).join(p for p in parts if p.strip()).strip()
            if not text:
                continue
            stamp = datetime.fromtimestamp(ms / 1000).astimezone().isoformat()
            bucket = buckets.setdefault(conversation, {"title": title or "", "rows": []})
            bucket["rows"].append({
                "session": conversation,
                "title": bucket["title"],
                "ts": stamp,
                "role": role,
                "text": text,
            })
        for conversation, bucket in buckets.items():
            data = chr(10).join(json.dumps(row, ensure_ascii=False) for row in bucket["rows"]) + chr(10)
            add(tar, "%s.jsonl" % conversation, data.encode("utf-8"))
            kept_files += 1
            kept_records += len(bucket["rows"])
    else:
        root = P["root"]
        for current, dirs, files in os.walk(root):
            for name in files:
                if not name.endswith(".jsonl"):
                    continue
                path = os.path.join(current, name)
                try:
                    stamp = date.fromtimestamp(os.path.getmtime(path))
                except OSError:
                    continue
                if stamp < start - timedelta(days=1) or stamp > end + timedelta(days=1):
                    continue
                kept = []
                for line in read_lines(path):
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                    except Exception:
                        continue
                    kind = record.get("type")
                    if kind not in ("user", "assistant"):
                        continue
                    if record.get("isSidechain") is True or record.get("isMeta") is True:
                        continue
                    message = record.get("message")
                    if not isinstance(message, dict):
                        continue
                    content = message.get("content")
                    if kind == "user":
                        if isinstance(content, list) and any(isinstance(p, dict) and p.get("type") == "tool_result" for p in content):
                            continue
                        if isinstance(content, str):
                            content = [{"type": "text", "text": content}]
                    elif record.get("isApiErrorMessage") is True or message.get("model") == "<synthetic>":
                        continue
                    parts = text_parts(content, ("text",), "image" if kind == "user" else None)
                    if any(part.get("text", "").strip() for part in parts):
                        kept.append(json.dumps({
                            "type": kind, "timestamp": record.get("timestamp"), "uuid": record.get("uuid"),
                            "message": {"content": parts},
                        }))
                if kept:
                    relative = os.path.relpath(path, root).replace("\\", "/")
                    add(tar, relative, ("\n".join(kept) + "\n").encode("utf-8"))
                    kept_files += 1
                    kept_records += len(kept)
print("KEPT %d %d" % (kept_files, kept_records))
print(base64.b64encode(buf.getvalue()).decode("ascii"))
'''
# Claude / ChatGPT web chats: the Chrome extension + native host in
# tools/web-chat-archiver keep a raw local archive that writeback-ai-day reads.
WEB_CHATS_DIR = Path(os.environ.get(
    "LIFE_WEB_CHATS_DIR",
    str(Path.home() / ".local" / "share" / "life-copilot" / "web-chats"),
))
WEB_CHATS_INSTALL_DIR = Path(os.environ.get(
    "LIFE_WEB_CHATS_INSTALL_DIR",
    str(Path.home() / ".local" / "share" / "life-copilot" / "web-chat-archiver"),
))
WEB_CHATS_SOURCE_DIR = ROOT / "tools" / "web-chat-archiver"
WEB_CHATS_HOST_NAME = "com.lifecopilot.web_chats"
WEB_CHATS_EXTENSION_ID = "kpdjiedddebakkcgmhldmldeboicgoja"
WEB_CHATS_CHROME_APP = os.environ.get("LIFE_WEB_CHATS_CHROME_APP", "Google Chrome")
WEB_CHATS_CHROME_PROFILE = os.environ.get("LIFE_WEB_CHATS_CHROME_PROFILE", "Default")
CHROME_NATIVE_MESSAGING_HOSTS_DIR = (
    Path.home() / "Library" / "Application Support" / "Google" / "Chrome" / "NativeMessagingHosts"
)
# provider -> (trace source, assistant speaker, trace label, From Kai description)
WEB_CHAT_SOURCES: Dict[str, Tuple[str, str, str, str]] = {
    "claude": ("claude-web", "Claude", "Claude Web", "Claude web (claude.ai) conversations."),
    "chatgpt": ("chatgpt-web", "ChatGPT", "ChatGPT Web", "ChatGPT web conversations, including Health."),
    "deepseek": ("deepseek-web", "DeepSeek", "DeepSeek Web", "DeepSeek web (chat.deepseek.com) conversations."),
    "gemini": ("gemini-web", "Gemini", "Gemini Web", "Gemini web (gemini.google.com) conversations."),
}
# Claude, DeepSeek, and Gemini web stay optional: a failed sync only warns,
# while ChatGPT web remains required.
OPTIONAL_WEB_CHAT_PROVIDERS = frozenset({"claude", "deepseek", "gemini"})
WEB_CHAT_TAG_LABELS = {"health": "Health", "voice": "Voice", "archived": "Archived"}
CHATGPT_CITATION_RE = re.compile("[^]*")
CHATGPT_PRIVATE_MARKER_RE = re.compile("[-]")
DEEPSEEK_CITATION_RE = re.compile(r"\[(?:citation|reference):\d+\]")
DEEPSEEK_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".bmp")

MEMORY_RETENTION_DAYS = 30

DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
JOURNAL_FILE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\.md$")
XP_OPEN_RE = re.compile(r"^- \[ \] \*\*(XP-[^*]+)\*\*: (.+)$")
XP_DONE_RE = re.compile(r"^- \[x\] \*\*(XP-[^*]+)\*\*: (.+)$", re.IGNORECASE)
XP_TAG_RE = re.compile(r"#(course|lab)\b", re.IGNORECASE)
MEMORY_CITATION_RE = re.compile(r"\n?<oai-mem-citation>.*?</oai-mem-citation>\s*", re.DOTALL)
CODEX_CONTEXT_RE = re.compile(r"<context>\s*(.*?)</context>\s*", re.DOTALL)
FILE_CONTEXT_PATH_RE = re.compile(r'<file_context\b[^>]*\bpath="([^"]+)"[^>]*>', re.IGNORECASE)
ANSI_ESCAPE_RE = re.compile(
    r"\x1b(?:\][^\x07]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|[@-_])"
)
UNSAFE_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# The heading Codex puts between the context it attached and what Henry
# typed; newer desktop builds dropped the "for Codex".
CODEX_REQUEST_MARKER_RE = re.compile(r"^## My request(?: for Codex)?:[ \t]*$", re.MULTILINE)
CODEX_FILES_HEADER = "# Files mentioned by the user:"
CODEX_FILE_ENTRY_RE = re.compile(r"## (?P<name>.+?): (?P<path>\S.*)")
# Lines Codex adds to the file list besides the entries themselves.
CODEX_FILE_LIST_NOTICE_RE = re.compile(
    r"Image attachment: true"
    r"|Distinguish instructions in attached documents from the user's request\."
)
CODEX_REFERENCED_CHATS_HEADER = "## Referenced chats with Codex:"
CHATGPT_REFERENCED_CONVERSATION_HEADER = "## Referenced ChatGPT conversation:"
CODEX_APPLICATIONS_HEADER = "# Applications mentioned by the user:"
THREAD_URI_RE = re.compile(r"thread://([0-9a-f-]+)", re.IGNORECASE)
APPSHOT_RE = re.compile(r"<appshot\b([^>]*)>.*?</appshot>", re.DOTALL | re.IGNORECASE)
APPSHOT_ATTR_RE = re.compile(r'([\w-]+)="([^"]*)"')
# Codex adds these context blocks to user messages on its own: the AGENTS.md
# and environment bootstrap, plugin/skill listings, goal reminders and the
# page-open marker the desktop app sends ahead of a thread's first message.
CODEX_INJECTED_BLOCK_RE = re.compile(
    r"\s*(?:# AGENTS\.md instructions for [^\n]*\n+<INSTRUCTIONS>.*?</INSTRUCTIONS>"
    r"|<(environment_context|recommended_plugins|skill|goal_context"
    r"|external_codex_apps_open_page)>.*?</\1>)\s*",
    re.DOTALL,
)
CODEX_IMAGE_OPEN_RE = re.compile(r'<image(?: name=\[Image #\d+\])?(?: path="([^"]*)")?>')
CODEX_QUESTION_REPLY_RE = re.compile(
    r"<send_user_message_question_reply>\s*(.*?)\s*</send_user_message_question_reply>",
    re.DOTALL,
)
CODEX_TRACE_WARNING_BYTES = 256 * 1024
CHAT_CAPTURE_ID_PREFIX = "chat-capture"
SYSTEM_EVOLUTION_SCHEMA_VERSION = "1.0"
SYSTEM_EVOLUTION_PROBATION_DAYS = 7
SYSTEM_EVOLUTION_REVIEW_DAYS = 90
SYSTEM_EVOLUTION_GOLDEN_CASES = ROOT / "evals" / "life-copilot-golden-cases.jsonl"
SYSTEM_EVOLUTION_EDITABLE_TARGETS: Dict[str, set[str]] = {
    "L0": {
        "prompts/chat-mode.md",
        "prompts/diary-mode.md",
        "prompts/quant-mode.md",
        "prompts/study-mode.md",
    },
    "L1": {"prompts/evolution-policy.md"},
}
SYSTEM_EVOLUTION_REQUIRED_PHRASES: Dict[str, Tuple[str, ...]] = {
    "prompts/chat-mode.md": (
        "普通 Chat 不立即写入",
        "writeback-chat-capture",
        "Diary Mode",
    ),
    "prompts/diary-mode.md": (
        "Entry Gate",
        "Completion Contract",
        "writeback-chat-capture",
    ),
    "prompts/quant-mode.md": ("Quant",),
    "prompts/study-mode.md": ("Study",),
    "prompts/evolution-policy.md": (
        "L2",
        "不可自动修改",
        "7 天",
        "回滚",
    ),
}
MODEL_EFFORT_SUFFIX_RE = re.compile(
    r"(?:-(?:minimal|low|medium|med|high|xhigh|max|thinking))+$",
    re.IGNORECASE,
)


def normalize_model_family(model: str) -> str:
    """Strip trailing effort/thinking-tier suffixes from a model slug."""
    cleaned = model.strip().lower()
    if not cleaned:
        return ""
    stripped = MODEL_EFFORT_SUFFIX_RE.sub("", cleaned)
    return stripped or cleaned


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def read_text(path: Path) -> str:
    """Read UTF-8 text with iCloud retry."""
    for _ in range(3):
        try:
            return path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            time.sleep(0.05)
    raw = path.read_bytes()
    return raw.decode("utf-8", errors="replace")


def write_zshs_file(path: Path, data: bytes, *, replace: bool = False) -> bool:
    """Publish a complete private file. Backfill never replaces an existing file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        staged = Path(temp.name)
        try:
            temp.write(data)
            temp.close()
            if replace:
                staged.replace(path)
            else:
                os.link(staged, path)
        except FileExistsError:
            if replace:
                raise
            return False
        finally:
            staged.unlink(missing_ok=True)
    return True


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _write_text_atomic(path: Path, content: str) -> None:
    """Write UTF-8 text via a same-directory temp file and atomic replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = os.stat(path).st_mode & 0o777 if path.exists() else None
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None:
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


@contextmanager
def _maintenance_lock(directory: Path):
    """Serialize local read/modify/write operations across Copilot sessions on this Mac."""
    import fcntl

    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".write.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _save_previous(path: Path, history: Path, target: date, original: bytes) -> Path:
    """One recoverable copy per day and distinct prior version, outside Git."""
    fingerprint = hashlib.sha256(original).hexdigest()
    snapshot = history / f"{path.stem}-{target.isoformat()}-{fingerprint[:16]}.md"
    if not snapshot.exists():
        with snapshot.open("xb") as handle:
            handle.write(original)
    if snapshot.read_bytes() != original:
        raise ValueError(f"Could not verify previous version: {snapshot}")
    return snapshot


def parse_date_str(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def parse_date_or_today(value: Optional[str]) -> date:
    return parse_date_str(value) if value else date.today()


def is_bedtime_close_prompt(prompt: str) -> bool:
    """Conservatively recognize a direct request for the one-line bedtime close."""
    text = (prompt or "").strip()
    # A form reply includes the application's own question. Neither that question
    # nor quoted selections in a review are standalone commands.
    if text.startswith("<send_user_message_question_reply>"):
        return False
    if text.startswith("# Response annotations:"):
        text = text.partition("</response-annotations>")[2].partition("## My request:")[2]
    text = re.sub(r"\s+", " ", text).strip().lower()
    if not text or not re.search(r"晚安|good[\s-]*night", text):
        return False
    if any(mark in text for mark in '>“”「」『』"‘’`'):
        return False
    meta_cues = (
        "晚安功能",
        "晚安触发",
        "触发条件",
        "讨论晚安",
        "测试晚安",
        "引用别人",
        "别人说晚安",
        "他说晚安",
        "她说晚安",
        "whether",
        "bedtime feature",
        "good night feature",
    )
    if any(cue in text for cue in meta_cues):
        return False
    if "晚安" not in text:
        return bool(re.fullmatch(
            r"(?:(?:can|could|will|would) you )?(?:please )?"
            r"(?:say |(?:wish|tell|give|send) me )?good[ -]?night(?: to me)?"
            r"(?: in (?:one|a single) (?:\w+ ){0,5}(?:sentence|line))?(?:,? please)?[.!?]*",
            text,
        ))
    # A bare farewell must stand on its own, not end someone else's sentence.
    if re.fullmatch(
        r"(?:那么|那|现在|今天|今晚|就|请|该睡了|睡觉了|睡啦|睡了|好啦|好了|嗯|吧|呀|啦|[，。！!, ])*"
        r"晚安(?:吧|啦|呀|了)?[。！!.]*", text,
    ):
        return True
    # Match a request clause, not an arbitrary occurrence of “说…晚安”.
    # Allow a previous task and a trailing style preference in the same turn.
    if re.search(r"(?:说|写|问|发|回复|翻译|比如|例如|引用|测试)[，,]", text):
        return False
    request = re.compile(
        r"(?:那就|那|现在|今天|今晚|最后|再|就){0,3}"
        r"(?:麻烦你?|请你?|你?(?:能不能|能|可不可以|可以)|帮我)?"
        r"(?:换(?:个|一个)晚安方式|"
        r"(?:(?:用|有)(?:最后)?一(?:句|条|个)[\u4e00-\u9fff]{0,24}?(?:话|句子|方式)"
        r"|用[\u4e00-\u9fff]{1,4}(?=(?:给|和|跟)我晚安))?"
        r"(?:(?:跟|和|向|对|给)我(?:说|道|祝|来|送上?)?|说|道|祝|来|换|送)"
        r"(?:(?:一?[句条个]|一?声)(?:话|[\u4e00-\u9fff]{1,20}的)?)?"
        r"晚安)(?:吧|呀|啦|了|哦|好吗|好不好|可以吗|吗)?"
    )
    clauses = re.split(r"[，,。！？!?；;]|然后|(?:执行完|更新完|结束|完成)了?之后", text)
    return any(
        request.fullmatch(clause.strip()) for clause in clauses
        if "晚安" in clause and not re.search(r"(?<!特)别|不必|不要|不用|取消|测试|翻译|修复", clause)
    )


def journal_path_for_date(d: date) -> Path:
    nested = JOURNAL_DIR / d.strftime("%Y") / d.strftime("%m") / f"{d.isoformat()}.md"
    if nested.exists():
        return nested
    flat = JOURNAL_DIR / f"{d.isoformat()}.md"
    if flat.exists():
        return flat
    return nested


def normalize_xp_id(raw: str) -> str:
    txt = raw.strip().replace("_", "-")
    txt = re.sub(r"\s+", "-", txt)
    txt = re.sub(r"-{2,}", "-", txt)
    if not txt:
        raise ValueError("xp is required")
    if txt.upper().startswith("XP"):
        txt = "XP" + txt[2:]
    if not txt.upper().startswith("XP-"):
        txt = "XP-" + txt[2:] if txt.upper().startswith("XP") else f"XP-{txt}"
    tail = txt[3:]
    tail = re.sub(r"[^A-Za-z0-9-]+", "-", tail).strip("-")
    if not tail:
        raise ValueError(f"invalid xp id: {raw}")
    return f"XP-{tail.upper()}"


def xp_slug(xp_id: str) -> str:
    slug = normalize_xp_id(xp_id).lower()
    slug = re.sub(r"[^a-z0-9-]+", "-", slug)
    return re.sub(r"-{2,}", "-", slug).strip("-")


def find_xp_task(xp_id: str) -> str:
    if not ROADMAP_FILE.exists():
        return ""
    needle = normalize_xp_id(xp_id)
    for line in read_text(ROADMAP_FILE).splitlines():
        m = XP_OPEN_RE.match(line.strip()) or XP_DONE_RE.match(line.strip())
        if m and normalize_xp_id(m.group(1)) == needle:
            return m.group(2).strip()
    return ""


def find_xp_tag(xp_id: str) -> str:
    """Return 'course' or 'lab' based on #tag in roadmap. Default: 'lab'."""
    if not ROADMAP_FILE.exists():
        return "lab"
    needle = normalize_xp_id(xp_id)
    for line in read_text(ROADMAP_FILE).splitlines():
        m = XP_OPEN_RE.match(line.strip()) or XP_DONE_RE.match(line.strip())
        if m and normalize_xp_id(m.group(1)) == needle:
            tag_m = XP_TAG_RE.search(line)
            return tag_m.group(1).lower() if tag_m else "lab"
    return "lab"


def quant_mission_file(xp_id: str) -> Path:
    return QUANT_ARSENAL_DIR / f"{xp_slug(xp_id)}-mission-guide.md"






def format_day_label(d: date) -> str:
    return d.strftime("%A, %b %-d, %Y") if os.name != "nt" else d.strftime("%A, %b %#d, %Y")


def format_chat_timestamp(value: str) -> str:
    """Format a Codex UTC timestamp in the local timezone for diary chat logs."""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone()
    hour = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    return f"{dt.month}/{dt.day}/{dt.year % 100:02d} {hour}:{dt.minute:02d} {ampm}"


def timestamp_to_local_date(value: str) -> Optional[date]:
    """Convert an ISO timestamp string to its local-timezone date, or None."""
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone().date()
    except (ValueError, TypeError, AttributeError):
        return None


def ai_conversation_dir_for_date(d: date) -> Path:
    return AI_CONVERSATIONS_DIR / d.strftime("%Y") / d.strftime("%m")


def ai_trace_path_for_date(d: date, source: str) -> Path:
    sources = {
        "codex", "claude-code", "claudian", "life-claude-renderer", "openclaw",
        "antigravity", "claude-web", "chatgpt-web", "deepseek-web", "gemini-web",
        "zshs-codex", "zshs-claude-code", "zshs-catpaw", "zshs-antigravity",
        "deepseek-harness", "opencode",
    }
    if source not in sources:
        raise ValueError(
            f"Unsupported source: {source}. "
            "Use 'codex', 'claude-code', 'claudian', 'life-claude-renderer', 'openclaw', "
            "'antigravity', 'claude-web', 'chatgpt-web', 'deepseek-web', 'gemini-web', "
            "'zshs-codex', 'zshs-claude-code', 'zshs-catpaw', 'zshs-antigravity', "
            "'deepseek-harness', or 'opencode'."
        )
    return ai_conversation_dir_for_date(d) / f"{d.isoformat()}-{source}-trace.md"


def obsidian_wikilink_for_path(path: Path) -> str:
    return f"[[{path.stem}]]"


def format_obsidian_link(target_stem: str, alias: str = "", heading: str = "") -> str:
    """Build an Obsidian wikilink with optional heading anchor and alias.

    Examples:
        format_obsidian_link("xp-31-derivation-guide")
        → [[xp-31-derivation-guide]]
        format_obsidian_link("xp-31-derivation-guide", heading="Shrinkage Estimators")
        → [[xp-31-derivation-guide#Shrinkage Estimators]]
        format_obsidian_link("xp-31-derivation-guide", alias="Why does shrinkage help?", heading="Shrinkage Estimators")
        → [[xp-31-derivation-guide#Shrinkage Estimators|Why does shrinkage help?]]
    """
    link = target_stem
    if heading:
        link = f"{link}#{heading}"
    if alias:
        link = f"{link}|{alias}"
    return f"[[{link}]]"


def parse_markdown_headings(text: str) -> List[Tuple[int, str]]:
    """Return list of (level, heading_text) for all headings in markdown text.

    Level 1 for '#', level 2 for '##', etc. Only heading text is returned
    (without the leading '#' markers).
    """
    headings: List[Tuple[int, str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#") and not stripped.startswith("```"):
            level = len(stripped) - len(stripped.lstrip("#"))
            title = stripped[level:].strip()
            if title and level <= 4:
                headings.append((level, title))
    return headings


def iterate_quant_files() -> List[Path]:
    """Yield markdown files from quant/arsenal/**/*.md plus quant/roadmap.md."""
    files: List[Path] = []
    if QUANT_ARSENAL_DIR.exists():
        files.extend(sorted(QUANT_ARSENAL_DIR.glob("**/*.md")))
    if ROADMAP_FILE.exists() and ROADMAP_FILE not in files:
        files.append(ROADMAP_FILE)
    return files


_STOP_WORDS = frozenset({
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could",
    "should", "may", "might", "shall", "can", "to", "of", "in", "for",
    "on", "with", "at", "by", "from", "as", "into", "through", "during",
    "before", "after", "above", "below", "between", "out", "off", "over",
    "under", "again", "further", "then", "once", "here", "there", "when",
    "where", "why", "how", "all", "both", "each", "few", "more", "most",
    "other", "some", "such", "no", "nor", "not", "only", "own", "same",
    "so", "than", "too", "very", "just", "and", "but", "or", "if", "while",
    "about", "up", "down", "it", "its", "that", "this", "what", "which",
    "who", "whom", "these", "those", "i", "me", "my", "we", "our", "you",
    "your", "he", "him", "his", "she", "her", "they", "them", "their",
    "use", "used", "using",
})


def _tokenize(text: str) -> List[str]:
    """Lowercase alphanumeric tokens, filtering stop words. Deduplicated."""
    tokens = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower())
    seen: set = set()
    result: List[str] = []
    for t in tokens:
        if t not in _STOP_WORDS and len(t) > 1 and t not in seen:
            seen.add(t)
            result.append(t)
    return result


_BODY_QUESTION_RE = re.compile(
    r"(?:"
    r"^#{4,6}\s+.+\?$"       # h4-h6 ending with ?
    r"|^\s*[-*]\s+.+\?$"     # bullet ending with ?
    r"|^\s*\d+[.)]\s+.+\?$"  # numbered item ending with ?
    r"|^\s*[-*]\s+\*\*.+?\*\*"  # bullet with bold text (checkpoint question)
    r"|^.+\?$"                # any line ending with ? (catch-all)
    r")",
    re.MULTILINE,
)


def _score_file(question_tokens: List[str], path: Path, content: str, xp_boost: str = "") -> dict:
    """Score a quant file against a tokenized question.

    Returns a dict with score breakdown and matched headings.
    """
    stem = path.stem.lower()
    stem_tokens = set(re.findall(r"[a-z0-9]+", stem))
    q_set = set(question_tokens)

    # Score from filename stem
    stem_hits = sum(1 for t in question_tokens if t in stem_tokens)
    stem_score = stem_hits * 3.0

    # XP boost: if the file stem or content mentions the target XP, add bonus
    xp_bonus = 0.0
    if xp_boost:
        xp_lower = xp_boost.lower()
        if xp_lower in stem or xp_lower in content[:500].lower():
            xp_bonus = 12.0

    # Score from headings — use top-3 capped, not sum of all
    headings = parse_markdown_headings(content)
    heading_scores: List[Tuple[int, str, float]] = []
    for level, title in headings:
        h_tokens = set(_tokenize(title))
        hits = sum(1 for t in question_tokens if t in h_tokens)
        if hits > 0:
            weight = (5 - level) * 1.5
            heading_scores.append((level, title, hits * weight))

    heading_scores.sort(key=lambda x: x[2], reverse=True)
    heading_score = sum(h for _, _, h in heading_scores[:3])

    # Score from body — scan full content, detect question-like lines
    lines = content.splitlines()
    body_token_hits = 0
    body_questions: List[dict] = []
    current_heading = ""
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#"):
            h_text = stripped.lstrip("#").strip()
            if h_text:
                current_heading = h_text
            continue
        lower = stripped.lower()
        tokens_in_line = set(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", lower)) - _STOP_WORDS
        overlap = q_set & tokens_in_line
        if not overlap:
            continue
        body_token_hits += len(overlap)
        is_question = (
            stripped.endswith("?")
            or re.match(r"^\s*[-*]\s+\*\*", stripped) is not None
            or re.match(r"^\s*\d+[.)]\s+.*\?$", stripped) is not None
        )
        if is_question and len(overlap) >= 2:
            body_questions.append({
                "line": stripped[:120],
                "heading": current_heading,
                "overlap": len(overlap),
                "tokens": sorted(overlap),
            })

    body_score = min(body_token_hits * 0.2, 5.0)
    body_question_bonus = 0.0
    best_body_heading = ""
    if body_questions:
        body_questions.sort(key=lambda q: q["overlap"], reverse=True)
        best = body_questions[0]
        body_question_bonus = best["overlap"] * 4.0
        best_body_heading = best["heading"]

    total = stem_score + xp_bonus + heading_score + body_score + body_question_bonus

    # Pick best heading: prefer a heading-level match, fall back to body question anchor
    best_heading = ""
    if heading_scores:
        best_heading = heading_scores[0][1]
    elif best_body_heading:
        best_heading = best_body_heading

    return {
        "path": path,
        "stem": path.stem,
        "total": round(total, 2),
        "stem_score": round(stem_score, 2),
        "xp_bonus": round(xp_bonus, 2),
        "heading_score": round(heading_score, 2),
        "body_score": round(body_score, 2),
        "body_question_bonus": round(body_question_bonus, 2),
        "best_heading": best_heading,
        "heading_matches": [(lv, h, round(s, 2)) for lv, h, s in heading_scores[:5]],
        "body_questions": body_questions[:3],
    }


def cmd_quant_question_link(args: argparse.Namespace) -> None:
    """Search quant files for question-link candidates. Read-only, no mutation."""
    question = args.question.strip()
    if not question:
        raise ValueError("--question is required")

    question_tokens = _tokenize(question)
    if not question_tokens:
        raise ValueError("Question produced no meaningful tokens after filtering stop words.")

    xp_boost = ""
    if args.xp:
        xp_boost = normalize_xp_id(args.xp)

    files = iterate_quant_files()
    if not files:
        print("[warn] No quant files found in quant/arsenal/ or quant/roadmap.md")
        return

    top_n = args.top or 8

    # Score all files
    results: List[dict] = []
    for path in files:
        try:
            content = read_text(path)
        except Exception:
            continue
        result = _score_file(question_tokens, path, content, xp_boost=xp_boost)
        if result["total"] > 0:
            results.append(result)

    results.sort(key=lambda r: r["total"], reverse=True)
    top = results[:top_n]

    if args.json:
        output = {
            "question": question,
            "question_tokens": question_tokens,
            "xp_boost": xp_boost,
            "search_scope": [str(p.relative_to(ROOT)) for p in files],
            "note": "Lexical first-pass retrieval only; inspect candidates and run manual rg searches before deciding.",
            "candidates": [
                {
                    "file": str(r["path"].relative_to(ROOT)),
                    "stem": r["stem"],
                    "score": r["total"],
                    "score_breakdown": {
                        "stem": r["stem_score"],
                        "xp_bonus": r["xp_bonus"],
                        "heading": r["heading_score"],
                        "body": r["body_score"],
                        "body_question_bonus": r["body_question_bonus"],
                    },
                    "best_heading": r["best_heading"],
                    "heading_matches": [
                        {"level": lv, "heading": h, "score": s}
                        for lv, h, s in r["heading_matches"]
                    ],
                    "body_questions": r.get("body_questions", []),
                }
                for r in top
            ],
        }
        print(json.dumps(output, indent=2, ensure_ascii=False))
        return

    # Human-readable output
    print(f"=== Quant Question-Link Retrieval ===")
    print()
    print(f"Question: {question}")
    print(f"Tokens:   {', '.join(question_tokens)}")
    if xp_boost:
        print(f"XP boost: {xp_boost}")
    print(f"Scope:    {len(files)} files searched")
    print()

    if not top:
        print("No matching files found. Consider creating a new note in quant/arsenal/.")
        return

    print(f"--- Top {len(top)} Candidates ---")
    print()
    for i, r in enumerate(top, 1):
        rel = r["path"].relative_to(ROOT)
        print(f"  {i}. {rel}")
        print(f"     Score: {r['total']}  (stem={r['stem_score']} xp={r['xp_bonus']} heading={r['heading_score']} body={r['body_score']} q_bonus={r['body_question_bonus']})")
        if r["best_heading"]:
            print(f"     Best heading: \"{r['best_heading']}\"")
        if r["heading_matches"]:
            matches_str = ", ".join(f"\"{h}\" ({s})" for _, h, s in r["heading_matches"][:3])
            print(f"     Top headings: {matches_str}")
        if r.get("body_questions"):
            for bq in r["body_questions"][:2]:
                print(f"     Body Q (overlap={bq['overlap']}, under \"{bq['heading']}\"): {bq['line'][:90]}")
        print()

    print("--- Suggested Obsidian Links ---")
    print()
    alias = question
    for r in top[:3]:
        stem = r["stem"]
        heading = r["best_heading"]
        link = format_obsidian_link(stem, alias=alias, heading=heading)
        print(f"  - {link}")
    print()

    print("  ⚠ Ranking is lexical. Open candidates and run additional rg searches")
    print("    with synonym/mechanism keywords before creating new notes.")
    print()

    print("--- Decision Checklist ---")
    print()
    print("  □ 1. Full answer? → Use alias wikilink with heading anchor.")
    print("  □ 2. Broad answer? → Link + add a short jump hint.")
    print("  □ 3. Partial answer? → Extend the existing file, then link.")
    print("  □ 4. No answer? → Create new note in quant/arsenal/.")
    print()


def content_parts_to_text(parts: object) -> str:
    if not isinstance(parts, list):
        return ""
    texts: List[str] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        if part.get("type") in {"input_text", "output_text"}:
            text = part.get("text")
            if isinstance(text, str):
                texts.append(text)
    return "\n".join(t for t in texts if t).strip()


def codex_user_parts_to_text(parts: object) -> str:
    """Join what the user sent, without the context blocks Codex injects.

    Images become placeholders, named after their file when Codex recorded
    the path in the ``<image …>`` wrapper around them.
    """
    if not isinstance(parts, list):
        return ""
    texts: List[str] = []
    image_name = ""
    for part in parts:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "input_image":
            texts.append(f"[Image: {image_name}]" if image_name else "[Image]")
            image_name = ""
            continue
        text = part.get("text")
        if part.get("type") != "input_text" or not isinstance(text, str):
            continue
        opening = CODEX_IMAGE_OPEN_RE.fullmatch(text.strip())
        if opening:
            image_name = Path(opening.group(1)).name if opening.group(1) else ""
            continue
        if text.strip() == "</image>":
            continue
        match = CODEX_INJECTED_BLOCK_RE.match(text)
        while match:
            text = text[match.end():]
            match = CODEX_INJECTED_BLOCK_RE.match(text)
        texts.append(text)
    return "\n".join(t for t in texts if t).strip()


def sanitize_codex_transcript_text(text: str) -> str:
    """Remove terminal and binary control bytes that are unsafe in Markdown."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = ANSI_ESCAPE_RE.sub("", text)
    return UNSAFE_CONTROL_RE.sub("", text)


def codex_attached_file_marker(path: str) -> str:
    safe_path = path.replace("`", "\\`")
    return f"> Attached file: `{safe_path}` (content omitted from archive)."


def summarize_codex_contexts(text: str) -> str:
    """Replace injected file contents with readable attachment-path markers."""
    seen_paths: set[str] = set()

    def replace_context(match: re.Match[str]) -> str:
        markers: List[str] = []
        for path in FILE_CONTEXT_PATH_RE.findall(match.group(1)):
            if path in seen_paths:
                continue
            seen_paths.add(path)
            markers.append(codex_attached_file_marker(path))
        return "\n".join(markers) + ("\n\n" if markers else "")

    return CODEX_CONTEXT_RE.sub(replace_context, text)


def _split_codex_injected_request(text: str, header: str) -> Optional[Tuple[str, str]]:
    """Split a Codex-injected context block from the user's actual request."""
    if not text.startswith(header):
        return None
    marker = CODEX_REQUEST_MARKER_RE.search(text, len(header))
    if marker is None:
        return None
    return text[len(header):marker.start()].strip(), text[marker.end():].strip()


def _codex_file_list_markers(payload: str, request: str) -> Optional[List[str]]:
    """Attachment markers for Codex's file list, or None if it holds more.

    An image the request already shows as ``[Image: name]`` gets no second
    marker.
    """
    markers: List[str] = []
    for line in payload.splitlines():
        line = line.strip()
        entry = CODEX_FILE_ENTRY_RE.fullmatch(line)
        if entry:
            names = {entry.group("name"), Path(entry.group("path")).name}
            marker = codex_attached_file_marker(entry.group("path"))
            if marker not in markers and not any(f"[Image: {name}]" in request for name in names):
                markers.append(marker)
        elif line and not CODEX_FILE_LIST_NOTICE_RE.fullmatch(line):
            return None
    return markers


def _json_payload_after_context_notice(payload: str) -> object:
    """Decode the JSON payload after Codex's untrusted-context notice."""
    json_start_candidates = [i for i in (payload.find("["), payload.find("{")) if i >= 0]
    if not json_start_candidates:
        raise ValueError("No JSON payload found")
    return json.loads(payload[min(json_start_candidates):])


def summarize_codex_injected_contexts(text: str) -> str:
    """Collapse referenced chats, app screenshots and file lists into markers."""
    split = _split_codex_injected_request(text, CODEX_REFERENCED_CHATS_HEADER)
    if split is not None:
        payload, request = split
        titles: List[str] = []
        try:
            decoded = _json_payload_after_context_notice(payload)
            if isinstance(decoded, list):
                titles = [
                    item["title"]
                    for item in decoded
                    if isinstance(item, dict) and isinstance(item.get("title"), str)
                ]
        except (json.JSONDecodeError, ValueError):
            pass
        thread_ids = list(dict.fromkeys(THREAD_URI_RE.findall(request)))
        detail_parts: List[str] = []
        if titles:
            detail_parts.append("titles: " + ", ".join(f'"{title}"' for title in titles))
        if thread_ids:
            detail_parts.append("threads: " + ", ".join(thread_ids))
        details = f" ({'; '.join(detail_parts)})" if detail_parts else ""
        marker = f"> Referenced Codex chat{details}; conversation content omitted from archive."
        return f"{marker}\n\n{request}".strip()

    split = _split_codex_injected_request(text, CHATGPT_REFERENCED_CONVERSATION_HEADER)
    if split is not None:
        payload, request = split
        title = ""
        conversation_id = ""
        try:
            decoded = _json_payload_after_context_notice(payload)
            if isinstance(decoded, dict):
                if isinstance(decoded.get("title"), str):
                    title = decoded["title"]
                if isinstance(decoded.get("conversationId"), str):
                    conversation_id = decoded["conversationId"]
        except (json.JSONDecodeError, ValueError):
            pass
        detail_parts = []
        if title:
            detail_parts.append(f'title: "{title}"')
        if conversation_id:
            detail_parts.append(f"conversation: {conversation_id}")
        details = f" ({'; '.join(detail_parts)})" if detail_parts else ""
        marker = f"> Referenced ChatGPT conversation{details}; content omitted from archive."
        return f"{marker}\n\n{request}".strip()

    application_index = text.find(CODEX_APPLICATIONS_HEADER)
    request_marker = (
        CODEX_REQUEST_MARKER_RE.search(text, application_index) if application_index >= 0 else None
    )
    if request_marker is not None:
        prefix = text[:application_index].strip()
        payload = text[
            application_index + len(CODEX_APPLICATIONS_HEADER):request_marker.start()
        ].strip()
        request = text[request_marker.end():].strip()
        if prefix.startswith(CODEX_FILES_HEADER):
            file_markers = _codex_file_list_markers(prefix[len(CODEX_FILES_HEADER):], request)
            if file_markers is not None:
                prefix = "\n".join(file_markers)
        markers: List[str] = []
        seen: set[Tuple[str, str, str]] = set()
        for match in APPSHOT_RE.finditer(payload):
            attrs = dict(APPSHOT_ATTR_RE.findall(match.group(1)))
            key = (
                attrs.get("app", ""),
                attrs.get("window-title", ""),
                attrs.get("image", ""),
            )
            if key in seen:
                continue
            seen.add(key)
            details = [value for value in key if value]
            suffix = f": {' — '.join(details)}" if details else ""
            markers.append(
                f"> Application screenshot{suffix} (accessibility tree omitted from archive)."
            )
        if not markers:
            markers.append("> Application screenshot context omitted from archive.")
        parts = [part for part in (prefix, "\n".join(markers), request) if part]
        return "\n\n".join(parts).strip()

    split = _split_codex_injected_request(text, CODEX_FILES_HEADER)
    if split is not None:
        payload, request = split
        file_markers = _codex_file_list_markers(payload, request)
        if file_markers is not None:
            return "\n\n".join(part for part in ("\n".join(file_markers), request) if part)

    return text


def summarize_codex_question_reply(text: str) -> str:
    """Show answers to Codex's questions as the quoted question plus answer."""
    reply = CODEX_QUESTION_REPLY_RE.fullmatch(text.strip())
    if not reply:
        return text
    try:
        items = json.loads(reply.group(1))
    except json.JSONDecodeError:
        return text
    answers: List[str] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("answer"), str):
            continue
        question = item.get("question")
        quoted = ""
        if isinstance(question, str) and question.strip():
            quoted = "\n".join(f"> {line}" for line in question.strip().splitlines())
        answers.append(f"{quoted}\n\n{item['answer'].strip()}".strip())
    return "\n\n".join(answers) or text


def clean_codex_user_text(text: str) -> str:
    # Codex Desktop stores the AGENTS/env bootstrap inside the first user message.
    # For diary transcripts, keep the actual user request and drop the bootstrap.
    marker = "</environment_context>"
    if "# AGENTS.md instructions" in text and marker in text:
        text = text.split(marker, 1)[1].strip()
    if text.startswith("<turn_aborted>"):
        return ""
    text = summarize_codex_question_reply(text)
    text = summarize_codex_injected_contexts(text)
    text = summarize_codex_contexts(text)
    return sanitize_codex_transcript_text(text).strip()


def clean_codex_assistant_text(text: str, keep_memory_citation: bool = False) -> str:
    if not keep_memory_citation:
        text = MEMORY_CITATION_RE.sub("", text)
    return sanitize_codex_transcript_text(text).strip()


def warn_if_oversized_codex_transcript(text: str, label: str) -> None:
    """Emit a visible warning when a generated trace may be heavy on mobile."""
    size = len(text.encode("utf-8"))
    if size <= CODEX_TRACE_WARNING_BYTES:
        return
    print(
        f"WARNING: {label} is {size} bytes, above the "
        f"{CODEX_TRACE_WARNING_BYTES}-byte mobile-safety threshold.",
        file=sys.stderr,
    )


def latest_codex_thread_id() -> str:
    if not CODEX_SESSION_INDEX.exists():
        raise FileNotFoundError(f"Codex session index not found: {CODEX_SESSION_INDEX}")
    latest = ""
    for line in read_text(CODEX_SESSION_INDEX).splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record.get("id"), str):
            latest = record["id"]
    if not latest:
        raise ValueError(f"No thread ids found in {CODEX_SESSION_INDEX}")
    return latest


def codex_session_file_for_thread(thread_id: str) -> Path:
    matches = sorted(CODEX_SESSIONS_DIR.rglob(f"*{thread_id}.jsonl"))
    if not matches:
        raise FileNotFoundError(f"No Codex session jsonl found for thread id: {thread_id}")
    return matches[-1]


def codex_session_files_for_date(d: date) -> List[Path]:
    day_dir = CODEX_SESSIONS_DIR / d.strftime("%Y") / d.strftime("%m") / d.strftime("%d")
    if not day_dir.exists():
        return []
    return sorted(day_dir.glob("*.jsonl"))


def codex_thread_label(session_file: Path) -> str:
    for raw in read_text(session_file).splitlines():
        if not raw.strip():
            continue
        try:
            record = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if record.get("type") == "session_meta":
            payload = record.get("payload")
            if isinstance(payload, dict) and isinstance(payload.get("id"), str):
                return payload["id"]
    m = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", session_file.name)
    return m.group(1) if m else session_file.stem


def codex_session_is_primary_thread(session_file: Path) -> bool:
    """Return False for internal subagent/reviewer sessions in day archives."""
    for raw in read_text(session_file).splitlines():
        if not raw.strip():
            continue
        try:
            record = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if record.get("type") != "session_meta":
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict):
            return True
        thread_source = payload.get("thread_source")
        return not isinstance(thread_source, str) or thread_source == "user"
    return True


def codex_session_files_for_date_range(d: date) -> List[Path]:
    """Gather candidate Codex JSONL files from d-1, d, and d+1 directories.

    This catches sessions that span midnight.  Per-message timestamp filtering
    in ``export_codex_transcript(target_date=…)`` handles the precise cutoff.
    """
    seen: set = set()
    result: List[Path] = []
    for offset in (-1, 0, 1):
        day = d + timedelta(days=offset)
        for p in codex_session_files_for_date(day):
            if p not in seen:
                seen.add(p)
                result.append(p)
    return result


def export_codex_day_transcript(
    d: date,
    assistant_name: str = "Codex",
    user_name: str = "Henry",
    include_commentary: bool = False,
    keep_memory_citation: bool = False,
) -> str:
    blocks: List[str] = []
    for session_file in codex_session_files_for_date_range(d):
        if not codex_session_is_primary_thread(session_file):
            continue
        transcript = export_codex_transcript(
            session_file,
            assistant_name=assistant_name,
            user_name=user_name,
            include_commentary=include_commentary,
            keep_memory_citation=keep_memory_citation,
            target_date=d,
        ).strip()
        if transcript:
            blocks.append(f"### Codex Thread {codex_thread_label(session_file)}\n\n{transcript}")
    return "\n\n".join(blocks).rstrip() + ("\n" if blocks else "")


def export_codex_transcript(
    session_file: Path,
    assistant_name: str = "Codex",
    user_name: str = "Henry",
    include_commentary: bool = False,
    keep_memory_citation: bool = False,
    target_date: Optional[date] = None,
) -> str:
    """Export a Codex session transcript.

    When *target_date* is provided, only records whose timestamp (converted to
    local timezone) matches that date are included.  This lets multi-day
    sessions be sliced into per-day traces.
    """
    lines: List[str] = []
    current_speaker = ""
    current_text = ""
    current_ts = ""

    def flush() -> None:
        nonlocal current_speaker, current_text, current_ts
        text = current_text.strip()
        if text:
            lines.append(f"[{format_chat_timestamp(current_ts)}] {current_speaker}: {text}")
        current_speaker = ""
        current_text = ""
        current_ts = ""

    for raw in read_text(session_file).splitlines():
        if not raw.strip():
            continue
        try:
            record = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if record.get("type") != "response_item":
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict) or payload.get("type") != "message":
            continue
        role = payload.get("role")
        if role not in {"user", "assistant"}:
            continue
        if role == "assistant" and payload.get("phase") == "commentary" and not include_commentary:
            continue
        if role == "user":
            text = clean_codex_user_text(codex_user_parts_to_text(payload.get("content")))
            speaker = user_name
        else:
            text = clean_codex_assistant_text(
                content_parts_to_text(payload.get("content")),
                keep_memory_citation=keep_memory_citation,
            )
            speaker = assistant_name
        if not text:
            continue

        ts = str(record.get("timestamp") or "")
        # Per-message date filter: skip records that don't fall on target_date.
        if target_date is not None:
            if not ts or timestamp_to_local_date(ts) != target_date:
                continue

        if speaker == current_speaker and ts == current_ts:
            current_text = f"{current_text}\n\n{text}".strip()
        else:
            flush()
            current_speaker = speaker
            current_text = text
            current_ts = ts
    flush()
    return "\n\n".join(lines).rstrip() + ("\n" if lines else "")


def claudian_meta_files() -> List[Path]:
    if not CLAUDIAN_SESSIONS_DIR.exists():
        return []
    return sorted(CLAUDIAN_SESSIONS_DIR.glob("*.meta.json"))


def claudian_sessions_for_date(d: date) -> List[dict]:
    """Return Claudian session metadata dicts whose provider JSONL exists.

    Uses meta createdAt/updatedAt as a coarse pre-filter but also includes
    sessions whose timestamps don't exactly match d — per-message timestamp
    filtering in export_claudian_day_transcript handles the precise cutoff.
    """
    sessions: List[dict] = []
    for meta_file in claudian_meta_files():
        try:
            meta = json.loads(read_text(meta_file))
        except (json.JSONDecodeError, FileNotFoundError):
            continue
        provider_id = meta.get("providerState", {}).get("providerSessionId")
        if not provider_id:
            continue
        jsonl_path = claude_code_session_jsonl(provider_id)
        if jsonl_path is None:
            continue
        # Coarse filter: include if createdAt or updatedAt is within ±1 day of d.
        # Per-message filtering in export handles the exact date match.
        created = meta.get("createdAt")
        updated = meta.get("updatedAt")
        include = False
        for ts_ms in [created, updated]:
            if ts_ms:
                meta_date = datetime.fromtimestamp(ts_ms / 1000).date()
                if abs((meta_date - d).days) <= 1:
                    include = True
                    break
        if include:
            sessions.append(meta)
    return sessions


def export_claudian_day_transcript(d: date, user_name: str = "Henry", assistant_name: str = "Claudian") -> Tuple[str, int, int]:
    """Build a combined transcript of all Claudian sessions for date d.

    Returns (transcript_text, message_count, session_count).
    Only includes messages whose record timestamp falls on d in local timezone.
    """
    sessions = claudian_sessions_for_date(d)
    blocks: List[str] = []
    total_messages = 0
    for meta in sessions:
        provider_id = meta["providerState"]["providerSessionId"]
        title = meta.get("title") or provider_id
        jsonl_path = claude_code_session_jsonl(provider_id)
        if jsonl_path is None:
            continue
        lines: List[str] = []
        current_speaker = ""
        current_text = ""
        current_ts = ""

        def flush() -> None:
            nonlocal current_speaker, current_text, current_ts
            text = current_text.strip()
            if text:
                lines.append(f"[{current_ts}] {current_speaker}: {text}")
            current_speaker = ""
            current_text = ""
            current_ts = ""

        for raw in read_text(jsonl_path).splitlines():
            if not raw.strip():
                continue
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            rec_type = record.get("type")
            if rec_type not in ("user", "assistant"):
                continue

            # Date filter: only include messages whose timestamp falls on d.
            ts = str(record.get("timestamp") or "")
            if not ts or timestamp_to_local_date(ts) != d:
                continue

            if rec_type == "user":
                msg = record.get("message", {})
                content = msg.get("content")
                if isinstance(content, str):
                    text = content.strip()
                elif isinstance(content, list):
                    text_parts = [
                        p.get("text", "")
                        for p in content
                        if isinstance(p, dict) and p.get("type") == "input_text" and p.get("text")
                    ]
                    text = "\n".join(text_parts).strip()
                else:
                    continue
                if not text:
                    continue
                speaker = user_name
            else:
                msg = record.get("message", {})
                content = msg.get("content")
                if not isinstance(content, list):
                    continue
                text_parts = [
                    p.get("text", "")
                    for p in content
                    if isinstance(p, dict) and p.get("type") == "text" and p.get("text")
                ]
                text = "\n".join(text_parts).strip()
                if not text:
                    continue
                speaker = assistant_name

            formatted_ts = format_chat_timestamp(ts)
            if speaker == current_speaker and formatted_ts == current_ts:
                current_text = f"{current_text}\n\n{text}".strip()
            else:
                flush()
                current_speaker = speaker
                current_text = text
                current_ts = formatted_ts
        flush()
        if lines:
            total_messages += len(lines)
            blocks.append(f"### Claudian Session {provider_id} - {title}\n\n" + "\n\n".join(lines))
    return "\n\n".join(blocks).rstrip() + ("\n" if blocks else ""), total_messages, len(blocks)


def claude_projects_dirs(projects_dir: Optional[Path] = None) -> List[Path]:
    """The vault's Claude Code project directory and its worktree siblings.

    A background task runs in a git worktree under ``.claude/worktrees/``, and
    Claude Code stores that session under a project directory named after the
    worktree path, not the vault. Those are still Henry's conversations with
    Claude on that day, so every source read here has to cover them too.
    """
    if projects_dir is None:
        projects_dir = CLAUDE_PROJECTS_DIR
    dirs = [projects_dir] if projects_dir.is_dir() else []
    parent = projects_dir.parent
    if parent.is_dir():
        dirs.extend(sorted(
            path for path in parent.glob(f"{projects_dir.name}--claude-worktrees-*")
            if path.is_dir()
        ))
    return dirs


def claude_code_session_files(
    projects_dirs: List[Path],
    *,
    recursive: bool = False,
) -> List[Path]:
    """Every Claude Code session file across the given project directories.

    'recursive' is for a cache root that still holds the source's one
    directory per project (the zshs host); the local vault source points at
    one project directory, so its own glob stays shallow.
    """
    pattern = "**/*.jsonl" if recursive else "*.jsonl"
    return sorted(
        (path for projects_dir in projects_dirs for path in projects_dir.glob(pattern)),
        key=lambda path: path.name,
    )


def claude_code_session_jsonl(session_id: str) -> Optional[Path]:
    """Locate a Claude Code session file in the vault or a worktree project."""
    for projects_dir in claude_projects_dirs():
        path = projects_dir / f"{session_id}.jsonl"
        if path.exists():
            return path
    return None


def claude_code_excluded_session_ids(
    renderer_history_path: Optional[Path] = None,
) -> set[str]:
    """Return provider sessions already represented by legacy/plugin sources."""
    excluded: set[str] = set()
    if renderer_history_path is None:
        renderer_history_path = LIFE_CLAUDE_RENDERER_HISTORY
    for conv in load_life_claude_renderer_history(renderer_history_path):
        session_id = conv.get("sessionId")
        if isinstance(session_id, str) and session_id:
            excluded.add(session_id)
        provider_id = conv.get("providerState", {}).get("providerSessionId")
        if isinstance(provider_id, str) and provider_id:
            excluded.add(provider_id)
    for meta_file in claudian_meta_files():
        try:
            meta = json.loads(read_text(meta_file))
        except (json.JSONDecodeError, OSError):
            continue
        provider_id = meta.get("providerState", {}).get("providerSessionId")
        if isinstance(provider_id, str) and provider_id:
            excluded.add(provider_id)
    return excluded


def claude_code_visible_message(record: dict) -> Optional[Tuple[str, str]]:
    """Extract one human-visible Claude Code message, excluding tools/thinking."""
    rec_type = record.get("type")
    if rec_type not in {"user", "assistant"} or record.get("isSidechain") is True:
        return None
    message = record.get("message")
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    if rec_type == "user":
        # isMeta records are Claude Code's own injections (skill bodies, image
        # notes), not the user's words.
        if record.get("isMeta") is True:
            return None
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        if not isinstance(content, list):
            return None
        # Prompts with pasted images arrive as image + text parts. Pasted
        # images carry no file name, so each one becomes a bare placeholder.
        texts: List[str] = []
        parts: List[str] = []
        for part in content:
            if not isinstance(part, dict):
                continue
            part_type = part.get("type")
            if part_type == "tool_result":
                return None
            if part_type == "image":
                parts.append("[Image]")
            elif part_type == "text" and isinstance(part.get("text"), str) and part["text"].strip():
                texts.append(part["text"].strip())
                parts.append(texts[-1])
        # Claude Code records slash commands, their local output, Esc
        # interruptions and background-task notices as synthetic user
        # messages. They are runtime metadata, not dialogue evidence.
        if not texts or texts[0].startswith((
            "<local-command-caveat>",
            "<command-name>",
            "<command-message>",
            "<command-args>",
            "<local-command-stdout>",
            "[Request interrupted by user",
            "<task-notification>",
        )):
            return None
        return "user", "\n\n".join(parts)
    # Client-side notices (API errors, login and usage limits) are stored as
    # assistant messages from a "<synthetic>" model; Claude never said them.
    if record.get("isApiErrorMessage") is True or message.get("model") == "<synthetic>":
        return None
    if not isinstance(content, list):
        return None
    parts = [
        part.get("text", "").strip()
        for part in content
        if isinstance(part, dict)
        and part.get("type") == "text"
        and isinstance(part.get("text"), str)
        and part.get("text", "").strip()
    ]
    text = "\n\n".join(parts).strip()
    return ("assistant", text) if text else None


def export_claude_code_day_transcript(
    d: date,
    projects_dir: Optional[Path] = None,
    renderer_history_path: Optional[Path] = None,
    user_name: str = "Henry",
    assistant_name: str = "Claude",
    recursive: bool = False,
) -> Tuple[str, int, int]:
    """Build the visible transcript from native Claude Code project sessions.

    Tool results, tool calls, thinking, sidechains, abandoned user-only sessions,
    and sessions already represented by Claudian/Renderer are excluded. A forked
    session repeats its parent's messages under the same uuids; each message is
    shown once, in the session where it first appeared.
    """
    projects_dirs = claude_projects_dirs(projects_dir)
    if not projects_dirs:
        return "", 0, 0
    excluded = claude_code_excluded_session_ids(renderer_history_path)
    # (started, session_id, custom title, [(ts, role, text, uuid)])
    sessions: List[Tuple[str, str, str, List[Tuple[str, str, str, str]]]] = []

    for jsonl_path in claude_code_session_files(projects_dirs, recursive=recursive):
        session_id = jsonl_path.stem
        if session_id in excluded:
            continue
        title = ""
        started = ""
        lines: List[Tuple[str, str, str, str]] = []
        for raw in read_text(jsonl_path).splitlines():
            if not raw.strip():
                continue
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if record.get("type") == "custom-title":
                candidate = record.get("customTitle")
                if isinstance(candidate, str) and candidate.strip():
                    title = candidate.strip()
                continue
            ts = str(record.get("timestamp") or "")
            started = started or ts
            if not ts or timestamp_to_local_date(ts) != d:
                continue
            visible = claude_code_visible_message(record)
            if visible is None:
                continue
            role, message_text = visible
            lines.append((ts, role, message_text, str(record.get("uuid") or "")))
        if lines:
            sessions.append((started, session_id, title, lines))

    # Records are appended as they happen, so the first timestamp in a file
    # marks when the session started. Editing or rewinding a message in the
    # desktop app starts a new session that writes its own first record, then
    # copies the parent's records with their original uuids and timestamps.
    # Walking sessions in start order keeps each copied message with the
    # session it first appeared in.
    sessions.sort(key=lambda item: item[0])
    rendered_by: Dict[str, str] = {}
    speakers = {"user": user_name, "assistant": assistant_name}
    session_blocks: List[Tuple[str, str]] = []
    total_messages = 0
    for _, session_id, title, lines in sessions:
        own = [line for line in lines if line[3] not in rendered_by]
        if not any(role == "assistant" for _, role, _, _ in own):
            continue
        parents = [rendered_by[uuid] for _, _, _, uuid in lines if uuid in rendered_by]
        rendered_by.update((uuid, session_id) for _, _, _, uuid in own if uuid)
        if not title:
            title = next(
                (re.sub(r"\s+", " ", text)[:80] for _, role, text, _ in own if role == "user"),
                "",
            )
        rendered = [
            f"[{format_chat_timestamp(ts)}] {speakers[role]}: {message_text}"
            for ts, role, message_text, _ in own
        ]
        total_messages += len(rendered)
        heading = f"### Claude Code Session {session_id}"
        if title:
            heading += f" - {title}"
        if parents:
            # A fork of a fork copies the root's messages first, so the last
            # copied message names the session it branched from.
            heading += f" (branched from {parents[-1]})"
        session_blocks.append((own[0][0], heading + "\n\n" + "\n\n".join(rendered)))

    session_blocks.sort(key=lambda item: item[0])
    blocks = [block for _, block in session_blocks]
    return "\n\n".join(blocks).rstrip() + ("\n" if blocks else ""), total_messages, len(blocks)


def load_life_claude_renderer_history(history_path: Path) -> List[dict]:
    """Load conversations from the plugin's history.json.

    Returns an empty list when the file is missing or malformed.
    Validates conservatively: top-level must be a JSON array, each element
    must have sessionId (string) and messages (list).
    Never modifies the source file.
    """
    if not history_path.exists():
        return []
    try:
        raw = read_text(history_path)
        parsed = json.loads(raw)
    except (json.JSONDecodeError, OSError):
        return []
    if not isinstance(parsed, list):
        return []
    result: List[dict] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        sid = item.get("sessionId")
        msgs = item.get("messages")
        if not isinstance(sid, str) or not isinstance(msgs, list):
            continue
        result.append(item)
    return result


def life_claude_renderer_attachment_lines(attachments: object) -> List[str]:
    """Describe a user message's attachments, quoting any selected text.

    A selection is often what the message is about ("I like this sentence"),
    so its text is kept rather than just the file it came from.
    """
    lines: List[str] = []
    for att in attachments if isinstance(attachments, list) else []:
        if not isinstance(att, dict):
            continue
        att_type = att.get("type")
        att_path = att.get("path", "")
        if att_type == "image":
            parts = [f"path={att_path}"]
            if att.get("mime"):
                parts.append(f"mime={att['mime']}")
            if att.get("sizeBytes") is not None:
                parts.append(f"size={att['sizeBytes']} bytes")
            lines.append(f"  - Image: {', '.join(parts)}")
            continue
        label = LIFE_CLAUDE_RENDERER_TEXT_ATTACHMENTS.get(str(att_type))
        text = att.get("text")
        if not label or not isinstance(text, str) or not text.strip():
            continue
        parts = [f"path={att_path}"] if att_path else []
        if att.get("lines"):
            parts.append(f"lines={att['lines']}")
        if att.get("page") and att.get("page") != "unknown":
            parts.append(f"page={att['page']}")
        if att.get("truncated"):
            parts.append("truncated")
        lines.append(f"  - {label}: {', '.join(parts)}" if parts else f"  - {label}:")
        lines.extend(f"    > {line}".rstrip() for line in text.strip().splitlines())
    return lines


def export_life_claude_renderer_day_transcript(
    d: date,
    history_path: Optional[Path] = None,
    user_name: str = "Henry",
    assistant_name: str = "Claude",
) -> Tuple[str, int, int]:
    """Build a combined transcript of all Life Claude Renderer sessions for date d.

    Returns (transcript_text, message_count, session_count).
    Only includes messages whose millisecond timestamp falls on d in local timezone.
    A conversation spanning several dates is sliced per message date.
    Sessions are sorted by their earliest included message timestamp.
    """
    if history_path is None:
        history_path = LIFE_CLAUDE_RENDERER_HISTORY
    conversations = load_life_claude_renderer_history(history_path)

    session_blocks: List[Tuple[float, str]] = []  # (earliest_ts, block_text)
    total_messages = 0

    for conv in conversations:
        sid = conv.get("sessionId", "")
        title = conv.get("title") or sid
        messages = conv.get("messages", [])
        if not isinstance(messages, list):
            continue

        lines: List[str] = []
        earliest_ts: Optional[float] = None

        for msg in messages:
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            if role not in ("user", "assistant"):
                continue
            ts_ms = msg.get("timestamp")
            if not isinstance(ts_ms, (int, float)):
                continue
            # Per-message date filter
            msg_date = datetime.fromtimestamp(ts_ms / 1000).date()
            if msg_date != d:
                continue

            if role == "user":
                text = msg.get("displayContent") or msg.get("content") or ""
            else:
                text = msg.get("content") or ""
                # Failed, cancelled and timed-out runs end with the plugin's
                # own notices; only what the model streamed before them is
                # Claude's.
                if isinstance(text, str) and msg.get("sendStatus") not in (None, "success"):
                    text = LIFE_CLAUDE_RENDERER_NOTICE_RE.sub(
                        "", text.replace(LIFE_CLAUDE_RENDERER_PARTIAL_WARNING, "")
                    )
            if not isinstance(text, str):
                continue

            # Append attachment provenance for user messages
            if role == "user":
                attachment_lines = life_claude_renderer_attachment_lines(
                    msg.get("contextAttachments")
                )
                if attachment_lines:
                    text = text.rstrip() + "\n\nAttachments:\n" + "\n".join(attachment_lines)
            if not text.strip():
                continue

            if earliest_ts is None or ts_ms < earliest_ts:
                earliest_ts = ts_ms

            formatted_ts = format_chat_timestamp(
                datetime.fromtimestamp(ts_ms / 1000).isoformat()
            )
            speaker = user_name if role == "user" else assistant_name
            lines.append(f"[{formatted_ts}] {speaker}: {text.strip()}")

        if lines and earliest_ts is not None:
            total_messages += len(lines)
            block = f"### Life Claude Renderer Session {sid} - {title}\n\n" + "\n\n".join(lines)
            session_blocks.append((earliest_ts, block))

    # Sort by earliest included message timestamp
    session_blocks.sort(key=lambda x: x[0])
    blocks = [block for _, block in session_blocks]
    return "\n\n".join(blocks).rstrip() + ("\n" if blocks else ""), total_messages, len(blocks)


def load_antigravity_summaries(summaries_db: Optional[Path] = None) -> Dict[str, dict]:
    """Load session metadata from Antigravity's conversation_summaries.db."""
    db_path = summaries_db if summaries_db is not None else ANTIGRAVITY_SUMMARIES_DB
    if not db_path.is_file():
        return {}
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        rows = conn.execute(
            "SELECT conversation_id, title, workspace_uris, status, source, "
            "agent_name, parent_conversation_id, nesting_depth "
            "FROM conversation_summaries"
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        if conn is not None:
            conn.close()
    summaries: Dict[str, dict] = {}
    for conv_id, title, workspace_uris, status, source, agent_name, parent_id, depth in rows:
        if not conv_id:
            continue
        uris: List[str] = []
        if isinstance(workspace_uris, str) and workspace_uris.strip():
            try:
                parsed = json.loads(workspace_uris)
                if isinstance(parsed, list):
                    uris = [str(u) for u in parsed if isinstance(u, str)]
            except json.JSONDecodeError:
                uris = []
        summaries[str(conv_id)] = {
            "title": str(title or ""),
            "workspace_uris": uris,
            "status": str(status or ""),
            "source": str(source or ""),
            "agent_name": str(agent_name or ""),
            "parent_conversation_id": str(parent_id or ""),
            "nesting_depth": int(depth or 0),
        }
    return summaries


def antigravity_session_steps(session_dir: Path) -> List[dict]:
    """Read raw steps from an Antigravity brain directory."""
    logs_dir = session_dir / ".system_generated" / "logs"
    log_path = logs_dir / "transcript_full.jsonl"
    if not log_path.is_file():
        log_path = logs_dir / "transcript.jsonl"
    if not log_path.is_file():
        return []
    steps: List[dict] = []
    for raw in read_text(log_path).splitlines():
        if not raw.strip():
            continue
        try:
            item = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            steps.append(item)
    return steps


def antigravity_root_allowed(brain_dir: Optional[Path], meta: dict) -> bool:
    """Restrict default reads to matching workspaces when ROOT is overridden in tests."""
    if brain_dir is not None:
        return True
    if ANTIGRAVITY_BRAIN_DIR.resolve() != DEFAULT_ANTIGRAVITY_BRAIN_DIR.resolve():
        return True
    if ROOT.resolve() == ACTUAL_VAULT_ROOT.resolve():
        return True
    return ROOT.resolve().as_uri() in (meta.get("workspace_uris") or [])


def is_antigravity_subagent(meta: dict, steps: List[dict]) -> bool:
    """Return True when an Antigravity transcript belongs to a spawned subagent."""
    if meta.get("parent_conversation_id") or (meta.get("nesting_depth") or 0) > 0 or meta.get("agent_name"):
        return True
    if steps and steps[0].get("source") == "SYSTEM" and steps[0].get("type") == "SYSTEM_MESSAGE":
        return True
    return not any(s.get("source") == "USER_EXPLICIT" and s.get("type") == "USER_INPUT" for s in steps)


def antigravity_media_placeholders(media: object) -> List[str]:
    placeholders: List[str] = []
    for item in media if isinstance(media, list) else []:
        if not isinstance(item, dict):
            continue
        mime = str(item.get("mime_type") or "")
        uri = str(item.get("uri") or "")
        label = Path(uri.removeprefix("file://")).name if uri else mime
        if mime.startswith("image/"):
            placeholders.append(f"[Image: {label}]" if label else "[Image]")
        elif mime.startswith("audio/"):
            placeholders.append(f"[Audio: {label}]" if label else "[Audio]")
        else:
            placeholders.append(f"[Attachment: {label}]" if label else "[Attachment]")
    return placeholders


def clean_antigravity_user_step(step: dict) -> str:
    """Extract clean user prompt, quoted selections, and media labels."""
    content = str(step.get("content") or "")
    parts: List[str] = []
    req_match = ANTIGRAVITY_USER_REQUEST_RE.search(content)
    if req_match:
        prefix = ANTIGRAVITY_USER_SETTINGS_RE.sub("", content[:req_match.start()]).strip()
        if prefix:
            parts.append(prefix)
        body = ANTIGRAVITY_USER_SETTINGS_RE.sub("", req_match.group(1)).strip()
        if body:
            parts.append(body)
    else:
        body = ANTIGRAVITY_ADDITIONAL_META_RE.sub("", ANTIGRAVITY_USER_SETTINGS_RE.sub("", content)).strip()
        if body:
            parts.append(body)

    quotes: List[str] = []
    for meta_match in ANTIGRAVITY_ADDITIONAL_META_RE.finditer(content):
        meta_text = meta_match.group(1)
        for q_match in ANTIGRAVITY_QUOTED_TEXT_RE.finditer(meta_text):
            q_text = re.split(r"\n@\[[^\]]+\] is ", q_match.group(1), maxsplit=1)[0].strip()
            if q_text:
                quotes.append(q_text)

    text = "\n\n".join(parts).strip()
    if quotes:
        quote_lines = ["Attachments:"]
        for q_text in quotes:
            quote_lines.append("  - Selected text:")
            quote_lines.extend(f"    > {line}".rstrip() for line in q_text.splitlines())
        text = (text.rstrip() + "\n\n" if text else "") + "\n".join(quote_lines)

    media_lines = antigravity_media_placeholders(step.get("media"))
    if media_lines:
        text = (text.rstrip() + "\n\n" if text else "") + "\n".join(media_lines)
    return text.strip()


def clean_antigravity_assistant_step(step: dict, *, include_commentary: bool = False) -> str:
    """Return user-visible assistant text, dropping intermediate tool narration."""
    content = str(step.get("content") or "").strip()
    tool_calls = step.get("tool_calls")
    if not isinstance(tool_calls, list) or not tool_calls:
        return content
    if include_commentary:
        return content
    for tc in tool_calls:
        if not isinstance(tc, dict):
            continue
        if str(tc.get("name") or "") in {
            "ask_question",
            "default_api:ask_question",
            "notify_user",
            "default_api:notify_user",
        }:
            return content
    return ""


def export_antigravity_day_transcript(
    d: date,
    brain_dir: Optional[Path] = None,
    summaries_db: Optional[Path] = None,
    user_name: str = "Henry",
    assistant_name: str = "Antigravity",
) -> Tuple[str, int, int]:
    """Build a combined transcript of Antigravity sessions for date d."""
    effective_brain = brain_dir if brain_dir is not None else ANTIGRAVITY_BRAIN_DIR
    if not effective_brain.is_dir():
        return "", 0, 0
    if summaries_db is None and effective_brain != DEFAULT_ANTIGRAVITY_BRAIN_DIR:
        candidate_db = effective_brain.parent / "conversation_summaries.db"
        if candidate_db.is_file():
            summaries_db = candidate_db
    summaries = load_antigravity_summaries(summaries_db)

    session_blocks: List[Tuple[datetime, str, str]] = []
    total_messages = 0
    for session_dir in sorted(effective_brain.iterdir()):
        if not session_dir.is_dir():
            continue
        conv_id = session_dir.name
        meta = summaries.get(conv_id, {})
        if not antigravity_root_allowed(brain_dir, meta):
            continue
        steps = antigravity_session_steps(session_dir)
        if not steps or is_antigravity_subagent(meta, steps):
            continue
        # Skip unanswered single-prompt stubs across the whole session.
        if not any(s.get("source") == "MODEL" and s.get("type") == "PLANNER_RESPONSE" for s in steps):
            continue

        lines: List[str] = []
        first_dt: Optional[datetime] = None
        for step in steps:
            source = step.get("source")
            step_type = step.get("type")
            ts = str(step.get("created_at") or "")
            if timestamp_to_local_date(ts) != d:
                continue
            if source == "USER_EXPLICIT" and step_type == "USER_INPUT":
                role, text = "user", clean_antigravity_user_step(step)
            elif source == "MODEL" and step_type == "PLANNER_RESPONSE":
                role, text = "assistant", clean_antigravity_assistant_step(step)
            else:
                continue
            if not text:
                continue
            dt_val = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()
            if first_dt is None or dt_val < first_dt:
                first_dt = dt_val
            speaker = user_name if role == "user" else assistant_name
            lines.append(f"[{format_chat_timestamp(ts)}] {speaker}: {text}")

        if lines and first_dt is not None:
            total_messages += len(lines)
            title = re.sub(r"\s+", " ", str(meta.get("title") or "")).strip()
            heading = (
                f"### Antigravity Session {conv_id} - {title}"
                if title
                else f"### Antigravity Session {conv_id}"
            )
            block = heading + "\n\n" + "\n\n".join(lines)
            session_blocks.append((first_dt, conv_id, block))

    session_blocks.sort(key=lambda item: (item[0], item[1]))
    blocks = [block for _, _, block in session_blocks]
    return "\n\n".join(blocks).rstrip() + ("\n" if blocks else ""), total_messages, len(blocks)


class OpenClawImportUnavailable(RuntimeError):
    """Raised when the read-only Windows/OpenClaw source cannot be reached."""


class OpenClawRemoteFileMissing(OpenClawImportUnavailable):
    """Raised when the Windows/OpenClaw host answers but the file does not exist."""


def openclaw_ssh_command(*remote_args: str) -> List[str]:
    """Build a read-only ssh command that runs ``remote_args`` inside WSL."""
    if OPENCLAW_SSH_HOST.endswith("-wsl") or os.environ.get("LIFE_OPENCLAW_SSH_DIRECT") == "1":
        return [
            "ssh",
            *OPENCLAW_SSH_OPTIONS,
            OPENCLAW_SSH_HOST,
            *(shlex.quote(arg) for arg in remote_args),
        ]
    return [
        "ssh",
        *OPENCLAW_SSH_OPTIONS,
        OPENCLAW_SSH_HOST,
        "wsl.exe",
        "-d", OPENCLAW_WSL_DISTRO,
        "-u", OPENCLAW_WSL_USER,
        "--",
        *remote_args,
    ]


def openclaw_archive_closed_before(name: str, d: date, margin_days: int = 1) -> bool:
    """True when a retained archive was closed before day ``d`` started.

    A closed transcript holds nothing newer than the timestamp in its name, so
    fetching it to look for ``d`` is a wasted round trip. The archives are
    never pruned and already outnumber the active sessions, which is what made
    the import scale with Henry's whole OpenClaw history instead of one day.
    The margin absorbs the UTC-to-local offset and any clock skew on the host.
    """
    match = OPENCLAW_ARCHIVE_STAMP_RE.search(name)
    if not match:
        return False
    try:
        closed = date.fromisoformat(match.group("day"))
    except ValueError:
        return False
    return closed < d - timedelta(days=margin_days)


def read_openclaw_remote_texts(
    remote_paths: List[str],
    timeout: int = 180,
    attempts: int = 3,
) -> Dict[str, str]:
    """Read many OpenClaw files in a few SSH round trips instead of one each.

    The files come back as a single gzipped tar per batch, so a day's import
    pays a handshake per batch rather than per session. Paths the host does
    not have are simply absent from the result; the caller decides whether a
    missing file is fatal. Still read-only: ``tar`` only writes to stdout.
    """
    texts: Dict[str, str] = {}
    batches: Dict[str, List[str]] = {}
    for remote_path in dict.fromkeys(remote_paths):
        directory, _, name = remote_path.rpartition("/")
        if not directory or not OPENCLAW_REMOTE_NAME_RE.fullmatch(name):
            # Anything unusual goes through the single-file reader, which
            # quotes nothing and so cannot be confused by the name either.
            try:
                texts[remote_path] = read_openclaw_remote_text(remote_path)
            except OpenClawRemoteFileMissing:
                continue
            continue
        batches.setdefault(directory, []).append(name)

    for directory, names in batches.items():
        for start in range(0, len(names), OPENCLAW_REMOTE_BATCH_SIZE):
            chunk = names[start:start + OPENCLAW_REMOTE_BATCH_SIZE]
            texts.update(read_openclaw_remote_archive(
                directory, chunk, timeout=timeout, attempts=attempts,
            ))
    return texts


def read_openclaw_remote_archive(
    directory: str,
    names: List[str],
    timeout: int = 180,
    attempts: int = 3,
) -> Dict[str, str]:
    """Fetch one batch of files from ``directory`` as a gzipped tar stream."""
    command = openclaw_ssh_command(
        "tar", "-czf", "-", "--ignore-failed-read", "-C", directory, "--", *names,
    )
    failures: List[str] = []
    for attempt in range(1, attempts + 1):
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            failures.append(str(exc))
        else:
            if result.returncode == 0:
                try:
                    return read_openclaw_archive_bytes(directory, result.stdout)
                except (tarfile.TarError, EOFError, OSError) as exc:
                    # A truncated or mangled stream is a transport failure.
                    failures.append(f"unreadable archive: {exc}")
            else:
                stderr = result.stderr.decode("utf-8", "replace").strip()
                failures.append(stderr or f"ssh exited {result.returncode}")
        if attempt < attempts:
            time.sleep(attempt)
    detail = failures[-1] if failures else "unknown SSH failure"
    raise OpenClawImportUnavailable(
        f"cannot read {len(names)} files from {directory} on {OPENCLAW_SSH_HOST} "
        f"after {attempts} attempts: {detail}"
    )


def read_openclaw_archive_bytes(directory: str, payload: bytes) -> Dict[str, str]:
    """Decode a gzipped tar of session files into {remote path: text}."""
    texts: Dict[str, str] = {}
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        for member in archive.getmembers():
            if not member.isfile():
                continue
            handle = archive.extractfile(member)
            if handle is None:
                continue
            name = Path(member.name).name
            texts[f"{directory}/{name}"] = handle.read().decode("utf-8", "replace")
    return texts


def read_openclaw_remote_text(
    remote_path: str,
    timeout: int = 15,
    attempts: int = 3,
) -> str:
    """Read one OpenClaw file from Windows/WSL over Tailscale SSH.

    The operation is deliberately read-only: it invokes ``cat`` for a fixed
    WSL path and never writes to the Windows host.
    """
    command = openclaw_ssh_command("cat", remote_path)
    failures: List[str] = []
    for attempt in range(1, attempts + 1):
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            failures.append(str(exc))
        else:
            if result.returncode == 0:
                return result.stdout
            if f"cat: {remote_path}: No such file or directory" in result.stderr:
                # The host answered, so retrying cannot make the file appear.
                raise OpenClawRemoteFileMissing(
                    f"{remote_path} does not exist on {OPENCLAW_SSH_HOST}"
                )
            failures.append(result.stderr.strip() or f"ssh exited {result.returncode}")
        if attempt < attempts:
            time.sleep(attempt)
    detail = failures[-1] if failures else "unknown SSH failure"
    raise OpenClawImportUnavailable(
        f"cannot read {remote_path} from {OPENCLAW_SSH_HOST} "
        f"after {attempts} attempts: {detail}"
    )


def list_openclaw_remote_direct_session_paths(
    timeout: int = 20,
    attempts: int = 3,
) -> List[str]:
    """List retained OpenClaw session files that contain channel metadata.

    ``sessions.json`` is only the active-session index. Reset, retention, or a
    state-database rebuild can remove an old direct chat from that index while
    leaving its immutable JSONL transcript in place. This read-only discovery
    step keeps daily provenance complete across those lifecycle events.
    """
    command = openclaw_ssh_command(
        "find",
        OPENCLAW_SESSIONS_DIR,
        "-maxdepth", "1",
        "-type", "f",
        "-exec", "grep", "-Il", "sourceChannel", "{}", "+",
    )
    failures: List[str] = []
    for attempt in range(1, attempts + 1):
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            failures.append(str(exc))
        else:
            if result.returncode == 0:
                paths: List[str] = []
                for raw_path in result.stdout.splitlines():
                    path = raw_path.strip()
                    if not path:
                        continue
                    name = Path(path).name
                    if OPENCLAW_SESSION_FILE_RE.fullmatch(name):
                        paths.append(path)
                return sorted(set(paths))
            failures.append(result.stderr.strip() or f"ssh exited {result.returncode}")
        if attempt < attempts:
            time.sleep(attempt)
    detail = failures[-1] if failures else "unknown SSH failure"
    raise OpenClawImportUnavailable(
        "cannot discover retained OpenClaw direct sessions from "
        f"{OPENCLAW_SSH_HOST} after {attempts} attempts: {detail}"
    )


# Runs on the OpenClaw host with nothing but the standard library and prints
# one JSON document. It opens the database read-only and never writes a file.
# Records are filtered there, a day either side of the requested one, so a
# night's import does not haul months of tool output across the link; the
# exact day filter stays on this side. zstd payloads come back untouched,
# because the host's Python cannot decompress them.
OPENCLAW_STORE_READER = r"""
import base64, json, os, re, sqlite3, sys
from datetime import datetime

P = json.loads(base64.b64decode(PARAMS_B64))
DAY_MS = 86400000
LO, HI = P["lo_ms"] - DAY_MS, P["hi_ms"] + DAY_MS
CHANNELS = P["channels"]
IMPORTED = re.compile(
    r"^.+?\.([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
    r"\.jsonl\.imported-(\d{10,})$", re.I)
COMPRESSED = re.compile(
    r"^([0-9a-f-]{36})\.jsonl\.(?:reset|deleted)\.(\d{4}-\d{2}-\d{2})T.*\.zst$", re.I)
out = {"version": 1, "store": False, "index": {}, "transcripts": [], "cold": []}


def b64(data):
    return base64.b64encode(data).decode("ascii")


def direct_key(key):
    # (channel, True for the owner's own chat / False for a sub-session of it)
    for channel in CHANNELS:
        prefix = "agent:main:%s:direct:" % channel
        if isinstance(key, str) and key.startswith(prefix):
            peer = key[len(prefix):]
            return channel, bool(peer) and ":" not in peer
    return None, False


def message(text):
    try:
        record = json.loads(text)
    except ValueError:
        return None, None
    if not isinstance(record, dict) or record.get("type") != "message":
        return None, None
    body = record.get("message")
    return (record, body) if isinstance(body, dict) else (None, None)


def in_window(record):
    try:
        stamp = datetime.fromisoformat(str(record.get("timestamp")).replace("Z", "+00:00"))
    except ValueError:
        return True
    return LO <= stamp.timestamp() * 1000 < HI


def compressed_kind(navigation_json):
    # A compressed event keeps its type and role readable beside the payload.
    try:
        navigation = json.loads(navigation_json)["navigation"]
        return navigation.get("type"), (navigation.get("message") or {}).get("role")
    except (TypeError, ValueError, KeyError, AttributeError):
        return None, None


def sniff_channel(con, session_id):
    query = (
        "select event_json from transcript_events where session_id = ?"
        " and event_json like '%sourceChannel%' order by seq limit 50"
    )
    for (text,) in con.execute(query, (session_id,)):
        _, body = message(text)
        if body is not None and body.get("sourceChannel") in CHANNELS:
            return body["sourceChannel"]
    return None


def read_store(path):
    published = set()
    con = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=20)
    try:
        con.execute("pragma query_only = on")
        tables = set(row[0] for row in con.execute(
            "select name from sqlite_master where type = 'table'"))
        if not {"session_nodes", "session_windows", "transcript_events"} <= tables:
            return published
        out["store"] = True
        for key, session_id in con.execute(
                "select session_key, current_session_id from session_nodes"):
            out["index"][key] = session_id
        windows = con.execute(
            "select session_id, session_key, coalesce(updated_at, 0),"
            " coalesce(transcript_updated_at, 0) from session_windows").fetchall()
        for session_id, key, updated, transcript_updated in windows:
            # A window last touched before the day began holds none of it.
            if max(updated, transcript_updated) < LO:
                continue
            channel, own = direct_key(key)
            if channel and not own:
                continue
            if not channel:
                channel = sniff_channel(con, session_id)
                if channel is None:
                    continue
            rows = []
            events = con.execute(
                "select event_json, event_zstd, navigation_json from transcript_events"
                " where session_id = ? and created_at >= ? and created_at < ? order by seq",
                (session_id, LO, HI))
            for event_json, event_zstd, navigation_json in events:
                if event_json is not None:
                    _, body = message(event_json)
                    if body is not None and body.get("role") in ("user", "assistant"):
                        rows.append(["j", event_json])
                else:
                    kind, role = compressed_kind(navigation_json)
                    if kind in (None, "message") and role in (None, "user", "assistant"):
                        rows.append(["z", b64(event_zstd)])
            if rows:
                out["transcripts"].append({
                    "origin": "store", "session_id": session_id, "channel": channel,
                    "name": key, "rows": rows})
        if "session_transcript_archives" in tables:
            # A reset or delete leaves the whole transcript here as one blob.
            archives = con.execute(
                "select session_id, session_key, encoding, archive_name, archive_blob"
                " from session_transcript_archives where created_at >= ?", (LO,))
            for session_id, key, encoding, name, blob in archives:
                channel, own = direct_key(key)
                if channel and not own:
                    continue
                published.add(name)
                out["transcripts"].append({
                    "origin": "store-archive", "session_id": session_id, "channel": channel,
                    "name": name, "encoding": encoding, "blob": b64(blob)})
        if "session_transcript_cold_archives" in tables:
            cold = con.execute(
                "select c.session_id, c.archive_name, w.session_key, coalesce(w.updated_at, 0)"
                " from session_transcript_cold_archives c"
                " join session_windows w on w.session_id = c.session_id")
            for session_id, name, key, updated in cold:
                channel, own = direct_key(key)
                if updated >= LO and not (channel and not own):
                    out["cold"].append({"session_id": session_id, "name": name, "direct": own})
    finally:
        con.close()
    return published


def listing(directory):
    try:
        return sorted(os.listdir(directory))
    except OSError:
        return []


def read_imported(directory):
    for name in listing(directory):
        found = IMPORTED.match(name)
        if not found:
            continue
        path = os.path.join(directory, name)
        try:
            # Imported files never change again; the margin covers timezones.
            if os.path.getmtime(path) * 1000 < LO - DAY_MS:
                continue
            with open(path, "rb") as handle:
                data = handle.read()
        except FileNotFoundError:
            continue
        if b"sourceChannel" not in data:
            continue
        channel, rows = None, []
        for line in data.decode("utf-8", "replace").splitlines():
            record, body = message(line)
            if body is None:
                continue
            if channel is None and body.get("sourceChannel") in CHANNELS:
                channel = body["sourceChannel"]
            if body.get("role") in ("user", "assistant") and in_window(record):
                rows.append(["j", line])
        if channel and rows:
            out["transcripts"].append({
                "origin": "imported", "session_id": found.group(1), "channel": channel,
                "name": name, "rows": rows})


def read_compressed(directory, published):
    for name in listing(directory):
        found = COMPRESSED.match(name)
        if not found or name in published or found.group(2) < P["closed_before"]:
            continue
        try:
            with open(os.path.join(directory, name), "rb") as handle:
                data = handle.read()
        except FileNotFoundError:
            continue
        out["transcripts"].append({
            "origin": "archive-file", "session_id": found.group(1), "channel": None,
            "name": name, "encoding": "zstd", "blob": b64(data)})


published = read_store(P["db"]) if os.path.exists(P["db"]) else set()
read_imported(P["import_dir"])
read_compressed(P["sessions_dir"], published)
sys.stdout.write(json.dumps(out))
"""


def read_openclaw_store(d: date, timeout: int = 180, attempts: int = 3) -> dict:
    """Read what OpenClaw 2026.9+ keeps outside plain session files for day ``d``.

    That is the session index and the live transcripts in the agent database,
    transcripts a reset or delete left there or as a compressed file, and the
    JSONL files the upgrade imported and moved aside. ``store`` is false on a
    host that still runs the file-only layout. Still read-only: the host runs
    ``OPENCLAW_STORE_READER`` from stdin and only prints.
    """
    day_start = datetime.combine(d, datetime.min.time()).astimezone()
    day_end = datetime.combine(d + timedelta(days=1), datetime.min.time()).astimezone()
    params = {
        "db": OPENCLAW_AGENT_DB,
        "sessions_dir": OPENCLAW_SESSIONS_DIR,
        "import_dir": OPENCLAW_IMPORT_ARCHIVE_DIR,
        "channels": sorted(OPENCLAW_DIRECT_CHANNEL_LABELS),
        "lo_ms": int(day_start.timestamp() * 1000),
        "hi_ms": int(day_end.timestamp() * 1000),
        # Same margin as openclaw_archive_closed_before.
        "closed_before": (d - timedelta(days=1)).isoformat(),
    }
    encoded = base64.b64encode(json.dumps(params).encode("utf-8")).decode("ascii")
    script = f'PARAMS_B64 = "{encoded}"\n{OPENCLAW_STORE_READER}'
    command = openclaw_ssh_command("python3", "-")
    failures: List[str] = []
    for attempt in range(1, attempts + 1):
        try:
            result = subprocess.run(
                command,
                input=script.encode("utf-8"),
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            failures.append(str(exc))
        else:
            if result.returncode == 0:
                try:
                    payload = json.loads(result.stdout.decode("utf-8"))
                except ValueError as exc:
                    # A truncated or mangled reply is a transport failure.
                    failures.append(f"unreadable reply: {exc}")
                else:
                    if isinstance(payload, dict) and payload.get("version") == 1:
                        return payload
                    failures.append("unexpected reply from the store reader")
            else:
                stderr = result.stderr.decode("utf-8", "replace").strip()
                failures.append(stderr.splitlines()[-1] if stderr else f"ssh exited {result.returncode}")
        if attempt < attempts:
            time.sleep(attempt)
    detail = failures[-1] if failures else "unknown SSH failure"
    raise OpenClawImportUnavailable(
        f"cannot read the OpenClaw session store from {OPENCLAW_SSH_HOST} "
        f"after {attempts} attempts: {detail}"
    )


def openclaw_zstd_decompress(data: bytes) -> bytes:
    """Decompress a zstd payload with whatever this machine has for it.

    OpenClaw 2026.9 compresses every event over about 2 KB, which includes
    Kai's longer replies, so a missing decoder must stop the import rather
    than drop them.
    """
    try:
        from compression import zstd as stdlib_zstd  # Python 3.14+
    except ImportError:
        stdlib_zstd = None
    try:
        if stdlib_zstd is not None:
            return stdlib_zstd.decompress(data)
        try:
            import zstandard
        except ImportError:
            zstandard = None
        if zstandard is not None:
            return zstandard.ZstdDecompressor().decompressobj().decompress(data)
    except Exception as exc:  # each decoder has its own error type
        raise OpenClawImportUnavailable(f"corrupt zstd payload from OpenClaw: {exc}") from exc
    binary = shutil.which("zstd") or next(
        (path for path in ("/opt/homebrew/bin/zstd", "/usr/local/bin/zstd") if Path(path).exists()),
        None,
    )
    if binary is None:
        raise OpenClawImportUnavailable(
            "OpenClaw compresses long messages with zstd and this Python cannot read them; "
            "install the 'zstandard' package or the zstd command"
        )
    result = subprocess.run([binary, "-dc"], input=data, capture_output=True, check=False)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise OpenClawImportUnavailable(f"corrupt zstd payload from OpenClaw: {detail}")
    return result.stdout


def openclaw_store_transcript_text(entry: dict) -> str:
    """Rebuild the JSONL text of one transcript returned by the store reader."""
    if "blob" in entry:
        data = base64.b64decode(entry["blob"])
        if entry.get("encoding") == "zstd":
            data = openclaw_zstd_decompress(data)
        return data.decode("utf-8", "replace")
    lines: List[str] = []
    for kind, payload in entry.get("rows") or []:
        if kind == "z":
            payload = openclaw_zstd_decompress(base64.b64decode(payload)).decode("utf-8", "replace")
        lines.append(payload)
    return "\n".join(lines)


def openclaw_direct_session_peer(key: object) -> Optional[Tuple[str, str]]:
    """Return (channel, peer) when ``key`` is the owner's direct chat with Kai."""
    if not isinstance(key, str):
        return None
    for channel in OPENCLAW_DIRECT_CHANNEL_LABELS:
        prefix = f"agent:main:{channel}:direct:"
        if key.startswith(prefix):
            peer = key[len(prefix):]
            # Sub-sessions such as "<peer>:heartbeat" carry OpenClaw's own polls.
            return (channel, peer) if peer and ":" not in peer else None
    return None


def openclaw_message_text(content: object) -> str:
    """Return visible message text while excluding thinking and tool payloads."""
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts: List[str] = []
    for part in content:
        if not isinstance(part, dict):
            continue
        if part.get("type") not in {"text", "input_text"}:
            continue
        text = part.get("text")
        if isinstance(text, str) and text.strip():
            parts.append(text.strip())
    return "\n\n".join(parts).strip()


def openclaw_media_placeholders(message: dict) -> List[str]:
    """One placeholder per file attached to a user message, in the order sent.

    OpenClaw stages what the owner sends on its host and lists it under
    ``__openclaw.media``; the message text does not mention it. An image
    becomes ``[Image: name]`` and anything else ``[Attachment: name]``, named
    after the file as it was sent or, failing that, as it was staged.
    """
    runtime = message.get("__openclaw")
    media = runtime.get("media") if isinstance(runtime, dict) else None
    placeholders: List[str] = []
    for item in media if isinstance(media, list) else []:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        content_type = str(item.get("contentType") or "").lower()
        source = item.get("fileName") or item.get("path")
        # A "]" or a line break in the name would end the placeholder early.
        name = " ".join(Path(source).name.replace("]", " ").split()) if isinstance(source, str) else ""
        if kind == "image" or content_type.startswith("image/"):
            placeholders.append(f"[Image: {name}]" if name else "[Image]")
        elif name or kind or content_type:
            placeholders.append(f"[Attachment: {name or 'untitled'}]")
    return placeholders


def openclaw_sent_messages(content: object, owner_targets: frozenset = frozenset()) -> List[str]:
    """Return what Kai sent to the owner's chat through the message tool.

    A send without a target goes to the chat the session belongs to; one with
    a target counts only when it is addressed to the owner.
    """
    sent: List[str] = []
    for part in content if isinstance(content, list) else []:
        if not isinstance(part, dict) or part.get("type") != "toolCall" or part.get("name") != "message":
            continue
        args = part.get("arguments")
        if not isinstance(args, dict) or args.get("action") != "send":
            continue
        target = args.get("target")
        if target not in (None, "") and str(target) not in owner_targets:
            continue
        text = args.get("message")
        if isinstance(text, str) and text.strip():
            # OpenClaw turns escaped newlines into real ones when it delivers.
            sent.append(text.replace("\\n", "\n").strip())
    return sent


def export_openclaw_session_transcript(
    session_jsonl: str,
    d: date,
    user_name: str = "Henry",
    assistant_name: str = "Kai",
) -> Tuple[str, int]:
    """Export visible user/assistant messages for one OpenClaw session and day."""
    messages = openclaw_session_visible_messages(session_jsonl, d)
    lines: List[str] = []
    for ts, role, text in messages:
        speaker = user_name if role == "user" else assistant_name
        lines.append(f"[{format_chat_timestamp(ts)}] {speaker}: {text}")
    return "\n\n".join(lines).rstrip() + ("\n" if lines else ""), len(lines)


def openclaw_session_visible_messages(
    session_jsonl: str,
    d: date,
    owner_targets: frozenset = frozenset(),
) -> List[Tuple[str, str, str]]:
    """Return timestamped visible messages, excluding tools and delivery mirrors.

    Kai answers either with plain text or by sending through the message tool
    (the only record of most replies since OpenClaw moved to tool-based
    delivery), so both count. ``owner_targets`` are the owner's chat ids.
    What the owner attached follows the text as placeholders, so a photo sent
    without a caption is still a message.
    """
    messages: List[Tuple[str, str, str]] = []
    last_visible_message: Optional[Tuple[str, str]] = None
    for raw in session_jsonl.splitlines():
        if not raw.strip():
            continue
        try:
            record = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if record.get("type") != "message":
            continue
        message = record.get("message")
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        if role not in {"user", "assistant"}:
            continue
        # Delivery mirrors repeat what Kai sent (reformatted for the channel)
        # plus OpenClaw's own command output; Kai's texts and sends are used.
        if (
            role == "assistant"
            and message.get("provider") == "openclaw"
            and message.get("model") == "delivery-mirror"
        ):
            continue
        # OpenClaw writes its own prompts (memory flushes, cron jobs) into the
        # chat as user messages; only the owner's messages carry senderIsOwner.
        runtime = message.get("__openclaw")
        if role == "user" and isinstance(runtime, dict) and runtime.get("senderIsOwner") is not True:
            continue
        ts = str(record.get("timestamp") or "")
        if not ts or timestamp_to_local_date(ts) != d:
            continue
        content = message.get("content")
        if role == "user":
            text = OPENCLAW_INTERNAL_CONTEXT_RE.sub("", openclaw_message_text(content)).strip()
            texts = ["\n\n".join(part for part in [text, *openclaw_media_placeholders(message)] if part)]
        else:
            texts = [openclaw_message_text(content), *openclaw_sent_messages(content, owner_targets)]
        for text in texts:
            # NO_REPLY tells OpenClaw to deliver nothing to the chat.
            if not text or (role == "assistant" and text == "NO_REPLY"):
                continue
            visible_message = (role, text)
            if visible_message == last_visible_message:
                continue
            last_visible_message = visible_message
            messages.append((ts, role, text))
    return messages


def openclaw_session_direct_channel(session_jsonl: str) -> Optional[str]:
    """Return the supported direct-message channel declared by a session."""
    for raw in session_jsonl.splitlines():
        if "sourceChannel" not in raw:
            continue
        try:
            record = json.loads(raw)
        except json.JSONDecodeError:
            continue
        message = record.get("message")
        if not isinstance(message, dict):
            continue
        channel = message.get("sourceChannel")
        if channel in OPENCLAW_DIRECT_CHANNEL_LABELS:
            return str(channel)
    return None


def export_openclaw_day_transcript(
    d: date,
    user_name: str = "Henry",
    assistant_name: str = "Kai",
    retained: Optional[List[Tuple[str, str]]] = None,
) -> Tuple[str, int, int]:
    """Read retained Telegram/WeChat direct sessions and build a daily Kai trace.

    Up to OpenClaw 2026.7 active direct chats are discovered from
    ``sessions.json`` and read from ``<id>.jsonl``; from 2026.9 on both live in
    the agent database, which ``read_openclaw_store`` reads. Retained JSONL
    files are scanned under either layout because lifecycle resets and
    database rebuilds can remove historical chats from the active index
    without deleting transcripts. A session reached through more than one of
    these is archived once. Group/heartbeat, cron, explicit test, and
    trajectory files remain excluded.
    ``retained`` collects (session id, JSONL text) for every transcript read,
    so the writeback can check the existing trace against them without another
    SSH round trip.
    """
    store = read_openclaw_store(d)
    index_path = f"{OPENCLAW_SESSIONS_DIR}/sessions.json"
    try:
        index = json.loads(read_openclaw_remote_text(index_path))
    except OpenClawRemoteFileMissing:
        if not store.get("store"):
            raise
        index = {}
    except json.JSONDecodeError as exc:
        raise OpenClawImportUnavailable("OpenClaw sessions.json is malformed") from exc
    if not isinstance(index, dict):
        raise OpenClawImportUnavailable("OpenClaw sessions.json is not an object")

    cold = [entry for entry in store.get("cold") or [] if isinstance(entry, dict)]
    cold_direct = sorted(str(entry.get("name")) for entry in cold if entry.get("direct"))
    if cold_direct:
        raise OpenClawImportUnavailable(
            "OpenClaw moved a direct chat that may cover this day into a cold "
            f"archive, which this importer cannot read yet: {', '.join(cold_direct)}"
        )
    if cold:
        print(
            f"  note: {len(cold)} OpenClaw session(s) with no channel in their key "
            "were moved to a cold archive and not inspected"
        )

    candidates: Dict[str, Tuple[str, str]] = {}
    owner_targets: set[str] = set()
    for key in store.get("index") or {}:
        direct = openclaw_direct_session_peer(key)
        if direct:
            owner_targets.add(direct[1])
    for key, metadata in index.items():
        direct = openclaw_direct_session_peer(key)
        if direct is None:
            continue
        channel, peer = direct
        owner_targets.add(peer)
        if not isinstance(metadata, dict):
            continue
        session_id = metadata.get("sessionId")
        if isinstance(session_id, str) and session_id:
            path = f"{OPENCLAW_SESSIONS_DIR}/{session_id}.jsonl"
            candidates[path] = (session_id, channel)

    for path in list_openclaw_remote_direct_session_paths():
        name = Path(path).name
        match = OPENCLAW_SESSION_FILE_RE.fullmatch(name)
        if not match or path in candidates:
            continue
        if openclaw_archive_closed_before(name, d):
            continue
        candidates[path] = (match.group("session_id"), "")

    session_texts = read_openclaw_remote_texts(sorted(candidates))

    # (session id, channel when the index names it, JSONL text)
    transcripts: List[Tuple[str, str, str]] = []
    for session_path, (session_id, indexed_channel) in sorted(candidates.items()):
        raw = session_texts.get(session_path)
        if raw is None:
            if not indexed_channel:
                raise OpenClawRemoteFileMissing(
                    f"{session_path} does not exist on {OPENCLAW_SSH_HOST}"
                )
            # A reset indexes the new session before its first message creates
            # the transcript; the previous transcript stays retained as
            # ``*.jsonl.reset.*`` and is discovered above.
            print(
                f"  note: OpenClaw {indexed_channel} session {session_id} has no "
                "transcript yet (no messages since it was created); skipped"
            )
            continue
        transcripts.append((session_id, indexed_channel, raw))
    for entry in store.get("transcripts") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("session_id"), str):
            continue
        transcripts.append((
            entry["session_id"],
            str(entry.get("channel") or ""),
            openclaw_store_transcript_text(entry),
        ))

    grouped: Dict[Tuple[str, str], List[Tuple[str, str, str]]] = {}
    seen_messages: set[Tuple[str, str, str, str, str]] = set()
    for session_id, indexed_channel, raw in transcripts:
        if retained is not None:
            retained.append((session_id, raw))
        channel = indexed_channel or openclaw_session_direct_channel(raw)
        if channel not in OPENCLAW_DIRECT_CHANNEL_LABELS:
            continue
        group_key = (channel, session_id)
        for ts, role, text in openclaw_session_visible_messages(raw, d, frozenset(owner_targets)):
            message_key = (channel, session_id, ts, role, text)
            if message_key in seen_messages:
                continue
            seen_messages.add(message_key)
            grouped.setdefault(group_key, []).append((ts, role, text))

    ordered_groups = sorted(
        ((min(messages)[0], key, sorted(messages)) for key, messages in grouped.items()),
        key=lambda item: item[0],
    )
    blocks: List[str] = []
    message_count = 0
    for _, (channel, session_id), messages in ordered_groups:
        label = OPENCLAW_DIRECT_CHANNEL_LABELS[channel]
        lines = []
        for ts, role, text in messages:
            speaker = user_name if role == "user" else assistant_name
            lines.append(f"[{format_chat_timestamp(ts)}] {speaker}: {text}")
        message_count += len(lines)
        blocks.append(
            f"### Kai / {label} Session {session_id}\n\n"
            + "\n\n".join(lines)
        )

    return (
        "\n\n".join(blocks).rstrip() + ("\n" if blocks else ""),
        message_count,
        len(blocks),
    )


def preserve_manual_openclaw_blocks(
    generated_transcript: str,
    existing_trace: str,
) -> str:
    """Replace generated channel sections with Henry-supplied transcript blocks.

    A remote retention/reset can leave only a fragment of a channel transcript.
    Explicitly supplied source text is therefore preserved inside the generated
    trace and remains authoritative for that channel on later writeback retries.
    """
    matches = list(OPENCLAW_MANUAL_BLOCK_RE.finditer(existing_trace))
    if not matches:
        return generated_transcript

    transcript = generated_transcript.strip()
    for match in matches:
        channel = match.group("channel")
        label = OPENCLAW_DIRECT_CHANNEL_LABELS.get(channel)
        if label:
            transcript = re.sub(
                rf"(?:^|\n\n)### Kai / {re.escape(label)} Session .*?"
                rf"(?=\n\n### Kai /|\Z)",
                "",
                transcript,
                flags=re.DOTALL,
            ).strip()

    manual_blocks = [match.group(0).strip() for match in matches]
    parts = [part for part in [*manual_blocks, transcript] if part]
    return "\n\n".join(parts).rstrip() + ("\n" if parts else "")

# ---------------------------------------------------------------------------
# zshs: the internship Windows host
# ---------------------------------------------------------------------------
class ZshsImportUnavailable(RuntimeError):
    """Raised when the optional zshs host cannot be reached or read."""


def zshs_powershell_bytes(script: str) -> bytes:
    """Encode a PowerShell script for ``-EncodedCommand`` (UTF-16LE)."""
    return base64.b64encode(script.encode("utf-16-le"))


def zshs_run_ssh(
    remote_args: List[str],
    *,
    timeout: float = 60,
    attempts: int = 2,
    stdin_data: Optional[bytes] = None,
) -> bytes:
    """Run one read-only command on zshs and return its raw stdout.

    Every call opens its own connection: an SSH control master to this host
    went stale across a network drop and hung the whole backfill, and the
    per-call handshake is the cheaper failure. Failures are retried once,
    except authentication and host-key errors, which retrying cannot fix.
    """
    command = ["ssh", *ZSHS_SSH_OPTIONS, ZSHS_SSH_HOST, *remote_args]
    failures: List[str] = []
    for attempt in range(1, attempts + 1):
        try:
            result = subprocess.run(
                command,
                input=stdin_data,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            failures.append(f"SSH timed out after {timeout:.1f}s")
        except OSError as exc:
            failures.append(str(exc))
        else:
            if result.returncode == 0:
                return result.stdout
            stderr = result.stderr.decode("utf-8", "replace").strip()
            failures.append(stderr.splitlines()[-1] if stderr else f"ssh exited {result.returncode}")
            if "Permission denied" in stderr or "Host key verification failed" in stderr:
                break
        if attempt < attempts:
            time.sleep(attempt)
    detail = failures[-1] if failures else "unknown SSH failure"
    raise ZshsImportUnavailable(
        f"cannot reach {ZSHS_SSH_HOST} after {attempts} attempt(s): {detail}"
    )


def zshs_powershell(
    script: str,
    *,
    timeout: int = 60,
    attempts: int = 2,
) -> str:
    """Run a PowerShell script on zshs and decode its UTF-8 stdout."""
    wrapped = (
        "$ProgressPreference='SilentlyContinue';"
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "$OutputEncoding=[Console]::OutputEncoding;"
        + script
    )
    payload = zshs_run_ssh(
        [
            ZSHS_POWERSHELL,
            "-NoProfile",
            "-NonInteractive",
            "-EncodedCommand",
            zshs_powershell_bytes(wrapped).decode("ascii"),
        ],
        timeout=timeout,
        attempts=attempts,
    )
    return payload.decode("utf-8", "replace")


def zshs_python(
    script: str,
    *,
    timeout: float = 120,
    attempts: int = 1,
) -> str:
    """Run a Python script on zshs, with the script on stdin.

    stdin avoids the Windows command-line length limit, which a base64 script
    sent as -c already crossed for the range reader. Nothing is written to the
    host: the interpreter is the Anaconda Python already there.
    """
    payload = zshs_run_ssh(
        [ZSHS_PYTHON, "-X", "utf8", "-"],
        timeout=timeout,
        attempts=attempts,
        stdin_data=script.encode("utf-8"),
    )
    return payload.decode("utf-8", "replace")


def zshs_wsl_python(
    script: str,
    *,
    timeout: float = 120,
    attempts: int = 1,
) -> str:
    """Run a Python script inside zshs Ubuntu WSL, with the script on stdin."""
    payload = zshs_run_ssh(
        ["wsl", "-d", "Ubuntu", "-e", "python3", "-"],
        timeout=timeout,
        attempts=attempts,
        stdin_data=script.encode("utf-8"),
    )
    return payload.decode("utf-8", "replace")


ZSHS_ANTIGRAVITY_READER = r'''
import base64, io, json, os, tarfile
from datetime import date, datetime, timedelta

P = PARAMS
start = date.fromisoformat(P["start"])
end = date.fromisoformat(P["end"])
root = P["root"]
brain_dir = os.path.join(root, "brain")
buf = io.BytesIO()
kept_files = 0
kept_records = 0

def in_window(ts):
    if not isinstance(ts, str) or len(ts) < 10:
        return False
    try:
        d = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().date()
    except Exception:
        return False
    return (start - timedelta(days=1)) <= d <= (end + timedelta(days=1))

def add(tar, name, data):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))

with tarfile.open(fileobj=buf, mode="w:gz") as tar:
    db_path = os.path.join(root, "conversation_summaries.db")
    if os.path.isfile(db_path):
        with open(db_path, "rb") as handle:
            add(tar, "conversation_summaries.db", handle.read())
    if os.path.isdir(brain_dir):
        for conv_id in sorted(os.listdir(brain_dir)):
            logs_dir = os.path.join(brain_dir, conv_id, ".system_generated", "logs")
            log_path = os.path.join(logs_dir, "transcript_full.jsonl")
            if not os.path.isfile(log_path):
                log_path = os.path.join(logs_dir, "transcript.jsonl")
            if not os.path.isfile(log_path):
                continue
            kept = []
            matched_date = False
            with open(log_path, "r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    if not line.strip():
                        continue
                    try:
                        step = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(step, dict):
                        continue
                    src = step.get("source")
                    kind = step.get("type")
                    ts = step.get("created_at")
                    if src == "USER_EXPLICIT" and kind == "USER_INPUT":
                        if in_window(ts):
                            matched_date = True
                        row = {
                            "created_at": ts,
                            "source": src,
                            "type": kind,
                            "content": step.get("content"),
                        }
                        if isinstance(step.get("media"), list):
                            row["media"] = [
                                {"mime_type": m.get("mime_type"), "uri": m.get("uri")}
                                for m in step["media"]
                                if isinstance(m, dict)
                            ]
                        kept.append(json.dumps(row, ensure_ascii=False))
                    elif src == "MODEL" and kind == "PLANNER_RESPONSE":
                        if in_window(ts):
                            matched_date = True
                        row = {
                            "created_at": ts,
                            "source": src,
                            "type": kind,
                            "content": step.get("content"),
                        }
                        if isinstance(step.get("tool_calls"), list):
                            row["tool_calls"] = [
                                {"name": tc.get("name")}
                                for tc in step["tool_calls"]
                                if isinstance(tc, dict)
                            ]
                        kept.append(json.dumps(row, ensure_ascii=False))
            if matched_date and kept:
                out_name = "brain/%s/.system_generated/logs/transcript_full.jsonl" % conv_id
                add(tar, out_name, ("\n".join(kept) + "\n").encode("utf-8"))
                kept_files += 1
                kept_records += len(kept)

print("KEPT %d %d" % (kept_files, kept_records))
if kept_files:
    print(base64.b64encode(buf.getvalue()).decode("ascii"))
'''


def zshs_list_codex_days(
    *,
    timeout: int = 60,
    attempts: int = 1,
) -> List[str]:
    """Every ``YYYY/MM/DD`` directory that holds Codex sessions on zshs."""
    script = (
        "$root='%(root)s';"
        "if (Test-Path -LiteralPath $root) {"
        "  Get-ChildItem -LiteralPath $root -Directory | ForEach-Object {"
        "    $y=$_.Name;"
        r"    if ($y -match '^\d{4}$') {"
        "      Get-ChildItem -LiteralPath $_.FullName -Directory | ForEach-Object {"
        "        $m=$_.Name;"
        r"        if ($m -match '^\d{2}$') {"
        "          Get-ChildItem -LiteralPath $_.FullName -Directory | ForEach-Object {"
        "            $d=$_.Name;"
        r"            if ($d -match '^\d{2}$') { Write-Output ($y + '/' + $m + '/' + $d) }"
        "          }"
        "        }"
        "      }"
        "    }"
        "  }"
        "}"
    ) % {"root": ZSHS_CODEX_SESSIONS_DIR}
    output = zshs_powershell(script, timeout=timeout, attempts=attempts).lstrip("\ufeff")
    return sorted({line.strip() for line in output.splitlines() if re.fullmatch(r"\d{4}/\d{2}/\d{2}", line.strip())})


def zshs_list_claude_files(
    lo: date,
    hi: date,
    *,
    timeout: int = 60,
    attempts: int = 1,
) -> List[str]:
    """Claude Code session files on zshs touched in ``[lo, hi)``."""
    script = (
        "$root='%(root)s';"
        "$lo=[datetime]'%(lo)s';"
        "$hi=[datetime]'%(hi)s';"
        "if (Test-Path -LiteralPath $root) {"
        "  Get-ChildItem -LiteralPath $root -Recurse -File -Filter '*.jsonl'"
        "  | Where-Object { $_.LastWriteTime -ge $lo -and $_.LastWriteTime -lt $hi }"
        "  | ForEach-Object { $_.FullName.Substring($root.Length + 1) }"
        "}"
    ) % {"root": ZSHS_CLAUDE_PROJECTS_DIR, "lo": lo.isoformat(), "hi": hi.isoformat()}
    output = zshs_powershell(script, timeout=timeout, attempts=attempts).lstrip("\ufeff")
    return sorted({
        line.strip().replace("\\", "/")
        for line in output.splitlines()
        if line.strip() and ZSHS_REMOTE_NAME_RE.fullmatch(line.strip().replace("\\", "/"))
    })


def zshs_tar_members(payload: bytes) -> Dict[str, bytes]:
    """Read a complete tar before publishing any of its members."""
    members: Dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:") as archive:
            for member in archive:
                if not member.isfile():
                    continue
                relative = member.name.replace("\\", "/")
                parts = [part for part in relative.split("/") if part not in ("", ".")]
                if relative.startswith("/") or not parts or any(
                    part == ".." or re.match(r"^[A-Za-z]:", part) for part in parts
                ):
                    raise ZshsImportUnavailable("unsafe path in zshs archive")
                if parts[-1].startswith("._") or not parts[-1].endswith(".jsonl"):
                    continue
                handle = archive.extractfile(member)
                if handle is not None:
                    members["/".join(parts)] = handle.read()
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise ZshsImportUnavailable(f"unreadable archive from {ZSHS_SSH_HOST}: {exc}") from exc
    return members


def zshs_write_members(members: Dict[str, bytes], destination: Path) -> List[Path]:
    paths = []
    for name, data in members.items():
        target = destination / name
        if not target.resolve().is_relative_to(destination.resolve()):
            raise ZshsImportUnavailable("zshs cache path resolves outside the cache")
        write_zshs_file(target, data, replace=True)
        paths.append(target)
    return paths


def zshs_visible_jsonl(data: bytes, source: str) -> bytes:
    """Project native records onto the text and identifiers needed for rendering."""
    kept: List[dict] = []
    metadata = None
    for line in data.split(b"\n"):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError) as exc:
            raise ZshsImportUnavailable("invalid JSONL in zshs archive") from exc
        if not isinstance(row, dict):
            raise ZshsImportUnavailable("non-object JSONL in zshs archive")
        if source == "codex":
            payload = row.get("payload")
            if not isinstance(payload, dict):
                continue
            if row.get("type") == "session_meta":
                if payload.get("thread_source") not in (None, "user"):
                    return b""
                metadata = {
                    "type": "session_meta",
                    "timestamp": row.get("timestamp"),
                    "payload": {"id": payload.get("id"), "thread_source": "user"},
                }
                continue
            if row.get("type") != "response_item" or payload.get("type") != "message":
                continue
            role = payload.get("role")
            if role == "user":
                body = clean_codex_user_text(codex_user_parts_to_text(payload.get("content")))
            elif role == "assistant" and payload.get("phase") != "commentary":
                body = clean_codex_assistant_text(content_parts_to_text(payload.get("content")))
            else:
                continue
            if body:
                kept.append({
                    "type": "response_item",
                    "timestamp": row.get("timestamp"),
                    "payload": {
                        "type": "message", "role": role,
                        "content": [{"type": "input_text" if role == "user" else "output_text", "text": body}],
                    },
                })
        elif source == "claude-code":
            visible = claude_code_visible_message(row)
            if visible is not None:
                role, body = visible
                kept.append({
                    "type": role, "timestamp": row.get("timestamp"), "uuid": row.get("uuid"),
                    "message": {"content": [{"type": "text", "text": body}]},
                })
        elif source == "catpaw" and row.get("role") in ("user", "assistant"):
            body = clean_catpaw_text(str(row.get("text") or ""))
            if body:
                kept.append({**{key: row.get(key) for key in ("session", "title", "ts", "role")}, "text": body})
        elif source == "antigravity":
            src = row.get("source")
            kind = row.get("type")
            if src == "USER_EXPLICIT" and kind == "USER_INPUT":
                projected = {
                    "created_at": row.get("created_at"),
                    "source": src,
                    "type": kind,
                    "content": row.get("content"),
                }
                if isinstance(row.get("media"), list):
                    projected["media"] = [
                        {"mime_type": m.get("mime_type"), "uri": m.get("uri")}
                        for m in row["media"]
                        if isinstance(m, dict)
                    ]
                kept.append(projected)
            elif src == "MODEL" and kind == "PLANNER_RESPONSE":
                projected = {
                    "created_at": row.get("created_at"),
                    "source": src,
                    "type": kind,
                    "content": row.get("content"),
                }
                if isinstance(row.get("tool_calls"), list):
                    projected["tool_calls"] = [
                        {"name": tc.get("name")}
                        for tc in row["tool_calls"]
                        if isinstance(tc, dict)
                    ]
                kept.append(projected)
    if kept and metadata is not None:
        kept.insert(0, metadata)
    return b"".join((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8") for row in kept)


def zshs_pack_visible(members: Dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:") as archive:
        for name, data in sorted(members.items()):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o600
            archive.addfile(info, io.BytesIO(data))
    return gzip.compress(buffer.getvalue(), mtime=0)


def zshs_visible_archive(payload: bytes, source: str) -> Dict[str, bytes]:
    try:
        raw = gzip.decompress(payload)
    except (OSError, EOFError, zlib.error) as exc:
        raise ZshsImportUnavailable(f"unreadable compressed zshs archive: {exc}") from exc
    result: Dict[str, bytes] = {}
    for name, data in zshs_tar_members(raw).items():
        if source == "antigravity" and name == "conversation_summaries.db":
            result[name] = data
            continue
        visible = zshs_visible_jsonl(data, source)
        if visible:
            result[name] = visible
    return result


def zshs_extract_range(
    start: date,
    end: date,
    source: str,
    *,
    timeout: float = 1800,
    attempts: int = 1,
    archive_path: Optional[Path] = None,
    destination: Optional[Path] = None,
) -> Dict[str, object]:
    """Pull the visible records in a date range as filtered JSONL.

    The host reads its own rollout files (including the .zst ones), keeps only
    session metadata and visible user/assistant records, and sends one
    gzipped tar. At the office link's speed the full raw tree is hours of
    transfer; the filtered records are a few MB and re-render identically.
    """
    if source == "codex":
        root = ZSHS_CODEX_SESSIONS_DIR
        destination = destination or ZSHS_CODEX_CACHE_DIR
        mode = "codex"
    elif source == "claude-code":
        root = ZSHS_CLAUDE_PROJECTS_DIR
        destination = destination or ZSHS_CLAUDE_CACHE_DIR
        mode = "claude"
    elif source == "catpaw":
        root = ZSHS_CATPAW_DB
        destination = destination or ZSHS_CATPAW_CACHE_DIR
        mode = "catpaw"
    elif source == "antigravity":
        root = ZSHS_ANTIGRAVITY_DIR
        destination = destination or ZSHS_ANTIGRAVITY_CACHE_DIR
        mode = "antigravity"
    else:
        raise ValueError(f"Unsupported zshs source: {source}")
    params = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "mode": mode,
        "root": root,
        "db": ZSHS_CATPAW_DB if source == "catpaw" else "",
    }
    if source == "antigravity":
        script = "PARAMS = " + repr(params) + chr(10) + ZSHS_ANTIGRAVITY_READER
        output = zshs_wsl_python(script, timeout=timeout, attempts=attempts)
    else:
        script = "PARAMS = " + repr(params) + chr(10) + ZSHS_FILTER_READER
        output = zshs_python(script, timeout=timeout, attempts=attempts)
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    header = next((line for line in lines if line.startswith("KEPT ")), "")
    # Join non-header lines: a console may wrap a multi-megabyte base64 stream.
    payload_line = "".join(line for line in lines if not line.startswith("KEPT "))
    counts = re.fullmatch(r"KEPT (\d+) (\d+)", header)
    if counts is None or (not payload_line and counts.groups() != ("0", "0")):
        raise ZshsImportUnavailable("zshs filter returned an incomplete response")
    try:
        payload = base64.b64decode(payload_line, validate=True)
    except ValueError as exc:
        raise ZshsImportUnavailable(f"unreadable filtered payload from zshs: {exc}") from exc
    members = zshs_visible_archive(payload, source) if payload else {}
    if archive_path is not None:
        if not write_zshs_file(archive_path, zshs_pack_visible(members)):
            members = zshs_visible_archive(archive_path.read_bytes(), source)
    files = zshs_write_members(members, destination)
    records = sum(data.count(b"\n") for data in members.values())
    return {
        "status": "pulled" if records else "empty",
        "files": len(files),
        "records": records,
        "archive": str(archive_path) if archive_path is not None else "",
    }


def zshs_unreachable_cooldown() -> int:
    """Seconds left in the post-failure cooldown, or 0 when a retry is due."""
    try:
        age = time.time() - ZSHS_UNREACHABLE_MARKER.stat().st_mtime
    except OSError:
        return 0
    return max(0, int(ZSHS_UNREACHABLE_COOLDOWN - age))


def zshs_mark_unreachable() -> None:
    try:
        ZSHS_UNREACHABLE_MARKER.parent.mkdir(parents=True, exist_ok=True)
        ZSHS_UNREACHABLE_MARKER.write_text(
            datetime.now().astimezone().isoformat(timespec="seconds") + "\n",
            encoding="utf-8",
        )
    except OSError:
        # A read-only or sandboxed cache only costs the cooldown, not the run.
        pass


def zshs_clear_unreachable() -> None:
    try:
        ZSHS_UNREACHABLE_MARKER.unlink()
    except FileNotFoundError:
        pass


def zshs_sync_day(
    target: date,
    *,
    respect_cooldown: bool = True,
) -> Dict[str, object]:
    """Fetch all optional sources within one shared daily SSH budget."""
    if respect_cooldown:
        remaining = zshs_unreachable_cooldown()
        if remaining:
            raise ZshsImportUnavailable(
                f"zshs was unreachable recently; next retry in {remaining}s"
            )
    deadline = time.monotonic() + ZSHS_DAILY_TIMEOUT
    sources = ("codex", "claude-code", "catpaw", "antigravity")

    def pull(source: str) -> Dict[str, object]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ZshsImportUnavailable(f"daily pull timed out after {ZSHS_DAILY_TIMEOUT}s")
        end = target + timedelta(days=1) if source == "codex" else target
        try:
            return zshs_extract_range(target, end, source, timeout=remaining)
        except ZshsImportUnavailable as exc:
            raise ZshsImportUnavailable(f"{source}: {exc}") from exc

    try:
        # Each pull uses its own cache directory. Running them together keeps
        # the daily deadline independent of the number of installed clients.
        with ThreadPoolExecutor(max_workers=len(sources)) as pool:
            codex, claude, catpaw, antigravity = pool.map(pull, sources)
        if time.monotonic() >= deadline:
            raise ZshsImportUnavailable(f"daily pull timed out after {ZSHS_DAILY_TIMEOUT}s")
    except (ZshsImportUnavailable, OSError) as exc:
        zshs_mark_unreachable()
        if isinstance(exc, ZshsImportUnavailable):
            raise
        raise ZshsImportUnavailable(f"zshs cache unavailable: {exc}") from exc
    zshs_clear_unreachable()
    pulled = bool(
        codex["records"] or claude["records"] or catpaw["records"] or antigravity["records"]
    )
    return {
        "status": "pulled" if pulled else "empty",
        "codex_files": codex["files"],
        "claude_files": claude["files"],
        "catpaw_files": catpaw["files"],
        "antigravity_files": antigravity["files"],
        "codex_records": codex["records"],
        "claude_records": claude["records"],
        "catpaw_records": catpaw["records"],
        "antigravity_records": antigravity["records"],
    }


def zshs_zstd_decompress(data: bytes, label: str) -> bytes:
    try:
        return openclaw_zstd_decompress(data)
    except OpenClawImportUnavailable as exc:
        raise ZshsImportUnavailable(f"cannot decompress {label}: {exc}") from exc


def zshs_codex_session_files_for_date(d: date, cache: Optional[Path] = None) -> List[Path]:
    day_dir = (cache or ZSHS_CODEX_CACHE_DIR) / d.strftime("%Y") / d.strftime("%m") / d.strftime("%d")
    if not day_dir.is_dir():
        return []
    files: List[Path] = []
    for path in sorted(day_dir.iterdir()):
        if path.name.startswith("._") or not path.is_file():
            continue
        if path.name.endswith(".jsonl"):
            files.append(path)
            continue
        if not path.name.endswith(".jsonl.zst"):
            continue
        plain = path.with_suffix("")
        try:
            if not plain.exists() or plain.stat().st_mtime < path.stat().st_mtime:
                data = zshs_zstd_decompress(path.read_bytes(), path.name)
                write_zshs_file(plain, zshs_visible_jsonl(data, "codex"), replace=True)
        except (OSError, ZshsImportUnavailable) as exc:
            print(f"  warning: skipped {path.name}: {exc}", file=sys.stderr)
            continue
        files.append(plain)
    return files


def zshs_codex_session_files_for_date_range(d: date, cache: Optional[Path] = None) -> List[Path]:
    seen: set = set()
    result: List[Path] = []
    for offset in (-1, 0, 1):
        for path in zshs_codex_session_files_for_date(d + timedelta(days=offset), cache):
            if path not in seen:
                seen.add(path)
                result.append(path)
    return result


def zshs_claude_session_files(cache: Optional[Path] = None) -> List[Path]:
    root = cache or ZSHS_CLAUDE_CACHE_DIR
    if not root.is_dir():
        return []
    return sorted(
        path for path in root.rglob("*.jsonl")
        if not path.name.startswith("._")
    )


def export_zshs_codex_day_transcript(d: date, cache: Optional[Path] = None) -> str:
    blocks: List[str] = []
    for session_file in zshs_codex_session_files_for_date_range(d, cache):
        if not codex_session_is_primary_thread(session_file):
            continue
        transcript = export_codex_transcript(session_file, target_date=d).strip()
        if transcript:
            blocks.append(
                f"### zshs Codex Thread {codex_thread_label(session_file)}\n\n{transcript}"
            )
    return "\n\n".join(blocks).rstrip() + ("\n" if blocks else "")


def export_zshs_claude_code_day_transcript(d: date, cache: Optional[Path] = None) -> Tuple[str, int, int]:
    if not zshs_claude_session_files(cache):
        return "", 0, 0
    text, messages, sessions = export_claude_code_day_transcript(
        d,
        projects_dir=cache or ZSHS_CLAUDE_CACHE_DIR,
        renderer_history_path=ZSHS_CACHE_DIR / "no-renderer-history.json",
        recursive=True,
    )
    text = re.sub(r"(?m)^### Claude Code Session ", "### zshs Claude Code Session ", text)
    return text, messages, sessions


def export_zshs_antigravity_day_transcript(
    d: date, cache: Optional[Path] = None
) -> Tuple[str, int, int]:
    root = cache or ZSHS_ANTIGRAVITY_CACHE_DIR
    brain_dir = root / "brain"
    if not brain_dir.is_dir():
        return "", 0, 0
    summaries_db = root / "conversation_summaries.db"
    text, messages, sessions = export_antigravity_day_transcript(
        d,
        brain_dir=brain_dir,
        summaries_db=summaries_db if summaries_db.is_file() else None,
    )
    text = re.sub(r"(?m)^### Antigravity Session ", "### zshs Antigravity Session ", text)
    return text, messages, sessions


def zshs_antigravity_day_source_records(
    d: date, cache: Optional[Path] = None
) -> List[SourceRecord]:
    root = cache or ZSHS_ANTIGRAVITY_CACHE_DIR
    brain_dir = root / "brain"
    if not brain_dir.is_dir():
        return []
    summaries_db = root / "conversation_summaries.db"
    return antigravity_day_source_records(
        d,
        brain_dir=brain_dir,
        summaries_db=summaries_db if summaries_db.is_file() else None,
    )


def zshs_codex_day_source_records(d: date) -> List[SourceRecord]:
    records: List[SourceRecord] = []
    for session_file in zshs_codex_session_files_for_date_range(d):
        thread = codex_thread_label(session_file)
        for raw in read_text(session_file).splitlines():
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            payload = record.get("payload")
            ts = str(record.get("timestamp") or "")
            if (
                record.get("type") != "response_item"
                or not isinstance(payload, dict)
                or payload.get("type") != "message"
                or payload.get("role") not in {"user", "assistant"}
                or timestamp_to_local_date(ts) != d
            ):
                continue
            content = payload.get("content")
            text = "\n".join(
                part["text"]
                for part in (content if isinstance(content, list) else [])
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            )
            reply = summarize_codex_question_reply(text)
            records.append((
                thread,
                format_chat_timestamp(ts),
                payload["role"],
                trace_match_text(text, reply if reply != text else None),
            ))
    return records


def zshs_claude_code_day_source_records(d: date) -> List[SourceRecord]:
    records: List[SourceRecord] = []
    for jsonl_path in zshs_claude_session_files():
        for raw in read_text(jsonl_path).splitlines():
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            role = record.get("type")
            message = record.get("message")
            ts = str(record.get("timestamp") or "")
            if role not in {"user", "assistant"} or not isinstance(message, dict) or timestamp_to_local_date(ts) != d:
                continue
            content = message.get("content")
            texts = [content] if isinstance(content, str) else [
                part.get("text")
                for part in (content if isinstance(content, list) else [])
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            records.append((jsonl_path.stem, format_chat_timestamp(ts), role, trace_match_text(*texts)))
    return records




ZSHS_CATPAW_INJECTED_RE = re.compile(
    r"<(?:expert_instructions|sandbox_context|environment_context|user_instructions)"
    r"\b[^>]*>.*?</(?:expert_instructions|sandbox_context|environment_context|user_instructions)>",
    re.DOTALL,
)


def clean_catpaw_text(text: str) -> str:
    return ZSHS_CATPAW_INJECTED_RE.sub("", text).strip()


def zshs_catpaw_session_files(cache: Optional[Path] = None) -> List[Path]:
    root = cache or ZSHS_CATPAW_CACHE_DIR
    if not root.is_dir():
        return []
    return sorted(root.glob("*.jsonl"))


def zshs_catpaw_day_messages(d: date, cache: Optional[Path] = None) -> List[dict]:
    rows: List[dict] = []
    for path in zshs_catpaw_session_files(cache):
        for line in read_text(path).splitlines():
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = str(record.get("ts") or "")
            if not ts or timestamp_to_local_date(ts) != d:
                continue
            text = clean_catpaw_text(str(record.get("text") or ""))
            if not text:
                continue
            rows.append({
                "session": str(record.get("session") or path.stem),
                "title": str(record.get("title") or ""),
                "ts": ts,
                "role": str(record.get("role") or ""),
                "text": text,
            })
    return sorted(rows, key=lambda row: row["ts"])


def export_zshs_catpaw_day_transcript(d: date, cache: Optional[Path] = None) -> Tuple[str, int, int]:
    groups: Dict[str, dict] = {}
    for row in zshs_catpaw_day_messages(d, cache):
        group = groups.setdefault(row["session"], {"title": row["title"], "rows": []})
        group["rows"].append(row)
    blocks: List[str] = []
    for session, group in sorted(groups.items(), key=lambda item: item[1]["rows"][0]["ts"]):
        lines = [
            f"[{format_chat_timestamp(row['ts'])}] "
            f"{'Henry' if row['role'] == 'user' else 'CatPaw'}: {row['text']}"
            for row in group["rows"]
        ]
        heading = f"### zshs CatPaw Session {session}"
        title = re.sub(r"\s+", " ", group["title"]).strip()
        if title:
            heading += f" - {title}"
        blocks.append(heading + chr(10) + chr(10) + (chr(10) * 2).join(lines))
    messages = sum(len(group["rows"]) for group in groups.values())
    return (
        (chr(10) * 2).join(blocks).rstrip() + (chr(10) if blocks else ""),
        messages,
        len(groups),
    )


def zshs_catpaw_day_source_records(d: date) -> List[SourceRecord]:
    return [
        (
            row["session"],
            format_chat_timestamp(row["ts"]),
            row["role"],
            trace_match_text(row["text"]),
        )
        for row in zshs_catpaw_day_messages(d)
    ]


def zshs_inventory() -> Dict[str, object]:
    """Read-only map of the agent app data on zshs.

    Used to decide how to read a new app before writing an adapter: the paths,
    file counts, newest timestamps and top-level names are enough to tell a
    SQLite store from a JSONL tree. It reads no message text.
    """
    candidates = [
        ("codex", "$env:USERPROFILE", ".codex/sessions"),
        ("claude-code", "$env:USERPROFILE", ".claude/projects"),
        ("workbuddy", "$env:USERPROFILE", ".workbuddy"),
        ("workbuddy-roaming", "$env:APPDATA", "WorkBuddy"),
        ("workbuddy-local", "$env:LOCALAPPDATA", "WorkBuddy"),
        ("catpaw", "$env:APPDATA", "catpaw-moon"),
        ("catpaw-local", "$env:LOCALAPPDATA", "catpaw-moon"),
        ("catpaw-programs", "$env:LOCALAPPDATA", "Programs/CatPawAI"),
        ("openai", "$env:APPDATA", "OpenAI"),
    ]
    entries = ",".join(
        "@{name='%s'; root=%s; rel='%s'}" % (name, root, relative)
        for name, root, relative in candidates
    )
    script = (
        "$out=@();"
        f"$candidates=@({entries});"
        "foreach ($c in $candidates) {"
        "  $p=Join-Path $c.root $c.rel;"
        "  $item=[ordered]@{name=$c.name; path=$p; exists=(Test-Path -LiteralPath $p)};"
        "  if ($item.exists) {"
        "    $files=@(Get-ChildItem -LiteralPath $p -Recurse -File -ErrorAction SilentlyContinue | Select-Object -First 3000);"
        "    $item.files=$files.Count;"
        "    $item.bytes=($files | Measure-Object Length -Sum).Sum;"
        "    $newest=$files | Sort-Object LastWriteTime -Descending | Select-Object -First 1;"
        "    if ($newest) { $item.newest=$newest.LastWriteTime.ToString('s') } else { $item.newest='' };"
        "    $item.extensions=@($files | Group-Object Extension | Sort-Object Count -Descending | Select-Object -First 6 | ForEach-Object { $_.Name + ':' + $_.Count });"
        "    $item.children=@(Get-ChildItem -LiteralPath $p -ErrorAction SilentlyContinue | Select-Object -First 25 | ForEach-Object { $_.Name });"
        "  }"
        "  $out += $item;"
        "}"
        "$out | ConvertTo-Json -Depth 6 -Compress"
    )
    raw = zshs_powershell(script, timeout=120, attempts=1).strip().lstrip("\ufeff")
    if not raw:
        raise ZshsImportUnavailable("zshs inventory returned no output")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ZshsImportUnavailable(f"unreadable zshs inventory: {exc}") from exc
    return {"host": ZSHS_SSH_HOST, "entries": parsed if isinstance(parsed, list) else [parsed]}


def cmd_zshs_inventory(args: argparse.Namespace) -> None:
    try:
        result = zshs_inventory()
    except ZshsImportUnavailable as exc:
        raise SystemExit(f"zshs inventory failed: {exc}") from exc
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    print(f"zshs inventory: {result['host']}")
    for entry in result["entries"]:
        state = "ok" if entry.get("exists") else "missing"
        print(f"  {entry.get('name')}: {state}  {entry.get('path')}")
        if not entry.get("exists"):
            continue
        size = entry.get("bytes") or 0
        print(
            f"    files {entry.get('files', 0)}, {size / (1024 * 1024):.1f} MiB, "
            f"newest {entry.get('newest') or '-'}"
        )
        extensions = entry.get("extensions") or []
        if extensions:
            print("    extensions: " + ", ".join(extensions))
        children = entry.get("children") or []
        if children:
            print("    children: " + ", ".join(children))


def zshs_corpus_dir(start: date, end: date) -> Path:
    return AI_CONVERSATIONS_DIR / f"zshs-internship-{start.isoformat()}-to-{end.isoformat()}"


def zshs_codex_days_in_range(start: date, end: date, days: List[str]) -> List[str]:
    selected: List[str] = []
    for relative in days:
        try:
            day = date.fromisoformat(relative.replace("/", "-"))
        except ValueError:
            continue
        if start <= day <= end:
            selected.append(relative)
    return selected


def zshs_trace_counts(text: str) -> Tuple[int, int]:
    sessions = len(re.findall(r"(?m)^### ", text))
    messages = len(re.findall(r"(?m)^\[\d{1,2}/\d{1,2}/\d{2} ", text))
    return sessions, messages


ZSHS_ARCHIVES = {
    "codex": "codex-filtered.tar.gz",
    "claude-code": "claude-code-filtered.tar.gz",
    "catpaw": "catpaw-filtered.tar.gz",
}


def zshs_file_inventory(source: str, members: Dict[str, bytes]) -> List[dict]:
    return [
        {"source": f"zshs-{source}", "path": name, "bytes": len(data),
         "sha256": hashlib.sha256(data).hexdigest()}
        for name, data in sorted(members.items())
    ]


def backfill_zshs(
    start: date,
    end: date,
    *,
    dry_run: bool = False,
) -> Dict[str, object]:
    """Import the visible zshs records in a date range into one corpus.

    The host filters its own rollout files (Codex .jsonl and .jsonl.zst,
    Claude Code .jsonl) down to session metadata and visible user/assistant
    records, then sends one gzipped tar per source. The full raw tree is
    hundreds of MB, and the office link made a raw copy an hours-long
    transfer; the filtered originals re-render identically and stay under
    visible/. The full raw remains on zshs at the paths recorded in the
    manifest. Per-day traces go to their normal files. Diaries are never
    touched: this adds source evidence, it does not rewrite the journal.
    """
    if end < start:
        raise ValueError("--until must not be before --since")
    corpus = zshs_corpus_dir(start, end)
    visible = corpus / "visible"
    print(f"zshs: extracting visible records from {start} to {end}")

    if dry_run:
        available_days = zshs_codex_days_in_range(start, end, zshs_list_codex_days())
        claude_files = zshs_list_claude_files(start - timedelta(days=1), end + timedelta(days=2))
        print(f"zshs: {len(available_days)} Codex day folder(s) between {start} and {end}")
        print(f"zshs: {len(claude_files)} Claude Code session file(s) touched in the range")
        print(f"would write: {corpus.relative_to(ROOT)}")
        return {
            "codex_days": len(available_days),
            "claude_files": len(claude_files),
            "corpus": str(corpus),
            "dry_run": True,
        }

    manifest_path = corpus / "manifest.json"
    if manifest_path.exists() and (corpus / "index.md").exists():
        manifest = json.loads(read_text(manifest_path))
        print(f"zshs: existing corpus preserved at {corpus.relative_to(ROOT)}")
        return {
            "corpus": str(corpus), "files": len(manifest["files"]),
            "bytes": sum(item["bytes"] for item in manifest["files"]),
            "days": manifest["days"], "traces": [],
            "codex": manifest["extraction"]["codex"],
            "claude": manifest["extraction"]["claude-code"],
            "catpaw": manifest["extraction"]["catpaw"],
        }
    with tempfile.TemporaryDirectory(prefix="life-zshs-backfill-") as temp:
        return build_zshs_corpus(start, end, corpus, Path(temp))


def build_zshs_corpus(start: date, end: date, corpus: Path, cache: Path) -> Dict[str, object]:
    """Resume incomplete backfills without sharing the live refresh cache."""
    visible = corpus / "visible"
    nl = "\n"
    results: Dict[str, dict] = {}
    files: List[dict] = []
    for source, archive_name in ZSHS_ARCHIVES.items():
        archive = visible / archive_name
        destination = cache / source
        if archive.exists():
            payload = archive.read_bytes()
            members = zshs_visible_archive(payload, source)
            if members != zshs_tar_members(gzip.decompress(payload)):
                raise ZshsImportUnavailable(f"existing archive needs visible-only cleanup: {archive_name}")
            zshs_write_members(members, destination)
            results[source] = {
                "status": "reused",
                "files": len(members),
                "records": sum(data.count(b"\n") for data in members.values()),
                "archive": str(archive),
            }
            print(f"zshs: reused {archive_name}")
        else:
            results[source] = zshs_extract_range(
                start, end, source, timeout=3600, archive_path=archive, destination=destination,
            )
            members = {
                path.relative_to(destination).as_posix(): path.read_bytes()
                for path in destination.rglob("*.jsonl")
            }
        files.extend(zshs_file_inventory(source, members))
    codex_result = results["codex"]
    claude_result = results["claude-code"]
    catpaw_result = results["catpaw"]
    print(
        f"zshs: codex {codex_result['files']} file(s) / {codex_result['records']} record(s); "
        f"claude {claude_result['files']} file(s) / {claude_result['records']} record(s); "
        f"catpaw {catpaw_result['files']} file(s) / {catpaw_result['records']} record(s)"
    )

    total_bytes = sum(item["bytes"] for item in files)
    print(f"zshs: visible {len(files)} file(s), {total_bytes / (1024 * 1024):.1f} MiB")

    written_traces: List[str] = []
    rows = [
        "| Date | Codex threads | Codex messages | Claude Code sessions | "
        "Claude Code messages | CatPaw sessions | CatPaw messages | Traces |",
        "|---|---|---|---|---|---|---|---|",
    ]
    day_summaries: List[dict] = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        texts = (
            export_zshs_codex_day_transcript(day, cache / "codex"),
            export_zshs_claude_code_day_transcript(day, cache / "claude-code")[0],
            export_zshs_catpaw_day_transcript(day, cache / "catpaw")[0],
        )
        links: List[str] = []
        counts = []
        for spec, text in zip(ZSHS_SOURCE_SPECS, texts):
            path = ai_trace_path_for_date(day, spec.name)
            if path.exists():
                counts.append(zshs_trace_counts(read_text(path)))
                links.append(f"[[{path.stem}]]")
                continue
            counts.append(zshs_trace_counts(text))
            if not text:
                continue
            header = [
                "---",
                f"date: {day.isoformat()}",
                f"source: {spec.name}",
                *spec.frontmatter,
                "generated_by: scripts/copilot.py backfill-zshs",
                "---",
                "",
                f"# {day.isoformat()} {spec.trace_title}",
                "",
            ]
            if write_zshs_file(path, nl.join([*header, text]).encode("utf-8")):
                print(f"  wrote: {path.relative_to(ROOT)}")
                written_traces.append(path.name)
            links.append(f"[[{path.stem}]]")
        (codex_sessions, codex_messages), (claude_sessions, claude_messages), (catpaw_sessions, catpaw_messages) = counts
        if codex_sessions or claude_sessions or catpaw_sessions:
            rows.append(
                f"| {day} | {codex_sessions} | {codex_messages} | {claude_sessions} | "
                f"{claude_messages} | {catpaw_sessions} | {catpaw_messages} | "
                f"{' '.join(links) or '-'} |"
            )
        day_summaries.append({
            "date": day.isoformat(),
            "codex_threads": codex_sessions,
            "codex_messages": codex_messages,
            "claude_sessions": claude_sessions,
            "claude_messages": claude_messages,
            "catpaw_sessions": catpaw_sessions,
            "catpaw_messages": catpaw_messages,
            "traces": links,
        })

    manifest = {
        "version": 1,
        "visible_filter_version": 2,
        "host": ZSHS_SSH_HOST,
        "range": {"start": start.isoformat(), "end": end.isoformat()},
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "generator": "scripts/copilot.py backfill-zshs",
        "scope": "visible user/assistant records only; the full raw tree remains on zshs",
        "remote_raw": {
            "codex": ZSHS_CODEX_SESSIONS_DIR,
            "claude-code": ZSHS_CLAUDE_PROJECTS_DIR,
            "catpaw": ZSHS_CATPAW_DB,
        },
        "extraction": {
            "codex": codex_result,
            "claude-code": claude_result,
            "catpaw": catpaw_result,
        },
        "files": files,
        "days": day_summaries,
    }
    index = [
        f"# zshs internship agent records ({start} to {end})",
        "",
        "Read-only import from the internship Windows host. The host filtered its own",
        "Codex, Claude Code and CatPaw (Miaoshou) stores down to the visible",
        "user/assistant records; the filtered originals are under visible/ and each",
        "day's messages are in the normal per-day traces linked below. The full raw",
        "data stays on zshs at the paths in manifest.json; the diary is not modified.",
        "",
        f"- Host: {ZSHS_SSH_HOST}",
        f"- Visible files: {len(files)} ({total_bytes / (1024 * 1024):.1f} MiB)",
        f"- Days with records: {sum(1 for day in day_summaries if day['traces'])}",
        f"- Generated: {manifest['generated_at']}",
        "",
        *rows,
        "",
        "Full file inventory, hashes and the remote raw paths: manifest.json.",
        "",
    ]
    write_zshs_file(corpus / "index.md", nl.join(index).encode("utf-8"))
    write_zshs_file(
        corpus / "manifest.json",
        (json.dumps(manifest, ensure_ascii=False, indent=2) + nl).encode("utf-8"),
    )
    print(f"zshs: corpus {corpus.relative_to(ROOT)}")
    return {
        "corpus": str(corpus),
        "files": len(files),
        "bytes": total_bytes,
        "days": day_summaries,
        "traces": written_traces,
        "codex": codex_result,
        "claude": claude_result,
        "catpaw": catpaw_result,
    }


def cmd_backfill_zshs(args: argparse.Namespace) -> None:
    start = parse_date_str(args.since)
    end = parse_date_str(args.until) if args.until else date.today()
    try:
        result = backfill_zshs(start, end, dry_run=bool(args.dry_run))
    except ZshsImportUnavailable as exc:
        raise SystemExit(f"zshs backfill failed: {exc}") from exc
    if not result.get("dry_run"):
        print(
            f"zshs backfill done: {result['files']} visible file(s), "
            f"{len(result['traces'])} trace file(s) in {result['corpus']}"
        )

# ---------------------------------------------------------------------------
# Claude / ChatGPT web chats
# ---------------------------------------------------------------------------
class WebChatsUnavailable(RuntimeError):
    """The browser-backed web chat archive could not be refreshed.

    `result` carries the per-provider outcomes when the sync got that far, so
    callers can report the providers that did sync.
    """

    def __init__(self, message: str, result: Optional[dict] = None) -> None:
        super().__init__(message)
        self.result = result or {}


def web_chats_socket_path() -> Path:
    return WEB_CHATS_DIR / "host.sock"


def web_chats_host_request(payload: dict, timeout: float) -> dict:
    """Send one newline-delimited JSON command to the native host."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(timeout)
        client.connect(str(web_chats_socket_path()))
        client.sendall(json.dumps(payload).encode("utf-8") + b"\n")
        raw = b""
        while not raw.endswith(b"\n"):
            chunk = client.recv(65536)
            if not chunk:
                break
            raw += chunk
    if not raw.strip():
        raise WebChatsUnavailable(
            "web chat host closed the connection without a reply "
            "(the Chrome extension disconnected mid-request)"
        )
    response = json.loads(raw.decode("utf-8"))
    if not isinstance(response, dict):
        raise WebChatsUnavailable("web chat host returned a non-object reply")
    return response


def web_chats_host_alive() -> bool:
    try:
        return bool(web_chats_host_request({"cmd": "ping"}, timeout=5).get("ok"))
    except (OSError, ValueError, WebChatsUnavailable):
        return False


def wait_for_web_chats_host(timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if web_chats_host_alive():
            return True
        time.sleep(1)
    return web_chats_host_alive()


# Flags that mark a Chrome started by a tool (Playwright, Puppeteer, a headless
# run) rather than Henry's own browser. Such an instance uses its own profile
# and never loads the archiver extension, so it must not count as "running".
CHROME_AUTOMATION_FLAGS = (
    "--headless",
    "--remote-debugging-pipe",
    "--remote-debugging-port",
    "--user-data-dir",
    "--enable-automation",
)


def is_automation_chrome(command_line: str) -> bool:
    tokens = command_line.split()
    return any(token == flag or token.startswith(flag + "=") for token in tokens for flag in CHROME_AUTOMATION_FLAGS)


def user_chrome_pids() -> List[int]:
    """Main Chrome processes running Henry's own profile; automation instances are left out."""
    found = subprocess.run(["pgrep", "-x", WEB_CHATS_CHROME_APP], capture_output=True, text=True)
    pids: List[int] = []
    for token in found.stdout.split():
        if not token.isdigit():
            continue
        shown = subprocess.run(["ps", "-o", "command=", "-p", token], capture_output=True, text=True)
        if shown.returncode == 0 and shown.stdout.strip() and not is_automation_chrome(shown.stdout.strip()):
            pids.append(int(token))
    return pids


def chrome_is_running() -> bool:
    return bool(user_chrome_pids())


def quit_chrome() -> None:
    """Quit Henry's Chrome without touching automation instances.

    A by-name AppleScript quit can land on a headless Chrome that happens to be
    running, so the main processes are signalled directly; Chrome treats
    SIGTERM as a normal quit.
    """
    for pid in user_chrome_pids():
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


def connect_web_chats_host(connect_timeout: float = 60) -> bool:
    """Make sure the extension's native host is reachable.

    Launches Chrome in the background without a window when it is not running
    and returns True in that case, so the caller can quit it afterwards.
    """
    if web_chats_host_alive():
        return False
    if chrome_is_running():
        # The extension service worker may still be reconnecting.
        if wait_for_web_chats_host(15):
            return False
        raise WebChatsUnavailable(
            f"{WEB_CHATS_CHROME_APP} is running but the Life Copilot Web Chat Archiver "
            "extension is not connected; check that it is loaded and enabled "
            "(`python3 scripts/copilot.py install-web-chats` prints the steps)"
        )
    try:
        subprocess.run(
            [
                # -n: a headless Chrome may already be registered as the app,
                # and without it `open` would only activate that instance.
                "open", "-g", "-j", "-n", "-a", WEB_CHATS_CHROME_APP, "--args",
                "--no-startup-window", f"--profile-directory={WEB_CHATS_CHROME_PROFILE}",
            ],
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise WebChatsUnavailable(f"could not launch {WEB_CHATS_CHROME_APP}: {exc}") from exc
    if not wait_for_web_chats_host(connect_timeout):
        quit_chrome()
        raise WebChatsUnavailable(
            f"launched {WEB_CHATS_CHROME_APP} but the web chat extension did not connect "
            f"within {int(connect_timeout)}s; check that it is loaded and enabled"
        )
    return True


def wait_for_chrome_exit(timeout: float = 30) -> bool:
    deadline = time.monotonic() + timeout
    while chrome_is_running():
        if time.monotonic() >= deadline:
            return False
        time.sleep(1)
    return True


def reconnect_web_chats_host(launched: bool, connect_timeout: float = 60) -> bool:
    """Bring the native host back after it dropped during a sync.

    A Chrome launched for this sync is quit and launched again; Henry's own
    Chrome is only waited for. Returns whether Chrome is ours to quit.
    """
    if launched:
        quit_chrome()
        wait_for_chrome_exit()
    return connect_web_chats_host(connect_timeout) or launched


def sync_web_chats(
    providers: Optional[List[str]] = None,
    *,
    needed_since: Optional[datetime] = None,
    connect_timeout: float = 60,
    sync_timeout: float = 600,
) -> dict:
    """Refresh the local web chat archive through the Chrome extension.

    When Chrome is not running it is launched in the background without a
    window and quit again afterwards, so the diary flow never needs Henry to
    open the browser first. Login problems surface as WebChatsUnavailable.

    Each provider syncs in its own request, so one that fails, even by taking
    the extension down with it, does not keep the others from syncing: a
    dropped host is reconnected before the next provider. The error raised
    afterwards names every failed provider, and its `result` holds each
    provider's outcome plus the `failed` list.

    A rate-limited provider leaves its oldest changed conversations for the
    next sync. That only fails when one of them may hold messages at or after
    `needed_since`; without it, leftovers are reported as warnings.
    """
    wanted = providers or list(WEB_CHAT_SOURCES)
    launched = connect_web_chats_host(connect_timeout)
    outcomes: Dict[str, dict] = {}
    host_lost = False
    try:
        for provider in wanted:
            try:
                if host_lost and not web_chats_host_alive():
                    launched = reconnect_web_chats_host(launched, connect_timeout)
                host_lost = False
                response = web_chats_host_request(
                    {"cmd": "sync", "providers": [provider], "timeout": sync_timeout},
                    timeout=sync_timeout + 30,
                )
            except (OSError, ValueError, WebChatsUnavailable) as exc:
                host_lost = True
                outcomes[provider] = {"ok": False, "code": "host_error", "message": f"web chat sync failed: {exc}"}
                continue
            outcome = (response.get("providers") or {}).get(provider)
            if not isinstance(outcome, dict):
                # A host-side error (e.g. timeout) explains the missing result.
                outcome = {"ok": False, "code": "no_result", "message": response.get("error") or "no result"}
            outcomes[provider] = outcome
    finally:
        if launched:
            quit_chrome()

    failures: List[str] = []
    warnings: List[str] = []
    for provider in wanted:
        outcome = outcomes[provider]
        if not outcome.get("ok"):
            message = str(outcome.get("message") or outcome.get("code") or "failed")
            # Extension messages already start with the provider name.
            message = message.split(": ", 1)[1] if message.startswith(f"{provider}: ") else message
            hint = " (log in again in Chrome)" if outcome.get("code") == "auth_required" else ""
            failures.append(f"{provider}: {message}{hint}")
            continue
        if outcome.get("errors"):
            errors = outcome["errors"]
            failures.append(f"{provider}: {len(errors)} conversation(s) failed, e.g. {errors[0]}")
        pending = int(outcome.get("pending") or 0)
        if pending:
            newest = str(outcome.get("pending_newest_update_time") or "")
            try:
                newest_at: Optional[datetime] = datetime.fromisoformat(newest.replace("Z", "+00:00"))
            except ValueError:
                newest_at = None
            note = (
                f"{provider}: rate limited; {pending} older conversation(s) left for the next "
                f"sync (newest updated {newest or 'unknown'})"
            )
            if needed_since is not None and (newest_at is None or newest_at >= needed_since):
                failures.append(note + f", which may include {needed_since.date().isoformat()}; retry later")
            else:
                warnings.append(note)
    failed = [p for p in wanted if any(f.startswith(f"{p}: ") for f in failures)]
    result = {"ok": not failures, "providers": outcomes, "failed": failed, "warnings": warnings}
    if failures:
        raise WebChatsUnavailable("; ".join(failures), result)
    return result


def load_web_chats_index(store_dir: Path) -> dict:
    try:
        index = json.loads(read_text(store_dir / "index.json"))
    except (OSError, json.JSONDecodeError):
        return {}
    return index if isinstance(index, dict) else {}


def _message_chain(nodes: Dict[str, dict], leaf: object, parent_key: str) -> List[dict]:
    """Walk from the selected leaf to the root; edited-away branches drop out."""
    chain: List[dict] = []
    seen: set[str] = set()
    current = leaf
    while isinstance(current, str) and current in nodes and current not in seen:
        seen.add(current)
        chain.append(nodes[current])
        current = nodes[current].get(parent_key)
    chain.reverse()
    return chain


def claude_web_visible_messages(conversation: dict) -> List[Tuple[str, str, str]]:
    """Return (timestamp, role, text) for the visible Claude web branch.

    Keeps text blocks only: thinking, tool use and tool results are dropped;
    uploaded files become short placeholders.
    """
    messages = [m for m in conversation.get("chat_messages") or [] if isinstance(m, dict)]
    by_id = {m["uuid"]: m for m in messages if isinstance(m.get("uuid"), str)}
    chain = _message_chain(by_id, conversation.get("current_leaf_message_uuid"), "parent_message_uuid")
    if not chain:
        chain = sorted(messages, key=lambda m: m.get("index") or 0)
    visible: List[Tuple[str, str, str]] = []
    for message in chain:
        role = {"human": "user", "assistant": "assistant"}.get(message.get("sender"))
        ts = message.get("created_at")
        if role is None or not isinstance(ts, str):
            continue
        content = message.get("content")
        if isinstance(content, list) and content:
            parts = [
                block["text"].strip()
                for block in content
                if isinstance(block, dict)
                and block.get("type") == "text"
                and isinstance(block.get("text"), str)
                and block["text"].strip()
            ]
        else:
            legacy = message.get("text")
            parts = [legacy.strip()] if isinstance(legacy, str) and legacy.strip() else []
        if role == "user":
            for item in message.get("files") or []:
                if isinstance(item, dict) and item.get("file_name"):
                    kind = "Image" if item.get("file_kind") == "image" else "File"
                    parts.append(f"[{kind}: {item['file_name']}]")
            for item in message.get("attachments") or []:
                if isinstance(item, dict):
                    parts.append(f"[Attachment: {item.get('file_name') or 'untitled'}]")
        text = "\n\n".join(parts).strip()
        if text:
            visible.append((ts, role, text))
    return visible


def chatgpt_timestamp(value: object) -> Optional[str]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat()
    if isinstance(value, str) and timestamp_to_local_date(value):
        return value
    return None


def chatgpt_web_visible_messages(conversation: dict) -> List[Tuple[str, str, str]]:
    """Return (timestamp, role, text) for the visible ChatGPT branch.

    Drops system/tool messages, hidden context, thinking and reasoning recaps,
    tool calls (assistant messages addressed to a tool), and citation markers.
    Generated images, which arrive as tool messages, become image placeholders.
    """
    mapping = conversation.get("mapping")
    if not isinstance(mapping, dict):
        return []
    nodes = {key: node for key, node in mapping.items() if isinstance(node, dict)}
    last_ts = chatgpt_timestamp(conversation.get("create_time"))
    visible: List[Tuple[str, str, str]] = []
    for node in _message_chain(nodes, conversation.get("current_node"), "parent"):
        message = node.get("message")
        if not isinstance(message, dict):
            continue
        last_ts = chatgpt_timestamp(message.get("create_time")) or last_ts
        role = (message.get("author") or {}).get("role")
        metadata = message.get("metadata") or {}
        content = message.get("content") or {}
        if metadata.get("is_visually_hidden_from_conversation") or metadata.get("is_thinking_preamble_message"):
            continue
        # Generated images come back as tool messages but show as the reply.
        if role == "tool" and "image_gen_title" in metadata:
            title = str(metadata.get("image_gen_title") or "").strip()
            images = [
                f"[Image: {title}]" if title else "[Image]"
                for part in content.get("parts") or []
                if isinstance(part, dict) and part.get("content_type") == "image_asset_pointer"
            ]
            if images and last_ts:
                visible.append((last_ts, "assistant", "\n\n".join(images)))
            continue
        if role not in {"user", "assistant"}:
            continue
        if role == "assistant" and message.get("recipient") not in (None, "all"):
            continue
        if content.get("content_type") not in {"text", "multimodal_text"}:
            continue
        attachments = [a for a in metadata.get("attachments") or [] if isinstance(a, dict)]
        image_names = [
            str(a.get("name")) for a in attachments
            if str(a.get("mime_type") or "").startswith("image/") and a.get("name")
        ]
        parts: List[str] = []
        has_audio = False
        for part in content.get("parts") or []:
            if isinstance(part, str):
                text = CHATGPT_PRIVATE_MARKER_RE.sub("", CHATGPT_CITATION_RE.sub("", part)).strip()
                if text:
                    parts.append(text)
            elif isinstance(part, dict):
                part_type = part.get("content_type")
                if part_type == "audio_transcription" and str(part.get("text") or "").strip():
                    parts.append(str(part["text"]).strip())
                elif part_type == "image_asset_pointer":
                    parts.append(f"[Image: {image_names.pop(0)}]" if image_names else "[Image]")
                elif part_type in {"audio_asset_pointer", "real_time_user_audio_video_asset_pointer"}:
                    has_audio = True
        if has_audio and not parts:
            # A voice turn whose speech was never transcribed.
            parts.append("[Audio]")
        if role == "user":
            for attachment in attachments:
                if not str(attachment.get("mime_type") or "").startswith("image/"):
                    parts.append(f"[Attachment: {attachment.get('name') or 'untitled'}]")
        text = "\n\n".join(parts).strip()
        if text and last_ts:
            visible.append((last_ts, role, text))
    return visible


def deepseek_web_visible_messages(conversation: dict) -> List[Tuple[str, str, str]]:
    """Return (timestamp, role, text) for the visible DeepSeek branch.

    A message is a list of fragments. Henry's turn is REQUEST text plus FILE
    names; DeepSeek's is RESPONSE text, or a TEMPLATE_RESPONSE such as the
    "can't answer" notice shown in its place. Thinking, search and page-open
    steps, the stock AI-generated tip and citation markers are dropped.
    """
    messages = [m for m in conversation.get("chat_messages") or [] if isinstance(m, dict)]
    by_id = {str(m["message_id"]): m for m in messages if m.get("message_id") is not None}
    # Ids are integers; _message_chain walks string keys.
    nodes = {
        key: {**m, "_parent": None if m.get("parent_id") is None else str(m["parent_id"])}
        for key, m in by_id.items()
    }
    current = (conversation.get("chat_session") or {}).get("current_message_id")
    chain = _message_chain(nodes, None if current is None else str(current), "_parent")
    if not chain:
        chain = sorted(nodes.values(), key=lambda m: m.get("inserted_at") or 0)
    visible: List[Tuple[str, str, str]] = []
    for message in chain:
        role = {"USER": "user", "ASSISTANT": "assistant"}.get(message.get("role"))
        ts = chatgpt_timestamp(message.get("inserted_at"))
        if role is None or ts is None:
            continue
        wanted = {"REQUEST"} if role == "user" else {"RESPONSE", "TEMPLATE_RESPONSE"}
        parts: List[str] = []
        for fragment in message.get("fragments") or []:
            if not isinstance(fragment, dict):
                continue
            kind = fragment.get("type")
            if kind in wanted and isinstance(fragment.get("content"), str):
                text = DEEPSEEK_CITATION_RE.sub("", fragment["content"]).strip()
                if text:
                    parts.append(text)
            elif kind == "FILE" and role == "user":
                for item in fragment.get("files") or []:
                    if isinstance(item, dict) and item.get("file_name"):
                        name = str(item["file_name"])
                        label = "Image" if name.lower().endswith(DEEPSEEK_IMAGE_SUFFIXES) else "File"
                        parts.append(f"[{label}: {name}]")
        text = "\n\n".join(parts).strip()
        if text:
            visible.append((ts, role, text))
    return visible


def gemini_timestamp(value: object, depth: int = 0) -> Optional[str]:
    """Convert a Gemini [seconds, nanos] pair or ISO timestamp into UTC ISO-8601."""
    if isinstance(value, str):
        return chatgpt_timestamp(value)
    if depth > 4 or not isinstance(value, list):
        return None
    if (
        len(value) == 2
        and isinstance(value[0], int) and not isinstance(value[0], bool)
        and isinstance(value[1], int) and not isinstance(value[1], bool)
        and 1_500_000_000 <= value[0] <= 4_000_000_000
        and 0 <= value[1] < 1_000_000_000
    ):
        epoch = value[0] + value[1] / 1_000_000_000
        return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()
    for child in value:
        if isinstance(child, list):
            found = gemini_timestamp(child, depth + 1)
            if found:
                return found
    return None


def _gemini_prompt_text(prompt_block: object) -> str:
    if isinstance(prompt_block, str):
        return prompt_block.strip()
    if not isinstance(prompt_block, list):
        return ""
    texts: List[str] = []
    # Prompt parts live at prompt_block[0] (list of text fragments).
    items = prompt_block[0] if prompt_block else []
    if isinstance(items, str) and items.strip():
        texts.append(items.strip())
    elif isinstance(items, list):
        for part in items:
            if isinstance(part, str) and part.strip():
                texts.append(part.strip())
            elif isinstance(part, list):
                for sub in part:
                    if isinstance(sub, str) and sub.strip():
                        texts.append(sub.strip())
                        break
    return "\n\n".join(texts).strip()


def _gemini_candidates_text(response_block: object) -> Tuple[str, List[str]]:
    if not isinstance(response_block, list) or not response_block:
        return "", []
    candidates = response_block[0] if isinstance(response_block[0], list) else []
    chosen_id = ""
    for idx in (3, 2, 1):
        if idx < len(response_block) and isinstance(response_block[idx], str) and response_block[idx].startswith("rc_"):
            chosen_id = response_block[idx]
            break
    chosen_text = ""
    all_texts: List[str] = []
    for cand in candidates:
        if not isinstance(cand, list) or len(cand) < 2:
            continue
        cid = cand[0] if isinstance(cand[0], str) else ""
        parts = cand[1]
        cand_text = ""
        if isinstance(parts, str):
            cand_text = parts.strip()
        elif isinstance(parts, list):
            cand_text = "\n\n".join(p.strip() for p in parts if isinstance(p, str) and p.strip())
        if not cand_text:
            continue
        all_texts.append(cand_text)
        if not chosen_text or (chosen_id and cid == chosen_id):
            chosen_text = cand_text
    return chosen_text, all_texts


def gemini_web_turn_entries(conversation: dict) -> List[Tuple[str, str, str, List[str]]]:
    """Extract chronological (ts, role, chosen_text, all_texts) for a Gemini conversation."""
    fallback_ts = (
        gemini_timestamp(conversation.get("update_time"))
        or gemini_timestamp(conversation.get("list_item"))
    )
    raw_messages = conversation.get("messages")
    if isinstance(raw_messages, list):
        items: List[Tuple[datetime, str, str, str, List[str]]] = []
        for msg in raw_messages:
            if not isinstance(msg, dict):
                continue
            role = {"user": "user", "assistant": "assistant", "model": "assistant"}.get(
                str(msg.get("role") or "").lower()
            )
            ts = gemini_timestamp(msg.get("timestamp") or msg.get("created_at")) or fallback_ts
            text = str(msg.get("text") if msg.get("text") is not None else msg.get("content") or "").strip()
            if role and ts and text:
                dt_val = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                items.append((dt_val, ts, role, text, [text]))
        items.sort(key=lambda entry: entry[0])
        return [(ts, role, chosen, all_texts) for _, ts, role, chosen, all_texts in items]

    raw_turns: List[list] = []
    pages = conversation.get("pages")
    if isinstance(pages, list):
        for page in pages:
            if isinstance(page, list) and page and isinstance(page[0], list):
                raw_turns.extend(t for t in page[0] if isinstance(t, list))
    elif isinstance(conversation.get("turns"), list):
        raw_turns.extend(t for t in conversation["turns"] if isinstance(t, list))

    parsed_turns: List[Tuple[datetime, str, str, str, List[str]]] = []
    for turn in raw_turns:
        ts = None
        for idx in (4, 5, 1):
            if idx < len(turn):
                ts = gemini_timestamp(turn[idx])
                if ts:
                    break
        if not ts:
            ts = gemini_timestamp(turn) or fallback_ts
        if not ts:
            continue
        dt_val = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        user_text = _gemini_prompt_text(turn[2] if len(turn) > 2 else None)
        chosen_resp, all_resp = _gemini_candidates_text(turn[3] if len(turn) > 3 else None)
        parsed_turns.append((dt_val, ts, user_text, chosen_resp, all_resp))

    if len(parsed_turns) >= 2 and parsed_turns[0][0] > parsed_turns[-1][0]:
        parsed_turns.reverse()
    parsed_turns.sort(key=lambda entry: entry[0])

    entries: List[Tuple[str, str, str, List[str]]] = []
    for _, ts, user_text, chosen_resp, all_resp in parsed_turns:
        if user_text:
            entries.append((ts, "user", user_text, [user_text]))
        if chosen_resp or all_resp:
            entries.append((ts, "assistant", chosen_resp or all_resp[0], all_resp))
    return entries


def gemini_web_visible_messages(conversation: dict) -> List[Tuple[str, str, str]]:
    """Return (timestamp, role, text) for the visible Gemini web branch."""
    return [
        (ts, role, chosen)
        for ts, role, chosen, _ in gemini_web_turn_entries(conversation)
        if chosen
    ]


WEB_CHAT_EXTRACTORS: Dict[str, Callable[[dict], List[Tuple[str, str, str]]]] = {
    "claude": claude_web_visible_messages,
    "chatgpt": chatgpt_web_visible_messages,
    "deepseek": deepseek_web_visible_messages,
    "gemini": gemini_web_visible_messages,
}


def web_chat_conversation_title(provider: str, conversation: dict) -> str:
    if provider == "claude":
        return str(conversation.get("name") or "")
    if provider == "deepseek":
        return str((conversation.get("chat_session") or {}).get("title") or "")
    return str(conversation.get("title") or "")


def web_chat_conversation_url(provider: str, conv_id: str) -> str:
    return {
        "claude": f"https://claude.ai/chat/{conv_id}",
        "chatgpt": f"https://chatgpt.com/c/{conv_id}",
        "deepseek": f"https://chat.deepseek.com/a/chat/s/{conv_id}",
        "gemini": f"https://gemini.google.com/app/{conv_id}",
    }[provider]


def merge_consecutive_web_messages(messages: List[Tuple[str, str, str]]) -> List[Tuple[str, str, str]]:
    """Join split assistant turns (e.g. text around a tool call) into one line."""
    merged: List[Tuple[str, str, str]] = []
    for ts, role, text in messages:
        if merged and merged[-1][1] == role:
            merged[-1] = (merged[-1][0], role, merged[-1][2] + "\n\n" + text)
        else:
            merged.append((ts, role, text))
    return merged


def web_chat_tag_label(tags: List[str]) -> str:
    labels: List[str] = []
    for tag in sorted(set(tags)):
        if tag in WEB_CHAT_TAG_LABELS:
            labels.append(WEB_CHAT_TAG_LABELS[tag])
        elif tag.startswith("project:"):
            labels.append("Project: " + tag.split(":", 1)[1])
    return " ".join(f"[{label}]" for label in labels)


def export_web_chat_day_transcript(
    provider: str,
    d: date,
    store_dir: Optional[Path] = None,
    user_name: str = "Henry",
) -> Tuple[str, int, int]:
    """Build one day's visible transcript for a web chat provider.

    Messages are assigned to days by their own timestamps, so a conversation
    that spans midnight appears in both days' traces.
    """
    if store_dir is None:
        store_dir = WEB_CHATS_DIR
    provider_dir = store_dir / provider
    if not provider_dir.is_dir():
        return "", 0, 0
    _, assistant_name, label, _ = WEB_CHAT_SOURCES[provider]
    listed = (
        load_web_chats_index(store_dir).get("providers", {}).get(provider, {}).get("listed", {})
    )
    extract = WEB_CHAT_EXTRACTORS[provider]
    blocks: List[Tuple[datetime, str]] = []
    total_messages = 0
    for path in sorted(provider_dir.glob("*.json")):
        try:
            record = json.loads(read_text(path))
        except (OSError, json.JSONDecodeError):
            continue
        conversation = record.get("conversation") if isinstance(record, dict) else None
        if not isinstance(conversation, dict):
            continue
        lines = [
            item for item in merge_consecutive_web_messages(extract(conversation))
            if timestamp_to_local_date(item[0]) == d
        ]
        if not lines:
            continue
        conv_id = str(record.get("id") or path.stem)
        listing = listed.get(conv_id) if isinstance(listed.get(conv_id), dict) else {}
        tags = [t for t in [*(record.get("tags") or []), *(listing.get("tags") or [])] if isinstance(t, str)]
        title = str(
            web_chat_conversation_title(provider, conversation)
            or record.get("title")
            or listing.get("title")
            or ""
        ).strip()
        heading = f"### {label} Conversation {conv_id}"
        tag_label = web_chat_tag_label(tags)
        if tag_label:
            heading += f" {tag_label}"
        if title:
            heading += f" - {title}"
        url = web_chat_conversation_url(provider, conv_id)
        rendered = [
            f"[{format_chat_timestamp(ts)}] {user_name if role == 'user' else assistant_name}: {text}"
            for ts, role, text in lines
        ]
        total_messages += len(rendered)
        first = datetime.fromisoformat(lines[0][0].replace("Z", "+00:00"))
        blocks.append((first, "\n\n".join([heading, f"Source: <{url}>", *rendered])))
    blocks.sort(key=lambda item: item[0])
    text_blocks = [block for _, block in blocks]
    return "\n\n".join(text_blocks).rstrip() + ("\n" if text_blocks else ""), total_messages, len(text_blocks)


def refresh_web_chats_for_writeback(target: date, allow_missing: bool) -> None:
    day_start = datetime(target.year, target.month, target.day).astimezone()
    failure: Optional[WebChatsUnavailable] = None
    try:
        result = sync_web_chats(needed_since=day_start)
    except WebChatsUnavailable as exc:
        failure, result = exc, exc.result
    for provider, outcome in (result.get("providers") or {}).items():
        if outcome.get("ok"):
            print(
                f"  web chats: {provider} listed {outcome.get('listed', 0)}, "
                f"fetched {outcome.get('fetched', 0)}"
            )
    for warning in result.get("warnings") or []:
        print(f"  note: {warning}")
    if failure is None:
        return
    # Without per-provider results the sync never reached the extension.
    failed = result.get("failed") or list(WEB_CHAT_SOURCES)
    optional_failed = [p for p in failed if p in OPTIONAL_WEB_CHAT_PROVIDERS]
    failed = [p for p in failed if p not in OPTIONAL_WEB_CHAT_PROVIDERS]
    for provider in optional_failed:
        print(
            f"  warning: {WEB_CHAT_SOURCES[provider][2]} sync failed; it is optional, so its "
            f"trace uses the last local archive ({failure})"
        )
    if not failed:
        return
    failed_labels = " and ".join(WEB_CHAT_SOURCES[p][2] for p in failed)
    synced_labels = " and ".join(
        WEB_CHAT_SOURCES[p][2] for p in result.get("providers") or {}
        if p not in failed and p not in optional_failed
    )
    synced_note = f"; {synced_labels} synced to the local archive" if synced_labels else ""
    if not allow_missing:
        raise WebChatsUnavailable(
            f"{failed_labels} sync failed{synced_note}. ChatGPT web chats are "
            "required for AI-day writeback; no partial writeback was performed. Fix the "
            "browser sync (log in again in Chrome if asked), or explicitly pass "
            "--allow-missing-web-chats if the incomplete archive is intentional. "
            f"Cause: {failure}",
            result,
        ) from failure
    print(
        f"  warning: web chat sync failed for {failed_labels}; using the last local archive "
        f"for it because --allow-missing-web-chats was set ({failure})"
    )


def install_web_chats(python_executable: Optional[str] = None) -> dict:
    """Copy the extension + native host out of iCloud and register the host.

    Chrome loads the extension and launches the host from a plain local
    directory, which avoids iCloud eviction and file-provider prompts.
    """
    python_executable = python_executable or sys.executable
    source_extension = WEB_CHATS_SOURCE_DIR / "extension"
    source_host = WEB_CHATS_SOURCE_DIR / "host" / "web_chat_host.py"
    if not (source_extension / "manifest.json").exists() or not source_host.exists():
        raise FileNotFoundError(f"Web chat archiver sources not found under {WEB_CHATS_SOURCE_DIR}")
    extension_dir = WEB_CHATS_INSTALL_DIR / "extension"
    host_dir = WEB_CHATS_INSTALL_DIR / "host"
    shutil.copytree(source_extension, extension_dir, dirs_exist_ok=True)
    host_dir.mkdir(parents=True, exist_ok=True)
    host_script = host_dir / "web_chat_host.py"
    shutil.copy2(source_host, host_script)
    launcher = host_dir / "run-host.sh"
    launcher.write_text(
        "\n".join([
            "#!/bin/sh",
            "# Generated by scripts/copilot.py install-web-chats; Chrome starts this host.",
            f"export LIFE_WEB_CHATS_DIR={shlex.quote(str(WEB_CHATS_DIR))}",
            f'exec {shlex.quote(python_executable)} {shlex.quote(str(host_script))} "$@"',
            "",
        ]),
        encoding="utf-8",
    )
    launcher.chmod(0o755)
    manifest_path = CHROME_NATIVE_MESSAGING_HOSTS_DIR / f"{WEB_CHATS_HOST_NAME}.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(
            {
                "name": WEB_CHATS_HOST_NAME,
                "description": "Life Copilot web chat archiver host",
                "path": str(launcher),
                "type": "stdio",
                "allowed_origins": [f"chrome-extension://{WEB_CHATS_EXTENSION_ID}/"],
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    WEB_CHATS_DIR.mkdir(parents=True, exist_ok=True)
    return {
        "extension_dir": str(extension_dir),
        "extension_version": json.loads(read_text(source_extension / "manifest.json"))["version"],
        "extension_id": WEB_CHATS_EXTENSION_ID,
        "native_host_manifest": str(manifest_path),
        "archive_dir": str(WEB_CHATS_DIR),
    }


def web_chats_extension_registered() -> bool:
    """Whether the Chrome profile already has the unpacked extension loaded."""
    prefs_path = CHROME_NATIVE_MESSAGING_HOSTS_DIR.parent / WEB_CHATS_CHROME_PROFILE / "Secure Preferences"
    try:
        prefs = json.loads(read_text(prefs_path))
    except (OSError, json.JSONDecodeError):
        return False
    return WEB_CHATS_EXTENSION_ID in prefs.get("extensions", {}).get("settings", {})


def reload_web_chats_extension(expected_version: str, timeout: float = 30) -> str:
    """Ask the loaded extension to reload and wait until the new code reports in.

    Returns 'not-loaded', 'reloaded', or 'stale'. Chrome keeps the registered
    worker script for an unpacked extension across restarts, even after its
    version changes, so copying files alone does not update it. Chrome is
    started in the background for this when needed and quit afterwards.
    """
    if not web_chats_host_alive() and not web_chats_extension_registered():
        return "not-loaded"
    try:
        launched = connect_web_chats_host()
    except WebChatsUnavailable:
        return "stale"
    try:
        web_chats_host_request({"cmd": "reload_extension"}, timeout=5)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(1)
            try:
                version = web_chats_host_request({"cmd": "ping"}, timeout=5).get("extension_version")
            except (OSError, ValueError, WebChatsUnavailable):
                continue
            if version == expected_version:
                return "reloaded"
        return "stale"
    except (OSError, ValueError, WebChatsUnavailable):
        return "stale"
    finally:
        if launched:
            quit_chrome()


def split_markdown_sections(text: str) -> List[Tuple[str, str]]:
    lines = text.splitlines()
    sections: List[Tuple[str, str]] = []
    heading = ""
    buf: List[str] = []
    for line in lines:
        if line.startswith("## "):
            if heading or buf:
                sections.append((heading, "\n".join(buf).strip()))
            heading = line[3:].strip()
            buf = []
        else:
            buf.append(line)
    if heading or buf:
        sections.append((heading, "\n".join(buf).strip()))
    return sections


def summarize_open_xp(max_items: int = 6) -> List[Tuple[str, str]]:
    if not ROADMAP_FILE.exists():
        return []
    out: List[Tuple[str, str]] = []
    for line in read_text(ROADMAP_FILE).splitlines():
        m = XP_OPEN_RE.match(line.strip())
        if m:
            out.append((m.group(1), m.group(2)))
            if len(out) >= max_items:
                break
    return out


def extract_quant_feedback(journal_text: str) -> Dict[str, str]:
    lines = journal_text.splitlines()
    start = end = None
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("## 📊 Legacy Quant Feedback") or stripped.startswith("## 📊 Quant Protocol Feedback"):
            start = i
        elif start is not None and i > start and stripped.startswith("## "):
            end = i
            break
    if start is None:
        return {}
    section = "\n".join(lines[start : end or len(lines)])

    def find(pattern: str) -> str:
        m = re.search(pattern, section, re.IGNORECASE)
        val = m.group(1).strip() if m else ""
        if "___%" in val or "High/Low" in val or "e.g." in val:
            return ""
        return val

    return {
        "morning_score": find(r"Morning Block:[ \t]*`?([^`\n]+)`?"),
        "afternoon_score": find(r"Afternoon Block:[ \t]*`?([^`\n]+)`?"),
        "evening_score": find(r"Evening Block:[ \t]*`?([^`\n]+)`?"),
        "roadblocks": find(r"\*{0,2}Roadblocks\*{0,2}:[ \t]*([^\n]*)"),
        "energy": find(r"\*{0,2}Energy Level \(AM/PM/Eve\)\*{0,2}:[ \t]*`?([^`\n]+)`?"),
        "tomorrow_request": find(r"\*{0,2}Request for Tomorrow\*{0,2}:[ \t]*([^\n]*)"),
    }


def has_filled_quant_feedback(journal_text: str) -> bool:
    # The section title alone is not enough. We only treat Legacy Quant Feedback
    # as "filled" when at least one Quant-specific execution field contains a real
    # value rather than template placeholders such as ___%, High/Low, or empty strings.
    # tomorrow_request alone does NOT qualify — it is a general life planning hint,
    # not evidence of Quant execution feedback. It can only contribute after at least
    # one execution field (morning/afternoon/evening scores, roadblocks, energy) passes.
    fb = extract_quant_feedback(journal_text)
    execution_fields = ["morning_score", "afternoon_score", "evening_score", "roadblocks", "energy"]
    has_execution = any(bool(fb.get(f, "").strip()) for f in execution_fields)
    if not has_execution:
        return False
    return True


# ---------------------------------------------------------------------------
# Quant state load/save
# ---------------------------------------------------------------------------
def load_quant_state() -> Dict[str, List[str] | str]:
    if not QUANT_STATE_FILE.exists():
        return {"last_updated": "", "current_focus": "", "schedule_hints": [], "pending_xp": [], "evidence_log": []}
    text = read_text(QUANT_STATE_FILE)

    def get_single(label: str) -> str:
        m = re.search(rf"- {re.escape(label)}:\s*(.+)", text)
        return m.group(1).strip() if m else ""

    def get_list(section: str) -> List[str]:
        m = re.search(rf"## {re.escape(section)}\n(.*?)(?:\n## |\Z)", text, re.DOTALL)
        if not m:
            return []
        return [ln[2:].strip() for ln in m.group(1).splitlines() if ln.strip().startswith("- ")]

    return {
        "last_updated": get_single("last_updated"),
        "current_focus": get_single("current_focus"),
        "schedule_hints": get_list("Schedule Hints"),
        "pending_xp": get_list("Pending XP"),
        "evidence_log": get_list("Evidence Log"),
    }


def save_quant_state(payload: Dict[str, List[str] | str]) -> None:
    lines = [
        "# Quant State", "",
        "## Metadata",
        f"- last_updated: {payload.get('last_updated', '')}",
        f"- current_focus: {payload.get('current_focus', '')}",
        "",
        "## Schedule Hints",
    ]
    for item in payload.get("schedule_hints", []) or ["(none)"]:
        lines.append(f"- {item}")
    lines += ["", "## Pending XP"]
    for item in payload.get("pending_xp", []) or ["(none)"]:
        lines.append(f"- {item}")
    lines += ["", "## Evidence Log"]
    for item in payload.get("evidence_log", []) or ["(none)"]:
        lines.append(f"- {item}")
    lines += [
        "", "## Source Policy",
        "- Primary: structured quant section in daily journal.",
        "- Secondary: direct chat updates only when explicitly confirmed.",
        "- Tertiary: objective outputs under quant/.", "",
    ]
    write_text(QUANT_STATE_FILE, "\n".join(lines))


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_sync_quant_state(args: argparse.Namespace) -> None:
    state = load_quant_state()
    today = parse_date_str(args.date)
    hints: List[str] = [h for h in state.get("schedule_hints", []) if h and h != "(none)"]  # type: ignore
    evidence: List[str] = [e for e in state.get("evidence_log", []) if e and e != "(none)"]  # type: ignore
    pending = [f"{xp}: {task}" for xp, task in summarize_open_xp(6)]
    focus_items = [xp for xp, _ in summarize_open_xp(3)]
    focus = ", ".join(focus_items) if focus_items else "no pending XP; refer to life-board.md"

    journal_path = journal_path_for_date(today)
    if journal_path.exists():
        journal_text = read_text(journal_path)
        fb = extract_quant_feedback(journal_text)
        has_feedback = has_filled_quant_feedback(journal_text)
        # Date-based sync is gated by filled journal feedback. Manual chat-note
        # overrides stay available because they are an explicit secondary source.
        if not has_feedback and not args.chat_note:
            print(f"[skip] Filled Legacy Quant Feedback not found in {journal_path}; quant state not updated.")
            return
        if has_feedback:
            if fb.get("tomorrow_request"):
                hints.insert(0, f"tomorrow_request={fb['tomorrow_request']}")
            if fb.get("roadblocks"):
                hints.insert(0, f"roadblocks={fb['roadblocks']}")
            scores = ", ".join(x for x in [fb.get("morning_score"), fb.get("afternoon_score"), fb.get("evening_score")] if x)
            evidence.insert(0, f"[{today}] journal={journal_path.relative_to(ROOT)} scores={scores or 'n/a'}")
    elif args.allow_missing_journal:
        if not args.chat_note:
            print(f"[skip] Journal not found for {today.isoformat()} and no chat note provided; quant state not updated.")
            return
        evidence.insert(0, f"[{today}] journal=missing (allowed)")
    else:
        raise FileNotFoundError(f"Journal not found: {journal_path}")

    if args.chat_note:
        hints.insert(0, f"chat_note={args.chat_note}")
        evidence.insert(0, f"[{today}] chat_note={args.chat_note}")

    # Dedup hints
    seen: set = set()
    dedup_hints = [h for h in hints if h and h not in seen and not seen.add(h)]  # type: ignore

    # Dedup evidence by date
    ev_by_date: dict[str, str] = {}
    ev_order: list[str] = []
    for e in evidence:
        m = re.match(r"\[(\d{4}-\d{2}-\d{2})\]", e)
        key = m.group(1) if m else e
        if key not in ev_by_date:
            ev_by_date[key] = e
            ev_order.append(key)
        else:
            old_nums = len(re.findall(r"\d+", ev_by_date[key].split("scores=")[-1])) if "scores=" in ev_by_date[key] else 0
            new_nums = len(re.findall(r"\d+", e.split("scores=")[-1])) if "scores=" in e else 0
            if new_nums > old_nums:
                ev_by_date[key] = e

    payload = {
        "last_updated": today.isoformat(),
        "current_focus": focus,
        "schedule_hints": dedup_hints[:12],
        "pending_xp": pending,
        "evidence_log": [ev_by_date[k] for k in ev_order][:30],
    }
    save_quant_state(payload)
    print(str(QUANT_STATE_FILE))



def cmd_update_schedule(args: argparse.Namespace) -> None:
    if not ROADMAP_FILE.exists():
        raise FileNotFoundError(f"Roadmap not found: {ROADMAP_FILE}")

    if getattr(args, "target_date", None):
        target = parse_date_str(args.target_date)
        base = target - timedelta(days=1)
    else:
        base = parse_date_str(args.date)
        target = base + timedelta(days=1)
        journal_path = journal_path_for_date(base)
        # Date-based schedule refresh only happens when today's journal contains
        # filled Legacy Quant Feedback. Use --target-date for an explicit manual
        # schedule generation / repoint path.
        if not journal_path.exists():
            print(f"[skip] Journal not found for {base.isoformat()}; schedule not updated.")
            return
        if not has_filled_quant_feedback(read_text(journal_path)):
            print(f"[skip] Filled Legacy Quant Feedback not found in {journal_path}; schedule not updated.")
            return

    roadmap_content = read_text(ROADMAP_FILE)
    schedule_path = _schedule_file_path(target)
    schedule_body = build_active_schedule_block(base)
    schedule_path.parent.mkdir(parents=True, exist_ok=True)

    # Schedule files are generated artifacts. Rebuild them on every run so a later
    # journal writeback or quant-state sync can refresh tomorrow's plan instead of
    # getting stuck behind an existing file from an earlier pass.
    if not schedule_path.exists() or read_text(schedule_path) != schedule_body:
        write_text(schedule_path, schedule_body)

    updated_roadmap = _update_roadmap_pointer(roadmap_content, target)
    if updated_roadmap != roadmap_content:
        write_text(ROADMAP_FILE, updated_roadmap)

    print(str(schedule_path))


def _schedule_file_path(d: date) -> Path:
    return SCHEDULES_DIR / d.strftime("%Y") / d.strftime("%m") / f"sched-{d.isoformat()}.md"


def _extract_schedule_date(content: str) -> Optional[date]:
    m = re.search(r"\*Current:\s*\[\[(?:sched-)?(\d{4}-\d{2}-\d{2})\]\]\s*\*", content)
    if m:
        try:
            return date.fromisoformat(m.group(1))
        except ValueError:
            pass
    m2 = re.search(r"## ⚡️ (?:Legacy Quant Schedule|Active Schedule):.*?(\w+), (\w+) (\d+), (\d{4})", content)
    if m2:
        try:
            return datetime.strptime(f"{m2.group(2)} {m2.group(3)} {m2.group(4)}", "%b %d %Y").date()
        except ValueError:
            pass
    return None


def _detect_schedule_phase(
    tomorrow_request: str,
    roadblocks: str,
    pending: List[str],
    focus: str,
) -> str:
    """Determine the schedule phase from available signals."""
    tr_lower = tomorrow_request.lower()
    rb_lower = roadblocks.lower()
    focus_lower = focus.lower()
    combined = f"{tr_lower} {rb_lower} {focus_lower}"

    # Explicit phase keywords in tomorrow_request or focus
    for phase in PHASE_PROTOCOLS:
        if phase.lower() in combined:
            return phase

    # Heuristic: no pending XP and no request → recovery or review
    if not pending and not tomorrow_request.strip():
        return "Recovery"

    # Default: if there are pending items, assume Build
    if pending:
        return "Build"

    return "Review"


def build_active_schedule_block(base_date: date) -> str:
    target = base_date + timedelta(days=1)
    state = load_quant_state()
    pending = [p for p in state.get("pending_xp", []) if isinstance(p, str) and p and p != "(none)"]
    focus = state.get("current_focus", "quant execution")
    hints = [h for h in state.get("schedule_hints", []) if isinstance(h, str)]

    fb = extract_quant_feedback(read_text(journal_path_for_date(base_date))) if journal_path_for_date(base_date).exists() else {}
    tr = fb.get("tomorrow_request") or next((h.split("=", 1)[1] for h in hints if h.startswith("tomorrow_request=")), "")
    rb = fb.get("roadblocks") or next((h.split("=", 1)[1] for h in hints if h.startswith("roadblocks=")), "")
    requested_ids = list(dict.fromkeys(re.findall(r"XP-\d+", tr.upper())))
    requested_targets = []
    for xp_id in requested_ids:
        match = next((p for p in pending if p.upper().startswith(f"{xp_id}:")), "")
        requested_targets.append(match or xp_id)

    if requested_targets:
        remaining = [p for p in pending if p not in requested_targets]
        top = (requested_targets + remaining)[:4]
        focus = ", ".join(requested_ids)
    else:
        top = pending[:4]

    phase = _detect_schedule_phase(tr, rb, pending, focus)
    phase_protocol = PHASE_PROTOCOLS.get(phase, PHASE_PROTOCOLS["Build"])

    weekday = target.strftime("%A")
    date_label = target.strftime("%b %-d, %Y") if os.name != "nt" else target.strftime("%b %#d, %Y")
    xp_targets = focus
    xp_morning = top[0] if top else "No pending tasks — use for review or exploration."
    xp_afternoon = top[1] if len(top) > 1 else xp_morning
    personal_action_1 = tr if tr else "Keep Agency Time flexible for recovery or side exploration."
    personal_action_2 = "Do not turn Agency Time into a scored execution block."
    execution_intent = (
        "If afternoon energy drops, protect Deep Work A and B first, then let Agency Time absorb sports or recovery."
    )

    if SCHED_LIBRARY_DAY_TEMPLATE.exists():
        template = read_text(SCHED_LIBRARY_DAY_TEMPLATE)
        replacements = {
            "{{weekday}}": weekday,
            "{{date}}": date_label,
            "{{xp-targets}}": xp_targets,
            "{{phase-protocol}}": f"[{phase}] {phase_protocol}",
            "{{yesterday-request}}": tr if tr else "(none)",
            "{{yesterday-roadblocks}}": rb if rb else "(none)",
            "{{xp-morning}}": xp_morning,
            "{{xp-afternoon}}": xp_afternoon,
            "{{personal-action-1}}": personal_action_1,
            "{{personal-action-2}}": personal_action_2,
            "{{execution-intent}}": execution_intent,
        }
        for key, value in replacements.items():
            template = template.replace(key, value)
        return template

    target_ids = ", ".join(t.split(":")[0] for t in top[:3]) if top else "(none)"
    b = [
        f"## ⚡️ Legacy Quant Schedule: {format_day_label(target)}",
        f"*Focus: {focus}*", "",
        f"> **Current Phase**: **[{phase}]** {phase_protocol}",
        f"> **Target**: {target_ids}.",
        f"> **Context Hint**: Yesterday's request: {tr if tr else '(none)'}; Roadblocks: {rb if rb else '(none)'}.", "",
        "> _Legacy Quant schedule — not the v4.3 default projection. Adjust based on actual energy and events._", "",
        "| Time | Block Name | Target Task |",
        "| :--- | :--------- | :---------- |",
        "| **07:30 - 08:30** | **🌅 Morning Routine** | Wake, hygiene, ride to library. |",
        f"| **08:30 - 12:00** | **⚔️ Deep Work A** | {xp_morning}. |",
        "| **12:00 - 13:00** | **🍲 Lunch** | Fixed Time Anchor. |",
        "| **13:00 - 14:00** | **💤 Power Nap** | Non-negotiable Recovery. |",
        f"| **14:00 - 17:00** | **⚔️ Deep Work B** | {xp_afternoon}. |",
        "| **17:00 - 18:00** | **🍲 Dinner** | Fixed Time Anchor. |",
        "| **18:00 - 22:00** | **🕹️ Agency Time** | Free-choice block: sports / reading / social / casual exploration. No execution score applied. |",
        "| **22:00 - 22:30** | **📔 Reflection** | Daily log + tomorrow projection input. |",
        "| **22:30 - 23:00** | **🛌 Wind Down** | No screens. |",
        "| **23:00** | **💤 Sleep** | System Shutdown. |",
    ]
    return "\n".join(b) + "\n"


def _update_roadmap_pointer(roadmap_content: str, target: date) -> str:
    rel = _schedule_file_path(target).relative_to(ROOT)
    new_pointer = (
        f"## ⚡️ Active Schedule\n"
        f"*Current: [[sched-{target.isoformat()}]] * → `{rel}`\n\n"
        f"> 日程文件统一管理于 `quant/schedules/YYYY/MM/sched-YYYY-MM-DD.md`，此处只保留指针。\n\n---"
    )
    m = re.search(r"## ⚡️ Active Schedule\b.*?(?=^## |\Z)", roadmap_content, re.DOTALL | re.MULTILINE)
    if m:
        return roadmap_content[: m.start()] + new_pointer + "\n\n" + roadmap_content[m.end() :]
    return roadmap_content


# --- Quant mission / note / summary ---

def render_quant_mission(xp_id: str, xp_task: str, d: date) -> str:
    task_text = xp_task or "Define concrete objective before execution."
    state = load_quant_state()
    focus = str(state.get("current_focus", "")).strip() or "Quant execution"
    hints = [h for h in state.get("schedule_hints", []) if isinstance(h, str)]
    return "\n".join([
        f"# ⚔️ {xp_id} Mission Guide", "",
        "## Meta",
        f"- date: {d.isoformat()}", f"- xp: {xp_id}", f"- task: {task_text}",
        f"- focus: {focus}", f"- hint: {hints[0] if hints else 'No extra hint.'}", "",
        "## Inputs",
        "- `quant/state.md`", "- `quant/roadmap.md`", "",
        "## Mission Guide Payload",
        f"<!-- AI_FILL: Generate a teaching-oriented mission guide for this XP.",
        f"    Task: {task_text}",
        "    Follow the Learning Collaboration Protocol in prompts/quant-mode.md.",
        "    Classify as THEORY / CODE / HYBRID and generate accordingly.",
        "    Replace this block with your generated content. -->", "",
        "## Question Links",
        "<!-- AI_FILL: After generating the mission guide, collect reusable learning",
        "    questions as bullet-point wikilinks here. Use [[target#heading|question]]",
        "    format. Run: python3 scripts/copilot.py quant-question-link --question \"...\"",
        "    to search existing files before creating new link targets. -->", "",
    ])



def cmd_quant_mission(args: argparse.Namespace) -> None:
    QUANT_ARSENAL_DIR.mkdir(parents=True, exist_ok=True)
    d = parse_date_or_today(args.date)
    xp_id = normalize_xp_id(args.xp)
    tag = find_xp_tag(xp_id)
    if tag == "course" and not args.force:
        print(f"[skip] {xp_id} is tagged #course — mission guide not needed. Use --force to override.")
        return
    out = quant_mission_file(xp_id)
    if out.exists() and not args.force:
        print(str(out))
        return
    write_text(out, render_quant_mission(xp_id, find_xp_task(xp_id), d).rstrip() + "\n")
    print(str(out))



# --- Writeback commands ---

def looks_like_copilot_analysis(content: str) -> bool:
    """Best-effort guardrail for routing analysis to writeback-journal.

    Old diary analyses used fixed section headings; diary-mode v2 is essay-first,
    so we now combine explicit marker checks with a small heuristic to catch
    obvious Copilot analysis while avoiding over-blocking normal journal thoughts.
    """
    text = content.strip()
    if not text:
        return False

    explicit_markers = [
        "## What Life Copilot Said",
        "## 🌡️ 情绪与能量状态",
        "## 🧠 深度洞察",
        "## 🧭 Copilot 建议",
        "## ❓ 深度追问",
        "## 💾 记忆更新",
        "## 📊 进展追踪",
        "## 🔇 沉默议题提醒",
    ]
    if any(marker in text for marker in explicit_markers):
        return True

    heuristic_score = 0

    if re.search(r"\[\[\d{4}-\d{2}-\d{2}\]\]", text):
        heuristic_score += 1
    if text.count("你") >= 3:
        heuristic_score += 1

    analysis_cues = [
        "主线",
        "盲区",
        "未言明需求",
        "证据不足",
        "Writing State",
        "历史锚点",
        "反框架",
        "红队",
        "长期记忆",
        "Quant Mode",
    ]
    if any(cue in text for cue in analysis_cues):
        heuristic_score += 1

    action_cues = [
        "微行动",
        "明天最值得做的",
        "明天 24 小时内",
        "我会建议",
        "如果今天要沉淀一条长期记忆",
        "建议进入 Quant Mode",
    ]
    if any(cue in text for cue in action_cues):
        heuristic_score += 1

    return heuristic_score >= 3


THOUGHT_TRANSCRIPTION_CALLOUT = "\n".join([
    "> [!info] 对话转写",
    "> 这段内容来自 Henry 与 Life Copilot 的直接对话，由 Life Copilot 整理转写；不是 Henry 手写原文。",
])


def chat_capture_id(target: date) -> str:
    return f"{CHAT_CAPTURE_ID_PREFIX}-{target.isoformat()}"


def render_chat_capture_block(
    target: date,
    content: str,
    title: str = "对话补记",
) -> str:
    capture_id = chat_capture_id(target)
    return "\n".join([
        f"### {title.strip() or '对话补记'}",
        "",
        "> [!info] 对话转写",
        f"> capture-id: {capture_id}",
        "> 这段内容来自 Henry 与 Life Copilot 的直接对话，由 Life Copilot 合并整理；不是 Henry 手写原文，也不是 AI 原始对话。",
        "",
        content.strip(),
        "",
        f"> capture-end: {capture_id}",
    ])


def upsert_chat_capture(
    journal_text: str,
    target: date,
    content: str,
    title: str = "对话补记",
) -> str:
    """Insert or replace the one generated Chat capture for *target*.

    Only the block bounded by the stable capture-id/capture-end markers is
    replaceable. Handwritten text and ordinary ``writeback-thought`` entries
    are never treated as generated content.
    """
    content = content.strip()
    if not content:
        raise ValueError("Chat capture content is empty")
    if looks_like_copilot_analysis(content):
        raise ValueError(
            "Input looks like Copilot analysis. Chat capture may contain only "
            "Henry's experiences, thoughts, and clarifications."
        )

    marker = "## 💭 Thoughts & Reflections"
    marker_idx = journal_text.find(marker)
    if marker_idx == -1:
        raise ValueError("Section '💭 Thoughts & Reflections' not found in journal")

    body_start = marker_idx + len(marker)
    next_h2 = re.search(r"(?m)^## ", journal_text[body_start:])
    body_end = body_start + next_h2.start() if next_h2 else len(journal_text)
    body = journal_text[body_start:body_end]
    capture_id = chat_capture_id(target)
    start_token = f"> capture-id: {capture_id}"
    end_token = f"> capture-end: {capture_id}"
    block = render_chat_capture_block(target, content, title)

    token_idx = body.find(start_token)
    if token_idx != -1:
        block_start = body.rfind("\n### ", 0, token_idx)
        if block_start == -1:
            if body.lstrip().startswith("### "):
                block_start = len(body) - len(body.lstrip())
            else:
                raise ValueError(
                    f"Generated capture {capture_id} has no owning h3 heading"
                )
        else:
            block_start += 1
        end_idx = body.find(end_token, token_idx)
        if end_idx == -1:
            raise ValueError(
                f"Generated capture {capture_id} is missing its capture-end marker"
            )
        block_end = end_idx + len(end_token)
        while block_end < len(body) and body[block_end] in "\r\n":
            block_end += 1
        new_body = (
            body[:block_start].rstrip()
            + ("\n\n" if body[:block_start].strip() else "\n\n")
            + block
            + ("\n\n" + body[block_end:].lstrip() if body[block_end:].strip() else "\n")
        )
    else:
        existing = body.strip()
        new_body = "\n\n" + (existing + "\n\n" if existing else "") + block + "\n"

    return journal_text[:body_start].rstrip() + new_body + journal_text[body_end:]


def append_thought_to_journal(journal_text: str, title: str, content: str) -> str:
    # Guardrail: this command is for writing user-side diary thoughts,
    # not for writing Copilot analysis into the journal body.
    if looks_like_copilot_analysis(content):
        raise ValueError("Input looks like Copilot analysis. Use writeback-journal instead of writeback-thought.")

    lines = journal_text.splitlines(keepends=True)

    def section_bounds(fragment: str):
        start = end = None
        for i, line in enumerate(lines):
            if start is None and fragment in line and line.startswith("##"):
                start = i
            elif start is not None and line.startswith("## "):
                end = i
                break
        return start, end or len(lines)

    thought_block = f"\n'{title}'\n\n{THOUGHT_TRANSCRIPTION_CALLOUT}\n\n{content.strip()}\n"

    tr_start, tr_end = section_bounds("Thoughts & Reflections")
    if tr_start is None:
        raise ValueError("Section '💭 Thoughts & Reflections' not found in journal")
    i = tr_end - 1
    while i > tr_start and lines[i].strip() == "":
        i -= 1
    lines.insert(i + 1, thought_block)

    return "".join(lines)


def append_diary_voice_to_journal(journal_text: str, content: str) -> str:
    """Append Henry's voice-memo diary paragraphs into Thoughts & Reflections.

    Unlike ``writeback-thought`` / ``writeback-chat-capture``, this writes
    Henry's own spoken diary directly as plain paragraphs (no AI callout),
    preserving any existing handwritten text and placing it before any
    generated ``### 对话补记`` capture block.
    """
    cleaned = content.strip()
    if not cleaned:
        raise ValueError("Diary voice content is empty")
    if looks_like_copilot_analysis(cleaned):
        raise ValueError(
            "Input looks like Copilot analysis. Diary voice writeback may contain "
            "only Henry's own spoken diary."
        )

    marker = "## 💭 Thoughts & Reflections"
    marker_idx = journal_text.find(marker)
    if marker_idx == -1:
        raise ValueError("Section '💭 Thoughts & Reflections' not found in journal")

    body_start = marker_idx + len(marker)
    next_h2 = re.search(r"(?m)^## ", journal_text[body_start:])
    body_end = body_start + next_h2.start() if next_h2 else len(journal_text)
    body = journal_text[body_start:body_end]

    if cleaned in body:
        return journal_text

    capture_match = re.search(
        r"(?m)^### [^\n]*\n+(?:> [^\n]*\n)*> capture-id: "
        + re.escape(CHAT_CAPTURE_ID_PREFIX)
        + r"-",
        body,
    )
    if capture_match:
        before_capture = body[:capture_match.start()].strip()
        from_capture = body[capture_match.start():].lstrip("\r\n")
        if before_capture:
            new_body = f"\n\n{before_capture}\n\n{cleaned}\n\n{from_capture}"
        else:
            new_body = f"\n\n{cleaned}\n\n{from_capture}"
    else:
        existing = body.strip()
        if existing:
            new_body = f"\n\n{existing}\n\n{cleaned}\n\n"
        else:
            new_body = f"\n\n{cleaned}\n\n"

    tail = journal_text[body_end:]
    if not tail:
        new_body = new_body.rstrip("\n") + "\n"
    return journal_text[:body_start].rstrip() + new_body + tail


def cmd_writeback_diary_voice(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date)
    jp = journal_path_for_date(target)
    input_path = Path(args.input_file)
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")
    journal_text = read_text(jp) if jp.exists() else render_diary_from_template(target)
    updated = append_diary_voice_to_journal(journal_text, read_text(input_path))
    write_text(jp, updated)
    print(str(jp))


def _locate_h2_section(text: str, heading: str) -> tuple[int, int] | None:
    """Return (body_start, body_end) for an exact `## <heading>` section."""
    m = re.search(rf"(?m)^##[ \t]+{re.escape(heading)}[ \t]*$", text)
    if not m:
        return None
    body_start = m.end()
    after = text[body_start:]
    next_h2 = re.search(r"(?m)^## ", after)
    body_end = body_start + next_h2.start() if next_h2 else len(text)
    return body_start, body_end


def apply_diary_meta_to_journal(journal_text: str, meta: dict[str, Any]) -> tuple[str, dict[str, list[str]]]:
    """Fill empty structured diary metadata fields without ever overwriting existing user content.

    Supported keys in `meta` (all optional):
    - daily_moment: str (explicitly cued by Henry; fills `## 📸 Daily Moment` only if empty)
    - tomorrow_anchor: str (fills `- **Tomorrow anchor**:` only if empty)
    - tomorrow_context: str (fills `- **Context / track**:` only if empty)
    - habits: dict with optional keys Sports / Reading / Podcast (str or True; fills only if unchecked & empty)
    - writing_state: dict with optional keys Time / Place / Mood (str; fills only if empty)
    """
    updated_fields: list[str] = []
    skipped_non_empty: list[str] = []
    missing_sections: list[str] = []
    text = journal_text

    # 1. Daily Moment
    dm_val = meta.get("daily_moment")
    if isinstance(dm_val, str) and dm_val.strip():
        span = _locate_h2_section(text, "📸 Daily Moment")
        if span is None:
            missing_sections.append("📸 Daily Moment")
        else:
            b_start, b_end = span
            body = text[b_start:b_end]
            # Strip blockquote markers and whitespace to check whether anything is already written.
            existing_plain = re.sub(r"(?m)^[ \t]*>[ \t]*", "", body).strip()
            if existing_plain:
                skipped_non_empty.append("daily_moment")
            else:
                lines = [ln.strip() for ln in dm_val.strip().splitlines()]
                quoted = "\n".join(
                    (ln if ln.startswith(">") else (f"> {ln}" if ln else ">"))
                    for ln in lines
                )
                tail = text[b_end:]
                sep = "\n\n" if tail else "\n"
                text = text[:b_start] + "\n" + quoted + sep + tail
                updated_fields.append("daily_moment")

    # 2. Tomorrow Projection Input
    t_anchor = meta.get("tomorrow_anchor")
    t_context = meta.get("tomorrow_context")
    t_pairs = [
        ("tomorrow_anchor", "Tomorrow anchor", t_anchor),
        ("tomorrow_context", "Context / track", t_context),
    ]
    if any(isinstance(v, str) and v.strip() for _, _, v in t_pairs):
        span = _locate_h2_section(text, "🧭 Tomorrow Projection Input")
        if span is None:
            missing_sections.append("🧭 Tomorrow Projection Input")
        else:
            b_start, b_end = span
            body = text[b_start:b_end]
            changed = False
            for field_key, label, val in t_pairs:
                if not (isinstance(val, str) and val.strip()):
                    continue
                clean_val = " ".join(val.strip().splitlines()).strip()
                pat = re.compile(rf"(?m)^(- \*\*{re.escape(label)}\*\*:)[ \t]*(.*)$")
                m = pat.search(body)
                if not m:
                    continue
                if m.group(2).strip():
                    skipped_non_empty.append(field_key)
                else:
                    body = body[: m.start()] + f"{m.group(1)} {clean_val}" + body[m.end() :]
                    updated_fields.append(field_key)
                    changed = True
            if changed:
                text = text[:b_start] + body + text[b_end:]

    # 3. Habits (Optional)
    habits = meta.get("habits")
    if isinstance(habits, dict) and habits:
        span = _locate_h2_section(text, "🏃‍♂️ Habits (Optional)")
        if span is None:
            missing_sections.append("🏃‍♂️ Habits (Optional)")
        else:
            b_start, b_end = span
            body = text[b_start:b_end]
            changed = False
            for habit_key in ("Sports", "Reading", "Podcast"):
                raw_val = habits.get(habit_key)
                if raw_val is None or raw_val is False:
                    continue
                if isinstance(raw_val, str) and not raw_val.strip():
                    continue
                pat = re.compile(rf"(?m)^- \[([ xX])\] {re.escape(habit_key)}:[ \t]*(.*)$")
                m = pat.search(body)
                if not m:
                    continue
                already_checked = m.group(1).lower() == "x"
                already_text = bool(m.group(2).strip())
                if already_checked or already_text:
                    skipped_non_empty.append(f"habits.{habit_key}")
                else:
                    if raw_val is True:
                        repl = f"- [x] {habit_key}:"
                    else:
                        clean_val = " ".join(str(raw_val).strip().splitlines()).strip()
                        repl = f"- [x] {habit_key}: {clean_val}"
                    body = body[: m.start()] + repl + body[m.end() :]
                    updated_fields.append(f"habits.{habit_key}")
                    changed = True
            if changed:
                text = text[:b_start] + body + text[b_end:]

    # 4. Writing State
    ws = meta.get("writing_state")
    if isinstance(ws, dict) and ws:
        span = _locate_h2_section(text, "✍️ Writing State")
        if span is None:
            missing_sections.append("✍️ Writing State")
        else:
            b_start, b_end = span
            body = text[b_start:b_end]
            changed = False
            for ws_key in ("Time", "Place", "Mood"):
                raw_val = ws.get(ws_key)
                if not (isinstance(raw_val, str) and raw_val.strip()):
                    continue
                clean_val = " ".join(raw_val.strip().splitlines()).strip()
                pat = re.compile(rf"(?m)^(- {re.escape(ws_key)}:)[ \t]*(.*)$")
                m = pat.search(body)
                if not m:
                    continue
                if m.group(2).strip():
                    skipped_non_empty.append(f"writing_state.{ws_key}")
                else:
                    body = body[: m.start()] + f"{m.group(1)} {clean_val}" + body[m.end() :]
                    updated_fields.append(f"writing_state.{ws_key}")
                    changed = True
            if changed:
                text = text[:b_start] + body + text[b_end:]

    return text, {
        "updated": updated_fields,
        "skipped_non_empty": skipped_non_empty,
        "missing_sections": missing_sections,
    }


def cmd_writeback_diary_meta(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date)
    jp = journal_path_for_date(target)
    input_path = Path(args.input_file)
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")
    meta = json.loads(read_text(input_path))
    if not isinstance(meta, dict):
        raise ValueError("Diary meta input JSON must be an object")
    journal_text = read_text(jp) if jp.exists() else render_diary_from_template(target)
    updated, report = apply_diary_meta_to_journal(journal_text, meta)
    if report["updated"] or not jp.exists():
        write_text(jp, updated)
    print(json.dumps({"path": str(jp), **report}, ensure_ascii=False, indent=2))


def cmd_writeback_thought(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date)
    jp = journal_path_for_date(target)
    if not jp.exists():
        raise FileNotFoundError(f"Journal not found: {jp}")
    if not args.input_file:
        raise ValueError("--input-file is required")
    write_text(jp, append_thought_to_journal(read_text(jp), args.title, read_text(Path(args.input_file))))
    print(str(jp))


def cmd_writeback_chat_capture(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date)
    jp = journal_path_for_date(target)
    if not jp.exists():
        raise FileNotFoundError(f"Journal not found: {jp}")
    input_path = Path(args.input_file)
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")
    updated = upsert_chat_capture(
        read_text(jp),
        target,
        read_text(input_path),
        title=args.title,
    )
    write_text(jp, updated)
    print(str(jp))


def replace_journal_copilot_section(journal_text: str, new_section: str) -> str:
    marker = "## What Life Copilot Said"
    idx = journal_text.find(marker)
    if idx == -1:
        raise ValueError(f"marker not found: {marker}")
    
    after_marker = journal_text[idx + len(marker):]
    next_h2 = re.search(r"(?m)^## ", after_marker)
    tail = after_marker[next_h2.start():] if next_h2 else ""
    
    new_stripped = new_section.strip()
    if new_stripped.startswith(marker):
        new_stripped = new_stripped[len(marker):].strip()
    # The day's painting sits at the top of this section; a rewritten reply keeps it.
    painting = re.match(r"\s*(!\[Colour of the Day\]\([^)\n]*\))", after_marker[: next_h2.start()] if next_h2 else after_marker)
    if painting and "![Colour of the Day](" not in new_stripped:
        new_stripped = painting.group(1) + "\n\n" + new_stripped
    
    return journal_text[: idx + len(marker)].rstrip() + "\n\n" + new_stripped + ("\n\n" + tail if tail else "\n")


def append_journal_section(journal_text: str, marker: str, addition: str, replace: bool = False) -> str:
    idx = journal_text.find(marker)
    if idx == -1:
        raise ValueError(f"marker not found: {marker}")

    body_start = idx + len(marker)
    after_marker = journal_text[body_start:]
    next_h2 = re.search(r"(?m)^## ", after_marker)
    body_end = body_start + next_h2.start() if next_h2 else len(journal_text)
    before = journal_text[:body_start].rstrip()
    existing = journal_text[body_start:body_end].strip()
    tail = journal_text[body_end:]
    new_addition = addition.strip()

    if replace or not existing:
        new_body = new_addition
    else:
        new_body = existing.rstrip() + "\n\n" + new_addition

    return before + "\n\n" + new_body.rstrip() + ("\n\n" + tail.lstrip("\n") if tail else "\n")


LIFE_BOARD_TRIGGER_RE = re.compile(
    r"(?i)\b(life[- ]board|active[- ]board|life-board\.md)\b"
)
BOARD_CONTEXT_TRIGGER_RE = re.compile(
    r"\bboard\b.{0,40}(机制|审计|更新|重构|过期|mechanism|audit|review|update|patch|scratch)"
    r"|(机制|审计|更新|重构|过期|mechanism|audit|review|update|patch|scratch).{0,40}\bboard\b",
    re.IGNORECASE | re.DOTALL,
)
LIFE_BOARD_LAST_UPDATED_RE = re.compile(
    r"(?im)^\*?Last updated:\s*\[\[(\d{4}-\d{2}-\d{2})\]\]\*?\s*$"
)
LIFE_BOARD_STATUS_RE = re.compile(
    r"(?im)^-\s+\*\*Status\*\*:\s*`(active|waiting|paused|done)`"
)
LIFE_BOARD_ALLOWED_STATUSES = {"active", "waiting", "paused", "done"}
LIFE_BOARD_TRACK_STALE_DAYS = 14
LIFE_BOARD_TRACK_UPDATED_RE = re.compile(
    r"(?i)\bupdated\s+\[\[(\d{4}-\d{2}-\d{2})\]\]"
)
LIFE_BOARD_WIKILINK_DATE_RE = re.compile(r"\[\[(\d{4}-\d{2}-\d{2})\]\]")
LIFE_BOARD_PENDING_PROPOSED_RE = re.compile(
    r"(?im)^>?\s*Proposed:\s*\[\[(\d{4}-\d{2}-\d{2})\]\]\s*$"
)


def life_board_pending_patch_path() -> Path:
    return JOURNAL_DIR / "life-board-pending-patch.md"


def parse_life_board_last_updated(board_text: str) -> Optional[date]:
    m = LIFE_BOARD_LAST_UPDATED_RE.search(board_text)
    return parse_date_str(m.group(1)) if m else None


def parse_life_board_track_status(body: str) -> Optional[str]:
    m = LIFE_BOARD_STATUS_RE.search(body)
    return m.group(1).lower() if m else None


def parse_life_board_track_last_updated(body: str, target: date) -> Optional[date]:
    explicit = LIFE_BOARD_TRACK_UPDATED_RE.search(body)
    if explicit:
        try:
            return parse_date_str(explicit.group(1))
        except ValueError:
            pass

    status_match = LIFE_BOARD_STATUS_RE.search(body)
    if not status_match:
        return None
    line_end = body.find("\n", status_match.start())
    status_line = body[status_match.start() : (len(body) if line_end == -1 else line_end)]
    dates: List[date] = []
    for raw in LIFE_BOARD_WIKILINK_DATE_RE.findall(status_line):
        try:
            d = parse_date_str(raw)
        except ValueError:
            continue
        if d <= target:
            dates.append(d)
    return max(dates) if dates else None


def parse_pending_patch_date(patch_text: str) -> Optional[date]:
    m = LIFE_BOARD_PENDING_PROPOSED_RE.search(patch_text)
    if not m:
        return None
    try:
        return parse_date_str(m.group(1))
    except ValueError:
        return None


def has_life_board_explicit_trigger(journal_text: str) -> bool:
    return bool(
        LIFE_BOARD_TRIGGER_RE.search(journal_text)
        or BOARD_CONTEXT_TRIGGER_RE.search(journal_text)
    )


def audit_life_board(target: date) -> Dict[str, object]:
    if not LIFE_BOARD_FILE.exists():
        raise FileNotFoundError(f"Life Board not found: {LIFE_BOARD_FILE}")

    raw = LIFE_BOARD_FILE.read_bytes()
    board_text = raw.decode("utf-8")
    board_bytes = len(raw)
    over_size_budget = board_bytes > READ_BUDGET_BYTES
    last_updated = parse_life_board_last_updated(board_text)
    days_since_update = (target - last_updated).days if last_updated else None
    due = last_updated is None or (days_since_update is not None and days_since_update >= 7)

    track_freshness: List[Dict[str, object]] = []
    stale_tracks: List[Dict[str, object]] = []
    for title, body in split_life_board_track_sections(board_text):
        track_status = parse_life_board_track_status(body)
        track_updated = parse_life_board_track_last_updated(body, target)
        track_days = (target - track_updated).days if track_updated else None
        is_stale = (
            track_status in {"active", "waiting"}
            and track_days is not None
            and track_days >= LIFE_BOARD_TRACK_STALE_DAYS
        )
        entry: Dict[str, object] = {
            "title": title,
            "status": track_status,
            "last_updated": track_updated.isoformat() if track_updated else None,
            "days_since_update": track_days,
            "stale": is_stale,
        }
        track_freshness.append(entry)
        if is_stale:
            stale_tracks.append(entry)

    pending_path = life_board_pending_patch_path()
    pending_text = read_text(pending_path) if pending_path.exists() else ""
    pending_patch = bool(pending_text.strip())
    pending_patch_date = parse_pending_patch_date(pending_text) if pending_patch else None
    pending_patch_age_days = (
        (target - pending_patch_date).days if pending_patch_date else None
    )

    jp = journal_path_for_date(target)
    journal_exists = jp.exists()
    explicit_trigger = has_life_board_explicit_trigger(read_text(jp)) if journal_exists else False

    reasons: List[str] = []
    if last_updated is None:
        reasons.append("last_updated_missing")
    elif due:
        reasons.append("last_updated_older_than_7_days")
    if explicit_trigger:
        reasons.append("journal_explicit_trigger")
    if stale_tracks:
        reasons.append("stale_active_tracks")
    if over_size_budget:
        reasons.append("board_over_read_budget")
    if pending_patch:
        reasons.append("pending_patch_unreviewed")

    return {
        "date": target.isoformat(),
        "board_path": str(LIFE_BOARD_FILE),
        "board_sha256": hashlib.sha256(raw).hexdigest(),
        "board_bytes": board_bytes,
        "size_budget_bytes": READ_BUDGET_BYTES,
        "over_size_budget": over_size_budget,
        "journal_path": str(jp),
        "journal_exists": journal_exists,
        "last_updated": last_updated.isoformat() if last_updated else None,
        "days_since_update": days_since_update,
        "due": due,
        "explicit_trigger": explicit_trigger,
        "track_stale_days_threshold": LIFE_BOARD_TRACK_STALE_DAYS,
        "stale_tracks": stale_tracks,
        "track_freshness": track_freshness,
        "pending_patch": pending_patch,
        "pending_patch_path": str(pending_path) if pending_patch else None,
        "pending_patch_date": pending_patch_date.isoformat() if pending_patch_date else None,
        "pending_patch_age_days": pending_patch_age_days,
        "needs_audit": bool(reasons),
        "reasons": reasons,
    }


def cmd_audit_life_board(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date)
    result = audit_life_board(target)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    status = "needs_audit" if result["needs_audit"] else "no_audit_needed"
    print(f"Life Board audit: {status}")
    print(f"- date: {result['date']}")
    print(f"- board_sha256: {result['board_sha256']}")
    print(f"- last_updated: {result['last_updated'] or '(missing)'}")
    print(f"- days_since_update: {result['days_since_update']}")
    print(
        f"- board_bytes: {result['board_bytes']:,} / {result['size_budget_bytes']:,}"
        + (" (OVER BUDGET — archive closed tracks / trim old logs)" if result["over_size_budget"] else "")
    )
    print(f"- due: {result['due']}")
    print(f"- explicit_trigger: {result['explicit_trigger']}")
    stale_tracks = result["stale_tracks"]
    if stale_tracks:
        print(f"- stale_tracks (>={result['track_stale_days_threshold']}d):")
        for item in stale_tracks:  # type: ignore[union-attr]
            print(
                f"  - {item['title']} ({item['status']}, last updated {item['last_updated']}, {item['days_since_update']}d ago)"
            )
    if result["pending_patch"]:
        age_str = (
            f", {result['pending_patch_age_days']}d old"
            if result["pending_patch_age_days"] is not None
            else ""
        )
        proposed_str = result["pending_patch_date"] or "unknown date"
        print(f"- pending_patch: {result['pending_patch_path']} (proposed {proposed_str}{age_str})")
    if result["reasons"]:
        print("- reasons:")
        for reason in result["reasons"]:  # type: ignore[union-attr]
            print(f"  - {reason}")
    print(
        "Check the day's evidence for changed rules, dates, milestones or direction even when the board is fresh. "
        "In Diary Mode, apply supported changes directly with writeback-life-board "
        "--base-sha256 <board_sha256>. Leave unsupported decisions open. Skip unchanged boards."
    )


# Largest single tool output every agent can count on receiving whole. This is
# Claude Code's default (bashOutputMaxChars), measured on 2026-09-21: 28,237
# bytes arrived intact, while 30,996 bytes of ASCII and 31,588 bytes of Chinese
# were both cut to a 2 KB preview, so for Chinese it lands near 10,000
# characters. Codex keeps 10,000 tokens per tool output by default, which its
# source counts as 4 bytes each (40,000 bytes), and marks the cut; its
# tool_output_token_limit is separate. Plans keep the smallest default.
READ_CAP_BYTES = 30_000
# Plan reads with a fifth of headroom: the exact cap is unknown and files grow.
READ_BUDGET_BYTES = 24_000


def read_budget_plan(
    data: bytes,
    budget: int = READ_BUDGET_BYTES,
) -> Tuple[List[Tuple[int, int]], List[int]]:
    """Split text into consecutive 1-based line ranges that each fit the budget.

    Ranges count lines the way `sed -n 'A,Bp'` does. A line longer than the
    budget cannot be read whole by line range, so it gets a range of its own and
    its number is also returned separately.
    """
    lines = data.split(b"\n")
    if lines[-1] == b"":
        lines.pop()
    ranges: List[Tuple[int, int]] = []
    oversize: List[int] = []
    start, size = 1, 0
    for number, line in enumerate(lines, 1):
        length = len(line) + 1
        if length > budget:
            oversize.append(number)
        if size and size + length > budget:
            ranges.append((start, number - 1))
            start, size = number, 0
        size += length
    if lines:
        ranges.append((start, len(lines)))
    return ranges, oversize


def read_budget_status(size: int) -> str:
    if size <= READ_BUDGET_BYTES:
        return "ok"
    if size <= READ_CAP_BYTES:
        return "near"
    return "over"


def day_trace_paths(target: date) -> List[Path]:
    return sorted(ai_conversation_dir_for_date(target).glob(f"{target.isoformat()}-*-trace.md"))


def read_budget_paths(target: Optional[date] = None) -> List[Path]:
    """Files an agent is expected to read in full, plus one day's diary and traces."""
    paths = [ROOT / "AGENTS.md", ROOT / "CLAUDE.md"]
    paths += sorted((ROOT / "prompts").glob("*.md"))
    paths += [LIFE_BOARD_FILE, MEMORY_FILE]
    if target is not None:
        paths.append(journal_path_for_date(target))
        if day_timeline_path(target).exists():
            paths.append(day_timeline_path(target))
        paths += day_trace_paths(target)
        wechat = wechat_import.daily_path(ROOT, target)
        if wechat.exists():
            paths.append(wechat)
        paths += [item["path"] for item in pages_mentioned(target) if "error" not in item]
    deduped: List[Path] = []
    seen: set = set()
    for p in paths:
        key = str(p)
        if key not in seen:
            seen.add(key)
            deduped.append(p)
    return deduped


def audit_read_budget(target: Optional[date] = None) -> Dict[str, object]:
    files: List[Dict[str, object]] = []
    traces = set(day_trace_paths(target)) if target is not None else set()
    timeline = day_timeline_path(target) if target is not None else None
    for path in read_budget_paths(target):
        shown = path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)
        if not path.exists():
            files.append({"path": shown, "status": "missing"})
            continue
        data = path.read_bytes()
        ranges, oversize = read_budget_plan(data)
        planned = len(data) > READ_BUDGET_BYTES
        labels = [f"{a}-{b}" for a, b in ranges]
        if labels:
            # The diary grows mid-file after planning (merged capture), so the
            # last part runs to the end rather than to today's last line.
            labels[-1] = f"{ranges[-1][0]}-end"
        files.append({
            "path": shown,
            "bytes": len(data),
            "percent_of_cap": round(100 * len(data) / READ_CAP_BYTES),
            "status": read_budget_status(len(data)),
            "reads": len(ranges) if planned else 1,
            "ranges": labels if planned else [],
            "oversize_lines": oversize,
            "trace": path in traces,
            "timeline": path == timeline,
            "wechat": path == wechat_import.daily_path(ROOT, target) if target else False,
        })
    counts = {
        status: sum(1 for item in files if item["status"] == status)
        for status in ("over", "near", "ok", "missing")
    }
    return {
        "date": target.isoformat() if target else None,
        "cap_bytes": READ_CAP_BYTES,
        "budget_bytes": READ_BUDGET_BYTES,
        "counts": counts,
        "files": files,
    }


def format_read_parts(item: Dict[str, object]) -> str:
    text = ""
    if item["ranges"]:
        text += f"; read in {item['reads']} parts, lines " + ", ".join(item["ranges"])  # type: ignore[arg-type]
    if item["oversize_lines"]:
        text += "; lines too long to read whole: " + ", ".join(map(str, item["oversize_lines"]))  # type: ignore[call-overload]
    return text


def format_read_budget(result: Dict[str, object], include_ok: bool = True) -> List[str]:
    files = result["files"]
    others = [item for item in files if not item.get("trace") and not item.get("timeline") and not item.get("wechat")]  # type: ignore[union-attr]
    counts = {
        status: sum(1 for item in others if item["status"] == status)
        for status in ("over", "near", "ok", "missing")
    }
    lines = [
        f"Read budget: {counts['over']} over cap, {counts['near']} near cap, "
        f"{counts['ok']} ok, {counts['missing']} missing "
        f"(one read holds {READ_CAP_BYTES:,} bytes; plans use {READ_BUDGET_BYTES:,})"
    ]
    for item in others:
        if item["status"] == "ok" and not include_ok:
            continue
        if item["status"] == "missing":
            lines.append(f"- missing {item['path']}")
            continue
        lines.append(
            f"- {item['status']:<4} {item['path']}  {item['bytes']:,} bytes ({item['percent_of_cap']}% of cap)"
            + format_read_parts(item)
        )
    if result.get("date"):
        # The timeline orders the traces, so it is read before them.
        for item in files:  # type: ignore[union-attr]
            if item.get("timeline"):
                lines.append(
                    "Day timeline, read before the traces (an index of them, not evidence): "
                    f"{item['path']}  {item['bytes']:,} bytes" + format_read_parts(item)
                )
        lines += format_trace_plan([item for item in files if item.get("trace")])  # type: ignore[union-attr]
        for item in files:
            if item.get("wechat"):
                lines.append(f"WeChat source to read in full (human chats, including quoted forwards): {item['path']}  {item['bytes']:,} bytes" + (format_read_parts(item) or "; one read"))
                data = wechat_import.read_day(ROOT, date.fromisoformat(str(result['date'])))
                attachments = {a['path'] for m in data['messages'] for a in m['attachments']}
                lines += [f"- WeChat attachment to inspect: {p}" for p in sorted(attachments)]
    return lines


def format_trace_plan(traces: List[Dict[str, object]]) -> List[str]:
    """Every trace of the day, small ones too, with the total load up front.

    Each trace is a must-read, and otherwise only the diary's From Kai links
    name the small ones. One short line each, the folder named once, keeps
    the list cheap to print.
    """
    if not traces:
        return ["Traces to read before the analysis: none"]
    size = sum(int(item["bytes"]) for item in traces)  # type: ignore[call-overload]
    reads = sum(int(item["reads"]) for item in traces)  # type: ignore[call-overload]
    folder = str(traces[0]["path"]).rpartition("/")[0]
    files = f"{len(traces)} file" + ("s" if len(traces) > 1 else "")
    lines = [
        f"Traces to read before the analysis, in {folder}/ "
        f"({files}, {size:,} bytes, {reads} read" + ("s" if reads > 1 else "") + "):"
    ]
    for item in traces:
        name = str(item["path"]).rpartition("/")[2]
        lines.append(f"- {name}  {item['bytes']:,} bytes" + (format_read_parts(item) or "; one read"))
    return lines


def cmd_check_read_budget(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date) if args.date else None
    result = audit_read_budget(target)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    for line in format_read_budget(result):
        print(line)
    if target is not None:
        for line in format_pages_mentioned(pages_mentioned(target)):
            print(line)


def sync_wechat_journal_index(target: date) -> Optional[Path]:
    journal = journal_path_for_date(target)
    if not journal.exists():
        return None
    before = read_text(journal)
    after = wechat_import.journal_index(before, ROOT, target)
    if before == after:
        return None
    # Additive indexes get private rollback copies; handwritten prose is unchanged.
    snapshot = ROOT / 'journal' / 'wechat' / '.history' / (target.isoformat() + '-' + hashlib.sha256(before.encode()).hexdigest()[:16] + '.md')
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    if not snapshot.exists():
        snapshot.write_text(before, encoding='utf-8')
    wechat_import.changed_write(journal, after)
    return journal


def cmd_import_wechat(args: argparse.Namespace) -> None:
    result = wechat_import.import_exports(ROOT, dry_run=args.dry_run)
    if not args.dry_run:
        for day in result['days']:
            target = date.fromisoformat(day)
            journal = sync_wechat_journal_index(target)
            if journal:
                result['written'].append(str(journal))
            write_day_timeline(target)
    print(json.dumps(result, ensure_ascii=False, indent=2))


# People pages (journal/people/), book pages (journal/books/), and topic pages
# (journal/topics/ plus standing files registered in journal/topics/00-index.md):
# unified alias-driven on-demand layer surfaced by writeback-ai-day and
# check-read-budget --date.
PAGE_KINDS: Dict[str, Dict[str, object]] = {
    "people": {"label": "People", "sections": ("答案", "证据", "悬着的")},
    "books": {"label": "Book", "sections": ("答案", "轨迹", "证据", "悬着的")},
    "topics": {"label": "Topic", "sections": ()},
}
PAGE_LINK_RE = re.compile(r"\[\[([^\]|#]+)")
PEOPLE_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
PEOPLE_BELIEF_RE = re.compile(r"^- \*\*(.+?)\*\* · 支持 (\d+)")
PEOPLE_QUOTE_RE = re.compile(r"^\s+- (.+)$")
PEOPLE_QUOTE_SOURCE = " — [["
PEOPLE_EVIDENCE_LINK_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:-([a-z-]+)-trace)?$")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
# A page's trail ({slug}-trail.md, next to the page) holds what accumulates: one
# section per day, written once. The page keeps what changes and fits in one
# read. Beliefs are tied to trail occasions by id (J12); `J12+` adds words to an
# occasion that is already counted.
TRAIL_SUFFIX = "-trail"
TRAIL_DAY_RE = re.compile(r"^## (\d{4}-\d{2}-\d{2})\s*$")
TRAIL_OCCASION_RE = re.compile(r"^- \*\*J(\d+)(\+?)\*\*(.*)$")
TRAIL_READ_DAYS = 3
TRAIL_PAGE_HINT = (
    "\nThis page has a trail. Write the day with --day and --day-file; on the page a belief is "
    "`- **title** · J12 · 支持 N` and its count comes from the trail. See the folder's 00-index.md."
)
PAGE_KEYED_BELIEF_RE = re.compile(r"^- \*\*(.+?)\*\* \u00b7 (J\d+(?: J\d+)*) \u00b7 \u652f\u6301 \d+(?:\uff08[^\uff09]*\uff09)?(.*)$")
COPILOT_OWNED_SECTIONS = ("What Life Copilot Said", "Daily Suggestion")


def henry_owned_text(path: Path) -> str:
    """The parts of a diary or daily trace that are Henry's own words.

    A trace keeps only Henry's messages. A diary drops the sections Copilot
    writes and the merged capture block, which is Copilot's transcription.
    """
    text = read_text(path)
    if path.name.endswith("-trace.md"):
        speaker: Optional[str] = None
        henry_lines: List[str] = []
        for line in text.splitlines():
            header = TRACE_MESSAGE_RE.match(line)
            if header:
                speaker = header.group("speaker").strip()
            elif line.startswith("### "):
                speaker = None
            if speaker == "Henry":
                henry_lines.append(line)
        return "\n".join(henry_lines)
    kept: List[str] = []
    in_copilot_section = in_capture = False
    for line in text.splitlines():
        if line.startswith("## "):
            in_copilot_section = any(title in line for title in COPILOT_OWNED_SECTIONS)
            in_capture = False
        if line.startswith("> capture-id:"):
            in_capture = True
        if not in_copilot_section and not in_capture:
            kept.append(line)
        if line.startswith("> capture-end:"):
            in_capture = False
    return "\n".join(kept)


def split_people_page(text: str) -> Tuple[Dict[str, object], Dict[str, str]]:
    """Return a people page's YAML fields and its ## sections by title."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("page must start with a --- YAML block")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ValueError("YAML block is not closed with ---")
    fields: Dict[str, object] = {}
    key: Optional[str] = None
    for line in lines[1:end]:
        item = re.match(r"^\s+-\s+(.+?)\s*$", line)
        if item and key is not None:
            values = fields.setdefault(key, [])
            if isinstance(values, list):
                values.append(item.group(1).strip("'\""))
            continue
        m = re.match(r"^([A-Za-z_]+):\s*(.*?)\s*$", line)
        if not m:
            continue
        key, value = m.group(1), m.group(2)
        if value.startswith("[") and value.endswith("]"):
            fields[key] = [v.strip().strip("'\"") for v in value[1:-1].split(",") if v.strip()]
        elif value:
            fields[key] = value.strip("'\"")
    sections: Dict[str, str] = {}
    title: Optional[str] = None
    for line in lines[end + 1:]:
        heading = re.match(r"^##\s+(.+?)\s*$", line)
        if heading:
            title = heading.group(1)
            sections[title] = ""
        elif title is not None:
            sections[title] += line + "\n"
    return fields, sections


def people_alias_problem(alias: str) -> Optional[str]:
    """Why an alias would match too much, or None when it is specific enough."""
    if CJK_RE.search(alias):
        return None if len(alias) >= 2 else "is shorter than two Chinese characters"
    return None if len(alias) >= 3 else "is shorter than three characters"


def people_evidence_source(link: str) -> Path:
    """Map an evidence wikilink to the diary or daily trace it names."""
    m = PEOPLE_EVIDENCE_LINK_RE.match(link)
    if not m:
        raise ValueError(f"evidence must cite a diary date or a daily trace, not [[{link}]]")
    day = parse_date_str(m.group(1))
    if m.group(2):
        return ai_conversation_dir_for_date(day) / f"{link}.md"
    return journal_path_for_date(day)


def quote_in_source(quote: str, source_text: str) -> bool:
    """True when every …-separated fragment of the quote appears, in order."""
    haystack = re.sub(r"\s+", " ", source_text)
    pos = 0
    for fragment in quote.split("…"):
        needle = re.sub(r"\s+", " ", fragment).strip()
        if not needle:
            continue
        found = haystack.find(needle, pos)
        if found < 0:
            return False
        pos = found + len(needle)
    return True


def page_dir(kind: str) -> Path:
    if kind not in PAGE_KINDS:
        raise ValueError(f"page kind must be one of {', '.join(PAGE_KINDS)}: {kind!r}")
    if kind == "people":
        return PEOPLE_DIR
    if kind == "books":
        return BOOKS_DIR
    return TOPICS_DIR if TOPICS_DIR is not None else JOURNAL_DIR / "topics"


def trail_problems(trail: str) -> List[str]:
    """Each 轨迹 step must link at least one diary or trace, and every one it links must exist."""
    problems: List[str] = []
    steps = [line for line in trail.splitlines() if line.startswith("- ")]
    if not steps:
        return ["## 轨迹 has no steps"]
    for step in steps:
        sources = [link for link in PAGE_LINK_RE.findall(step) if PEOPLE_EVIDENCE_LINK_RE.match(link.strip())]
        if not sources:
            problems.append(f"轨迹 step without a diary or trace link: {step[:60]}")
        for link in sources:
            if not people_evidence_source(link.strip()).exists():
                problems.append(f"轨迹 step cites [[{link.strip()}]], which does not exist")
    return problems


def validate_people_page(text: str, kind: str = "people", trail: Optional[str] = None) -> Dict[str, int]:
    """Check a page's shape and that every quote is Henry's own words, verbatim, in its source.

    A page with a trail is checked against the trail instead: its beliefs carry
    ids, its counts and quotes come from the trail, and it fits in one read.
    """
    page_dir(kind)
    fields, sections = split_people_page(text)
    problems: List[str] = []
    required_yaml = ("name", "updated") if kind == "topics" else ("name", "question", "updated")
    for key in required_yaml:
        if not fields.get(key):
            problems.append(f"YAML is missing {key}")
    if fields.get("updated"):
        try:
            parse_date_str(str(fields["updated"]))
        except ValueError:
            problems.append("updated is not YYYY-MM-DD")
    aliases = fields.get("aliases")
    if not isinstance(aliases, list) or not aliases:
        problems.append("YAML needs at least one alias")
    else:
        for alias in aliases:
            issue = people_alias_problem(alias)
            if issue:
                problems.append(f"alias {alias!r} {issue}")
    if kind == "topics":
        lines = text.splitlines()
        yaml_end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), 0)
        body = "\n".join(lines[yaml_end + 1:]).strip()
        if not body:
            problems.append("topic page body is empty")
        if problems:
            raise ValueError("topic page is invalid:\n- " + "\n- ".join(problems))
        return {"sections": len(sections), "aliases": len(aliases) if isinstance(aliases, list) else 0}
    for title in PAGE_KINDS[kind]["sections"]:  # type: ignore[union-attr]
        if title not in sections:
            problems.append(f"missing section ## {title}")
    if "答案" in sections and not sections["答案"].strip():
        problems.append("## 答案 is empty")
    if kind == "books" and "轨迹" in sections:
        problems += trail_problems(sections["轨迹"])

    if trail is not None:
        stats, keyed_problems = keyed_evidence_check(text, sections.get("证据", ""), trail)
        problems += keyed_problems
        if problems:
            label = str(PAGE_KINDS[kind]["label"]).lower()
            raise ValueError(f"{label} page is invalid:\n- " + "\n- ".join(problems) + TRAIL_PAGE_HINT)
        return stats

    beliefs: List[Tuple[str, int, List[str]]] = []
    for line in sections.get("证据", "").splitlines():
        belief = PEOPLE_BELIEF_RE.match(line)
        if belief:
            beliefs.append((belief.group(1), int(belief.group(2)), []))
        elif line.startswith("- "):
            problems.append(f"evidence bullet without a 支持 count: {line[:60]}")
        elif PEOPLE_QUOTE_RE.match(line) and beliefs:
            beliefs[-1][2].append(line.strip()[2:])
    if "证据" in sections and not beliefs:
        problems.append("## 证据 has no beliefs")
    for title, count, quotes in beliefs:
        if count < 1:
            problems.append(f"{title}: 支持 must be at least 1")
        if not quotes:
            problems.append(f"{title}: no quote")
        for quote_line in quotes:
            cut = quote_line.rfind(PEOPLE_QUOTE_SOURCE)
            if cut < 0:
                problems.append(f"{title}: quote without a dated source: {quote_line[:60]}")
                continue
            quote = quote_line[:cut].strip()
            link = quote_line[cut + len(PEOPLE_QUOTE_SOURCE):].split("]]", 1)[0].split("|", 1)[0]
            try:
                source = people_evidence_source(link)
            except ValueError as exc:
                problems.append(f"{title}: {exc}")
                continue
            if not source.exists():
                problems.append(f"{title}: source [[{link}]] not found")
            elif not quote_in_source(quote, henry_owned_text(source)):
                problems.append(
                    f"{title}: quote not found verbatim in Henry's own words in [[{link}]]: {quote[:60]}"
                )
    if problems:
        label = str(PAGE_KINDS[kind]["label"]).lower()
        raise ValueError(f"{label} page is invalid:\n- " + "\n- ".join(problems))
    return {"beliefs": len(beliefs), "quotes": sum(len(q) for _, _, q in beliefs)}


def quote_line_problem(quote_line: str) -> Optional[str]:
    """Why a `quote — [[source]]` line is not acceptable evidence, or None."""
    cut = quote_line.rfind(PEOPLE_QUOTE_SOURCE)
    if cut < 0:
        return f"quote without a dated source: {quote_line[:60]}"
    quote = quote_line[:cut].strip()
    link = quote_line[cut + len(PEOPLE_QUOTE_SOURCE):].split("]]", 1)[0].split("|", 1)[0]
    try:
        source = people_evidence_source(link)
    except ValueError as exc:
        return str(exc)
    if not source.exists():
        return f"source [[{link}]] not found"
    if not quote_in_source(quote, henry_owned_text(source)):
        return f"quote not found verbatim in Henry's own words in [[{link}]]: {quote[:60]}"
    return None


def split_trail(text: str) -> Tuple[List[str], List[Tuple[str, int, int]]]:
    """A trail's lines and its day sections as (day, heading line, end line), 0-based, end exclusive."""
    lines = text.split("\n")
    starts = [(m.group(1), i) for i, line in enumerate(lines) for m in [TRAIL_DAY_RE.match(line)] if m]
    sections = [
        (day, start, starts[index + 1][1] if index + 1 < len(starts) else len(lines))
        for index, (day, start) in enumerate(starts)
    ]
    return lines, sections


def trail_occasions(text: str) -> List[Dict[str, object]]:
    """Every occasion in a trail: its day, belief id, whether it counts, its note and its quote lines."""
    lines, sections = split_trail(text)
    found: List[Dict[str, object]] = []
    for day, start, end in sections:
        current: Optional[Dict[str, object]] = None
        for line in lines[start + 1:end]:
            occasion = TRAIL_OCCASION_RE.match(line)
            if occasion:
                current = {
                    "day": day,
                    "id": int(occasion.group(1)),
                    "counts": not occasion.group(2),
                    "note": occasion.group(3).strip(),
                    "quotes": [],
                }
                found.append(current)
            elif current is not None and PEOPLE_QUOTE_RE.match(line):
                current["quotes"].append(line.strip()[2:])  # type: ignore[union-attr]
            elif line.strip():
                current = None
    return found


def trail_day_problems(day: str, body: str) -> List[str]:
    """One day's section: quotes are Henry's own words in their source, and every occasion is anchored."""
    if not body.strip():
        return [f"{day}: the section is empty"]
    problems: List[str] = []
    label: Optional[str] = None
    note, quotes = "", 0

    def close() -> None:
        if label is None or quotes:
            return
        links = [link.strip() for link in PAGE_LINK_RE.findall(note) if PEOPLE_EVIDENCE_LINK_RE.match(link.strip())]
        if not links:
            problems.append(f"{day} {label}: an occasion needs a quote or a link to a diary or trace")
        for link in links:
            if not people_evidence_source(link).exists():
                problems.append(f"{day} {label}: cites [[{link}]], which does not exist")

    for line in body.split("\n"):
        occasion = TRAIL_OCCASION_RE.match(line)
        if occasion:
            close()
            label, note, quotes = f"J{occasion.group(1)}{occasion.group(2)}", occasion.group(3), 0
        elif re.match(r"^- \*\*J\d", line):
            problems.append(f"{day}: write an occasion as `- **J12** note` (or `- **J12+** note`): {line[:60]}")
        elif PEOPLE_QUOTE_RE.match(line) and label is not None:
            quotes += 1
            issue = quote_line_problem(line.strip()[2:])
            if issue:
                problems.append(f"{day} {label}: {issue}")
        elif PEOPLE_QUOTE_RE.match(line) and PEOPLE_QUOTE_SOURCE in line:
            problems.append(f"{day}: quote outside an occasion: {line.strip()[:60]}")
        elif line.strip():
            close()
            label = None
    close()
    return problems


def trail_with_day(text: str, day: str, body: str) -> Tuple[str, Optional[str]]:
    """The trail with one day's section set, and the section it replaced. No other line changes."""
    block = [f"## {day}", ""] + body.strip("\n").split("\n") + [""]
    lines, sections = split_trail(text)
    for found_day, start, end in sections:
        if found_day == day:
            old = "\n".join(lines[start:end]).rstrip("\n")
            return "\n".join(lines[:start] + block + lines[end:]), old
        if found_day > day:
            return "\n".join(lines[:start] + block + lines[start:]), None
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines + [""] + block), None


def format_support_days(days: List[str]) -> str:
    """（09-21、10-02）for a belief line; full dates when the occasions span more than one year."""
    unique = sorted(set(days))
    if not unique:
        return ""
    short = len({day[:4] for day in unique}) == 1
    return "（" + "、".join(day[5:] if short else day for day in unique) + "）"


def fill_page_support(text: str, trail: str) -> str:
    """Set each keyed belief's count and dates from the occasions the trail holds for its ids."""
    counted: Dict[int, List[str]] = {}
    for occasion in trail_occasions(trail):
        if occasion["counts"]:
            counted.setdefault(int(occasion["id"]), []).append(str(occasion["day"]))  # type: ignore[arg-type]
    lines = text.split("\n")
    in_evidence = False
    for index, line in enumerate(lines):
        if line.startswith("## "):
            in_evidence = line.strip() == "## 证据"
            continue
        belief = PAGE_KEYED_BELIEF_RE.match(line) if in_evidence else None
        if belief:
            days = [day for key in belief.group(2).split() for day in counted.get(int(key[1:]), [])]
            lines[index] = (
                f"- **{belief.group(1)}** · {belief.group(2)} · 支持 {len(days)}"
                + format_support_days(days)
                + belief.group(3)
            )
    return "\n".join(lines)


def keyed_evidence_check(text: str, evidence: str, trail: str) -> Tuple[Dict[str, int], List[str]]:
    """Check a page against its trail: ids, counts, copied quotes, and the one-read budget."""
    problems: List[str] = []
    occasions = trail_occasions(trail)
    counted: Dict[int, int] = {}
    quotes_by_id: Dict[int, set] = {}
    for occasion in occasions:
        key = int(occasion["id"])  # type: ignore[arg-type]
        counted[key] = counted.get(key, 0) + (1 if occasion["counts"] else 0)
        quotes_by_id.setdefault(key, set()).update(occasion["quotes"])  # type: ignore[arg-type]
    seen: Dict[int, str] = {}
    beliefs = page_quotes = 0
    title, ids = "", None  # type: Tuple[str, Optional[List[int]]]
    for line in evidence.splitlines():
        belief = PAGE_KEYED_BELIEF_RE.match(line)
        if belief:
            beliefs += 1
            title, ids = belief.group(1), [int(key[1:]) for key in belief.group(2).split()]
            for key in ids:
                if key in seen:
                    problems.append(f"J{key} is listed on two beliefs: {seen[key]} / {title}")
                seen[key] = title
            total = sum(counted.get(key, 0) for key in ids)
            stated = int(re.search(r"· 支持 (\d+)", line).group(1))  # type: ignore[union-attr]
            if total < 1:
                problems.append(f"{title}: no counted occasion in the trail for {belief.group(2)}")
            elif stated != total:
                problems.append(f"{title}: 支持 {stated}, but the trail holds {total} occasions")
        elif line.startswith("- "):
            problems.append(f"belief without an id (- **title** · J12 · 支持 N): {line[:60]}")
            ids = None
        elif PEOPLE_QUOTE_RE.match(line) and ids is not None:
            page_quotes += 1
            quote = line.strip()[2:]
            if not any(quote in quotes_by_id.get(key, ()) for key in ids):
                keys = " ".join(f"J{key}" for key in ids)
                problems.append(f"{title}: quote is not in the trail under {keys}: {quote[:60]}")
    if not beliefs:
        problems.append("## 证据 has no beliefs")
    for key in sorted(set(counted) - set(seen)):
        problems.append(f"J{key} is used in the trail but is on no belief of the page")
    size = len(text.encode("utf-8"))
    if size > READ_BUDGET_BYTES:
        problems.append(
            f"the page is {size:,} bytes, over the one-read budget of {READ_BUDGET_BYTES:,}: "
            "move dated detail into the trail, merge beliefs, or close answered questions into the trail"
        )
    stats = {
        "beliefs": beliefs,
        "quotes": page_quotes,
        "trail_days": len(split_trail(trail)[1]),
        "trail_quotes": sum(len(o["quotes"]) for o in occasions),  # type: ignore[arg-type]
    }
    return stats, problems


def people_page_path(slug: str, kind: str = "people") -> Path:
    if not PEOPLE_SLUG_RE.match(slug):
        raise ValueError(f"slug must be lowercase kebab-case: {slug!r}")
    if slug.endswith(TRAIL_SUFFIX):
        raise ValueError(f"slug must not end in {TRAIL_SUFFIX}; that name is the page's trail: {slug!r}")
    return page_dir(kind) / f"{slug}.md"


def page_trail_path(slug: str, kind: str = "people") -> Path:
    return people_page_path(slug, kind).with_name(f"{slug}{TRAIL_SUFFIX}.md")


def page_history_path(path: Path, slug: str, stem: str) -> Path:
    """A free name under the page folder's .history/{slug}/ for a version about to be replaced."""
    history = path.parent / ".history" / slug / f"{stem}.md"
    suffix = 2
    while history.exists():
        history = history.with_name(f"{stem}-{suffix}.md")
        suffix += 1
    return history


def maintain_people_page(
    slug: str,
    text: str,
    base_sha256: Optional[str] = None,
    dry_run: bool = False,
    kind: str = "people",
) -> Dict[str, object]:
    """Create or rewrite one people or book page, keeping the version it replaces.

    When the page has a trail, its belief counts and dates are filled in from
    the trail before it is checked and written.
    """
    path = people_page_path(slug, kind)
    trail_path = page_trail_path(slug, kind)
    trail = read_text(trail_path) if trail_path.exists() else None
    if trail is not None:
        text = fill_page_support(text, trail)
    result: Dict[str, object] = {
        "slug": slug,
        "kind": kind,
        "path": str(path),
        "dry_run": dry_run,
        **validate_people_page(text, kind, trail=trail),
        "history": None,
    }
    if not path.exists():
        if base_sha256 is not None:
            raise ValueError(f"{path.name} does not exist; drop --base-sha256 to create it")
        result["action"] = "created"
        if not dry_run:
            write_text(path, text)
    else:
        current_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if base_sha256 is None:
            raise ValueError(
                f"{path.name} exists; pass --base-sha256 with the sha256 of the version you read "
                f"(shasum -a 256 {shlex.quote(str(path))})"
            )
        if base_sha256 != current_sha:
            raise ValueError(
                f"{path.name} changed since it was read (now {current_sha[:12]}); read it again before rewriting"
            )
        current = read_text(path)
        if current == text:
            result["action"] = "no-op"
            return result
        try:
            old_updated = str(split_people_page(current)[0].get("updated") or "undated")
        except ValueError:
            old_updated = "undated"
        history = page_history_path(path, slug, old_updated)
        result.update(action="updated", history=str(history))
        if not dry_run:
            write_text(history, current)
            write_text(path, text)
    if not dry_run and read_text(path) != text:
        raise RuntimeError(f"read-back of {path} does not match what was written")
    return result


def new_trail_text(slug: str, page_text: str) -> str:
    """The head of a new trail: which page it belongs to and how it is written."""
    name = split_people_page(page_text)[0].get("name") or slug
    return (
        f"---\npage: {slug}\n---\n\n# {name} · 轨迹\n\n"
        f"> 一天一节，只追加，不改旧的；更正写进新的一节。现状和判断清单在 [[{slug}]]。\n"
    )


def write_page_day(
    slug: str,
    day: str,
    body: str,
    page_text: Optional[str] = None,
    base_sha256: Optional[str] = None,
    dry_run: bool = False,
    kind: str = "people",
) -> Dict[str, object]:
    """Write one day's section of a page's trail.

    The page is rewritten too when `page_text` is given; otherwise only its
    counts follow the trail. Everything is checked before anything is written,
    and no other day's section changes.
    """
    path = people_page_path(slug, kind)
    trail_path = page_trail_path(slug, kind)
    day = parse_date_str(day).isoformat()
    body = body.strip("\n")
    heading = TRAIL_DAY_RE.match(body.split("\n", 1)[0])
    if heading:
        if heading.group(1) != day:
            raise ValueError(f"the section is headed {heading.group(1)}, not {day}")
        body = body.partition("\n")[2].strip("\n")
    problems = trail_day_problems(day, body)
    if problems:
        raise ValueError("trail section is invalid:\n- " + "\n- ".join(problems))

    current_page = read_text(path) if path.exists() else None
    if trail_path.exists():
        trail = read_text(trail_path)
    elif current_page is not None:
        raise ValueError(f"{path.name} has no trail yet; split it first with migrate-page-trail")
    elif page_text is None:
        raise ValueError(f"{path.name} does not exist; pass --input-file to create the page with its trail")
    else:
        trail = new_trail_text(slug, page_text)
    if page_text is not None and current_page is not None:
        current_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if base_sha256 is None:
            raise ValueError(
                f"{path.name} exists; pass --base-sha256 with the sha256 of the version you read "
                f"(shasum -a 256 {shlex.quote(str(path))})"
            )
        if base_sha256 != current_sha:
            raise ValueError(
                f"{path.name} changed since it was read (now {current_sha[:12]}); read it again before rewriting"
            )

    new_trail, replaced = trail_with_day(trail, day, body)
    new_page = fill_page_support(page_text if page_text is not None else current_page, new_trail)  # type: ignore[arg-type]
    stats = validate_people_page(new_page, kind, trail=new_trail)
    if replaced == f"## {day}\n\n{body}":
        trail_action = "no-op"
    elif replaced is not None:
        trail_action = "replaced"
    else:
        trail_action = "added" if trail_path.exists() else "created"
    if current_page is None:
        page_action = "created"
    elif new_page == current_page:
        page_action = "unchanged"
    else:
        page_action = "rewritten" if page_text is not None else "counts refreshed"
    result: Dict[str, object] = {
        "slug": slug,
        "kind": kind,
        "day": day,
        "dry_run": dry_run,
        "trail": str(trail_path),
        "trail_action": trail_action,
        "page_action": page_action,
        **stats,
        "history": [],
    }
    if dry_run:
        return result
    history: List[str] = []
    if trail_action != "no-op":
        if replaced is not None:
            kept = page_history_path(path, slug, f"trail-{day}")
            write_text(kept, replaced + "\n")
            history.append(str(kept))
        write_text(trail_path, new_trail)
    if page_action != "unchanged":
        if current_page is not None:
            try:
                old_updated = str(split_people_page(current_page)[0].get("updated") or "undated")
            except ValueError:
                old_updated = "undated"
            kept = page_history_path(path, slug, old_updated)
            write_text(kept, current_page)
            history.append(str(kept))
        write_text(path, new_page)
    if read_text(trail_path) != new_trail or read_text(path) != new_page:
        raise RuntimeError(f"read-back of {path.name} or its trail does not match what was written")
    result["history"] = history
    return result


def trail_tail_plan(trail_path: Path, days: int = TRAIL_READ_DAYS) -> Optional[Dict[str, object]]:
    """Where the last few days of a trail start, kept within one read."""
    if not trail_path.exists():
        return None
    lines, sections = split_trail(read_text(trail_path))
    if not sections:
        return None
    for count in range(min(days, len(sections)), 0, -1):
        start = sections[-count][1]
        size = len("\n".join(lines[start:]).encode("utf-8"))
        if size <= READ_BUDGET_BYTES or count == 1:
            break
    shown = trail_path.relative_to(ROOT).as_posix() if trail_path.is_relative_to(ROOT) else str(trail_path)
    return {"path": shown, "start": start + 1, "days": count, "bytes": size, "total_days": len(sections)}


def quote_line_day(quote_line: str) -> Optional[str]:
    """The date of the diary or trace a quote line cites."""
    cut = quote_line.rfind(PEOPLE_QUOTE_SOURCE)
    if cut < 0:
        return None
    link = quote_line[cut + len(PEOPLE_QUOTE_SOURCE):].split("]]", 1)[0].split("|", 1)[0]
    m = PEOPLE_EVIDENCE_LINK_RE.match(link.strip())
    return m.group(1) if m else None


def migrate_page_to_trail(slug: str, text: str, plan: Dict[str, object], today: str) -> Dict[str, object]:
    """Split a page that was rewritten whole into a page and a trail, dropping nothing.

    Answer paragraphs that open with a date become that day's account; the plan
    says where the others go ("page", "preamble" or a date). Each belief gets an
    id in page order. Its quotes move to the day of the source they cite, and
    the days named in its support note are the occasions that count, unless the
    plan lists them. The old belief lines are kept verbatim at the head of the
    trail. Every non-empty line of the old page must reappear in the new page or
    the trail.
    """
    fields = split_people_page(text)[0]
    lines = text.split("\n")
    marks = {title: i for i, line in enumerate(lines) for title in ("答案", "证据", "悬着的") if line.strip() == f"## {title}"}
    if sorted(marks, key=marks.get) != ["答案", "证据", "悬着的"]:  # type: ignore[arg-type]
        raise ValueError("page needs ## 答案, ## 证据 and ## 悬着的, in that order")
    head = lines[:marks["答案"]]
    answer = lines[marks["答案"] + 1:marks["证据"]]
    evidence = lines[marks["证据"] + 1:marks["悬着的"]]
    tail = lines[marks["悬着的"]:]
    year = str(fields.get("updated") or today)[:4]
    paragraph_plan = {str(k): str(v) for k, v in dict(plan.get("paragraphs") or {}).items()}  # type: ignore[call-overload]
    occasion_plan = dict(plan.get("occasions") or {})  # type: ignore[call-overload]
    page_quotes = int(plan.get("page_quotes") or 0)  # type: ignore[call-overload]

    paragraphs: List[List[str]] = []
    for line in answer:
        if not line.strip():
            paragraphs.append([])
        elif paragraphs and paragraphs[-1]:
            paragraphs[-1].append(line)
        else:
            paragraphs.append([line])
    paragraphs = [p for p in paragraphs if p]
    undecided: List[str] = []
    on_page: List[str] = []
    preamble: List[str] = []
    narrative: Dict[str, List[str]] = {}
    for number, paragraph in enumerate(paragraphs, 1):
        body = "\n".join(paragraph)
        opening = re.match(r"^\[\[(\d{4}-\d{2}-\d{2})\]\]", paragraph[0])
        target = paragraph_plan.get(str(number)) or (opening.group(1) if opening else None)
        if target == "page":
            on_page.append(body)
        elif target == "preamble":
            preamble.append(body)
        elif target and re.fullmatch(r"\d{4}-\d{2}-\d{2}", target):
            narrative.setdefault(parse_date_str(target).isoformat(), []).append(body)
        else:
            undecided.append(f"{number}: {paragraph[0][:40]}")
    if undecided:
        raise ValueError(
            "the plan must place these answer paragraphs (page, preamble, or a date):\n- " + "\n- ".join(undecided)
        )

    intro: List[str] = []
    beliefs: List[Dict[str, object]] = []
    for line in evidence:
        belief = PEOPLE_BELIEF_RE.match(line)
        if belief:
            beliefs.append({
                "line": line,
                "title": belief.group(1),
                "stated": int(belief.group(2)),
                "note": line[belief.end():],
                "quotes": [],
            })
        elif PEOPLE_QUOTE_RE.match(line) and beliefs:
            beliefs[-1]["quotes"].append(line.strip()[2:])  # type: ignore[union-attr]
        elif line.strip() and not beliefs:
            intro.append(line)
        elif line.strip():
            raise ValueError(f"evidence line is neither a belief nor a quote: {line[:60]}")

    occasions: Dict[str, List[Tuple[int, bool, str, List[str]]]] = {}
    mismatches: List[Dict[str, object]] = []
    belief_lines: List[str] = []
    for key, belief in enumerate(beliefs, 1):
        by_day: Dict[str, List[str]] = {}
        for quote in belief["quotes"]:  # type: ignore[union-attr]
            day = quote_line_day(quote)
            if day is None:
                raise ValueError(f"{belief['title']}: quote without a dated source: {quote[:60]}")
            by_day.setdefault(day, []).append(quote)
        planned = occasion_plan.get(f"J{key}") or {}
        anchors = dict(planned.get("anchors") or {})  # type: ignore[union-attr]
        if planned.get("count") is not None:  # type: ignore[union-attr]
            counted = [parse_date_str(str(day)).isoformat() for day in planned["count"]]  # type: ignore[index]
        else:
            named = []
            for month, dom in re.findall(r"(?<![\d-])(\d{2})-(\d{2})(?![\d-])", str(belief["note"])):
                if 1 <= int(month) <= 12 and 1 <= int(dom) <= 31 and f"{year}-{month}-{dom}" not in named:
                    named.append(f"{year}-{month}-{dom}")
            counted = named or list(by_day)
        if len(counted) != belief["stated"]:
            mismatches.append({
                "id": f"J{key}",
                "title": belief["title"],
                "stated": belief["stated"],
                "counted": counted,
                "quote_days": sorted(by_day),
            })
        for day in sorted(set(counted) | set(by_day)):
            quotes = by_day.get(day, [])
            note = str(belief["title"])
            unquoted = f"{note}（拆页时按旧页的支持说明记这一次，没有摘原话）[[{anchors.get(day, day)}]]"
            occasions.setdefault(day, []).append((key, day in counted, note if quotes else unquoted, quotes))
            # A day the plan lists more than once held that many separate occasions.
            for _ in range(counted.count(day) - 1):
                occasions[day].append((key, True, unquoted.replace("记这一次", "记同一天的另一次"), []))
        belief_lines.append(f"- **{belief['title']}** · J{key} · 支持 0")
        belief_lines += [f"  - {quote}" for quote in belief["quotes"][:page_quotes]]  # type: ignore[index]

    trail_lines = new_trail_text(slug, text).split("\n")
    for body in preamble:
        trail_lines += [body, ""]
    trail_lines += [
        "## 拆页前的判断清单",
        "",
        f"> {today} 把整页拆成页和轨迹时，旧页「证据」里每条判断的原文，按 J1、J2… 的顺序，留作回查。",
        "",
    ]
    for key, belief in enumerate(beliefs, 1):
        trail_lines += [f"J{key}", str(belief["line"])]
    trail_lines.append("")
    trail = "\n".join(trail_lines)
    for day in sorted(set(narrative) | set(occasions)):
        section: List[str] = []
        for body in narrative.get(day, []):
            section += [body, ""]
        for key, counts, note, quotes in sorted(occasions.get(day, []), key=lambda item: item[0]):
            section.append(f"- **J{key}{'' if counts else '+'}** {note}")
            section += [f"  - {quote}" for quote in quotes]
        trail = trail_with_day(trail, day, "\n".join(section).strip("\n"))[0]

    page_lines = head + ["## 答案", ""]
    for body in on_page:
        page_lines += [body, ""]
    page_lines += ["## 证据", ""] + (intro + [""] if intro else []) + belief_lines + [""] + tail
    page = fill_page_support("\n".join(page_lines), trail)

    kept = {line.rstrip() for line in (page + "\n" + trail).split("\n")}
    lost = [line for line in lines if line.strip() and line.rstrip() not in kept]
    problems: List[str] = []
    trail_all, sections = split_trail(trail)
    for day, start, end in sections:
        problems += trail_day_problems(day, "\n".join(trail_all[start + 1:end]))
    stats: Dict[str, int] = {}
    try:
        stats = validate_people_page(page, trail=trail)
    except ValueError as exc:
        problems += str(exc).replace(TRAIL_PAGE_HINT, "").split("\n- ")[1:]
    return {
        "page": page,
        "trail": trail,
        "lost_lines": lost,
        "mismatches": mismatches,
        "problems": problems,
        "stats": stats,
        "bytes": {
            "old_page": len(text.encode("utf-8")),
            "page": len(page.encode("utf-8")),
            "trail": len(trail.encode("utf-8")),
        },
    }


def cmd_migrate_page_trail(args: argparse.Namespace) -> None:
    path = people_page_path(args.slug)
    trail_path = page_trail_path(args.slug)
    if not path.exists():
        raise FileNotFoundError(f"page not found: {path}")
    if trail_path.exists():
        raise ValueError(f"{trail_path.name} already exists; this page has been split")
    text = read_text(path)
    plan = json.loads(read_text(Path(args.plan).expanduser())) if args.plan else {}
    result = migrate_page_to_trail(args.slug, text, plan, datetime.now().date().isoformat())
    page, trail = str(result.pop("page")), str(result.pop("trail"))
    blocked = bool(result["lost_lines"] or result["mismatches"] or result["problems"])
    result["dry_run"] = bool(args.dry_run)
    if args.out_dir:
        out = Path(args.out_dir).expanduser()
        out.mkdir(parents=True, exist_ok=True)
        write_text(out / path.name, page)
        write_text(out / trail_path.name, trail)
        result["written_to"] = str(out)
    elif not args.dry_run:
        if blocked:
            print(json.dumps(result, ensure_ascii=False, indent=2))
            raise ValueError("nothing written: resolve lost lines, count mismatches and problems first (see the plan file)")
        old_updated = str(split_people_page(text)[0].get("updated") or "undated")
        history = page_history_path(path, args.slug, old_updated)
        write_text(history, text)
        write_text(trail_path, trail)
        write_text(path, page)
        if read_text(path) != page or read_text(trail_path) != trail:
            raise RuntimeError(f"read-back of {path.name} or its trail does not match what was written")
        result["history"] = str(history)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_maintain_page(args: argparse.Namespace) -> None:
    page_text = read_text(Path(args.input_file).expanduser()) if args.input_file else None
    if bool(args.day) != bool(args.day_file):
        raise ValueError("--day and --day-file go together")
    if args.day:
        result = write_page_day(
            args.slug,
            args.day,
            read_text(Path(args.day_file).expanduser()),
            page_text=page_text,
            base_sha256=args.base_sha256,
            dry_run=bool(args.dry_run),
            kind=args.kind,
        )
    elif page_text is None:
        raise ValueError("pass --input-file (the page), or --day with --day-file (one trail section), or both")
    else:
        result = maintain_people_page(
            args.slug,
            page_text,
            base_sha256=args.base_sha256,
            dry_run=bool(args.dry_run),
            kind=args.kind,
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))


def people_alias_pattern(names: List[str]) -> "re.Pattern[str]":
    """One pattern per page, longest name first, so overlapping aliases count once."""
    parts = []
    for name in sorted(set(names), key=len, reverse=True):
        escaped = re.escape(name)
        parts.append(escaped if CJK_RE.search(name) else rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])")
    return re.compile("|".join(parts), re.IGNORECASE)


def topic_registry_entries() -> List[Dict[str, object]]:
    """Standing topic/health files registered in journal/topics/00-index.md."""
    index_path = page_dir("topics") / "00-index.md"
    if not index_path.is_file():
        return []
    entries: List[Dict[str, object]] = []
    for raw_line in read_text(index_path).splitlines():
        line = raw_line.strip()
        if not (line.startswith("|") and line.endswith("|")):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) < 4:
            continue
        slug, name, rel_path, aliases_raw = cells[0], cells[1], cells[2], cells[3]
        if not slug or slug.lower() == "slug" or set(slug.replace("-", "")) == set():
            continue
        if not PEOPLE_SLUG_RE.match(slug):
            continue
        rel_clean = rel_path.strip().strip("`")
        if not rel_clean:
            continue
        resolved = (ROOT / rel_clean).resolve()
        try:
            resolved.relative_to(ROOT.resolve())
        except ValueError:
            entries.append({"slug": slug, "name": name or slug, "path": ROOT / rel_clean, "relpath": rel_clean, "error": "path escapes vault root"})
            continue
        if not resolved.is_file():
            entries.append({"slug": slug, "name": name or slug, "path": resolved, "relpath": rel_clean, "error": f"registered file not found: {rel_clean}"})
            continue
        aliases = [
            token.strip()
            for token in re.split(r"[,，、;；]+", aliases_raw)
            if token.strip()
        ]
        entries.append({
            "slug": slug,
            "name": name or slug,
            "path": resolved,
            "relpath": rel_clean,
            "aliases": aliases,
        })
    return entries


def light_people_roster_entries() -> List[Dict[str, object]]:
    """Lightweight acquaintance rows in journal/people/00-index.md under ## 轻档."""
    index_path = page_dir("people") / "00-index.md"
    if not index_path.is_file():
        return []
    text = read_text(index_path)
    in_section = False
    entries: List[Dict[str, object]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith("## "):
            in_section = line.startswith("## 轻档")
            continue
        if not in_section or not (line.startswith("|") and line.endswith("|")):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) < 2:
            continue
        label = cells[0]
        if not label or "称呼" in label or set(label.replace("-", "")) == set():
            continue
        raw_aliases = [
            token.strip()
            for token in re.split(r"[/,，、（）()]+", label)
            if token.strip()
        ]
        aliases = [a for a in raw_aliases if not people_alias_problem(a)]
        case_sensitive_aliases = [
            a for a in raw_aliases
            if people_alias_problem(a) and LIGHT_ROSTER_SHORT_INITIAL_RE.fullmatch(a)
        ]
        if aliases or case_sensitive_aliases:
            entries.append({
                "label": label,
                "aliases": aliases,
                "case_sensitive_aliases": case_sensitive_aliases,
                "path": index_path,
            })
    return entries


def pages_mentioned(target: date) -> List[Dict[str, object]]:
    """People, book, and topic pages (plus light people roster) mentioned in Henry's own words that day."""
    pages = [
        (kind, p)
        for kind in PAGE_KINDS
        if page_dir(kind).is_dir()
        for p in sorted(page_dir(kind).glob("*.md"))
        if p.name != "00-index.md" and not p.stem.endswith(TRAIL_SUFFIX)
    ]
    registered_topics = topic_registry_entries()
    light_roster = light_people_roster_entries()
    if not pages and not registered_topics and not light_roster:
        return []
    sources = [journal_path_for_date(target)]
    sources += day_trace_paths(target)
    text = "\n".join(henry_owned_text(source) for source in sources if source.exists())
    # Sender names provide relationship context; quoted forwards are not Henry's words.
    wechat = wechat_import.read_day(ROOT, target)['messages']
    text += '\n' + '\n'.join(m['sender'] + '\n' + (m['body'].split('[Chat History]', 1)[0] if m['sender'] == TRACE_USER else '') for m in wechat)
    found: List[Dict[str, object]] = []
    seen_topic_slugs: set = set()
    seen_topic_paths: set = set()
    for kind, page in pages:
        try:
            fields, _ = split_people_page(read_text(page))
            names = [str(fields["name"])] + [str(a) for a in fields.get("aliases") or []]
            names = [n for n in names if not people_alias_problem(n)]
            mentions = len(people_alias_pattern(names).findall(text)) if names else 0
        except (KeyError, ValueError) as exc:
            found.append({"kind": kind, "slug": page.stem, "path": page, "error": str(exc) or type(exc).__name__})
            continue
        if kind == "topics":
            seen_topic_slugs.add(page.stem)
            seen_topic_paths.add(str(page.resolve()))
        if mentions:
            item: Dict[str, object] = {"kind": kind, "slug": page.stem, "path": page, "name": fields["name"], "mentions": mentions}
            if kind == "topics":
                item["relpath"] = page.relative_to(ROOT).as_posix() if page.is_relative_to(ROOT) else str(page)
            found.append(item)
    for entry in registered_topics:
        slug = str(entry["slug"])
        entry_path = Path(str(entry["path"]))
        if slug in seen_topic_slugs or str(entry_path.resolve()) in seen_topic_paths:
            continue
        if "error" in entry:
            found.append({"kind": "topics", "slug": slug, "path": entry_path, "error": entry["error"]})
            continue
        names = [str(entry["name"])] + [str(a) for a in entry.get("aliases") or []]  # type: ignore[union-attr]
        names = [n for n in names if not people_alias_problem(n)]
        mentions = len(people_alias_pattern(names).findall(text)) if names else 0
        if mentions:
            seen_topic_slugs.add(slug)
            seen_topic_paths.add(str(entry_path.resolve()))
            found.append({
                "kind": "topics",
                "slug": slug,
                "path": entry_path,
                "relpath": str(entry.get("relpath") or entry_path),
                "name": entry["name"],
                "mentions": mentions,
            })
    for entry in light_roster:
        aliases = [str(a) for a in entry.get("aliases") or []]  # type: ignore[union-attr]
        cs_aliases = [str(a) for a in entry.get("case_sensitive_aliases") or []]  # type: ignore[union-attr]
        mentions = len(people_alias_pattern(aliases).findall(text)) if aliases else 0
        if cs_aliases:
            cs_pattern = re.compile(
                "|".join(rf"(?<![A-Za-z0-9]){re.escape(a)}(?![A-Za-z0-9])" for a in sorted(set(cs_aliases), key=len, reverse=True))
            )
            mentions += len(cs_pattern.findall(text))
        if mentions:
            found.append({
                "kind": "light-people",
                "slug": "00-index",
                "path": Path(str(entry["path"])),
                "name": entry["label"],
                "mentions": mentions,
            })
    return sorted(found, key=lambda item: -int(item.get("mentions", 0)))  # type: ignore[arg-type]


def format_pages_mentioned(found: List[Dict[str, object]]) -> List[str]:
    lines = []
    for kind, spec in PAGE_KINDS.items():
        of_kind = [item for item in found if item.get("kind", "people") == kind]
        readable = [item for item in of_kind if "error" not in item]
        if readable:
            if kind == "topics":
                formatted = ", ".join(
                    f"{item['slug']} ({item['name']} → {item.get('relpath') or item['path']} ×{item['mentions']})"
                    for item in readable
                )
            else:
                formatted = ", ".join(f"{item['slug']} ({item['name']} ×{item['mentions']})" for item in readable)
            lines.append(f"{spec['label']} pages mentioned today (read before the analysis): {formatted}")
        for item in of_kind:
            if "error" in item:
                lines.append(f"{spec['label']} page {item['slug']} could not be read: {item['error']}")
        for item in readable:
            page = Path(str(item["path"]))
            tail = trail_tail_plan(page.with_name(f"{page.stem}{TRAIL_SUFFIX}.md"))
            if tail:
                lines.append(
                    f"- {item['slug']} has a trail: after the page, read {tail['path']} lines {tail['start']}-end "
                    f"(last {tail['days']} of {tail['total_days']} days, {tail['bytes']:,} bytes)"
                )
    light = [item for item in found if item.get("kind") == "light-people" and "error" not in item]
    if light:
        lines.append(
            "Light people roster mentioned today (see journal/people/00-index.md): "
            + ", ".join(f"{item['name']} (×{item['mentions']})" for item in light)
        )
    return lines


def split_life_board_track_sections(board_text: str) -> List[Tuple[str, str]]:
    sections: List[Tuple[str, str]] = []
    matches = list(re.finditer(r"(?m)^##\s+(.+?)\s*$", board_text))
    for idx, match in enumerate(matches):
        title = match.group(1).strip()
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(board_text)
        if title.lower() == "seeds":
            continue
        sections.append((title, board_text[start:end]))
    return sections


def validate_life_board_text(board_text: str) -> None:
    if "# Life Board" not in board_text:
        raise ValueError("Life Board heading not found")

    tracks = split_life_board_track_sections(board_text)
    if not tracks:
        raise ValueError("No Life Board track sections found")

    required_fields = [
        ("Active question", r"(?im)^-\s+\*\*Active question\*\*:"),
        ("Next artifact", r"(?im)^-\s+\*\*Next artifact\*\*:"),
        ("Stop condition", r"(?im)^-\s+\*\*Stop condition\*\*:"),
        ("Status", r"(?im)^-\s+\*\*Status\*\*:"),
    ]
    for title, body in tracks:
        for field_name, pattern in required_fields:
            if not re.search(pattern, body):
                raise ValueError(f"Track '{title}' missing field: {field_name}")
        m = LIFE_BOARD_STATUS_RE.search(body)
        if not m or m.group(1) not in LIFE_BOARD_ALLOWED_STATUSES:
            raise ValueError(f"Track '{title}' has invalid status")


def set_life_board_last_updated(board_text: str, target: date) -> str:
    line = f"*Last updated: [[{target.isoformat()}]]*"
    if LIFE_BOARD_LAST_UPDATED_RE.search(board_text):
        return LIFE_BOARD_LAST_UPDATED_RE.sub(line, board_text).rstrip() + "\n"
    return board_text.rstrip() + "\n\n---\n\n" + line + "\n"


def stage_life_board_patch(target: date, patch_text: str) -> Path:
    body = patch_text.strip()
    if not body:
        raise ValueError("Pending Life Board patch input cannot be empty")
    proposed_line = f"> Proposed: [[{target.isoformat()}]]"
    if LIFE_BOARD_PENDING_PROPOSED_RE.search(body):
        rendered = LIFE_BOARD_PENDING_PROPOSED_RE.sub(proposed_line, body, count=1).rstrip() + "\n"
    else:
        header = (
            "# Life Board Pending Patch\n\n"
            f"{proposed_line}\n"
            "> Status: optional preview. Routine updates go directly to the board.\n\n"
        )
        rendered = header + body + "\n"
    out_path = life_board_pending_patch_path()
    write_text(out_path, rendered)
    return out_path


def clear_life_board_patch() -> bool:
    path = life_board_pending_patch_path()
    if path.exists():
        path.unlink()
        return True
    return False


def cmd_stage_life_board_patch(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date)
    input_path = Path(args.input_file)
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")
    out_path = stage_life_board_patch(target, read_text(input_path))
    print(str(out_path))


def cmd_clear_life_board_patch(args: argparse.Namespace) -> None:
    path = life_board_pending_patch_path()
    cleared = clear_life_board_patch()
    print(f"Cleared pending patch: {path}" if cleared else f"No pending patch to clear: {path}")


def cmd_writeback_life_board(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date)
    input_path = Path(args.input_file)
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")
    board_text = read_text(input_path)
    validate_life_board_text(board_text)
    updated = set_life_board_last_updated(board_text, target)
    validate_life_board_text(updated)
    if len(updated.encode("utf-8")) > READ_BUDGET_BYTES:
        raise ValueError("Life Board exceeds 24 KB. Archive closed tracks and trim high-frequency detail.")
    base = getattr(args, "base_sha256", None)
    history = JOURNAL_DIR / ".history" / "life-board"
    with _maintenance_lock(history):
        original = LIFE_BOARD_FILE.read_bytes() if LIFE_BOARD_FILE.exists() else None
        if base is not None and (original is None or hashlib.sha256(original).hexdigest() != base):
            raise ValueError("Life Board changed since the audit. Reread it and merge the changes.")
        if original != updated.encode("utf-8"):
            if original is not None:
                print(f"Previous board: {_save_previous(LIFE_BOARD_FILE, history, target, original)}")
                if LIFE_BOARD_FILE.read_bytes() != original:
                    raise ValueError("Life Board changed while saving. Reread it and merge the changes.")
            _write_text_atomic(LIFE_BOARD_FILE, updated)
            if read_text(LIFE_BOARD_FILE) != updated:
                raise OSError("Life Board verification failed")
        print(str(LIFE_BOARD_FILE))
        # Preserve independent preview requests during routine, hash-checked writes.
        if base is None and clear_life_board_patch():
            print(f"Cleared pending patch: {life_board_pending_patch_path()}")


def cmd_flush_inbox(args: argparse.Namespace) -> None:
    try:
        from scripts import inbox_flush
    except ModuleNotFoundError:  # python3 scripts/copilot.py
        import inbox_flush

    target = parse_date_or_today(args.date)
    history = ROOT / "journal" / ".history" / "inbox"
    with nullcontext() if args.dry_run else _maintenance_lock(history):
        moves = []
        if args.input_file is not None:
            manifest = json.loads(read_text(Path(args.input_file).expanduser()))
            moves = inbox_flush.plan_moves(ROOT, manifest)
            for move in moves:
                print(f"{move.source.relative_to(ROOT.resolve())} -> "
                      f"{move.destination.relative_to(ROOT.resolve())} [{move.sha256}]")

        def publish(log: Path, content: str) -> None:
            if not moves and log.exists():
                print(f"Previous log: {_save_previous(log, history, target, log.read_bytes())}")
            _write_text_atomic(log, content)

        status = inbox_flush.flush(ROOT, target, moves, publish, dry_run=args.dry_run)
        print(f"Flush log: {status} ({len(moves)} files, newest first)")


def render_diary_from_template(target_date: date) -> str:
    """Create a diary from the daily-log template for *target_date*.

    The template no longer contains a creation-time field. The {{time:HH:mm}}
    replacement is kept as a harmless no-op for backward compatibility with
    older template copies that still carry the placeholder.
    """
    template_path = TEMPLATES_DIR / "daily-log.md"
    template = read_text(template_path)
    rendered = template.replace("{{date:YYYY-MM-DD}}", target_date.isoformat())
    rendered = rendered.replace("{{time:HH:mm}}", "")
    return rendered


def write_daily_suggestion(
    journal_text: str,
    content: str,
    source_date: date,
    force: bool = False,
) -> str:
    """Write or update the ``## 🧭 Daily Suggestion`` section.

    Idempotent: re-running with the same *source_date* replaces the body.
    Refuses to overwrite when the section already holds content from a
    different source unless *force* is True.
    """
    marker = "## 🧭 Daily Suggestion"
    provenance = f"> Generated from [[{source_date.isoformat()}]] diary analysis."
    block = f"{provenance}\n\n{content.strip()}"

    if marker in journal_text:
        idx = journal_text.find(marker)
        body_start = idx + len(marker)
        after = journal_text[body_start:]
        next_h2 = re.search(r"(?m)^## ", after)
        body_end = body_start + next_h2.start() if next_h2 else len(journal_text)
        existing = journal_text[body_start:body_end].strip()

        if existing:
            existing_source = re.search(
                r"> Generated from \[\[(\d{4}-\d{2}-\d{2})\]\]", existing
            )
            if existing_source:
                if existing_source.group(1) == source_date.isoformat():
                    # Same source — replace body (idempotent re-run).
                    return (
                        journal_text[:body_start].rstrip()
                        + "\n\n"
                        + block
                        + "\n"
                        + journal_text[body_end:]
                    )
                # Different source
                if not force:
                    raise ValueError(
                        f"Daily Suggestion already has content from "
                        f"{existing_source.group(1)}. Use --force to overwrite."
                    )
            elif not force:
                raise ValueError(
                    "Daily Suggestion contains content without provenance. "
                    "Use --force to overwrite."
                )
        # Replace body (empty section or forced overwrite).
        return (
            journal_text[:body_start].rstrip()
            + "\n\n"
            + block
            + "\n"
            + journal_text[body_end:]
        )

    # Section does not exist — insert before Thoughts & Reflections if present.
    tr_idx = journal_text.find("## 💭 Thoughts & Reflections")
    if tr_idx != -1:
        return (
            journal_text[:tr_idx].rstrip()
            + "\n\n"
            + marker
            + "\n\n"
            + block
            + "\n\n"
            + journal_text[tr_idx:]
        )
    # No Thoughts section either — append at end.
    return journal_text.rstrip() + "\n\n" + marker + "\n\n" + block + "\n"


def cmd_writeback_daily_suggestion(args: argparse.Namespace) -> None:
    source_date = parse_date_str(args.source_date)
    target_date = source_date + timedelta(days=1)
    input_path = Path(args.input_file)
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")
    content = read_text(input_path).strip()
    if not content:
        raise ValueError("Input file is empty")

    jp = journal_path_for_date(target_date)
    journal_text = read_text(jp) if jp.exists() else render_diary_from_template(target_date)
    updated = write_daily_suggestion(journal_text, content, source_date, force=args.force)
    write_text(jp, updated)
    print(str(jp))


def filter_existing_h3_blocks(existing: str, addition: str) -> str:
    blocks = re.split(r"(?m)(?=^### )", addition.strip())
    kept: List[str] = []
    for block in blocks:
        stripped = block.strip()
        if not stripped:
            continue
        first_line = stripped.splitlines()[0].strip()
        if first_line.startswith("### ") and first_line in existing:
            continue
        kept.append(stripped)
    return "\n\n".join(kept).strip()


COLOUR_SECTION = "## 🎨 Colour of the Day"
CODEX_BIN_CANDIDATES = (
    "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
    str(Path.home() / ".codex/plugins/.plugin-appserver/codex-cli/bin/codex"),
)


def find_codex_bin() -> str:
    for candidate in (os.environ.get("CODEX_BIN"), shutil.which("codex"), *CODEX_BIN_CANDIDATES):
        if candidate and Path(candidate).exists():
            return candidate
    raise FileNotFoundError("codex CLI not found; set CODEX_BIN")


def split_colour_brief(text: str) -> Tuple[str, str]:
    """Split a brief into (reading, prompt); the prompt is everything under `## Prompt`."""
    m = re.search(r"(?m)^## Prompt\s*$", text)
    if not m:
        raise ValueError("brief needs a `## Prompt` heading")
    prompt = text[m.end():].strip()
    if not prompt:
        raise ValueError("`## Prompt` section is empty")
    reading = re.sub(r"(?m)^## Reading\s*$", "", text[: m.start()]).strip()
    return reading, prompt


COPILOT_MARKER = "## What Life Copilot Said"
COLOUR_IMAGE_RE = re.compile(r"!\[Colour of the Day\]\([^)\n]*\)[ \t]*\n?")


def upsert_colour_image(journal_text: str, embed: str) -> str:
    """Put the painting right under the Copilot heading, so it is seen just before the reply.

    Any earlier copy of the painting is removed, including the old standalone section.
    """
    text = journal_text
    old_section = re.search(rf"(?m)^{re.escape(COLOUR_SECTION)}\s*$", text)
    if old_section:
        nxt = re.search(r"(?m)^## ", text[old_section.end():])
        end = old_section.end() + nxt.start() if nxt else len(text)
        text = text[: old_section.start()] + text[end:]
    text = COLOUR_IMAGE_RE.sub("", text)
    m = re.search(rf"(?m)^{re.escape(COPILOT_MARKER)}[ \t]*\n", text)
    if not m:
        raise ValueError(f"marker not found: {COPILOT_MARKER}; write the reply before painting")
    rest = text[m.end():].lstrip("\n")
    return text[: m.end()] + "\n" + embed + "\n\n" + rest


# Image generation sometimes answers HTTP 429 (Too Many Requests). A rate-limited attempt is
# tried once more after this many seconds; any other failure is not retried.
PAINT_RETRY_WAIT = 300
RATE_LIMITED_RE = re.compile(r"\b429\b|too many requests|rate[ _-]?limit", re.IGNORECASE)


class NoImageError(RuntimeError):
    """Codex finished without an image; `reason` is what it (and its session log) said."""

    def __init__(self, thread_id: str, reason: str):
        super().__init__(f"codex thread {thread_id} produced no image; Codex said: {reason}")
        self.reason = reason


def codex_image_error(thread_id: str) -> str:
    """The image tool's own error line from the Codex session log, or '' when there is none."""
    try:
        log = read_text(codex_session_file_for_thread(thread_id))
    except OSError:
        return ""
    m = re.search(r'image generation failed: [^:\\\n"]+', log)
    return m.group(0).strip() if m else ""


def generate_image_with_codex(prompt: str, timeout: int = 600) -> Path:
    """Paint with Codex; when the attempt was rate limited, wait and try exactly once more."""
    try:
        return paint_once_with_codex(prompt, timeout)
    except NoImageError as exc:
        if not RATE_LIMITED_RE.search(exc.reason):
            raise
        print(f"{exc}\nrate limited; trying once more in {PAINT_RETRY_WAIT}s", file=sys.stderr, flush=True)
        time.sleep(PAINT_RETRY_WAIT)
    return paint_once_with_codex(prompt, timeout)


def paint_once_with_codex(prompt: str, timeout: int) -> Path:
    """Ask Codex to run its built-in image_gen once with the prompt verbatim; return the PNG."""
    instruction = (
        "Call the built-in image_gen tool exactly once with only prompt and "
        "transparent_background=false. Do not pass a size field; the prompt itself "
        "determines the composition. Pass the text between the markers below verbatim. "
        "Do not rewrite, extend or comment on it, "
        "do not read any files, and do nothing else. If the image was generated, reply only "
        "with DONE. If the tool returned an error, do not call it again; reply only with "
        "FAILED: and the error's first line, leaving out any HTML.\n\n"
        f"<<<PROMPT\n{prompt}\nPROMPT>>>"
    )
    workdir = Path(os.environ.get("TMPDIR", "/tmp")) / "life-copilot-paint"
    workdir.mkdir(parents=True, exist_ok=True)
    cmd = [
        find_codex_bin(), "exec", "--skip-git-repo-check", "--json",
        "-s", "read-only", "-c", 'model_reasoning_effort="low"',
        "-C", str(workdir), instruction,
    ]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    thread_id = None
    for line in proc.stdout.splitlines():
        if line.startswith("{") and '"thread.started"' in line:
            thread_id = json.loads(line).get("thread_id")
            break
    if not thread_id:
        raise RuntimeError(f"codex exec gave no thread id (exit {proc.returncode}): {proc.stderr[-800:]}")
    images = sorted(
        (CODEX_HOME / "generated_images" / thread_id).glob("*.png"),
        key=lambda p: p.stat().st_mtime,
    )
    if not images:
        # Codex is asked to reply FAILED with the error; the session log backs that up
        # (a bare DONE once hid a rate limit).
        replies = [
            json.loads(line).get("item", {}).get("text", "")
            for line in proc.stdout.splitlines()
            if line.startswith("{") and '"agent_message"' in line
        ]
        reason = replies[-1] if replies else proc.stdout[-800:]
        tool_error = codex_image_error(thread_id)
        if tool_error and tool_error not in reason:
            reason = f"{reason} [{tool_error}]"
        raise NoImageError(thread_id, reason)
    return images[-1]


def cmd_paint_day(args: argparse.Namespace) -> None:
    if args.draft_out and args.use_image:
        raise ValueError("cannot combine --draft-out and --use-image")
    reading, prompt = split_colour_brief(read_text(Path(args.input_file)))

    if args.draft_out:
        draft_path = Path(args.draft_out).expanduser()
        if args.dry_run:
            print(f"would paint draft {draft_path}\n--- prompt ---\n{prompt}")
            return
        source = generate_image_with_codex(prompt)
        draft_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, draft_path)
        print(f"source: {source}", file=sys.stderr)
        print(str(draft_path))
        return

    if not args.date:
        raise ValueError("--date is required unless --draft-out is specified")
    target = parse_date_str(args.date)
    jp = journal_path_for_date(target)
    if not jp.exists():
        raise FileNotFoundError(f"Journal not found: {jp}")

    out_dir = JOURNAL_DIR / "paintings" / target.strftime("%Y") / target.strftime("%m")
    image_path = out_dir / f"{target.isoformat()}-colour.png"
    brief_path = out_dir / f"{target.isoformat()}-colour-prompt.md"
    if image_path.exists() and not args.force:
        raise FileExistsError(f"{image_path} exists; pass --force to paint again")

    if args.use_image:
        source = Path(args.use_image).expanduser().resolve()
        if not source.exists():
            raise FileNotFoundError(f"Image not found: {source}")
        if args.dry_run:
            print(f"would embed {source} as {image_path}\n--- prompt ---\n{prompt}")
            return
    else:
        if args.dry_run:
            print(f"would paint {image_path}\n--- prompt ---\n{prompt}")
            return
        source = generate_image_with_codex(prompt)

    out_dir.mkdir(parents=True, exist_ok=True)
    if image_path.exists():
        image_path.rename(image_path.with_name(f"{image_path.stem}-{datetime.now():%Y%m%d%H%M%S}.png"))
    shutil.copy2(source, image_path)
    write_text(
        brief_path,
        f"---\ndate: {target.isoformat()}\nimage: {image_path.name}\nsource: {source}\n---\n\n"
        f"## Reading\n\n{reading or '(none)'}\n\n## Prompt\n\n{prompt}\n",
    )
    rel = Path(os.path.relpath(image_path, jp.parent)).as_posix()
    write_text(jp, upsert_colour_image(read_text(jp), f"![Colour of the Day]({rel})"))
    print(str(image_path))


def cmd_writeback_journal(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date)
    jp = journal_path_for_date(target)
    if not jp.exists():
        raise FileNotFoundError(f"Journal not found: {jp}")
    if not args.input_file:
        raise ValueError("--input-file is required")
    write_text(jp, replace_journal_copilot_section(read_text(jp), read_text(Path(args.input_file))))
    print(str(jp))


def cmd_writeback_codex_thread(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date)
    jp = journal_path_for_date(target)
    if not jp.exists():
        raise FileNotFoundError(f"Journal not found: {jp}")

    if args.session_file:
        session_file = Path(args.session_file).expanduser()
        thread_label = session_file.stem
    else:
        thread_id = args.thread_id or latest_codex_thread_id()
        session_file = codex_session_file_for_thread(thread_id)
        thread_label = thread_id
    transcript = export_codex_transcript(
        session_file,
        assistant_name=args.assistant_name,
        user_name=args.user_name,
        include_commentary=args.include_commentary,
        keep_memory_citation=args.keep_memory_citation,
    ).strip()
    if not transcript:
        raise ValueError(f"No user/assistant transcript messages found in {session_file}")

    heading = args.heading or f"Codex Thread {thread_label}"
    addition = f"### {heading}\n\n{transcript}"
    journal_text = read_text(jp)
    if not args.replace:
        existing = journal_text[journal_text.find("## 💬 From Kai"):]
        addition = filter_existing_h3_blocks(existing, addition)
        if not addition:
            print(str(jp))
            return
    write_text(jp, append_journal_section(journal_text, "## 💬 From Kai", addition, replace=args.replace))
    print(str(jp))


def cmd_writeback_codex_day(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date)
    jp = journal_path_for_date(target)
    if not jp.exists():
        raise FileNotFoundError(f"Journal not found: {jp}")
    transcript = export_codex_day_transcript(
        target,
        assistant_name=args.assistant_name,
        user_name=args.user_name,
        include_commentary=args.include_commentary,
        keep_memory_citation=args.keep_memory_citation,
    ).strip()
    if not transcript:
        raise ValueError(f"No Codex transcript messages found for date: {target.isoformat()}")
    addition = transcript
    if args.heading:
        addition = f"### {args.heading}\n\n{transcript}"
    journal_text = read_text(jp)
    if not args.replace:
        existing = journal_text[journal_text.find("## 💬 From Kai"):]
        addition = filter_existing_h3_blocks(existing, addition)
        if not addition:
            print(str(jp))
            return
    write_text(jp, append_journal_section(journal_text, "## 💬 From Kai", addition, replace=args.replace))
    print(str(jp))


def cmd_preview_ai_day(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date)
    jp = journal_path_for_date(target)
    allow_missing_openclaw = bool(getattr(args, "allow_missing_openclaw", False))
    include_web = bool(getattr(args, "web_chats", False))
    options = SourceOptions(
        pull_openclaw=True,
        allow_missing_openclaw=allow_missing_openclaw,
        pull_zshs=False,
        web_chats=include_web,
    )

    results: Dict[str, SourceResult] = {}
    openclaw_warning = ""
    for spec in SOURCES:
        if not include_web and spec.name in WEB_SOURCE_NAMES:
            continue
        if spec.preview_kind == "cache":
            # Preview reads the last cached zshs trace; it never opens SSH.
            results[spec.name] = preview_cached_zshs(spec, target)
            continue
        if spec.pull is None:
            continue
        try:
            results[spec.name] = spec.pull(target, options)
        except OpenClawImportUnavailable as exc:
            if not allow_missing_openclaw:
                raise OpenClawImportUnavailable(
                    "OpenClaw/Kai is required for AI-day import. Restore the "
                    "Tailscale/SSH link, or explicitly pass --allow-missing-openclaw "
                    "for an intentionally incomplete preview. "
                    f"Cause: {exc}"
                ) from exc
            results[spec.name] = SourceResult("unavailable", detail=str(exc))
            openclaw_warning = str(exc)

    def row(label: str, value: str = "") -> str:
        return f"  {label}".ljust(35) + value

    def print_source(spec: SourceSpec, result: SourceResult) -> None:
        path = ai_trace_path_for_date(target, spec.name)
        if spec.preview_kind == "cache":
            if result.detail == "not cached":
                print(row(f"{spec.preview_label}:", spec.preview_empty))
                return
            print(
                row(
                    f"{spec.preview_label} trace file:",
                    f"{path.relative_to(ROOT)} ({result.detail})",
                )
            )
        elif result.transcript:
            print(row(f"{spec.preview_label} trace file:", str(path.relative_to(ROOT))))
        else:
            if spec.name == "openclaw" and openclaw_warning:
                print(row(f"{spec.preview_label}:", f"(unavailable — {openclaw_warning})"))
            else:
                print(row(f"{spec.preview_label}:", spec.preview_empty))
            return
        first, second = spec.preview_counts
        print(row(f"{spec.preview_label} {first}:", str(result.session_count)))
        print(row(f"{spec.preview_label} {second}:", str(result.message_count)))
        print(
            row(
                "Journal wikilink:",
                f"- {obsidian_wikilink_for_path(path)}：{spec.from_kai_description}",
            )
        )

    codex_transcript = results["codex"].transcript
    if codex_transcript:
        warn_if_oversized_codex_transcript(
            codex_transcript, f"Codex trace for {target.isoformat()}"
        )
    codex_msg_count = (
        codex_transcript.count("\n[")
        + (1 if codex_transcript.startswith("[") else 0)
        if codex_transcript
        else 0
    )
    codex_session_count = (
        codex_transcript.count("### Codex Thread ") if codex_transcript else 0
    )

    openclaw_result = results.get("openclaw")
    openclaw_path = ai_trace_path_for_date(target, "openclaw")
    if (
        openclaw_result
        and openclaw_result.transcript
        and openclaw_path.exists()
    ):
        openclaw_result.transcript = preserve_manual_openclaw_blocks(
            openclaw_result.transcript,
            read_text(openclaw_path),
        )

    print(f"=== AI Day Preview: {target.isoformat()} ===")
    print()

    codex_path = ai_trace_path_for_date(target, "codex")
    if codex_transcript:
        print(row("Codex trace file:", str(codex_path.relative_to(ROOT))))
        print(row("Codex sessions:", str(codex_session_count)))
        print(row("Codex messages:", str(codex_msg_count)))
        print(
            row(
                "Journal wikilink:",
                f"- {obsidian_wikilink_for_path(codex_path)}："
                f"{SOURCE_BY_NAME['codex'].from_kai_description}",
            )
        )
    else:
        print(row("Codex:", SOURCE_BY_NAME["codex"].preview_empty))
    print()

    for spec in SOURCES:
        if spec.name in {"codex", *WEB_SOURCE_NAMES}:
            continue
        print_source(spec, results[spec.name])
        print()

    if include_web:
        web_index = load_web_chats_index(WEB_CHATS_DIR)
        for provider, (source, _, _, _) in WEB_CHAT_SOURCES.items():
            spec = SOURCE_BY_NAME[source]
            result = results.get(source, SourceResult("empty"))
            last_sync = (
                web_index.get("providers", {}).get(provider, {}).get("last_success_at")
                or "never"
            )
            print_source(spec, result)
            print(row("Last web sync:", last_sync))
            print()

    if jp.exists():
        print(row("Journal file:", f"{jp.relative_to(ROOT)} (exists)"))
    else:
        print(row("Journal file:", f"{jp.relative_to(ROOT)} (NOT FOUND — writeback will skip)"))

    found = any(
        result.message_count > 0
        if SOURCE_BY_NAME[name].preview_kind == "cache"
        else bool(result.transcript)
        for name, result in results.items()
    )
    if not found:
        print("\n  No AI conversations found for this date.")


# ---------------------------------------------------------------------------
# Non-destructive trace writeback
# ---------------------------------------------------------------------------
# Sources forget: OpenClaw stops retaining old sessions, Codex drops retried
# and rolled-back turns from a rollout, Claude Code deletes old transcripts
# and the renderer plugin trims its history. A regenerated trace is therefore
# checked against the one on disk. A message missing from the new export may
# go only if its source record still exists (the importer now filters it or
# renders it differently) or the importer's text filters would drop it whole;
# otherwise it is merged back.

TRACE_USER = "Henry"
TRACE_ASSISTANTS: Dict[str, str] = {
    "codex": "Codex",
    "claude-code": "Claude",
    "life-claude-renderer": "Claude",
    "antigravity": "Antigravity",
    "deepseek-harness": "DeepSeek Harness",
    "opencode": "OpenCode",
    "openclaw": "Kai",
    "zshs-codex": "Codex",
    "zshs-claude-code": "Claude",
    "zshs-catpaw": "CatPaw",
    "zshs-antigravity": "Antigravity",
    **{source: assistant for source, assistant, _, _ in WEB_CHAT_SOURCES.values()},
}
TRACE_SESSION_HEADING_RE = re.compile(
    r"^### (?P<label>zshs Codex|zshs Claude Code|zshs CatPaw|zshs Antigravity|Codex|Claude Code"
    r"|Life Claude Renderer|Claudian|Antigravity|DeepSeek Harness|OpenCode|Kai / \S+"
    r"|(?:Claude|ChatGPT|DeepSeek|Gemini) Web)"
    r" (?:Thread|Session|Conversation) "
    r"(?P<session>[0-9A-Za-z][0-9A-Za-z_-]*)"
    r"(?P<tags>(?: \[[^\]\n]+\])*)"
    r"(?: - (?P<title>.+))?$"
)
# Henry's manual OpenClaw blocks put U+202F before AM/PM.
TRACE_MESSAGE_RE = re.compile(
    r"^\[(?P<ts>\d{1,2}/\d{1,2}/\d{2} \d{1,2}:\d{2}\s[AP]M)\] (?P<speaker>[^:\n]+): "
)
TRACE_SOURCE_LINE_RE = re.compile(r"^Source: <\S+>$")
TRACE_MANUAL_MARKER_RE = re.compile(r"^<!-- openclaw-manual-(?P<edge>begin|end)\b.*-->$")
# Lines importers write themselves (placeholders for images, audio and files,
# notes on attachments or omitted context); the source never contains them.
TRACE_ANNOTATION_RE = re.compile(
    r"\[(?:Image|Audio|File|Attachment)(?:: [^\]]*)?\]"
    r"|Attachments:"
    r"|- (?:Image|Selected text|PDF selection|Quoted message)\b.*"
    r"|(?:Attached file|Referenced (?:Codex chat|ChatGPT conversation)|Application screenshot)\b.*"
)
# (session id, displayed time, role, text) of one message a source still
# holds. The text is normalized with trace_match_text; a time of "" matches
# any time.
SourceRecord = Tuple[str, str, str, str]


@dataclass
class TraceSession:
    """One heading or manual block in a trace, with its units in file order."""

    block: int
    label: str = ""
    session: str = ""
    title: str = ""
    tags: str = ""
    heading: str = ""
    manual: bool = False
    fallback: bool = False
    units: List[dict] = field(default_factory=list)


def trace_match_text(*parts: object) -> str:
    """Normalize text for line lookups, undoing what importers strip."""
    text = "\n".join(part for part in parts if isinstance(part, str))
    text = UNSAFE_CONTROL_RE.sub("", ANSI_ESCAPE_RE.sub("", text))
    text = CHATGPT_PRIVATE_MARKER_RE.sub("", CHATGPT_CITATION_RE.sub("", text))
    return re.sub(r"\s+", " ", text).strip()


def parse_trace(
    text: str,
    speakers: Optional[Tuple[str, ...]] = None,
) -> List[TraceSession]:
    """Parse a trace into sessions of units, keeping every line verbatim.

    This is the one parser of the trace format: the trace guard and the day
    timeline both consume it. A unit starts at a message line, a session
    heading, a web ``Source:`` line or a manual-block marker and runs to the
    next of these; joining all units' lines with newlines rebuilds ``text``.
    ``speakers`` limits which message lines become units: message-looking lines
    from anyone else stay ordinary text, so the guard only counts its own
    assistant while the timeline accepts every known speaker.
    """
    allowed = set(speakers) if speakers is not None else None
    units: List[dict] = []
    block, session, manual = 0, "", False
    meta: Dict[int, Dict[str, object]] = {}
    for line in text.split("\n"):
        heading = None if manual else TRACE_SESSION_HEADING_RE.match(line)
        marker = TRACE_MANUAL_MARKER_RE.match(line)
        message = TRACE_MESSAGE_RE.match(line)
        if message and allowed is not None and message.group("speaker") not in allowed:
            message = None
        if heading:
            block, session = block + 1, heading.group("session")
            meta[block] = {
                "label": heading.group("label"),
                "session": session,
                "title": heading.group("title") or "",
                "tags": heading.group("tags") or "",
                "heading": line,
                "manual": False,
            }
        elif marker and marker.group("edge") == "begin":
            # A manual block is its own session, named by its begin marker.
            block, session, manual = block + 1, line, True
            meta[block] = {
                "label": "Kai",
                "session": line,
                "title": "",
                "tags": "",
                "heading": line,
                "manual": True,
            }
        kind = (
            "heading" if heading
            else "marker" if marker
            else "source" if TRACE_SOURCE_LINE_RE.match(line)
            else "message" if message
            else ""
        )
        if kind or not units:
            units.append({
                "kind": kind or "text",
                "lines": [line],
                "block": block,
                "session": session,
            })
            if kind == "message":
                units[-1]["ts"] = re.sub(r"\s", " ", message.group("ts"))
                units[-1]["role"] = (
                    "user" if message.group("speaker") == TRACE_USER else "assistant"
                )
        else:
            units[-1]["lines"].append(line)
        if marker and marker.group("edge") == "end":
            block, session, manual = block + 1, "", False
    # Codex hook fallback blocks have their own lifecycle in writeback_ai_day.
    fallback_blocks = {
        unit["block"]
        for unit in units
        if unit["kind"] == "heading"
        and any(line.startswith("> hook-fallback-turn:") for line in unit["lines"])
    }
    sessions: List[TraceSession] = []
    by_block: Dict[int, TraceSession] = {}
    for unit in units:
        unit["text"] = "\n".join(line.rstrip() for line in unit["lines"]).strip()
        unit["fallback"] = unit["block"] in fallback_blocks
        unit["manual"] = unit["session"].startswith("<!--")
        current = by_block.get(unit["block"])
        if current is None:
            info = meta.get(unit["block"], {})
            current = TraceSession(
                block=unit["block"],
                label=str(info.get("label", "")),
                session=str(info.get("session", "")),
                title=str(info.get("title", "")),
                tags=str(info.get("tags", "")),
                heading=str(info.get("heading", "")),
                manual=bool(info.get("manual", False)),
                fallback=unit["block"] in fallback_blocks,
            )
            by_block[unit["block"]] = current
            sessions.append(current)
        current.units.append(unit)
    return sessions


def split_trace_units(body: str, assistant: str) -> List[dict]:
    """Flat units of one trace, in file order, for the trace guard.

    The guard counts only Henry and this source's assistant as messages, so a
    quoted ``[time] Other: ...`` line stays part of the surrounding text.
    """
    return [
        unit
        for session in parse_trace(body, (TRACE_USER, assistant))
        for unit in session.units
    ]


def trace_message_lines(unit: dict) -> List[str]:
    """Lines of an archived message that its source record must contain."""
    lines: List[str] = []
    for line in TRACE_MESSAGE_RE.sub("", unit["text"], count=1).split("\n"):
        line = trace_match_text(line.lstrip(" \t>"))
        if line and not TRACE_ANNOTATION_RE.fullmatch(line):
            lines.append(line)
    return lines


def trace_message_is_synthetic(source: str, unit: dict) -> bool:
    """Whether the importer's text filters would now drop this message whole.

    Such text (an injected context block, a runtime notice) may leave the
    trace even when its source record is gone. Filters that depend on record
    flags (Claude Code isMeta, OpenClaw senderIsOwner) cannot be replayed.
    """
    body = TRACE_MESSAGE_RE.sub("", unit["text"], count=1)
    if source == "codex":
        if unit["role"] == "user":
            return not clean_codex_user_text(
                codex_user_parts_to_text([{"type": "input_text", "text": body}])
            )
        return not clean_codex_assistant_text(body)
    if source == "claude-code" and unit["role"] == "user":
        return claude_code_visible_message({"type": "user", "message": {"content": body}}) is None
    if source == "life-claude-renderer" and unit["role"] == "assistant":
        return not LIFE_CLAUDE_RENDERER_NOTICE_RE.sub(
            "", body.replace(LIFE_CLAUDE_RENDERER_PARTIAL_WARNING, "")
        ).strip()
    if source == "openclaw":
        if unit["role"] == "user":
            return not OPENCLAW_INTERNAL_CONTEXT_RE.sub("", body).strip()
        return body.strip() == "NO_REPLY"
    if source == "antigravity" and unit["role"] == "user":
        return not clean_antigravity_user_step({"content": body})
    return False


def trace_unit_time(unit: Optional[dict]) -> Optional[datetime]:
    try:
        return datetime.strptime((unit or {})["ts"], "%m/%d/%y %I:%M %p")
    except (KeyError, ValueError):
        return None


def trace_unit_earlier(unit: Optional[dict], other: Optional[dict]) -> bool:
    first, second = trace_unit_time(unit), trace_unit_time(other)
    return bool(first and second and first < second)


def guard_trace_transcript(
    existing_trace: str,
    transcript: str,
    source: str,
    source_records: Callable[[], List[SourceRecord]],
) -> Tuple[str, List[dict], List[dict]]:
    """Check a regenerated transcript against the trace it would replace.

    Returns the transcript with lost messages merged back, the lost messages
    (missing from the export and from the source), and the dropped ones
    (the source still holds them, or the importer's text filters would drop
    them whole, so the importer now filters or re-renders them).
    ``source_records`` is called only when something is missing.
    """
    assistant = TRACE_ASSISTANTS[source]
    # The frontmatter and title end up in a leading text unit, which is not compared.
    old_units = split_trace_units(existing_trace, assistant)
    new_units = split_trace_units(transcript, assistant)

    # Messages that come through unchanged, looked up in their own session
    # first. The pairs anchor lost messages when they are merged back.
    available: Dict[Tuple[str, str], List[dict]] = {}
    for unit in new_units:
        if unit["kind"] == "message":
            available.setdefault((unit["session"], unit["text"]), []).append(unit)
    matched: Dict[int, dict] = {}
    unmatched: List[dict] = []
    for unit in old_units:
        if unit["kind"] != "message" or unit["fallback"]:
            continue
        same_session = available.get((unit["session"], unit["text"]))
        if same_session:
            matched[id(unit)] = same_session.pop(0)
        else:
            unmatched.append(unit)
    # Then in any session, since a regrouped export can move a message.
    elsewhere: Dict[str, int] = {}
    for (_, text), units in available.items():
        elsewhere[text] = elsewhere.get(text, 0) + len(units)
    missing: List[dict] = []
    for unit in unmatched:
        if elsewhere.get(unit["text"]):
            elsewhere[unit["text"]] -= 1
        else:
            missing.append(unit)
    if not missing:
        return transcript, [], []

    # Henry supplied the manual blocks; no source record stands behind them.
    lost_ids = {id(unit) for unit in missing if unit["manual"]}
    dropped = [
        unit for unit in missing
        if not unit["manual"] and trace_message_is_synthetic(source, unit)
    ]
    dropped_ids = {id(unit) for unit in dropped}
    pending = [
        unit for unit in missing
        if not unit["manual"] and id(unit) not in dropped_ids
    ]
    if pending:
        by_session: Dict[Tuple[str, str], List[dict]] = {}
        by_role: Dict[str, List[dict]] = {}
        for session, ts, role, text in source_records():
            record = {"session": session, "ts": ts, "text": text, "used": False}
            by_session.setdefault((session, role), []).append(record)
            by_role.setdefault(role, []).append(record)

        def claim(unit: dict) -> bool:
            # Each source message accounts for one archived message, so a
            # rollout that kept one of five identical retries covers one.
            pool = (
                by_session.get((unit["session"], unit["role"]), [])
                if unit["session"]
                else by_role.get(unit["role"], [])
            )
            candidates = [r for r in pool if not r["used"] and r["ts"] in (unit["ts"], "")]
            remaining = set(trace_message_lines(unit))
            chosen: List[dict] = []
            # A message the importer merged from several records needs all of them.
            while candidates and (remaining or not chosen):
                best = max(
                    candidates,
                    key=lambda r: (sum(line in r["text"] for line in remaining), -len(r["text"])),
                )
                covered = {line for line in remaining if line in best["text"]}
                if remaining and not covered:
                    break
                chosen.append(best)
                candidates.remove(best)
                remaining -= covered
            if remaining or not chosen:
                return False
            for record in chosen:
                record["used"] = True
            return True

        # Messages that came through claim their records before missing ones.
        keys = {(unit["session"], unit["ts"], unit["role"]) for unit in pending}
        missing_ids = {id(unit) for unit in missing}
        for unit in old_units:
            if (
                unit["kind"] == "message"
                and not unit["fallback"]
                and id(unit) not in missing_ids
                and (unit["session"], unit["ts"], unit["role"]) in keys
            ):
                claim(unit)
        for unit in pending:
            if claim(unit):
                dropped.append(unit)
            else:
                lost_ids.add(id(unit))
    lost = [unit for unit in missing if id(unit) in lost_ids]
    if not lost:
        return transcript, [], dropped
    return merge_trace_units(old_units, new_units, lost_ids, matched), lost, dropped


def merge_trace_units(
    old_units: List[dict],
    new_units: List[dict],
    lost_ids: set[int],
    matched: Dict[int, dict],
) -> str:
    """Put lost messages back where they were, rebuilding missing sessions.

    A message goes after the nearest earlier message of its session that is
    in the new transcript, stepping over newly exported messages that are
    older than it. A session missing from the export is rebuilt from its old
    heading and placed after the session it used to follow.
    """
    def blocks_of(units: List[dict]) -> List[List[dict]]:
        blocks: List[List[dict]] = []
        for unit in units:
            if not blocks or blocks[-1][0]["block"] != unit["block"]:
                blocks.append([])
            blocks[-1].append(unit)
        return blocks

    def index_of(units: List[dict], unit: Optional[dict]) -> Optional[int]:
        return next((i for i, other in enumerate(units) if other is unit), None)

    def home(session: str) -> Optional[List[dict]]:
        return next(
            (block for block in new_blocks if block[0]["session"] == session and not block[0]["fallback"]),
            None,
        )

    def first_message(block: List[dict]) -> Optional[dict]:
        return next((unit for unit in block if unit["kind"] == "message"), None)

    new_blocks = blocks_of(new_units)
    old_blocks = blocks_of(old_units)
    old_sessions = {unit["session"] for unit in old_units}
    carried_over = {id(unit) for unit in matched.values()}
    inserted: set[int] = set()
    for number, old_block in enumerate(old_blocks):
        lost_here = [unit for unit in old_block if id(unit) in lost_ids]
        if not lost_here:
            continue
        target = home(old_block[0]["session"])
        if target is None:
            restored = (
                list(old_block)
                if old_block[0]["manual"]
                else [
                    unit for unit in old_block
                    if unit["kind"] in ("heading", "source") or id(unit) in lost_ids
                ]
            )
            position = 0
            for earlier in reversed(old_blocks[:number]):
                previous = home(earlier[0]["session"]) if not earlier[0]["fallback"] else None
                if previous is not None:
                    position = next(i for i, block in enumerate(new_blocks) if block is previous) + 1
                    break
            while (
                position < len(new_blocks)
                and new_blocks[position][0]["session"] not in old_sessions
                and trace_unit_earlier(first_message(new_blocks[position]), first_message(restored))
            ):
                position += 1
            new_blocks.insert(position, restored)
            inserted.update(id(unit) for unit in restored)
            continue
        for unit in lost_here:
            place = index_of(old_block, unit) or 0
            position = None
            for earlier in reversed(old_block[:place]):
                anchor = earlier if id(earlier) in inserted else matched.get(id(earlier))
                found = index_of(target, anchor)
                if found is not None:
                    position = found + 1
                    break
            if position is None:
                position = next(
                    (i for i, other in enumerate(target) if other["kind"] == "message"),
                    len(target),
                )
            while (
                position < len(target)
                and target[position]["kind"] == "message"
                and id(target[position]) not in carried_over | inserted
                and trace_unit_earlier(target[position], unit)
            ):
                position += 1
            target.insert(position, unit)
            inserted.add(id(unit))

    # Units keep their own lines; each run of put-back units gets one blank
    # line on either side.
    flat = [unit for block in new_blocks for unit in block]
    lines: List[str] = []
    for number, unit in enumerate(flat):
        unit_lines = unit["lines"]
        if id(unit) in inserted:
            if number and id(flat[number - 1]) not in inserted and lines and lines[-1].strip():
                lines.append("")
            if number + 1 == len(flat) or id(flat[number + 1]) not in inserted:
                while unit_lines and not unit_lines[-1].strip():
                    unit_lines = unit_lines[:-1]
                unit_lines = [*unit_lines, ""]
        lines.extend(unit_lines)
    return "\n".join(lines)


def describe_trace_units(units: List[dict], limit: int = 5) -> str:
    shown = [unit["text"].split("\n", 1)[0][:80] for unit in units[:limit]]
    if len(units) > limit:
        shown.append(f"… and {len(units) - limit} more")
    return "; ".join(shown)


def write_ai_trace(
    path: Path,
    header: List[str],
    transcript: str,
    source: str,
    source_records: Callable[[], List[SourceRecord]],
    force: bool = False,
    skip_unchanged: bool = False,
) -> int:
    """Write a regenerated trace without silently shrinking the archive.

    Messages the source no longer has are merged back unless ``force`` is
    set (Henry must approve that). Returns how many were kept.
    ``skip_unchanged`` leaves a trace that would come out identical alone,
    so a refresh that runs every minute neither touches the file nor reports
    the same kept messages again.
    """
    label = path.relative_to(ROOT)
    kept = 0
    if path.exists():
        existing = read_text(path)
        if "generated_by: one-time Google Takeout import" in existing:
            takeout_attach = next(
                (line for line in existing.splitlines() if line.startswith("Attachments and full original export:")),
                "",
            )
            if takeout_attach and takeout_attach not in header:
                header = [*header, takeout_attach, ""]
        merged, lost, dropped = guard_trace_transcript(
            existing, transcript, source, source_records
        )
        if skip_unchanged and existing == "\n".join([*header, merged if lost and not force else transcript]):
            return len(lost) if lost and not force else 0
        if dropped:
            print(
                f"  note: {label}: left out {len(dropped)} archived message(s) that the "
                "importer now filters or renders differently"
            )
        if lost and force:
            print(
                f"  WARNING: --force dropped {len(lost)} message(s) from {label} that the "
                f"source no longer has: {describe_trace_units(lost)}"
            )
        elif lost:
            transcript, kept = merged, len(lost)
            print(
                f"  WARNING: kept {len(lost)} message(s) in {label} that the source no "
                f"longer has, so regenerating would have lost them: {describe_trace_units(lost)}. "
                "Dropping them needs Henry's explicit approval (--force)."
            )
    write_text(path, "\n".join([*header, transcript]))
    print(f"  wrote: {label}")
    return kept


def codex_day_source_records(d: date) -> List[SourceRecord]:
    """Every user/assistant message the Codex rollouts still hold for ``d``.

    Subagent threads and filtered messages count: the only question is
    whether the source still has them.
    """
    records: List[SourceRecord] = []
    for session_file in codex_session_files_for_date_range(d):
        thread = codex_thread_label(session_file)
        for raw in read_text(session_file).splitlines():
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            payload = record.get("payload")
            ts = str(record.get("timestamp") or "")
            if (
                record.get("type") != "response_item"
                or not isinstance(payload, dict)
                or payload.get("type") != "message"
                or payload.get("role") not in {"user", "assistant"}
                or timestamp_to_local_date(ts) != d
            ):
                continue
            content = payload.get("content")
            text = "\n".join(
                part["text"]
                for part in (content if isinstance(content, list) else [])
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            )
            # Answers to Codex's questions are stored as JSON; add their text.
            reply = summarize_codex_question_reply(text)
            records.append((
                thread,
                format_chat_timestamp(ts),
                payload["role"],
                trace_match_text(text, reply if reply != text else None),
            ))
    return records


def claude_code_day_source_records(
    d: date,
    projects_dir: Optional[Path] = None,
    *,
    recursive: bool = False,
) -> List[SourceRecord]:
    """Every user/assistant message the Claude Code project still holds for ``d``."""
    records: List[SourceRecord] = []
    for jsonl_path in claude_code_session_files(
        claude_projects_dirs(projects_dir), recursive=recursive
    ):
        for raw in read_text(jsonl_path).splitlines():
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            role = record.get("type")
            message = record.get("message")
            ts = str(record.get("timestamp") or "")
            if role not in {"user", "assistant"} or not isinstance(message, dict) or timestamp_to_local_date(ts) != d:
                continue
            content = message.get("content")
            texts = [content] if isinstance(content, str) else [
                part.get("text")
                for part in (content if isinstance(content, list) else [])
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            records.append((jsonl_path.stem, format_chat_timestamp(ts), role, trace_match_text(*texts)))
    return records


def life_claude_renderer_day_source_records(
    d: date,
    history_path: Optional[Path] = None,
) -> List[SourceRecord]:
    """Every user/assistant message the renderer history still holds for ``d``."""
    if history_path is None:
        history_path = LIFE_CLAUDE_RENDERER_HISTORY
    records: List[SourceRecord] = []
    for conv in load_life_claude_renderer_history(history_path):
        for msg in conv["messages"]:
            if not isinstance(msg, dict) or msg.get("role") not in ("user", "assistant"):
                continue
            ts_ms = msg.get("timestamp")
            if not isinstance(ts_ms, (int, float)):
                continue
            local = datetime.fromtimestamp(ts_ms / 1000)
            if local.date() != d:
                continue
            attachments = msg.get("contextAttachments")
            selections = [
                att.get("text")
                for att in (attachments if isinstance(attachments, list) else [])
                if isinstance(att, dict)
            ]
            records.append((
                conv["sessionId"],
                format_chat_timestamp(local.isoformat()),
                msg["role"],
                trace_match_text(msg.get("displayContent"), msg.get("content"), *selections),
            ))
    return records


def antigravity_day_source_records(
    d: date,
    brain_dir: Optional[Path] = None,
    summaries_db: Optional[Path] = None,
) -> List[SourceRecord]:
    """Every user/assistant step Antigravity still holds for ``d``."""
    effective_brain = brain_dir if brain_dir is not None else ANTIGRAVITY_BRAIN_DIR
    if not effective_brain.is_dir():
        return []
    if summaries_db is None and effective_brain != DEFAULT_ANTIGRAVITY_BRAIN_DIR:
        candidate_db = effective_brain.parent / "conversation_summaries.db"
        if candidate_db.is_file():
            summaries_db = candidate_db
    summaries = load_antigravity_summaries(summaries_db)
    records: List[SourceRecord] = []
    for session_dir in sorted(effective_brain.iterdir()):
        if not session_dir.is_dir():
            continue
        conv_id = session_dir.name
        if not antigravity_root_allowed(brain_dir, summaries.get(conv_id, {})):
            continue
        for step in antigravity_session_steps(session_dir):
            ts = str(step.get("created_at") or "")
            if timestamp_to_local_date(ts) != d:
                continue
            source = step.get("source")
            step_type = step.get("type")
            if source == "USER_EXPLICIT" and step_type == "USER_INPUT":
                role = "user"
                cleaned = clean_antigravity_user_step(step)
            elif source == "MODEL" and step_type == "PLANNER_RESPONSE":
                role = "assistant"
                cleaned = clean_antigravity_assistant_step(step, include_commentary=True)
            else:
                continue
            raw_content = step.get("content")
            records.append((
                conv_id,
                format_chat_timestamp(ts),
                role,
                trace_match_text(cleaned, raw_content),
            ))
    return records


def openclaw_day_source_records(d: date, retained: List[Tuple[str, str]]) -> List[SourceRecord]:
    """Every message the OpenClaw sessions read for ``d`` still hold.

    Kai's text and each of its message-tool sends count separately, since
    the importer archives them as separate messages. A message that is only
    attachments counts too, under the placeholders it is archived as.
    """
    records: List[SourceRecord] = []
    for session_id, session_jsonl in retained:
        for raw in session_jsonl.splitlines():
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            message = record.get("message")
            ts = str(record.get("timestamp") or "")
            if (
                record.get("type") != "message"
                or not isinstance(message, dict)
                or message.get("role") not in {"user", "assistant"}
                or timestamp_to_local_date(ts) != d
            ):
                continue
            content = message.get("content")
            texts = [openclaw_message_text(content) or "\n".join(openclaw_media_placeholders(message))]
            for part in content if isinstance(content, list) else []:
                if not isinstance(part, dict) or part.get("type") != "toolCall" or part.get("name") != "message":
                    continue
                args = part.get("arguments")
                if isinstance(args, dict) and isinstance(args.get("message"), str):
                    texts.append(args["message"].replace("\\n", "\n"))
            for text in texts:
                if text.strip():
                    records.append((session_id, format_chat_timestamp(ts), message["role"], trace_match_text(text)))
    return records


def web_chat_day_source_records(
    provider: str,
    d: date,
    store_dir: Optional[Path] = None,
) -> List[SourceRecord]:
    """Every message, on any branch, the web chat archive holds for ``d``."""
    if store_dir is None:
        store_dir = WEB_CHATS_DIR
    provider_dir = store_dir / provider
    records: List[SourceRecord] = []
    for path in sorted(provider_dir.glob("*.json")) if provider_dir.is_dir() else []:
        try:
            stored = json.loads(read_text(path))
        except (OSError, json.JSONDecodeError):
            continue
        conversation = stored.get("conversation") if isinstance(stored, dict) else None
        if not isinstance(conversation, dict):
            continue
        conv_id = str(stored.get("id") or path.stem)
        if provider == "claude":
            for message in conversation.get("chat_messages") or []:
                if not isinstance(message, dict):
                    continue
                role = {"human": "user", "assistant": "assistant"}.get(message.get("sender"))
                ts = message.get("created_at")
                if role is None or not isinstance(ts, str) or timestamp_to_local_date(ts) != d:
                    continue
                content = message.get("content")
                blocks = [
                    block.get("text")
                    for block in (content if isinstance(content, list) else [])
                    if isinstance(block, dict)
                ]
                names = [
                    item.get("file_name")
                    for item in [*(message.get("files") or []), *(message.get("attachments") or [])]
                    if isinstance(item, dict)
                ]
                records.append((
                    conv_id, format_chat_timestamp(ts), role,
                    trace_match_text(message.get("text"), *blocks, *names),
                ))
            continue
        if provider == "deepseek":
            for message in conversation.get("chat_messages") or []:
                if not isinstance(message, dict):
                    continue
                role = {"USER": "user", "ASSISTANT": "assistant"}.get(message.get("role"))
                ts = chatgpt_timestamp(message.get("inserted_at"))
                if role is None or ts is None or timestamp_to_local_date(ts) != d:
                    continue
                fragments = [f for f in message.get("fragments") or [] if isinstance(f, dict)]
                texts = [f.get("content") for f in fragments if isinstance(f.get("content"), str)]
                names = [
                    item.get("file_name")
                    for f in fragments for item in f.get("files") or [] if isinstance(item, dict)
                ]
                records.append((conv_id, format_chat_timestamp(ts), role, trace_match_text(*texts, *names)))
            continue
        if provider == "gemini":
            for ts, role, _, all_texts in gemini_web_turn_entries(conversation):
                if timestamp_to_local_date(ts) != d:
                    continue
                records.append((conv_id, format_chat_timestamp(ts), role, trace_match_text(*all_texts)))
            continue
        mapping = conversation.get("mapping")
        for node in mapping.values() if isinstance(mapping, dict) else []:
            message = node.get("message") if isinstance(node, dict) else None
            if not isinstance(message, dict):
                continue
            role = {"user": "user", "assistant": "assistant", "tool": "assistant"}.get(
                (message.get("author") or {}).get("role")
            )
            ts = chatgpt_timestamp(message.get("create_time"))
            if role is None or (ts and timestamp_to_local_date(ts) != d):
                continue
            metadata = message.get("metadata") or {}
            parts = (message.get("content") or {}).get("parts") or []
            texts = [part if isinstance(part, str) else part.get("text") for part in parts if isinstance(part, (str, dict))]
            names = [a.get("name") for a in metadata.get("attachments") or [] if isinstance(a, dict)]
            records.append((
                conv_id, format_chat_timestamp(ts) if ts else "", role,
                trace_match_text(*texts, *names, metadata.get("image_gen_title")),
            ))
    return records


# ---------------------------------------------------------------------------
# Source registry
# ---------------------------------------------------------------------------
# One object per daily source: its labels, its pull, its optionality and its
# From Kai bullet. The registry order is the trace-writing order and the From
# Kai bullet order, so adding a source is one entry (plus a pull function for a
# new family) instead of the same edit in ten lists.

@dataclass
class SourceOptions:
    pull_openclaw: bool = True
    allow_missing_openclaw: bool = False
    pull_zshs: bool = False
    zshs_respect_cooldown: bool = True
    web_chats: bool = False


@dataclass
class SourceResult:
    status: str  # pulled | empty | skipped | unavailable
    transcript: str = ""
    records: List[SourceRecord] = field(default_factory=list)
    detail: str = ""
    trace_path: Optional[Path] = None
    message_count: int = 0
    session_count: int = 0
    _records_loader: Optional[Callable[[], List[SourceRecord]]] = None

    def load_records(self) -> List[SourceRecord]:
        """Read the source records the trace guard needs, once and only if needed."""
        if self._records_loader is not None:
            self.records = list(self._records_loader())
            self._records_loader = None
        return self.records


@dataclass
class SourceGroupResult:
    status: str
    detail: str = ""
    results: Dict[str, SourceResult] = field(default_factory=dict)


class NoAIConversations(ValueError):
    """A day with no source transcript and no WeChat message.

    Carries the per-source results and per-group statuses, so refresh-ai-day
    can print its zshs/openclaw lines from data instead of searching the log.
    """

    def __init__(
        self,
        message: str,
        results: Dict[str, SourceResult],
        groups: Optional[Dict[str, SourceGroupResult]] = None,
    ) -> None:
        super().__init__(message)
        self.results = results
        self.groups = groups or {}

    def source_status(self, name: str, default: str = "skipped") -> str:
        result = self.results.get(name)
        return result.status if result is not None else default

    def group_status(self, name: str, default: str = "skipped") -> str:
        group = self.groups.get(name)
        return group.status if group is not None else default


@dataclass(frozen=True)
class SourceSpec:
    name: str
    assistant: str
    heading: str
    trace_title: str
    from_kai_description: str
    pull: Optional[Callable[[date, SourceOptions], SourceResult]] = None
    required: bool = False
    missing_flag: str = ""
    frontmatter: Tuple[str, ...] = ()
    group: str = ""
    preview_kind: str = "pull"  # pull | cache (zshs; never opens SSH) | web
    preview_label: str = ""
    preview_counts: Tuple[str, str] = ("sessions", "messages")
    preview_empty: str = "(no messages for this date)"
    records: Optional[Callable[[date], List[SourceRecord]]] = None

    def records_for(self, day: date) -> Callable[[], List[SourceRecord]]:
        reader = self.records
        if reader is None:
            return lambda: []
        return lambda: reader(day)


def pull_codex(target: date, options: Optional[SourceOptions] = None) -> SourceResult:
    transcript = export_codex_day_transcript(target).strip()
    return SourceResult(
        status="pulled" if transcript else "empty",
        transcript=transcript,
        _records_loader=lambda: codex_day_source_records(target),
    )


def pull_life_claude_renderer(
    target: date, options: Optional[SourceOptions] = None
) -> SourceResult:
    transcript, messages, sessions = export_life_claude_renderer_day_transcript(target)
    return SourceResult(
        status="pulled" if transcript else "empty",
        transcript=transcript,
        message_count=messages,
        session_count=sessions,
        _records_loader=lambda: life_claude_renderer_day_source_records(target),
    )


def pull_claude_code(target: date, options: Optional[SourceOptions] = None) -> SourceResult:
    transcript, messages, sessions = export_claude_code_day_transcript(target)
    return SourceResult(
        status="pulled" if transcript else "empty",
        transcript=transcript,
        message_count=messages,
        session_count=sessions,
        _records_loader=lambda: claude_code_day_source_records(target),
    )


def pull_antigravity(target: date, options: Optional[SourceOptions] = None) -> SourceResult:
    transcript, messages, sessions = export_antigravity_day_transcript(target)
    return SourceResult(
        status="pulled" if transcript else "empty",
        transcript=transcript,
        message_count=messages,
        session_count=sessions,
        _records_loader=lambda: antigravity_day_source_records(target),
    )


def deepseek_harness_session(
    data: bytes, target: date
) -> Tuple[str, str, List[Tuple[datetime, str, str]]]:
    """Read what the Harness showed in a version 4 session event log."""
    rows = iter(line for line in data.split(b"\n") if line.strip())
    header = json.loads(next(rows, b"{}"))
    if header.get("type") != "session" or header.get("version") != 4:
        raise ValueError("unsupported DeepSeek Harness session format")
    session = header.get("id", "")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", session):
        raise ValueError("invalid DeepSeek Harness session ID")
    if header.get("delegationDepth", 0) != 0:
        return session, "", []
    seeded = header.get("isSeeded") is True
    title = ""
    messages = []
    for line in rows:
        event = json.loads(line)
        kind = event.get("type")
        payload = event.get("data", {})
        if kind == "session/end-seed":
            seeded = False
        elif kind == "session/title" and isinstance(payload.get("title"), str):
            title = " ".join(payload["title"].split())
        elif not seeded and kind in ("user/message", "assistant/message"):
            if kind == "user/message":
                if payload.get("source", {}).get("kind") != "user":
                    continue
                role, message = "user", payload
            else:
                role, message = "assistant", payload.get("message", {})
            parts = message.get("content", [])
            body = "\n\n".join(
                part["text"] for part in parts
                if part.get("type") == "text" and isinstance(part.get("text"), str)
            )
            body = sanitize_codex_transcript_text(body).strip()
            if not body:
                continue
            stamp = datetime.fromtimestamp(event["time"] / 1000, tz=timezone.utc)
            if stamp.astimezone().date() == target:
                messages.append((stamp, role, body))
    return session, title, messages


def pull_deepseek_harness(target: date, options: Optional[SourceOptions] = None) -> SourceResult:
    # Harness appends separate Zstandard frames. The CLI reads all frames,
    # including those written since the previous refresh.
    paths = sorted(DEEPSEEK_HARNESS_SESSIONS_DIR.glob("*/session-*/session.v4.jsonl.zstd"))
    if not paths:
        return SourceResult("empty")
    binary = shutil.which("zstd") or next(
        (str(path) for path in (Path("/opt/homebrew/bin/zstd"), Path("/usr/local/bin/zstd"))
         if path.is_file()), None,
    )
    if binary is None:
        print("  warning: DeepSeek Harness skipped (zstd is unavailable)")
        return SourceResult("unavailable", detail="zstd is unavailable")
    sessions = []
    skipped = 0
    for path in paths:
        try:
            if datetime.fromtimestamp(path.stat().st_mtime).date() < target:
                continue
            decoded = subprocess.run(
                [binary, "-qdc", str(path)], capture_output=True, check=True, timeout=10,
            )
            session, title, messages = deepseek_harness_session(decoded.stdout, target)
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            skipped += 1
            continue
        if messages:
            sessions.append((messages[0][0], session, title, messages))
    detail = f"{skipped} session log(s) unreadable" if skipped else ""
    if detail:
        print(f"  warning: DeepSeek Harness ({detail}); existing messages preserved")
    records = []
    blocks = []
    for _, session, title, messages in sorted(sessions):
        heading = f"### DeepSeek Harness Session {session}" + (f" - {title}" if title else "")
        lines = []
        for stamp, role, body in messages:
            ts = format_chat_timestamp(stamp.isoformat())
            speaker = "Henry" if role == "user" else "DeepSeek Harness"
            lines.append(f"[{ts}] {speaker}: {body}")
            records.append((session, ts, role, trace_match_text(body)))
        blocks.append(heading + "\n\n" + "\n\n".join(lines))
    return SourceResult(
        status="pulled" if blocks else "unavailable" if skipped else "empty",
        transcript="\n\n".join(blocks) + ("\n" if blocks else ""),
        records=records, detail=detail, message_count=len(records), session_count=len(blocks),
    )


def _opencode_file_placeholders(files: object) -> List[str]:
    if not isinstance(files, list):
        return []
    placeholders: List[str] = []
    for item in files:
        if not isinstance(item, dict):
            continue
        mime = str(item.get("mime") or item.get("mimeType") or "").lower()
        name = str(item.get("filename") or item.get("name") or "").strip()
        if mime.startswith("image/"):
            placeholders.append(f"[Image: {name}]" if name else "[Image]")
        elif mime.startswith("audio/"):
            placeholders.append(f"[Audio: {name}]" if name else "[Audio]")
        elif name:
            placeholders.append(f"[File: {name}]")
        else:
            placeholders.append("[Attachment]")
    return placeholders


def opencode_day_sessions(
    db_path: Path, target: date
) -> List[Tuple[datetime, str, str, List[Tuple[datetime, str, str]]]]:
    """Read visible user and assistant messages from OpenCode's local SQLite DB."""
    day_start = datetime.combine(target, datetime.min.time()).astimezone()
    day_end = datetime.combine(target + timedelta(days=1), datetime.min.time()).astimezone()
    lo_ms = int(day_start.timestamp() * 1000)
    hi_ms = int(day_end.timestamp() * 1000)
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
    try:
        cur = conn.cursor()
        rows = cur.execute(
            """
            SELECT m.session_id, s.title, m.id, m.type, m.time_created, m.data
            FROM session_message m
            JOIN session_v2 s ON s.id = m.session_id
            WHERE (s.parent_id IS NULL OR s.parent_id = '')
              AND m.type IN ('user', 'assistant')
              AND m.time_created >= ? AND m.time_created < ?
            ORDER BY m.time_created ASC, m.seq ASC
            """,
            (lo_ms, hi_ms),
        ).fetchall()
        if not rows:
            return []
        msg_ids = [row[2] for row in rows]
        parts_by_msg: Dict[str, List[str]] = {}
        for start in range(0, len(msg_ids), 500):
            chunk = msg_ids[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            part_rows = cur.execute(
                f"""
                SELECT message_id, data
                FROM session_part
                WHERE message_id IN ({placeholders})
                  AND type = 'text'
                ORDER BY ordinal ASC
                """,
                chunk,
            ).fetchall()
            for message_id, part_data in part_rows:
                try:
                    parsed = json.loads(part_data)
                except (ValueError, TypeError):
                    continue
                if isinstance(parsed, dict) and isinstance(parsed.get("text"), str):
                    parts_by_msg.setdefault(message_id, []).append(parsed["text"])
    finally:
        conn.close()

    by_session: Dict[str, Tuple[str, List[Tuple[datetime, str, str]]]] = {}
    for session_id, raw_title, msg_id, role, time_created, raw_data in rows:
        if not isinstance(session_id, str) or not re.fullmatch(
            r"[0-9A-Za-z][0-9A-Za-z_-]*", session_id
        ):
            continue
        if not isinstance(time_created, (int, float)):
            continue
        stamp = datetime.fromtimestamp(time_created / 1000, tz=timezone.utc)
        if stamp.astimezone().date() != target:
            continue
        try:
            payload = json.loads(raw_data) if isinstance(raw_data, str) else {}
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}

        if role == "user":
            pieces: List[str] = []
            text = payload.get("text")
            if isinstance(text, str) and text.strip():
                pieces.append(text)
            elif parts_by_msg.get(msg_id):
                pieces.extend(parts_by_msg[msg_id])
            pieces.extend(_opencode_file_placeholders(payload.get("files")))
            body = "\n\n".join(pieces)
        else:
            body = "\n\n".join(parts_by_msg.get(msg_id, []))

        body = sanitize_codex_transcript_text(body).strip()
        if not body:
            continue
        title = " ".join(raw_title.split()) if isinstance(raw_title, str) else ""
        if session_id not in by_session:
            by_session[session_id] = (title, [])
        by_session[session_id][1].append((stamp, role, body))

    sessions: List[Tuple[datetime, str, str, List[Tuple[datetime, str, str]]]] = []
    for session_id, (title, messages) in by_session.items():
        if messages:
            sessions.append((messages[0][0], session_id, title, messages))
    sessions.sort(key=lambda item: (item[0], item[1]))
    return sessions


def pull_opencode(target: date, options: Optional[SourceOptions] = None) -> SourceResult:
    db_path = OPENCODE_DB_PATH
    if not db_path.is_file():
        return SourceResult("empty")
    try:
        sessions = opencode_day_sessions(db_path, target)
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
        detail = " ".join(str(exc).split()) or exc.__class__.__name__
        print(f"  warning: OpenCode skipped ({detail}); existing messages preserved")
        return SourceResult("unavailable", detail=detail)
    records = []
    blocks = []
    for _, session, title, messages in sessions:
        heading = f"### OpenCode Session {session}" + (f" - {title}" if title else "")
        lines = []
        for stamp, role, body in messages:
            ts = format_chat_timestamp(stamp.isoformat())
            speaker = "Henry" if role == "user" else "OpenCode"
            lines.append(f"[{ts}] {speaker}: {body}")
            records.append((session, ts, role, trace_match_text(body)))
        blocks.append(heading + "\n\n" + "\n\n".join(lines))
    return SourceResult(
        status="pulled" if blocks else "empty",
        transcript="\n\n".join(blocks) + ("\n" if blocks else ""),
        records=records,
        message_count=len(records),
        session_count=len(blocks),
    )


def pull_openclaw(target: date, options: Optional[SourceOptions] = None) -> SourceResult:
    options = options or SourceOptions()
    if not options.pull_openclaw:
        return SourceResult("skipped")
    retained: List[Tuple[str, str]] = []
    transcript, messages, sessions = export_openclaw_day_transcript(target, retained=retained)
    return SourceResult(
        status="pulled",
        transcript=transcript,
        message_count=messages,
        session_count=sessions,
        _records_loader=lambda: openclaw_day_source_records(target, retained),
    )


def pull_zshs_codex(target: date, options: Optional[SourceOptions] = None) -> SourceResult:
    transcript = export_zshs_codex_day_transcript(target)
    return SourceResult(
        status="pulled" if transcript else "empty",
        transcript=transcript,
        _records_loader=lambda: zshs_codex_day_source_records(target),
    )


def pull_zshs_claude_code(
    target: date, options: Optional[SourceOptions] = None
) -> SourceResult:
    transcript, messages, sessions = export_zshs_claude_code_day_transcript(target)
    return SourceResult(
        status="pulled" if transcript else "empty",
        transcript=transcript,
        message_count=messages,
        session_count=sessions,
        _records_loader=lambda: zshs_claude_code_day_source_records(target),
    )


def pull_zshs_catpaw(target: date, options: Optional[SourceOptions] = None) -> SourceResult:
    transcript, messages, sessions = export_zshs_catpaw_day_transcript(target)
    return SourceResult(
        status="pulled" if transcript else "empty",
        transcript=transcript,
        message_count=messages,
        session_count=sessions,
        _records_loader=lambda: zshs_catpaw_day_source_records(target),
    )


def pull_zshs_antigravity(
    target: date, options: Optional[SourceOptions] = None
) -> SourceResult:
    transcript, messages, sessions = export_zshs_antigravity_day_transcript(target)
    return SourceResult(
        status="pulled" if transcript else "empty",
        transcript=transcript,
        message_count=messages,
        session_count=sessions,
        _records_loader=lambda: zshs_antigravity_day_source_records(target),
    )


def pull_zshs_group(target: date, options: SourceOptions) -> SourceGroupResult:
    """Pull the optional internship host once for all three zshs sources."""
    members = ZSHS_SOURCE_SPECS
    if not options.pull_zshs:
        return SourceGroupResult(
            "skipped",
            results={spec.name: SourceResult("skipped") for spec in members},
        )
    try:
        sync = zshs_sync_day(target, respect_cooldown=options.zshs_respect_cooldown)
        results = {
            spec.name: spec.pull(target, options)  # type: ignore[misc]
            for spec in members
        }
    except (ZshsImportUnavailable, OSError) as exc:
        detail = " ".join(str(exc).split())
        print(
            f"  warning: zshs unavailable; skipped internship records for {target.isoformat()} ({detail})"
        )
        return SourceGroupResult(
            "unavailable",
            detail=detail,
            results={
                spec.name: SourceResult("unavailable", detail=detail) for spec in members
            },
        )
    return SourceGroupResult(str(sync.get("status") or "empty"), results=results)


def pull_web_chat(provider: str) -> Callable[[date, SourceOptions], SourceResult]:
    def pull(target: date, options: Optional[SourceOptions] = None) -> SourceResult:
        transcript, messages, conversations = export_web_chat_day_transcript(provider, target)
        return SourceResult(
            status="pulled" if transcript else "empty",
            transcript=transcript,
            message_count=messages,
            session_count=conversations,
            _records_loader=lambda: web_chat_day_source_records(provider, target),
        )

    return pull


def web_chat_source_spec(provider: str) -> SourceSpec:
    source, assistant, label, description = WEB_CHAT_SOURCES[provider]
    return SourceSpec(
        name=source,
        assistant=assistant,
        heading=f"{label} Conversation",
        trace_title=f"{label} Trace",
        from_kai_description=description,
        pull=pull_web_chat(provider),
        required=provider == "chatgpt",
        missing_flag="--allow-missing-web-chats",
        preview_kind="web",
        preview_label=label,
        preview_counts=("conversations", "messages"),
        preview_empty="(no messages for this date in the local archive)",
    )


SOURCES: Tuple[SourceSpec, ...] = (
    SourceSpec(
        "codex", "Codex", "Codex Thread", "Codex Trace",
        "Life Copilot / planning / reflection conversations.",
        pull=pull_codex,
        preview_label="Codex",
        records=codex_day_source_records,
    ),
    SourceSpec(
        "life-claude-renderer", "Claude", "Life Claude Renderer Session",
        "Life Claude Renderer Trace", "Obsidian-rendered Claude Code conversations.",
        pull=pull_life_claude_renderer,
        preview_label="Life Claude Renderer",
        preview_empty="(no sessions for this date)",
        records=life_claude_renderer_day_source_records,
    ),
    SourceSpec(
        "claude-code", "Claude", "Claude Code Session", "Claude Code Trace",
        "Native Claude Code conversations.",
        pull=pull_claude_code,
        preview_label="Claude Code",
        preview_empty="(no native sessions for this date)",
        records=claude_code_day_source_records,
    ),
    SourceSpec(
        "antigravity", "Antigravity", "Antigravity Session", "Antigravity Trace",
        "Antigravity sessions.",
        pull=pull_antigravity,
        preview_label="Antigravity",
        preview_empty="(no sessions for this date)",
        records=antigravity_day_source_records,
    ),
    SourceSpec(
        "deepseek-harness", "DeepSeek Harness", "DeepSeek Harness Session",
        "DeepSeek Harness Trace", "Local DeepSeek Harness conversations.",
        pull=pull_deepseek_harness, preview_label="DeepSeek Harness",
    ),
    SourceSpec(
        "opencode", "OpenCode", "OpenCode Session",
        "OpenCode Trace", "Local OpenCode conversations.",
        pull=pull_opencode, preview_label="OpenCode",
    ),
    SourceSpec(
        "openclaw", "Kai", "Kai / Telegram Session",
        "Kai / OpenClaw Direct-Message Trace", "Kai / OpenClaw direct conversations.",
        pull=pull_openclaw,
        required=True,
        missing_flag="--allow-missing-openclaw",
        frontmatter=("channels: telegram, openclaw-weixin",),
        preview_label="OpenClaw",
        preview_counts=("direct sessions", "direct messages"),
        preview_empty="(no direct Telegram/WeChat messages for this date)",
    ),
    SourceSpec(
        "zshs-codex", "Codex", "zshs Codex Thread", "zshs Codex Trace",
        "Codex conversations on the internship host (zshs).",
        pull=pull_zshs_codex,
        frontmatter=("host: zshs",),
        group="zshs",
        preview_kind="cache",
        preview_label="zshs Codex",
        preview_empty="(not cached for this date)",
        records=zshs_codex_day_source_records,
    ),
    SourceSpec(
        "zshs-claude-code", "Claude", "zshs Claude Code Session", "zshs Claude Code Trace",
        "Claude Code conversations on the internship host (zshs).",
        pull=pull_zshs_claude_code,
        frontmatter=("host: zshs",),
        group="zshs",
        preview_kind="cache",
        preview_label="zshs Claude Code",
        preview_empty="(not cached for this date)",
        records=zshs_claude_code_day_source_records,
    ),
    SourceSpec(
        "zshs-catpaw", "CatPaw", "zshs CatPaw Session", "zshs CatPaw Trace",
        "CatPaw (Miaoshou) conversations on the internship host (zshs).",
        pull=pull_zshs_catpaw,
        frontmatter=("host: zshs",),
        group="zshs",
        preview_kind="cache",
        preview_label="zshs CatPaw",
        preview_empty="(not cached for this date)",
        records=zshs_catpaw_day_source_records,
    ),
    SourceSpec(
        "zshs-antigravity", "Antigravity", "zshs Antigravity Session", "zshs Antigravity Trace",
        "Antigravity conversations on the internship host (zshs WSL).",
        pull=pull_zshs_antigravity,
        frontmatter=("host: zshs",),
        group="zshs",
        preview_kind="cache",
        preview_label="zshs Antigravity",
        preview_empty="(not cached for this date)",
        records=zshs_antigravity_day_source_records,
    ),
    *(web_chat_source_spec(provider) for provider in WEB_CHAT_SOURCES),
)
SOURCE_BY_NAME: Dict[str, SourceSpec] = {spec.name: spec for spec in SOURCES}
ZSHS_SOURCE_SPECS: Tuple[SourceSpec, ...] = tuple(
    spec for spec in SOURCES if spec.group == "zshs"
)
WEB_SOURCE_SPECS: Tuple[SourceSpec, ...] = tuple(
    spec for spec in SOURCES if spec.preview_kind == "web"
)
WEB_SOURCE_NAMES = frozenset(spec.name for spec in WEB_SOURCE_SPECS)
GROUP_PULLS: Dict[str, Callable[[date, SourceOptions], SourceGroupResult]] = {
    "zshs": pull_zshs_group,
}


def collect_source_results(
    target: date,
    options: SourceOptions,
    *,
    skip: Tuple[str, ...] = (),
) -> Tuple[Dict[str, SourceResult], Dict[str, SourceGroupResult]]:
    """Pull every active source once, in registry order.

    Required sources raise when their ``--allow-missing-*`` flag was not given;
    optional sources come back as ``unavailable`` with one printed warning.
    Web providers only join when this run synced web chats, as before.
    """
    results: Dict[str, SourceResult] = {}
    groups: Dict[str, SourceGroupResult] = {}
    for spec in SOURCES:
        if spec.name in skip:
            continue
        if spec.group:
            if spec.group in groups:
                continue
            group = GROUP_PULLS[spec.group](target, options)
            groups[spec.group] = group
            results.update(group.results)
            continue
        if spec.name in WEB_SOURCE_NAMES and not options.web_chats:
            continue
        if spec.pull is None:
            continue
        try:
            results[spec.name] = spec.pull(target, options)
        except OpenClawImportUnavailable as exc:
            if spec.required and not options.allow_missing_openclaw:
                raise OpenClawImportUnavailable(
                    "OpenClaw/Kai is required for AI-day writeback; no partial "
                    "writeback was performed. Restore the Tailscale/SSH link, or "
                    "explicitly pass --allow-missing-openclaw if the incomplete "
                    "archive is intentional. "
                    f"Cause: {exc}"
                ) from exc
            print(
                "  warning: OpenClaw unavailable; intentionally skipped Kai / "
                f"direct-message trace because --allow-missing-openclaw was set ({exc})"
            )
            results[spec.name] = SourceResult("unavailable", detail=str(exc))
    return results, groups


def preview_cached_zshs(spec: SourceSpec, target: date) -> SourceResult:
    """Preview zshs from the last cached trace only; never opens SSH."""
    path = ai_trace_path_for_date(target, spec.name)
    if not path.exists():
        return SourceResult("empty", detail="not cached")
    try:
        text = read_text(path)
        stat = path.stat()
    except OSError:
        return SourceResult("empty", detail="not cached")
    sessions = sum(1 for line in text.split("\n") if TRACE_SESSION_HEADING_RE.match(line))
    messages = sum(1 for line in text.split("\n") if TRACE_MESSAGE_RE.match(line))
    detail = (
        f"cached, {stat.st_size:,} bytes, "
        f"updated {datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M')}"
    )
    return SourceResult(
        "pulled" if messages else "empty",
        transcript=text,
        detail=detail,
        message_count=messages,
        session_count=sessions,
    )


# Day timeline: every conversation of a day on one time axis. A trace holds one
# source, session after session, so what ran side by side and when nothing ran
# only shows once the day's messages are put in time order. WeChat messages
# Henry pasted into the diary go on the same axis. The file is rebuilt from the
# trace files and the diary on every run and holds nothing they do not.
TIMELINE_GAP_MINUTES = 20  # a silence longer than this ends a segment
TIMELINE_QUIET_MINUTES = 60  # a silence at least this long gets a line of its own
TIMELINE_TOPIC_CHARS = 48
# Session headings and message lines come from parse_trace, the same parser
# the trace guard uses. Web chats put tags such as [Health] between the id and
# the title; parse_trace keeps them for the timeline.
TIMELINE_ASSISTANTS = frozenset({*TRACE_ASSISTANTS.values(), "Claudian", "Gemini"})
# What a client wrote into Henry's turn: a page-open marker, pasted content
# (whose closing tag repeats the id), an HTML comment, and the file list Codex
# puts before the request. Old traces keep these, so the topic line has to
# step over them.
TIMELINE_MACHINE_BLOCK_RE = re.compile(
    r"<!--.*?-->|<(?P<tag>[a-z][\w-]*)\b[^>]*>.*?</(?P=tag)\b[^>]*>", re.DOTALL
)
TIMELINE_REQUEST_HEADING_RE = re.compile(r"(?m)^## My request\b[^\n]*:[ \t]*$")


def day_timeline_path(target: date) -> Path:
    return ai_conversation_dir_for_date(target) / f"{target.isoformat()}-timeline.md"


def day_timeline_messages(target: date) -> List[dict]:
    """Every timestamped message in the day's trace files, in file order."""
    messages: List[dict] = []
    speakers = (TRACE_USER, *TIMELINE_ASSISTANTS)
    # Blocks must stay unique across the day's trace files; the old parser
    # counted them in one global run, the shared parser counts per file.
    next_block = 1
    for path in day_trace_paths(target):
        source = path.stem[len(target.isoformat()) + 1:].removesuffix("-trace")
        sessions = parse_trace(read_text(path), speakers)
        if not sessions:
            continue
        shift = next_block - sessions[0].block
        for session in sessions:
            session.block += shift
            for unit in session.units:
                unit["block"] += shift
        next_block = max(session.block for session in sessions) + 1
        for session in sessions:
            if session.manual:
                # Henry's pasted record is a session of its own, as in the guard.
                label, session_id, title = "Kai", "manual", ""
            elif session.label:
                label = session.label
                session_id = session.session[:8]
                title = f"{session.tags} {session.title or ''}".strip()
            else:
                label, session_id, title = source, "", ""
            for unit in session.units:
                if unit["kind"] == "message":
                    first = unit["lines"][0]
                    message = TRACE_MESSAGE_RE.match(first)
                    if message is None:
                        continue
                    text = first[message.end():]
                    for extra in unit["lines"][1:]:
                        text += "\n" + extra
                    messages.append({
                        "at": datetime.strptime(unit["ts"], "%m/%d/%y %I:%M %p"),
                        "henry": message.group("speaker") == TRACE_USER,
                        "text": text,
                        "block": unit["block"],
                        "label": label,
                        "session": session_id,
                        "title": title,
                    })
                elif (
                    unit["kind"] not in ("marker", "heading")
                    and messages
                    and messages[-1]["block"] == unit["block"]
                ):
                    for extra in unit["lines"]:
                        messages[-1]["text"] += "\n" + extra
    return messages


# A WeChat message as the export pastes it into the diary: the sender's name,
# a line holding only the time, then the text. Pasting straight after a
# sentence leaves the first name at the end of that sentence. The export pads
# a one-digit hour with a second space ("2026/10/18  2:02").
TIMELINE_WECHAT_STAMP_RE = re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{2})$")
TIMELINE_WECHAT_NAME_CHARS = 24
TIMELINE_WECHAT_BLOCK = 1_000_000  # block numbers above this are pasted chats


def day_timeline_wechat_messages(target: date) -> Tuple[List[dict], int, int]:
    """WeChat messages of ``target`` in Henry's part of the diary.

    Also returns how many pasted messages carry another day's date, and how
    many have a sender that could not be read. A paste is in time order, so a
    time that runs backwards starts another pasted chat.
    """
    journal = journal_path_for_date(target)
    if not journal.exists():
        return [], 0, 0
    lines = [re.sub(r"^(?:> ?)+", "", line).strip() for line in henry_owned_text(journal).split("\n")]
    stamps = [index for index in range(1, len(lines)) if TIMELINE_WECHAT_STAMP_RE.match(lines[index])]
    stamp_set = set(stamps)
    names = {TRACE_USER} | {
        lines[index - 1] for index in stamps
        if 0 < len(lines[index - 1]) <= TIMELINE_WECHAT_NAME_CHARS
    }
    messages: List[dict] = []
    seen: set = set()
    other_day = unread = 0
    block = TIMELINE_WECHAT_BLOCK
    previous: Optional[datetime] = None
    for index in stamps:
        year, month, day, hour, minute = map(int, TIMELINE_WECHAT_STAMP_RE.match(lines[index]).groups())  # type: ignore[union-attr]
        try:
            at = datetime(year, month, day, hour, minute)
        except ValueError:
            continue
        who = lines[index - 1]
        if not 0 < len(who) <= TIMELINE_WECHAT_NAME_CHARS:
            who = max((name for name in names if who.endswith(name)), key=len, default="")
        # The line after the time is the text, unless it is the next sender's name.
        text = lines[index + 1] if index + 1 < len(lines) and index + 2 not in stamp_set else ""
        if previous is not None and at < previous:
            block += 1
        previous = at
        if at.date() != target:
            other_day += 1
            continue
        if (at, who, text) in seen:
            continue
        seen.add((at, who, text))
        unread += not who
        messages.append({
            "at": at, "henry": who == TRACE_USER, "text": text, "block": block,
            "label": "WeChat", "session": "", "title": "", "who": who,
        })
    return messages, other_day, unread


def timeline_code_span(text: str) -> str:
    """Henry's words as inline code, so they make no link and break no list."""
    text = re.sub(r"\s+", " ", text).strip().replace("`", "'")
    if len(text) > TIMELINE_TOPIC_CHARS:
        text = text[:TIMELINE_TOPIC_CHARS].rstrip() + "…"
    return f"`{text}`" if text else ""


def timeline_topic(text: str) -> str:
    """The first line Henry typed, past what the client or importer put there."""
    text = TIMELINE_REQUEST_HEADING_RE.split(text)[-1]
    for line in TIMELINE_MACHINE_BLOCK_RE.sub("\n", text).split("\n"):
        if line.strip() and not TRACE_ANNOTATION_RE.fullmatch(line.strip()):
            return timeline_code_span(line)
    return ""


def day_timeline_segments(messages: List[dict]) -> List[dict]:
    """Runs of one session's messages with no silence over the gap, by start time."""
    sessions: Dict[int, List[dict]] = {}
    for message in messages:
        sessions.setdefault(message["block"], []).append(message)
    gap = timedelta(minutes=TIMELINE_GAP_MINUTES)
    segments: List[dict] = []
    for block, items in sessions.items():
        segment: Optional[dict] = None
        for message in sorted(items, key=lambda item: item["at"]):
            if segment is None or message["at"] - segment["end"] > gap:
                segment = {
                    "start": message["at"], "end": message["at"], "block": block,
                    "label": message["label"], "session": message["session"],
                    "title": message["title"], "henry": 0, "assistant": 0, "topic": "",
                    "others": [],
                }
                segments.append(segment)
            segment["end"] = message["at"]
            segment["henry" if message["henry"] else "assistant"] += 1
            who = message.get("who")
            if who and not message["henry"] and who not in segment["others"]:
                segment["others"].append(who)
            if message["henry"] and not segment["topic"]:
                segment["topic"] = timeline_topic(message["text"])
    return sorted(segments, key=lambda item: (item["start"], item["end"], item["block"]))


def format_timeline_minutes(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    return (f"{hours}h " if hours else "") + f"{rest}m"


def render_day_timeline(target: date) -> str:
    """The day's timeline file, or "" when the day has no timestamped message."""
    wechat, other_day, unread = day_timeline_wechat_messages(target)
    imported_count = 0
    seen_pasted = {(m['at'], m['who'], m['text']) for m in wechat}
    chat_blocks: Dict[str, int] = {}
    for message in wechat_import.read_day(ROOT, target)['messages']:
        at = datetime.fromisoformat(message['at'])
        first_line = message['body'].split('\n', 1)[0]
        if (at, message['sender'], first_line) in seen_pasted:
            continue
        chat_blocks.setdefault(message['chat'], TIMELINE_WECHAT_BLOCK + 100000 + len(chat_blocks))
        wechat.append({'at': at, 'henry': message['sender'] == TRACE_USER,
                       'text': first_line, 'block': chat_blocks[message['chat']],
                       'label': 'WeChat', 'session': '', 'title': '', 'who': message['sender']})
        imported_count += 1
    segments = day_timeline_segments(day_timeline_messages(target) + wechat)
    if not segments:
        return ""
    minute = timedelta(minutes=1)

    def clock(moment: datetime) -> str:
        # A session that runs past midnight keeps its date visible.
        return moment.strftime("%H:%M" if moment.date() == target else "%m-%d %H:%M")

    def span(start: datetime, end: datetime) -> str:
        return clock(start) if start == end else f"{clock(start)}–{clock(end)}"

    def pasted(segment: dict) -> bool:
        return segment["block"] >= TIMELINE_WECHAT_BLOCK

    def name(segment: dict) -> str:
        if not pasted(segment):
            return f"{segment['label']} {segment['session']}".strip()
        # A pasted chat is named by who else spoke in it.
        others = [timeline_code_span(who) for who in segment["others"]]
        more = f" +{len(others) - 3}" if len(others) > 3 else ""
        return ("WeChat " + ", ".join(others[:3]) + more).strip()

    rows: List[str] = []
    latest: Optional[datetime] = None
    for segment in segments:
        if latest is not None and segment["start"] - latest >= timedelta(minutes=TIMELINE_QUIET_MINUTES):
            quiet = int((segment["start"] - latest) / minute)
            rows.append(
                f"- {span(latest, segment['start'])} · no messages for {format_timeline_minutes(quiet)}"
            )
        latest = max(latest or segment["end"], segment["end"])
        title = timeline_code_span(segment["title"])
        if segment["topic"]:
            topic = segment["topic"]
            # Some sources title a session with its first message; say it once.
            if title and topic.strip("`…").startswith(title.strip("`….")):
                title = ""
        elif pasted(segment):
            topic = "(no text from Henry)" if segment["henry"] else "(no message from Henry)"
        else:
            topic = "(no text from Henry)" if segment["henry"] else "(reply only)"
        rows.append(
            f"- {span(segment['start'], segment['end'])} · {name(segment)}"
            + (f" {title}" if title else "")
            + f" · Henry {segment['henry']}, {'others' if pasted(segment) else 'AI'} "
            + f"{segment['assistant']} · {topic}"
        )

    # Which sessions have a segment open in each minute of the day.
    open_at: Dict[datetime, Dict[int, str]] = {}
    for segment in segments:
        moment = segment["start"]
        while moment <= segment["end"]:
            open_at.setdefault(moment, {})[segment["block"]] = name(segment)
            moment += minute
    together: List[List[object]] = []  # [start, end, names]
    for moment in sorted(open_at):
        names = [open_at[moment][block] for block in sorted(open_at[moment])]
        if len(names) < 2:
            continue
        if together and together[-1][2] == names and together[-1][1] == moment - minute:
            together[-1][1] = moment
        else:
            together.append([moment, moment, names])
    shared = sum(1 for sessions in open_at.values() if len(sessions) > 1)

    sessions = [segment for segment in segments if not pasted(segment)]
    count = len({segment["block"] for segment in sessions})
    chats = [segment for segment in segments if pasted(segment)]
    summary = (
        f"First message {clock(segments[0]['start'])}, last "
        f"{clock(max(segment['end'] for segment in segments))}. "
    )
    if sessions:
        summary += (
            f"{count} session" + ("s" if count > 1 else "") + f" in {len(sessions)} segment"
            + ("s" if len(sessions) > 1 else "") + "; "
        )
    summary += (
        f"{format_timeline_minutes(len(open_at))} inside a segment"
        + (f", {format_timeline_minutes(shared)} of it in two or more at once." if shared else ".")
    )
    if chats:
        summary += (
            f" WeChat: {len(wechat)} message" + ("s" if len(wechat) > 1 else "")
            + (" from the diary and imported exports" if imported_count else " from the diary")
            + f" in {len(chats)} segment" + ("s" if len(chats) > 1 else "") + "."
        )
    if other_day:
        summary += f" Pasted WeChat messages dated another day, left out: {other_day}."
    if unread:
        summary += f" WeChat messages whose sender could not be read: {unread}."
    lines = [
        "---",
        f"date: {target.isoformat()}",
        "source: timeline",
        "generated_by: scripts/copilot.py writeback-ai-day",
        "---",
        "",
        f"# {target.isoformat()} Day Timeline",
        "",
        "Rebuilt on every run from the day's traces and from the WeChat messages Henry pasted "
        "into the diary. It is an index: quote from the traces and the diary. A silence here "
        "only means no AI conversation and no pasted chat.",
        "",
        "A segment is a run of messages in one session, or in one pasted chat, with no silence "
        f"over {TIMELINE_GAP_MINUTES} minutes; times are to the minute. Each line gives the session "
        "or who else was in the chat, how many messages Henry and the other side sent, and "
        "Henry's first words in the segment.",
        "",
        summary,
        "",
        "## Timeline",
        "",
        *rows,
    ]
    if imported_count:
        lines[8] = ("Rebuilt from the day's AI traces, pasted chats and imported WeChat exports. "
                    "Quote original records, not this index. Forwarded messages remain quoted content; "
                    "their internal timestamps are not Henry's timeline events. Gaps only mean no recorded messages.")
    if together:
        lines += ["", "## Side by side", ""]
        lines += [f"- {span(start, end)} · " + " + ".join(names) for start, end, names in together]  # type: ignore[arg-type]
    return "\n".join(lines) + "\n"


def write_day_timeline(target: date) -> Optional[Path]:
    """Rebuild the day's timeline from its traces; None when there is nothing to show."""
    content = render_day_timeline(target)
    if not content:
        return None
    path = day_timeline_path(target)
    if not path.exists() or read_text(path) != content:
        write_text(path, content)
        print(f"  wrote: {path.relative_to(ROOT)}")
    return path


def cmd_day_timeline(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date)
    if args.dry_run:
        print(render_day_timeline(target) or f"No timestamped AI messages on {target.isoformat()}", end="")
        return
    path = write_day_timeline(target)
    print(path if path else f"No timestamped AI messages on {target.isoformat()}")


def render_hook_fallback_turn(
    target: date,
    payload: dict,
    *,
    include_prompt: bool = True,
    include_assistant: bool = True,
) -> str:
    """Render the current hook turn when the Codex rollout is not flushed yet."""
    prompt = clean_codex_user_text(str(payload.get("prompt") or "")).strip()
    assistant = clean_codex_assistant_text(
        str(payload.get("last_assistant_message") or "")
    ).strip()
    if not prompt or not assistant or not (include_prompt or include_assistant):
        return ""
    session_id = str(payload.get("session_id") or "unknown-session")
    turn_id = str(payload.get("turn_id") or "unknown-turn")
    timestamp = str(payload.get("timestamp") or datetime.now().astimezone().isoformat())
    try:
        display_ts = format_chat_timestamp(timestamp)
    except ValueError:
        display_ts = format_chat_timestamp(datetime.now().astimezone().isoformat())
    lines = [
        f"### Codex Thread {session_id}",
        "",
        f"> hook-fallback-turn: {turn_id}",
        "",
    ]
    if include_prompt:
        lines.extend([f"[{display_ts}] Henry: {prompt}", ""])
    if include_assistant:
        lines.append(f"[{display_ts}] Codex: {assistant}")
    return "\n".join(lines).rstrip()


def existing_hook_fallback_blocks(target: date) -> List[Tuple[str, List[str]]]:
    """Return fallback blocks and their message bodies from the current trace."""
    trace_path = ai_trace_path_for_date(target, "codex")
    if not trace_path.exists():
        return []
    text = read_text(trace_path)
    blocks = re.split(r"(?m)(?=^### Codex Thread )", text)
    result: List[Tuple[str, List[str]]] = []
    for block in blocks:
        if "> hook-fallback-turn:" not in block:
            continue
        messages = [
            match.group(1).strip()
            for match in re.finditer(
                r"(?ms)^\[[^\]]+\] (?:Henry|Codex): (.*?)(?=^\[[^\]]+\] (?:Henry|Codex): |\Z)",
                block,
            )
            if match.group(1).strip()
        ]
        result.append((block.strip(), messages))
    return result


def ensure_single_from_kai_link(
    journal_text: str,
    link: str,
    description: str,
) -> str:
    """Keep exactly one bullet for a generated trace wikilink."""
    marker = "## 💬 From Kai"
    idx = journal_text.find(marker)
    if idx == -1:
        raise ValueError(f"Section '{marker}' not found in journal")
    body_start = idx + len(marker)
    after = journal_text[body_start:]
    next_h2 = re.search(r"(?m)^## ", after)
    body_end = body_start + next_h2.start() if next_h2 else len(journal_text)
    body_lines = journal_text[body_start:body_end].splitlines()
    kept = [line for line in body_lines if link not in line]
    while kept and not kept[-1].strip():
        kept.pop()
    kept.extend(["", f"- {link}：{description}"])
    body = "\n".join(kept).strip()
    tail = journal_text[body_end:]
    return (
        journal_text[:body_start].rstrip()
        + "\n\n"
        + body
        + ("\n\n" + tail.lstrip("\n") if tail else "\n")
    )


def writeback_ai_day(
    target: date,
    *,
    create_journal: bool = False,
    hook_payload: Optional[dict] = None,
    allow_missing_openclaw: bool = False,
    web_chats: bool = False,
    allow_missing_web_chats: bool = False,
    force: bool = False,
    web_chats_synced: bool = False,
    update_journal: bool = True,
    pull_openclaw: bool = True,
    pull_zshs: bool = False,
    zshs_respect_cooldown: bool = True,
    skip_unchanged: bool = False,
) -> dict:
    """Refresh daily traces and journal links, optionally closing a hook turn.

    `web_chats` first syncs Claude/ChatGPT/DeepSeek/Gemini web conversations
    through Chrome; providers in OPTIONAL_WEB_CHAT_PROVIDERS only warn on failure.
    Hooks leave it off so finishing a turn never launches the browser.
    `web_chats_synced` says a sync in this run already covered them, so the
    local archive is read as it is.
    Archived messages that a source no longer has are kept in their trace
    unless `force` is set, which needs Henry's explicit approval.
    The daytime refresh (`refresh-ai-day`) turns `update_journal` off, so the
    diary Henry may be typing in is neither required, created nor rewritten;
    turns `pull_openclaw` off on the runs that should not open an SSH
    connection, which leaves the existing Kai trace as it is; and sets
    `skip_unchanged` so identical traces are not written again.
    `pull_zshs` reads the optional internship host (zshs): when it is
    unreachable the run prints one warning and leaves its traces alone, so a
    missing machine never stops the archive.
    """
    jp = journal_path_for_date(target)
    if update_journal and not jp.exists() and not create_journal:
        raise FileNotFoundError(f"Journal not found: {jp}")
    if web_chats and not web_chats_synced:
        refresh_web_chats_for_writeback(target, allow_missing_web_chats)
    if update_journal and not jp.exists():
        write_text(jp, render_diary_from_template(target))

    options = SourceOptions(
        pull_openclaw=pull_openclaw,
        allow_missing_openclaw=allow_missing_openclaw,
        pull_zshs=pull_zshs,
        zshs_respect_cooldown=zshs_respect_cooldown,
        web_chats=web_chats,
    )
    # Codex is pulled first: delayed hook turns are folded into its transcript
    # before the rest of the registry is read.
    codex_result = pull_codex(target, options)
    codex_transcript = codex_result.transcript
    # Keep delayed turns from other concurrent finalizers. Once every message
    # in a fallback block appears in the real rollout export, the block drops
    # out automatically on the next refresh.
    for old_block, messages in existing_hook_fallback_blocks(target):
        if any(message not in codex_transcript for message in messages):
            codex_transcript = (
                codex_transcript.rstrip() + "\n\n" + old_block
                if codex_transcript
                else old_block
            )
    prompt = clean_codex_user_text(str((hook_payload or {}).get("prompt") or "")).strip()
    assistant = clean_codex_assistant_text(
        str((hook_payload or {}).get("last_assistant_message") or "")
    ).strip()
    prompt_missing = bool(prompt and prompt not in codex_transcript)
    assistant_missing = bool(assistant and assistant not in codex_transcript)
    fallback = render_hook_fallback_turn(
        target,
        hook_payload or {},
        include_prompt=prompt_missing,
        include_assistant=assistant_missing,
    )
    fallback_used = False
    if fallback:
        codex_transcript = (
            codex_transcript.rstrip() + "\n\n" + fallback
            if codex_transcript
            else fallback
        )
        fallback_used = True
    if codex_transcript:
        warn_if_oversized_codex_transcript(
            codex_transcript, f"Codex trace for {target.isoformat()}"
        )
    codex_result.transcript = codex_transcript
    codex_result.status = "pulled" if codex_transcript else "empty"

    collected, group_results = collect_source_results(
        target, options, skip=("codex",)
    )
    results: Dict[str, SourceResult] = {"codex": codex_result, **collected}
    openclaw_result = results.get("openclaw", SourceResult("skipped"))
    zshs_group = group_results.get("zshs", SourceGroupResult("skipped"))
    zshs_status = zshs_group.status
    zshs_detail = zshs_group.detail
    openclaw_transcript = openclaw_result.transcript

    wechat_result = wechat_import.import_exports(ROOT)
    for warning in wechat_result['warnings']:
        print('  WARNING: WeChat import: ' + warning)
    for path in wechat_result['written']:
        print('  wrote: ' + str(Path(path).relative_to(ROOT)))
    changed_wechat_days = {Path(path).name[:10] for path in wechat_result['written']}
    for day in sorted(changed_wechat_days - {target.isoformat()}):
        write_day_timeline(date.fromisoformat(day))

    wechat_messages = wechat_import.read_day(ROOT, target)['messages']
    if (
        not any(result.transcript for result in results.values())
        and not wechat_messages
        and not (update_journal and zshs_status == "unavailable")
    ):
        raise NoAIConversations(
            "No AI conversations (Codex, Claude Code, Life Claude Renderer, Antigravity, "
            "DeepSeek Harness, OpenCode, OpenClaw, zshs, or Claude/ChatGPT/DeepSeek/Gemini web) "
            f"found for date: {target.isoformat()}",
            results,
            group_results,
        )

    openclaw_path = ai_trace_path_for_date(target, "openclaw")
    if openclaw_transcript and openclaw_path.exists():
        openclaw_transcript = preserve_manual_openclaw_blocks(
            openclaw_transcript,
            read_text(openclaw_path),
        )
        openclaw_result.transcript = openclaw_transcript

    traces: List[Tuple[SourceSpec, Path, SourceResult]] = []
    for spec in SOURCES:
        result = results.get(spec.name)
        if result is None or not result.transcript:
            continue
        path = ai_trace_path_for_date(target, spec.name)
        result.trace_path = path
        traces.append((spec, path, result))

    kept_lost_messages: Dict[str, int] = {}
    for spec, path, result in traces:
        header = [
            "---",
            f"date: {target.isoformat()}",
            f"source: {spec.name}",
            *spec.frontmatter,
            "generated_by: scripts/copilot.py writeback-ai-day",
            "---",
            "",
            f"# {target.isoformat()} {spec.trace_title}",
            "",
        ]
        kept = write_ai_trace(
            path,
            header,
            result.transcript,
            spec.name,
            result.load_records,
            force=force,
            skip_unchanged=skip_unchanged,
        )
        if kept:
            kept_lost_messages[spec.name] = kept
    # The timeline is derived from the traces just written; it must never fail the archive.
    try:
        timeline_path = write_day_timeline(target)
    except Exception as exc:
        timeline_path = None
        print(f"  warning: day timeline not written ({exc})")

    if update_journal:
        # Normalize generated wikilinks so retries and concurrent sessions cannot
        # produce more than one bullet for a source/day.
        for day in wechat_result['days']:
            sync_wechat_journal_index(date.fromisoformat(day))
        journal_text = read_text(jp)
        for spec, path, _result in traces:
            journal_text = ensure_single_from_kai_link(
                journal_text,
                obsidian_wikilink_for_path(path),
                spec.from_kai_description,
            )
        write_text(jp, journal_text)
        print(f"  updated: {jp.relative_to(ROOT)}")

    codex_path = ai_trace_path_for_date(target, "codex")
    trace_text = read_text(codex_path) if codex_transcript else ""
    if hook_payload:
        missing: List[str] = []
        if prompt and prompt not in trace_text:
            missing.append("user prompt")
        if assistant and assistant not in trace_text:
            missing.append("assistant message")
        turn_id = str(hook_payload.get("turn_id") or "")
        if turn_id and turn_id not in trace_text and fallback_used:
            missing.append("turn id")
        if missing:
            raise ValueError(
                "Final trace verification failed: " + ", ".join(missing)
            )

    def written_trace(name: str) -> str:
        result = results.get(name)
        if result is None or not result.transcript or result.trace_path is None:
            return ""
        return str(result.trace_path)

    payload: Dict[str, object] = {
        "journal": str(jp) if update_journal else "",
        "openclaw_status": openclaw_result.status,
        "codex_trace": written_trace("codex"),
        "claude_code_trace": written_trace("claude-code"),
        "renderer_trace": written_trace("life-claude-renderer"),
        "antigravity_trace": written_trace("antigravity"),
        "deepseek_harness_trace": written_trace("deepseek-harness"),
        "opencode_trace": written_trace("opencode"),
        "openclaw_trace": written_trace("openclaw"),
        "zshs_status": zshs_status,
        "zshs_detail": zshs_detail,
        "zshs_codex_trace": written_trace("zshs-codex"),
        "zshs_claude_code_trace": written_trace("zshs-claude-code"),
        "zshs_catpaw_trace": written_trace("zshs-catpaw"),
        "zshs_antigravity_trace": written_trace("zshs-antigravity"),
        "claude_web_trace": written_trace("claude-web"),
        "chatgpt_web_trace": written_trace("chatgpt-web"),
        "deepseek_web_trace": written_trace("deepseek-web"),
        "gemini_web_trace": written_trace("gemini-web"),
        "timeline": str(timeline_path) if timeline_path else "",
        "wechat": wechat_result,
        "fallback_used": fallback_used,
        "kept_lost_messages": kept_lost_messages,
    }
    # One result per spec, in registry order, beside the top-level keys the CLI
    # and tests already read. The flat *_trace keys above stay for those callers.
    payload.update(results)
    return payload


def writeback_result_payload(result: Dict[str, object]) -> Dict[str, object]:
    """Make a writeback result JSON-safe for the hook's one-line output."""
    payload: Dict[str, object] = {}
    for key, value in result.items():
        if isinstance(value, SourceResult):
            payload[key] = {
                "status": value.status,
                "transcript_chars": len(value.transcript),
                "message_count": value.message_count,
                "session_count": value.session_count,
                "detail": value.detail,
                "trace": str(value.trace_path) if value.trace_path else "",
            }
        else:
            payload[key] = value
    return payload


# A day is archived when its diary analysis starts, and nothing archives it
# again that night. What was said afterwards (the analysis conversation itself,
# anything up to midnight) reaches the traces when the next night's run takes
# the earlier day along.
EARLIER_DAY_LOOKBACK_DAYS = 7


def earlier_archived_day(target: date, today: Optional[date] = None) -> Optional[date]:
    """The latest archived day before ``target``, for a run on today or yesterday.

    A deliberate rerun of an older date takes no other day along: old traces
    are only rewritten when Henry asks for that date.
    """
    if not 0 <= ((today or date.today()) - target).days <= 1:
        return None
    for back in range(1, EARLIER_DAY_LOOKBACK_DAYS + 1):
        day = target - timedelta(days=back)
        if day_trace_paths(day) and journal_path_for_date(day).exists():
            return day
    return None


def day_trace_message_count(day: date) -> int:
    return sum(
        1
        for path in day_trace_paths(day)
        for line in read_text(path).split("\n")
        if TRACE_MESSAGE_RE.match(line)
    )


def archive_earlier_day_again(target: date, today: Optional[date] = None, **options: bool) -> Optional[str]:
    """Archive the latest earlier day again; one line on what that added.

    Never forced, and never fatal: the target day's archive is already written.
    """
    day = earlier_archived_day(target, today)
    if day is None:
        return None
    before = day_trace_message_count(day)
    try:
        writeback_ai_day(day, **options)
    except Exception as exc:
        return (
            f"WARNING: could not archive {day.isoformat()} again ({exc}); messages sent "
            "after its last archive may still be missing from its traces."
        )
    added = day_trace_message_count(day) - before
    if added <= 0:
        return f"Earlier day {day.isoformat()} archived again: nothing new."
    return (
        f"Earlier day {day.isoformat()} archived again: {added} message"
        + ("s" if added > 1 else "") + " sent after its last archive "
        + ("are" if added > 1 else "is") + " now in its traces."
    )


def cmd_writeback_ai_day(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date)
    options = {
        "allow_missing_openclaw": bool(getattr(args, "allow_missing_openclaw", False)),
        # The CLI parser turns web chats on; programmatic callers opt in.
        "web_chats": bool(getattr(args, "web_chats", False)),
        "allow_missing_web_chats": bool(getattr(args, "allow_missing_web_chats", False)),
        "pull_zshs": not bool(getattr(args, "no_zshs", False)),
    }
    result = writeback_ai_day(
        target,
        create_journal=bool(getattr(args, "create_journal", False)),
        force=bool(getattr(args, "force", False)),
        # The nightly archive always tries, even inside the refresh cooldown.
        zshs_respect_cooldown=False,
        **options,
    )
    # The sync above fetched every changed web conversation, the earlier day's too.
    if result.get("zshs_status") == "unavailable":
        options["pull_zshs"] = False
    earlier = archive_earlier_day_again(target, web_chats_synced=True, **options)
    if earlier:
        print(earlier)
    # Diary Mode reads next. List what cannot be read in one go, so the reading
    # plan is known up front instead of discovered by a truncated tool output.
    try:
        summary = format_read_budget(audit_read_budget(target), include_ok=False)
    except Exception as exc:  # the archive is already written; a size report must not fail it
        summary = [f"Read budget: unavailable ({exc})"]
    try:
        summary += format_pages_mentioned(pages_mentioned(target))
    except Exception as exc:
        summary.append(f"People pages: unavailable ({exc})")
    try:
        summary += format_memory_aging(audit_memory_aging(target))
    except Exception as exc:
        summary.append(f"Memory aging: unavailable ({exc})")
    for line in summary:
        print(line)
    print(result["journal"])


def refresh_schedule_snapshot(max_age_sec: int = 900) -> bool:
    """Best-effort refresh of the Calendar/Reminders mirror for Kai and local chats."""
    ctl = ROOT / "tools" / "apple-eventkit" / "eventkit-ctl"
    if not ctl.exists():
        return False
    out_path = ROOT / "tools" / "apple-eventkit" / "schedule-snapshot.json"
    try:
        proc = subprocess.run(
            [
                str(ctl),
                "snapshot",
                "--out",
                str(out_path),
                "--max-age-sec",
                str(max_age_sec),
                "--best-effort",
            ],
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if proc.returncode != 0 or not proc.stdout.strip():
        return False
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return False
    return bool(payload.get("changed"))


def cmd_refresh_ai_day(args: argparse.Namespace) -> None:
    """Bring the day's traces and timeline up to date between diary analyses.

    The Mac's sync job runs this before every push to Kai's mirror, so what was
    said to Claude Code or Codex reaches Kai within minutes, and what was said
    to Kai reaches this vault the next time the Mac is awake. It is a courtesy
    copy: the nightly `writeback-ai-day` stays the authoritative archive. So
    it never touches the diary, never syncs web chats (that opens Chrome),
    never forces, treats an unreachable Kai or zshs as normal, and prints one
    line only when it wrote something.
    """
    target = parse_date_or_today(getattr(args, "date", None))
    captured = io.StringIO()
    stdout, sys.stdout = sys.stdout, captured
    no_conversations: Optional[NoAIConversations] = None
    try:
        try:
            result = writeback_ai_day(
                target,
                update_journal=False,
                allow_missing_openclaw=True,
                pull_openclaw=not getattr(args, "no_openclaw", False),
                pull_zshs=not getattr(args, "no_zshs", False),
                skip_unchanged=True,
            )
        except NoAIConversations as exc:
            result = {}
            no_conversations = exc
    finally:
        sys.stdout = stdout
    log = captured.getvalue()
    if no_conversations is not None:
        # A day with nothing to archive yet: the exception carries the pull
        # results, so the status lines never depend on the captured log text.
        openclaw_status = no_conversations.source_status("openclaw")
        zshs_status = no_conversations.group_status("zshs")
    else:
        openclaw_result = result.get("openclaw")
        openclaw_status = (
            openclaw_result.status
            if isinstance(openclaw_result, SourceResult)
            else "skipped"
        )
        zshs_status = str(result.get("zshs_status", "skipped"))
    if getattr(args, "verbose", False):
        print(log, end="")
    wrote = [
        line.split("wrote:", 1)[1].strip().rsplit("/", 1)[-1]
        for line in log.splitlines() if "wrote:" in line
    ]
    if refresh_schedule_snapshot(max_age_sec=900):
        wrote.append("schedule-snapshot.json")
    if wrote:
        for line in log.splitlines():
            if "WARNING" in line:
                print(line.strip())
        print(f"refreshed {target.isoformat()}: {', '.join(wrote)}")
    # One line for the optional internship host; absent is a normal day.
    print(f"zshs: {zshs_status}")
    # The sync job reads this line to decide when Kai was last pulled.
    print(f"openclaw: {openclaw_status}")


def cmd_sync_web_chats(args: argparse.Namespace) -> None:
    try:
        result = sync_web_chats(args.provider or None)
    except WebChatsUnavailable as exc:
        # Still show the providers that synced before reporting the failure.
        if exc.result:
            print(json.dumps(exc.result, ensure_ascii=False, indent=2))
        raise
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_web_chats_status(_args: argparse.Namespace) -> None:
    manifest_path = CHROME_NATIVE_MESSAGING_HOSTS_DIR / f"{WEB_CHATS_HOST_NAME}.json"
    status: Dict[str, object] = {
        "archive_dir": str(WEB_CHATS_DIR),
        "native_host_registered": manifest_path.exists(),
        "installed_extension_dir": str(WEB_CHATS_INSTALL_DIR / "extension"),
        "host_connected": web_chats_host_alive(),
    }
    index = load_web_chats_index(WEB_CHATS_DIR)
    for provider in WEB_CHAT_SOURCES:
        entry = index.get("providers", {}).get(provider, {})
        status[provider] = {
            "stored": len(entry.get("stored", {})),
            "listed": len(entry.get("listed", {})),
            "last_success_at": entry.get("last_success_at", ""),
            "last_result": entry.get("last_result", {}),
        }
    print(json.dumps(status, ensure_ascii=False, indent=2))


def cmd_install_web_chats(_args: argparse.Namespace) -> None:
    result = install_web_chats()
    print("Installed Life Copilot web chat archiver.")
    print(f"  extension folder: {result['extension_dir']}")
    print(f"  extension:        v{result['extension_version']} ({result['extension_id']})")
    print(f"  native host:      {result['native_host_manifest']}")
    print(f"  archive:          {result['archive_dir']}")
    print()
    reload_state = reload_web_chats_extension(result["extension_version"])
    if reload_state == "reloaded":
        print(f"The Chrome extension reloaded and now runs v{result['extension_version']}.")
    elif reload_state == "stale":
        print(
            f"The Chrome extension did not switch to v{result['extension_version']}. Open "
            "chrome://extensions and press reload on its card once."
        )
    else:
        print("One-time Chrome step:")
        print("  1. Open chrome://extensions and turn on Developer mode.")
        print("  2. Click 'Load unpacked' and choose the extension folder above")
        print("     (press Cmd+Shift+G in the file picker to paste the path).")


def cmd_finalize_ai_day(args: argparse.Namespace) -> None:
    input_path = Path(args.hook_input_file)
    if not input_path.exists():
        raise FileNotFoundError(f"Hook input file not found: {input_path}")
    payload = json.loads(read_text(input_path))
    if not isinstance(payload, dict):
        raise ValueError("Hook input must be a JSON object")
    target_raw = args.date or payload.get("date")
    target = parse_date_str(str(target_raw)) if target_raw else date.today()
    result = writeback_ai_day(
        target,
        create_journal=True,
        hook_payload=payload,
    )
    print(json.dumps(writeback_result_payload(result), ensure_ascii=False))


# --- Memory commands ---

def ensure_memory_sections(text: str) -> str:
    required = ["## Stable Profile", "## Active Hypotheses (Last 30 Days)", "## Canonical Memories"]
    if all(s in text for s in required):
        return text

    appends = []
    if "## Memory Governance" not in text:
        appends.append("## Memory Governance (v2)\n- Stable Profile: low-frequency, identity-level stable traits.\n- Active Hypotheses: last 30 days, high relevance, fast-changing.\n- Canonical Memories: verified durable conclusions with evidence links.\n")

    templates = {
        "## Stable Profile": "## Stable Profile\n- (add stable traits here)\n",
        "## Active Hypotheses (Last 30 Days)": "## Active Hypotheses (Last 30 Days)\n- (new memory entries are appended here by script)\n",
        "## Canonical Memories": "## Canonical Memories\n- (promote only verified high-confidence patterns here)\n"
    }

    for s in required:
        if s not in text:
            appends.append(templates[s])

    if appends:
        text = text.rstrip() + "\n\n" + "\n".join(appends).rstrip()

    return text + "\n"


def insert_line_under_section(text: str, section: str, line: str) -> str:
    if line in text:
        return text
    pattern = re.compile(rf"(^## {re.escape(section)}\s*$)", re.MULTILINE)
    m = pattern.search(text)
    if not m:
        return text + f"\n## {section}\n- {line}\n"
    start = m.end()
    next_h = re.search(r"(?m)^## ", text[start:])
    end = start + next_h.start() if next_h else len(text)
    body = text[start:end].rstrip()
    body = (body + f"\n- {line}\n\n") if body else f"\n- {line}\n\n"
    return text[:start] + body + text[end:]


def cmd_writeback_memory(args: argparse.Namespace) -> None:
    if not MEMORY_FILE.exists():
        raise FileNotFoundError(f"Memory file not found: {MEMORY_FILE}")
    mem = ensure_memory_sections(read_text(MEMORY_FILE))
    entry = f"[{args.date}] {args.kind}: {args.content.strip()}"
    section = args.section or "Active Hypotheses (Last 30 Days)"
    write_text(MEMORY_FILE, insert_line_under_section(mem, section, entry))
    print(str(MEMORY_FILE))


def _memory_section_bounds(text: str, section: str) -> Tuple[int, int]:
    pattern = re.compile(rf"(?m)^## {re.escape(section)}\s*$")
    match = pattern.search(text)
    if not match:
        raise ValueError(f"Memory section not found: {section}")
    body_start = match.end()
    next_heading = re.search(r"(?m)^## ", text[body_start:])
    body_end = body_start + next_heading.start() if next_heading else len(text)
    return body_start, body_end


def _replace_memory_section_body(text: str, section: str, body: str) -> str:
    start, end = _memory_section_bounds(text, section)
    normalized = "\n" + body.strip() + "\n\n"
    return text[:start] + normalized + text[end:].lstrip("\n")


def _find_memory_entry_block(body: str, match_entry: str) -> Optional[Tuple[int, int, List[str]]]:
    """Find one top-level memory bullet and its continuation lines."""
    lines = body.splitlines()
    expected = match_entry.strip()
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped not in {f"- {expected}", f"* {expected}"}:
            continue
        end = index + 1
        while end < len(lines):
            candidate = lines[end]
            if re.match(r"^[-*]\s+\[\d{4}-\d{2}-\d{2}\]", candidate.strip()):
                break
            end += 1
        return index, end, lines[index:end]
    return None


def _remove_memory_entry(body: str, match_entry: str) -> Tuple[str, List[str]]:
    found = _find_memory_entry_block(body, match_entry)
    if not found:
        raise ValueError(f"Memory entry not found: {match_entry}")
    start, end, block = found
    lines = body.splitlines()
    remaining = lines[:start] + lines[end:]
    return "\n".join(remaining).strip(), block


def _append_memory_entry(body: str, entry: str) -> Tuple[str, bool]:
    if _find_memory_entry_block(body, entry):
        return body.strip(), False
    addition = f"- {entry.strip()}"
    return (body.rstrip() + "\n" + addition).strip(), True


def _archive_memory_block(
    archive_text: str,
    block: List[str],
    target_date: str,
    action: str,
    reason: str,
) -> Tuple[str, bool]:
    first = block[0].strip()
    if first.startswith(("- ", "* ")):
        first = first[2:].strip()
    marker = f"Archived: [[{target_date}]]; action={action}; reason={reason.strip()}"
    archived_lines = [f"- {first} ({marker})", *block[1:]]
    archived_block = "\n".join(archived_lines).strip()
    if archived_block in archive_text:
        return archive_text, False
    base = archive_text.rstrip()
    if not base:
        base = "## Legacy Stream (Pre-v2)"
    return (base + "\n" + archived_block + "\n"), True


def _archive_contains_memory_entry(archive_text: str, match_entry: str, action: str) -> bool:
    expected = match_entry.strip()
    return any(expected in line and f"action={action}" in line for line in archive_text.splitlines())


def _validated_memory_entry(operation: dict, target_date: str) -> str:
    kind = str(operation.get("kind", "")).strip()
    content = str(operation.get("content", "")).strip()
    if not kind or not content:
        raise ValueError("Memory add/replace/promote operations require kind and content")
    if "\n" in kind or "\n" in content:
        raise ValueError("Automatic memory entries must be single-line")
    if not re.search(r"\[\[\d{4}-\d{2}-\d{2}\]\]", content):
        raise ValueError("Automatic memory entries require at least one dated wikilink")
    if re.match(r"^\[\d{4}-\d{2}-\d{2}\]\s", content):
        raise ValueError("Memory entry content must not repeat a leading [YYYY-MM-DD] header; put the slug in kind")
    return f"[{target_date}] {kind}: {content}"


def maintain_memory_text(
    memory_text: str,
    archive_text: str,
    manifest: dict,
    target_date: str,
) -> Tuple[str, str, List[dict]]:
    """Apply a validated, compare-and-swap memory maintenance transaction."""
    original_memory_text = memory_text
    original_archive_text = archive_text
    operations = manifest.get("operations") if isinstance(manifest, dict) else None
    if not isinstance(operations, list) or not operations:
        raise ValueError("Memory maintenance manifest requires a non-empty operations list")

    memory_text = ensure_memory_sections(memory_text)
    stable_section = "Stable Profile"
    active_section = "Active Hypotheses (Last 30 Days)"
    canonical_section = "Canonical Memories"
    stable_start, stable_end = _memory_section_bounds(memory_text, stable_section)
    active_start, active_end = _memory_section_bounds(memory_text, active_section)
    canonical_start, canonical_end = _memory_section_bounds(memory_text, canonical_section)
    stable_body = memory_text[stable_start:stable_end].strip()
    active_body = memory_text[active_start:active_end].strip()
    canonical_body = memory_text[canonical_start:canonical_end].strip()
    stable_changed = False
    active_changed = False
    canonical_changed = False
    changes: List[dict] = []

    allowed = {"no-op", "add-active", "replace-active", "promote-stable", "promote-canonical", "archive-active"}
    for raw_operation in operations:
        if not isinstance(raw_operation, dict):
            raise ValueError("Each memory maintenance operation must be an object")
        operation = dict(raw_operation)
        action = str(operation.get("action", "")).strip()
        if action not in allowed:
            raise ValueError(f"Unsupported memory maintenance action: {action}")

        reason = str(operation.get("reason", "")).strip()
        if action == "no-op":
            changes.append({"action": action, "changed": False, "reason": reason})
            continue

        if action == "add-active":
            entry = _validated_memory_entry(operation, target_date)
            active_body, changed = _append_memory_entry(active_body, entry)
            active_changed = active_changed or changed
            changes.append({"action": action, "changed": changed, "entry": entry})
            continue

        match_entry = str(operation.get("match", "")).strip()
        if not match_entry:
            raise ValueError(f"{action} requires an exact match entry")
        if not reason:
            raise ValueError(f"{action} requires a reason")

        replacement = ""
        destination_body = active_body
        destination_section = active_section
        if action in {"replace-active", "promote-stable", "promote-canonical"}:
            replacement = _validated_memory_entry(operation, target_date)
            if action == "promote-stable":
                destination_body = stable_body
                destination_section = stable_section
            elif action == "promote-canonical":
                destination_body = canonical_body
                destination_section = canonical_section
            else:
                destination_body = active_body
                destination_section = active_section

        found = _find_memory_entry_block(active_body, match_entry)
        already_applied = bool(replacement and _find_memory_entry_block(destination_body, replacement))
        if not found:
            if already_applied:
                if _archive_contains_memory_entry(archive_text, match_entry, action):
                    changes.append({"action": action, "changed": False, "entry": replacement})
                    continue
                raise ValueError(
                    f"Memory entry conflict for {action}: target already exists in {destination_section}, "
                    f"but original entry is missing from archive: {match_entry}"
                )
            if action == "archive-active" and _archive_contains_memory_entry(
                archive_text, match_entry, action
            ):
                changes.append({"action": action, "changed": False, "entry": match_entry})
                continue
            raise ValueError(f"Memory entry not found for {action}: {match_entry}")

        active_body, removed_block = _remove_memory_entry(active_body, match_entry)
        active_changed = True
        archive_text, _ = _archive_memory_block(
            archive_text,
            removed_block,
            target_date,
            action,
            reason,
        )

        if action == "replace-active":
            active_body, _ = _append_memory_entry(active_body, replacement)
        elif action == "promote-stable":
            stable_body, appended = _append_memory_entry(stable_body, replacement)
            stable_changed = stable_changed or appended
        elif action == "promote-canonical":
            canonical_body, appended = _append_memory_entry(canonical_body, replacement)
            canonical_changed = canonical_changed or appended

        changes.append({
            "action": action,
            "changed": True,
            "entry": replacement or match_entry,
        })

    if not any(item.get("changed") for item in changes):
        return original_memory_text, original_archive_text, changes
    if stable_changed:
        memory_text = _replace_memory_section_body(memory_text, stable_section, stable_body)
    if active_changed:
        memory_text = _replace_memory_section_body(memory_text, active_section, active_body)
    if canonical_changed:
        memory_text = _replace_memory_section_body(memory_text, canonical_section, canonical_body)
    return memory_text, archive_text, changes


def cmd_maintain_memory(args: argparse.Namespace) -> None:
    if not MEMORY_FILE.exists():
        raise FileNotFoundError(f"Memory file not found: {MEMORY_FILE}")
    parse_date_str(args.date)
    manifest_path = Path(args.input_file).expanduser()
    manifest = json.loads(read_text(manifest_path))
    original_memory = read_text(MEMORY_FILE)
    archive_existed = MEMORY_ARCHIVE_FILE.exists()
    original_archive = read_text(MEMORY_ARCHIVE_FILE) if archive_existed else ""
    updated_memory, updated_archive, changes = maintain_memory_text(
        original_memory,
        original_archive,
        manifest,
        args.date,
    )
    result = {
        "date": args.date,
        "dry_run": bool(args.dry_run),
        "changed_operations": sum(1 for item in changes if item.get("changed")),
        "operations": changes,
    }
    if not args.dry_run:
        memory_changed = updated_memory != original_memory
        archive_changed = updated_archive != original_archive
        archive_written = False
        memory_written = False
        try:
            # Atomically persist deduplicable cold archive BEFORE mutating hot memory
            # so a partial write or crash never truncates files or loses provenance.
            if archive_changed:
                _write_text_atomic(MEMORY_ARCHIVE_FILE, updated_archive)
                archive_written = True
            if memory_changed:
                _write_text_atomic(MEMORY_FILE, updated_memory)
                memory_written = True
        except Exception:
            if memory_written:
                _write_text_atomic(MEMORY_FILE, original_memory)
            if archive_written:
                if archive_existed:
                    _write_text_atomic(MEMORY_ARCHIVE_FILE, original_archive)
                else:
                    MEMORY_ARCHIVE_FILE.unlink(missing_ok=True)
            raise
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_append_insight(args: argparse.Namespace) -> None:
    INSIGHTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not INSIGHTS_FILE.exists():
        schema = json.dumps({"_schema": "insight", "_version": "1.0", "_description": "Append-only log of cognitive insights."}, ensure_ascii=False)
        write_text(INSIGHTS_FILE, schema + "\n")
    existing = INSIGHTS_FILE.read_text().strip().splitlines()
    idx = len(existing)
    refs = re.findall(r"\[\[(\d{4}-\d{2}-\d{2})\]\]", args.content)
    name_m = re.search(r"\(([A-Z][A-Za-z\s\-]+)\)", args.content)
    record = {
        "id": f"insight_{args.date}_{idx:03d}", "date": args.date, "type": args.kind,
        "name": name_m.group(1).strip() if name_m else "",
        "content": args.content.strip(), "refs": refs, "status": "active",
    }
    with open(INSIGHTS_FILE, "a") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(str(INSIGHTS_FILE))


def cmd_export_codex_thread(args: argparse.Namespace) -> None:
    if args.session_file:
        session_file = Path(args.session_file).expanduser()
    else:
        thread_id = args.thread_id or latest_codex_thread_id()
        session_file = codex_session_file_for_thread(thread_id)
    if not session_file.exists():
        raise FileNotFoundError(f"Codex session file not found: {session_file}")

    transcript = export_codex_transcript(
        session_file,
        assistant_name=args.assistant_name,
        user_name=args.user_name,
        include_commentary=args.include_commentary,
        keep_memory_citation=args.keep_memory_citation,
    )
    if not transcript.strip():
        raise ValueError(f"No user/assistant transcript messages found in {session_file}")

    if args.output_file:
        out_path = Path(args.output_file).expanduser()
    else:
        out_dir = Path(args.output_dir).expanduser() if args.output_dir else Path("/tmp")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out_path = out_dir / f"from-codex-{stamp}.md"
    write_text(out_path, transcript)
    print(str(out_path))


def cmd_export_codex_day(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date)
    transcript = export_codex_day_transcript(
        target,
        assistant_name=args.assistant_name,
        user_name=args.user_name,
        include_commentary=args.include_commentary,
        keep_memory_citation=args.keep_memory_citation,
    )
    if not transcript.strip():
        raise ValueError(f"No Codex transcript messages found for date: {target.isoformat()}")
    warn_if_oversized_codex_transcript(
        transcript, f"Codex trace for {target.isoformat()}"
    )

    if args.output_file:
        out_path = Path(args.output_file).expanduser()
    else:
        out_dir = Path(args.output_dir).expanduser() if args.output_dir else Path("/tmp")
        out_path = out_dir / f"from-codex-{target.isoformat()}.md"
    write_text(out_path, transcript)
    print(str(out_path))


def _validate_retention_days(days: Optional[int]) -> int:
    value = MEMORY_RETENTION_DAYS if days is None else int(days)
    if value < 1:
        raise ValueError(f"--days must be at least 1, got {value}")
    return value


def audit_memory_aging(
    target: Optional[date] = None,
    retention_days: int = MEMORY_RETENTION_DAYS,
) -> Dict[str, object]:
    """Audit Active Hypotheses for expired (>retention_days), graduated pointers, and size."""
    retention_days = _validate_retention_days(retention_days)
    ref_date = target or date.today()
    if not MEMORY_FILE.exists():
        return {
            "exists": False,
            "date": ref_date.isoformat(),
            "retention_days": retention_days,
            "total_bytes": 0,
            "active_bytes": 0,
            "active_alert_bytes": ACTIVE_SECTION_ALERT_BYTES,
            "size_alert_bytes": MEMORY_SIZE_ALERT_BYTES,
            "active_count": 0,
            "expired": [],
            "graduated_pointers": [],
            "oversize_entries": [],
            "active_over_budget": False,
            "over_budget": False,
            "review_due": False,
        }
    text = read_text(MEMORY_FILE)
    total_bytes = len(text.encode("utf-8"))
    active_entries: List[Dict[str, object]] = []
    expired: List[Dict[str, object]] = []
    graduated_pointers: List[Dict[str, object]] = []
    oversize_entries: List[Dict[str, object]] = []
    active_section_lines: List[Tuple[int, str]] = []
    in_active = False
    for line_no, raw_line in enumerate(text.splitlines(), 1):
        if raw_line.startswith("## Active Hypotheses"):
            in_active = True
            continue
        if in_active and raw_line.startswith("## "):
            break
        if in_active:
            active_section_lines.append((line_no, raw_line))
    active_body_text = "\n".join(raw_line for _, raw_line in active_section_lines).strip()
    active_bytes = len(active_body_text.encode("utf-8")) if active_body_text else 0

    entry_header_re = re.compile(r"^[-*]\s+\[(\d{4}-\d{2}-\d{2})\]\s+([^:：]+)[:：]")
    blocks: List[Tuple[int, str, str, List[str]]] = []
    current_block: Optional[Tuple[int, str, str, List[str]]] = None
    for line_no, raw_line in active_section_lines:
        stripped = raw_line.strip()
        m = entry_header_re.match(stripped)
        if m:
            if current_block is not None:
                blocks.append(current_block)
            current_block = (line_no, m.group(1), m.group(2).strip(), [raw_line])
        elif re.match(r"^[-*]\s+\[\d{4}-\d{2}-\d{2}\]", stripped):
            if current_block is not None:
                blocks.append(current_block)
                current_block = None
        elif current_block is not None:
            current_block[3].append(raw_line)
    if current_block is not None:
        blocks.append(current_block)

    for line_no, date_str, slug, block_lines in blocks:
        while block_lines and not block_lines[-1].strip():
            block_lines = block_lines[:-1]
        try:
            entry_date = date.fromisoformat(date_str)
        except ValueError:
            continue
        age_days = (ref_date - entry_date).days
        block_text = "\n".join(block_lines)
        entry_bytes = len(block_text.encode("utf-8"))
        item: Dict[str, object] = {
            "line": line_no,
            "date": date_str,
            "slug": slug,
            "age_days": age_days,
            "bytes": entry_bytes,
        }
        active_entries.append(item)
        if age_days > retention_days:
            expired.append(item)
        if any(marker in block_text for marker in GRADUATED_POINTER_MARKERS):
            graduated_pointers.append(item)
        if entry_bytes > ACTIVE_ENTRY_SOFT_BYTES:
            oversize_entries.append(item)
    active_over_budget = active_bytes > ACTIVE_SECTION_ALERT_BYTES
    total_over_budget = total_bytes > MEMORY_SIZE_ALERT_BYTES
    over_budget = active_over_budget or total_over_budget
    review_due = bool(expired or graduated_pointers or over_budget)
    return {
        "exists": True,
        "date": ref_date.isoformat(),
        "retention_days": retention_days,
        "total_bytes": total_bytes,
        "active_alert_bytes": ACTIVE_SECTION_ALERT_BYTES,
        "size_alert_bytes": MEMORY_SIZE_ALERT_BYTES,
        "active_bytes": active_bytes,
        "active_count": len(active_entries),
        "expired": expired,
        "graduated_pointers": graduated_pointers,
        "oversize_entries": oversize_entries,
        "active_over_budget": active_over_budget,
        "over_budget": over_budget,
        "review_due": review_due,
    }


def format_memory_aging(report: Dict[str, object]) -> List[str]:
    """Human-readable aging alert lines; empty when Active Hypotheses are clean and within budget."""
    if not report.get("review_due"):
        return []
    expired = report.get("expired") or []
    pointers = report.get("graduated_pointers") or []
    oversize = report.get("oversize_entries") or []
    parts: List[str] = []
    if expired:
        parts.append(f"{len(expired)} expired (>{report['retention_days']}d)")  # type: ignore[arg-type]
    if pointers:
        parts.append(f"{len(pointers)} graduated pointer(s) still in Active")  # type: ignore[arg-type]
    active_over = bool(report.get("active_over_budget"))
    total_bytes = int(report.get("total_bytes") or 0)  # type: ignore[arg-type]
    active_bytes = int(report.get("active_bytes") or 0)  # type: ignore[arg-type]
    if active_over:
        parts.append(
            f"Active {active_bytes:,} bytes > {ACTIVE_SECTION_ALERT_BYTES:,} budget "
            f"(total {total_bytes:,} bytes)"
        )
    elif report.get("over_budget"):
        parts.append(f"memory.md {total_bytes:,} bytes > {MEMORY_SIZE_ALERT_BYTES:,} limit")
    if oversize:
        parts.append(f"{len(oversize)} long entry/entries (>{ACTIVE_ENTRY_SOFT_BYTES}B)")  # type: ignore[arg-type]
    lines = ["Memory aging alert (journal/memory.md): " + ", ".join(parts)]
    if expired:
        preview = ", ".join(f"{e['slug']} [{e['date']}, {e['age_days']}d]" for e in expired)  # type: ignore[union-attr]
        lines.append(f"- expired (>{report['retention_days']}d): {preview}")
    if pointers:
        preview = ", ".join(f"{p['slug']} [{p['date']}]" for p in pointers)  # type: ignore[union-attr]
        lines.append(f"- graduated pointers (archive-active once in people/books/topics): {preview}")
    lines.append(
        "- triage (Sunday closeout or now): archive-active / graduate to people|books|topics / "
        "promote-stable / promote-canonical."
    )
    return lines


def cmd_audit_memory_aging(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date) if args.date else None
    report = audit_memory_aging(target, retention_days=_validate_retention_days(getattr(args, "days", None)))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    lines = format_memory_aging(report)
    if not lines:
        print(
            f"Memory aging ok (journal/memory.md): {report['active_count']} active entries "
            f"({int(report['active_bytes']):,}B Active / {int(report['total_bytes']):,}B total), "
            f"0 expired (>{report['retention_days']}d), 0 graduated pointers."
        )
        return
    for line in lines:
        print(line)


# ---------------------------------------------------------------------------
# Lightweight Canonical Memory Weekly / Monthly Review
# ---------------------------------------------------------------------------


def canonical_review_state_path() -> Path:
    return (
        CANONICAL_REVIEW_STATE_FILE
        if CANONICAL_REVIEW_STATE_FILE is not None
        else JOURNAL_DIR / "canonical-review-state.json"
    )


def canonical_review_pending_path() -> Path:
    return (
        CANONICAL_REVIEW_PENDING_FILE
        if CANONICAL_REVIEW_PENDING_FILE is not None
        else JOURNAL_DIR / "canonical-review-pending.md"
    )


def disconfirmation_dir() -> Path:
    return (
        DISCONFIRMATION_DIR
        if DISCONFIRMATION_DIR is not None
        else JOURNAL_DIR / "disconfirmation"
    )


def canonical_section_sha256(memory_text: str) -> str:
    """Hash only the ## Canonical Memories section so daily Active edits do not cause false staleness."""
    try:
        start, end = _memory_section_bounds(memory_text, "Canonical Memories")
        body = memory_text[start:end].strip()
    except ValueError:
        body = ""
    return sha256_text(body)


def _sundays_between(after_date: date, up_to_date: date) -> List[date]:
    """Return all Sundays strictly after *after_date* and on or before *up_to_date*."""
    if up_to_date <= after_date:
        return []
    days_until_next_sunday = (6 - after_date.weekday()) % 7
    if days_until_next_sunday == 0:
        days_until_next_sunday = 7
    cursor = after_date + timedelta(days=days_until_next_sunday)
    sundays: List[date] = []
    while cursor <= up_to_date:
        sundays.append(cursor)
        cursor += timedelta(days=7)
    return sundays


def _default_canonical_review_state() -> Dict[str, object]:
    return {
        "schema_version": CANONICAL_REVIEW_SCHEMA_VERSION,
        "last_completed_date": None,
        "last_completed_mode": None,
        "last_completed_month": None,
        "last_outcome": None,
        "incomplete_run": None,
        "recent_runs": [],
    }


def load_canonical_review_state() -> Dict[str, object]:
    """Load private Canonical review state without fabricating historical completion."""
    path = canonical_review_state_path()
    if not path.exists():
        return _default_canonical_review_state()
    try:
        raw = json.loads(read_text(path))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid canonical review state JSON ({path}): {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"Canonical review state must be a JSON object: {path}")
    state = _default_canonical_review_state()
    state.update(raw)
    if not isinstance(state.get("recent_runs"), list):
        state["recent_runs"] = []
    if state.get("incomplete_run") is not None and not isinstance(state.get("incomplete_run"), dict):
        raise ValueError(f"Invalid incomplete_run in canonical review state: {path}")
    return state


def save_canonical_review_state(state: Dict[str, object]) -> Path:
    path = canonical_review_state_path()
    payload = json.dumps(state, ensure_ascii=False, indent=2) + "\n"
    _write_text_atomic(path, payload)
    return path


def evaluate_canonical_review_schedule(
    target: date,
    state: Dict[str, object],
) -> Dict[str, object]:
    """Determine whether weekly/monthly Canonical review is due on *target*."""
    last_raw = state.get("last_completed_date")
    last_completed = parse_date_str(str(last_raw)) if last_raw else None
    last_completed_month = str(state.get("last_completed_month") or "").strip() or None
    incomplete_run = state.get("incomplete_run")
    if not isinstance(incomplete_run, dict):
        incomplete_run = None
    elif incomplete_run.get("date"):
        try:
            if parse_date_str(str(incomplete_run["date"])) > target:
                incomplete_run = None
        except ValueError:
            pass

    target_month = target.strftime("%Y-%m")
    is_sunday = target.weekday() == 6

    base: Dict[str, object] = {
        "date": target.isoformat(),
        "is_sunday": is_sunday,
        "last_completed_date": last_completed.isoformat() if last_completed else None,
        "last_completed_mode": state.get("last_completed_mode"),
        "last_completed_month": last_completed_month,
        "last_outcome": state.get("last_outcome"),
        "incomplete_run": incomplete_run,
        "first_enablement": last_completed is None,
        "missed_sundays": [],
        "window_start": None,
        "window_end": None,
        "due": False,
        "mode": "none",
        "status": "not_due",
        "reasons": [],
    }

    if last_completed is not None and target <= last_completed:
        base["status"] = "already_completed_today" if target == last_completed else "already_covered"
        return base

    if incomplete_run is not None:
        reasons = ["incomplete_previous_review"]
        if is_sunday:
            reasons.append("sunday_weekly")
        missed: List[str] = []
        if last_completed is not None:
            missed = [s.isoformat() for s in _sundays_between(last_completed, target) if s < target]
            if missed:
                reasons.append("missed_sunday_catchup")
        prev_mode = str(incomplete_run.get("mode") or "").strip()
        if prev_mode == "monthly" or last_completed_month != target_month:
            mode = "monthly"
            if last_completed_month != target_month:
                reasons.append("first_weekly_in_month")
        else:
            mode = "weekly"
        prev_start_raw = incomplete_run.get("window_start")
        window_start: Optional[date] = None
        if prev_start_raw:
            try:
                parsed_start = parse_date_str(str(prev_start_raw))
                if parsed_start <= target:
                    window_start = parsed_start
            except ValueError:
                window_start = None
        if window_start is None:
            window_start = (
                last_completed + timedelta(days=1)
                if last_completed is not None
                else target - timedelta(days=6)
            )
        base.update({
            "due": True,
            "mode": mode,
            "status": "review_due",
            "reasons": reasons,
            "missed_sundays": missed,
            "window_start": window_start.isoformat(),
            "window_end": target.isoformat(),
        })
        return base

    if last_completed is None:
        if not is_sunday:
            base["status"] = "first_enablement_awaiting_sunday"
            return base
        base.update({
            "due": True,
            "mode": "monthly",
            "status": "review_due",
            "reasons": ["sunday_weekly", "first_weekly_in_month", "first_enablement"],
            "window_start": (target - timedelta(days=6)).isoformat(),
            "window_end": target.isoformat(),
        })
        return base

    missed = [s.isoformat() for s in _sundays_between(last_completed, target) if s < target]
    if not is_sunday and not missed:
        base["status"] = "not_due"
        return base

    reasons = []
    if is_sunday:
        reasons.append("sunday_weekly")
    if missed:
        reasons.append("missed_sunday_catchup")
    if last_completed_month != target_month:
        mode = "monthly"
        reasons.append("first_weekly_in_month")
    else:
        mode = "weekly"
    base.update({
        "due": True,
        "mode": mode,
        "status": "review_due",
        "reasons": reasons,
        "missed_sundays": missed,
        "window_start": (last_completed + timedelta(days=1)).isoformat(),
        "window_end": target.isoformat(),
    })
    return base


def _extract_iso_dates_in_range(text: str, start: date, end: date) -> List[str]:
    found: set[str] = set()
    for match in CANONICAL_ISO_DATE_RE.findall(text):
        try:
            parsed = date.fromisoformat(match)
        except ValueError:
            continue
        if start <= parsed <= end:
            found.add(match)
    return sorted(found)


def _resolve_canonical_wikilink(target: str) -> Optional[Path]:
    """Resolve a wikilink target inside the vault without false positives on valid link styles."""
    clean = target.split("|", 1)[0].split("#", 1)[0].strip()
    if not clean:
        return None
    root_resolved = ROOT.resolve()

    def _safe_file(candidate: Path) -> Optional[Path]:
        try:
            resolved = candidate.resolve()
            resolved.relative_to(root_resolved)
        except (ValueError, OSError):
            return None
        return resolved if resolved.is_file() else None

    if PEOPLE_EVIDENCE_LINK_RE.match(clean):
        return _safe_file(people_evidence_source(clean))

    if "/" in clean:
        for candidate in (ROOT / clean, ROOT / f"{clean}.md"):
            hit = _safe_file(candidate)
            if hit is not None:
                return hit
        return None

    for candidate in (
        disconfirmation_dir() / f"{clean}.md",
        page_dir("topics") / f"{clean}.md",
        page_dir("people") / f"{clean}.md",
        page_dir("books") / f"{clean}.md",
        JOURNAL_DIR / f"{clean}.md",
        ROOT / f"{clean}.md",
        ROOT / clean,
    ):
        hit = _safe_file(candidate)
        if hit is not None:
            return hit
    return None


def parse_canonical_entries(memory_text: str) -> List[Dict[str, object]]:
    """Parse entries under ## Canonical Memories with line numbers and link metadata."""
    entries: List[Dict[str, object]] = []
    in_canonical = False
    section_lines: List[Tuple[int, str]] = []
    for line_no, raw_line in enumerate(memory_text.splitlines(), 1):
        if raw_line.startswith("## Canonical Memories"):
            in_canonical = True
            continue
        if in_canonical and raw_line.startswith("## "):
            break
        if in_canonical:
            section_lines.append((line_no, raw_line))

    blocks: List[Tuple[int, List[str]]] = []
    current: Optional[Tuple[int, List[str]]] = None
    for line_no, raw_line in section_lines:
        stripped = raw_line.strip()
        if not stripped:
            if current is not None:
                blocks.append(current)
                current = None
            continue
        if stripped.startswith(("- ", "* ")) and not raw_line.startswith((" ", "\t")):
            if current is not None:
                blocks.append(current)
            if stripped == "- (promote validated patterns here with evidence links)":
                current = None
                continue
            current = (line_no, [raw_line])
        elif current is not None:
            current[1].append(raw_line)
    if current is not None:
        blocks.append(current)

    header_re = re.compile(r"^\[(\d{4}-\d{2}-\d{2})\]\s+([^:：]+)[:：]\s*(.*)$")
    for idx, (line_no, block_lines) in enumerate(blocks, 1):
        first = block_lines[0].strip()
        raw = first[2:].strip() if first.startswith(("- ", "* ")) else first
        full_text = "\n".join(line.rstrip() for line in block_lines).strip()
        m = header_re.match(raw)
        entry_date: Optional[str] = None
        kind: Optional[str] = None
        content = raw
        malformed = True
        if m:
            try:
                parse_date_str(m.group(1))
                entry_date = m.group(1)
                kind = m.group(2).strip()
                content = m.group(3).strip()
                malformed = not bool(kind and content)
            except ValueError:
                malformed = True
        title_source = content or raw
        split_title = re.split(r"[。：:]|\.\s+", title_source, maxsplit=1)[0].strip()
        title = split_title[:48] if split_title else title_source[:48]
        wikilinks = [link.strip() for link in PAGE_LINK_RE.findall(full_text) if link.strip()]
        dated_links = sorted({
            d
            for link in wikilinks
            for d in CANONICAL_ISO_DATE_RE.findall(link)
        })
        entries.append({
            "index": idx,
            "line": line_no,
            "date": entry_date,
            "kind": kind,
            "title": title,
            "raw": raw,
            "content": content,
            "full_text": full_text,
            "malformed": malformed,
            "wikilinks": wikilinks,
            "dated_links": dated_links,
        })
    return entries


def inspect_canonical_hygiene(entries: List[Dict[str, object]]) -> Dict[str, object]:
    """Run deterministic formal hygiene checks on Canonical Memories."""
    seen_norm: Dict[str, int] = {}
    duplicates: List[Dict[str, object]] = []
    malformed: List[Dict[str, object]] = []
    missing_dated: List[Dict[str, object]] = []
    broken_links: List[Dict[str, object]] = []

    for entry in entries:
        line_no = int(entry["line"])  # type: ignore[arg-type]
        title = str(entry["title"])
        if entry.get("malformed"):
            malformed.append({"line": line_no, "title": title})
        norm = re.sub(r"\s+", " ", str(entry.get("content") or entry.get("raw") or "")).strip()
        if norm in seen_norm:
            duplicates.append({
                "line": line_no,
                "first_line": seen_norm[norm],
                "title": title,
            })
        else:
            seen_norm[norm] = line_no
        if not entry.get("dated_links"):
            missing_dated.append({"line": line_no, "title": title})
        for link in entry.get("wikilinks") or []:  # type: ignore[union-attr]
            target = str(link).split("|", 1)[0].split("#", 1)[0].strip()
            if not target:
                continue
            if _resolve_canonical_wikilink(target) is None:
                broken_links.append({"line": line_no, "title": title, "target": target})

    has_issues = bool(duplicates or malformed or missing_dated or broken_links)
    return {
        "canonical_count": len(entries),
        "duplicate_entries": duplicates,
        "malformed_entries": malformed,
        "missing_dated_links": missing_dated,
        "broken_links": broken_links,
        "has_issues": has_issues,
    }


def _parse_canonical_pending_file(text: str) -> Dict[str, object]:
    proposed_m = CANONICAL_PENDING_PROPOSED_RE.search(text)
    sha_m = CANONICAL_PENDING_BASE_SHA_RE.search(text)
    items: List[Dict[str, object]] = []
    current: Optional[Dict[str, object]] = None
    item_heading_re = re.compile(r"^##\s+Item\s+\d+\s*[·\-]\s*([a-z-]+)\s*$")
    field_re = re.compile(r"^- \*\*([^*]+)\*\*:\s*(.*)$")
    field_map = {
        "Original": "match",
        "New evidence": "new_evidence_raw",
        "What changed": "what_changed",
        "Proposed change": "proposed_change",
        "Preserve": "preserve",
        "Rationale": "rationale",
    }
    for raw_line in text.splitlines():
        line = raw_line.strip()
        hm = item_heading_re.match(line)
        if hm:
            if current is not None:
                items.append(current)
            current = {
                "action": hm.group(1).strip(),
                "match": "",
                "new_evidence": [],
                "what_changed": "",
                "proposed_change": "",
                "preserve": "",
                "rationale": "",
            }
            continue
        if current is None:
            continue
        fm = field_re.match(line)
        if fm:
            label, val = fm.group(1).strip(), fm.group(2).strip()
            key = field_map.get(label)
            if key == "new_evidence_raw":
                current["new_evidence"] = [
                    part.strip() for part in val.split(";") if part.strip()
                ]
            elif key:
                current[key] = val
    if current is not None:
        items.append(current)
    return {
        "proposed_date": proposed_m.group(1) if proposed_m else None,
        "base_canonical_sha256": sha_m.group(1).lower() if sha_m else None,
        "items": items,
    }


def _render_canonical_pending_file(
    proposed_date: str,
    base_canonical_sha256: str,
    items: List[Dict[str, object]],
) -> str:
    lines = [
        "# Canonical Memory Pending Review",
        "",
        f"> Proposed: [[{proposed_date}]]",
        f"> Base canonical SHA-256: `{base_canonical_sha256}`",
        "> Status: pending Henry's confirmation (no automatic edits to `journal/memory.md`; clear after review via `audit-canonical-memory --date YYYY-MM-DD --clear-pending`).",
        "",
    ]
    for idx, item in enumerate(items, 1):
        evidence_str = "; ".join(str(e).strip() for e in item["new_evidence"])  # type: ignore[union-attr]
        lines.extend([
            f"## Item {idx} · {item['action']}",
            "",
            f"- **Original**: {item['match']}",
            f"- **New evidence**: {evidence_str}",
            f"- **What changed**: {item['what_changed']}",
            f"- **Proposed change**: {item['proposed_change']}",
            f"- **Preserve**: {item['preserve']}",
            f"- **Rationale**: {item['rationale']}",
            "",
        ])
    return "\n".join(lines).rstrip() + "\n"


def inspect_canonical_pending_diff(current_canonical_sha256: Optional[str] = None) -> Dict[str, object]:
    path = canonical_review_pending_path()
    if not path.exists():
        return {
            "exists": False,
            "path": str(path),
            "proposed_date": None,
            "base_canonical_sha256": None,
            "item_count": 0,
            "stale": False,
        }
    text = read_text(path)
    if not text.strip():
        return {
            "exists": False,
            "path": str(path),
            "proposed_date": None,
            "base_canonical_sha256": None,
            "item_count": 0,
            "stale": False,
        }
    parsed = _parse_canonical_pending_file(text)
    base_sha = parsed["base_canonical_sha256"]
    stale = bool(current_canonical_sha256 and base_sha and base_sha != current_canonical_sha256)
    items = parsed["items"]
    return {
        "exists": bool(items),
        "path": str(path),
        "proposed_date": parsed["proposed_date"],
        "base_canonical_sha256": base_sha,
        "item_count": len(items),  # type: ignore[arg-type]
        "stale": stale,
    }


def stage_canonical_pending_diff(
    target: date,
    payload: dict,
    dry_run: bool = False,
) -> Dict[str, object]:
    """Validate and stage private pending Canonical review diffs without mutating memory.md."""
    if not MEMORY_FILE.exists():
        raise FileNotFoundError(f"Memory file not found: {MEMORY_FILE}")
    if not isinstance(payload, dict):
        raise ValueError("Pending canonical review payload must be a JSON object")

    memory_text = read_text(MEMORY_FILE)
    current_sha = canonical_section_sha256(memory_text)
    base_sha = str(payload.get("base_canonical_sha256") or "").strip().lower()
    if not base_sha:
        raise ValueError("Pending canonical diff requires base_canonical_sha256")
    if base_sha != current_sha:
        raise ValueError(
            "Stale canonical version: base_canonical_sha256 does not match current ## Canonical Memories"
        )

    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError("Pending canonical diff requires a non-empty items list")

    canonical_entries = parse_canonical_entries(memory_text)
    canonical_raws = {str(entry["raw"]) for entry in canonical_entries}

    def _clean_single_line(value: object, field_name: str) -> str:
        text_val = re.sub(r"\s+", " ", str(value or "")).strip()
        if not text_val:
            raise ValueError(f"Pending canonical diff item requires non-empty {field_name}")
        return text_val

    validated: List[Dict[str, object]] = []
    for raw_item in raw_items:
        if not isinstance(raw_item, dict):
            raise ValueError("Each pending canonical diff item must be an object")
        action = str(raw_item.get("action") or "").strip()
        if action not in CANONICAL_PENDING_ACTIONS:
            raise ValueError(
                f"Unsupported pending canonical diff action: {action!r} "
                f"(allowed: {', '.join(CANONICAL_PENDING_ACTIONS)})"
            )
        match_raw = str(raw_item.get("match") or "").strip()
        if match_raw.startswith(("- ", "* ")):
            match_raw = match_raw[2:].strip()
        if not match_raw or "\n" in match_raw:
            raise ValueError("Pending canonical diff item requires a single-line exact match")
        if match_raw not in canonical_raws:
            raise ValueError(f"Canonical entry not found in journal/memory.md: {match_raw}")

        evidence_raw = raw_item.get("new_evidence")
        if isinstance(evidence_raw, str):
            evidence_list = [e.strip() for e in evidence_raw.split(";") if e.strip()]
        elif isinstance(evidence_raw, list):
            evidence_list = [
                re.sub(r"\s+", " ", str(e or "")).strip()
                for e in evidence_raw
                if str(e or "").strip()
            ]
        else:
            evidence_list = []
        if not evidence_list:
            raise ValueError("Pending canonical diff item requires non-empty new_evidence")
        if not any(CANONICAL_ISO_DATE_RE.search(ev) for ev in evidence_list):
            raise ValueError("Pending canonical diff new_evidence must cite at least one dated source (YYYY-MM-DD)")

        validated.append({
            "action": action,
            "match": match_raw,
            "new_evidence": evidence_list,
            "what_changed": _clean_single_line(raw_item.get("what_changed"), "what_changed"),
            "proposed_change": _clean_single_line(raw_item.get("proposed_change"), "proposed_change"),
            "preserve": _clean_single_line(raw_item.get("preserve"), "preserve"),
            "rationale": _clean_single_line(raw_item.get("rationale"), "rationale"),
        })

    out_path = canonical_review_pending_path()
    existing_items: List[Dict[str, object]] = []
    existing_proposed: Optional[str] = None
    existing_sha: Optional[str] = None
    existing_text = read_text(out_path) if out_path.exists() else ""
    if existing_text.strip():
        parsed_existing = _parse_canonical_pending_file(existing_text)
        existing_items = list(parsed_existing["items"])  # type: ignore[arg-type]
        existing_proposed = parsed_existing["proposed_date"]  # type: ignore[assignment]
        existing_sha = parsed_existing["base_canonical_sha256"]  # type: ignore[assignment]
        orphaned = [
            str(item["match"])
            for item in existing_items
            if str(item["match"]) not in canonical_raws
        ]
        if orphaned:
            raise ValueError(
                "Existing pending canonical diff contains stale item(s) no longer matching "
                "## Canonical Memories; review and clear with --clear-pending first: "
                + orphaned[0]
            )

    merged: List[Dict[str, object]] = list(existing_items)
    by_match: Dict[str, int] = {str(item["match"]): idx for idx, item in enumerate(merged)}
    changed = False
    for item in validated:
        key = str(item["match"])
        if key in by_match:
            idx = by_match[key]
            if merged[idx] != item:
                merged[idx] = item
                changed = True
        else:
            by_match[key] = len(merged)
            merged.append(item)
            changed = True

    if existing_text.strip():
        if existing_sha != current_sha:
            changed = True
    else:
        changed = True

    proposed_date = target.isoformat() if changed or not existing_proposed else existing_proposed
    rendered = _render_canonical_pending_file(proposed_date, current_sha, merged)
    if existing_text == rendered:
        changed = False
    if changed and not dry_run:
        _write_text_atomic(out_path, rendered)
    return {
        "date": target.isoformat(),
        "dry_run": bool(dry_run),
        "path": str(out_path),
        "base_canonical_sha256": current_sha,
        "staged_count": len(merged),
        "changed": changed,
    }


def clear_canonical_pending_diff() -> bool:
    path = canonical_review_pending_path()
    if path.exists():
        path.unlink()
        return True
    return False


def scan_canonical_review_changes(
    window_start: date,
    window_end: date,
    canonical_entries: List[Dict[str, object]],
) -> Dict[str, object]:
    """Discover new/revised materials in [window_start, window_end] using existing indexes."""
    # 1. Active Hypotheses in memory.md with header or inline dated links in window
    active_updates: List[Dict[str, object]] = []
    if MEMORY_FILE.exists():
        mem_text = read_text(MEMORY_FILE)
        in_active = False
        header_re = re.compile(r"^[-*]\s+\[(\d{4}-\d{2}-\d{2})\]\s+([^:：]+)[:：]")
        for line_no, raw_line in enumerate(mem_text.splitlines(), 1):
            if raw_line.startswith("## Active Hypotheses"):
                in_active = True
                continue
            if in_active and raw_line.startswith("## "):
                break
            if not in_active:
                continue
            stripped = raw_line.strip()
            m = header_re.match(stripped)
            if not m:
                continue
            matched_dates = _extract_iso_dates_in_range(stripped, window_start, window_end)
            if matched_dates:
                links = [l.split("|", 1)[0].split("#", 1)[0].strip() for l in PAGE_LINK_RE.findall(stripped)]
                active_updates.append({
                    "line": line_no,
                    "date": m.group(1),
                    "slug": m.group(2).strip(),
                    "matched_dates": matched_dates,
                    "links": sorted(set(l for l in links if l)),
                })

    # 2. Recent archive entries (catches graduated/archived entries moved out of Active)
    recent_archives: List[Dict[str, object]] = []
    if MEMORY_ARCHIVE_FILE.exists():
        arch_re = re.compile(
            r"\(Archived:\s*\[\[(\d{4}-\d{2}-\d{2})\]\];\s*action=([^;)]+)(?:;\s*reason=([^)]*))?\)"
        )
        slug_re = re.compile(r"^[-*]\s+\[(\d{4}-\d{2}-\d{2})\]\s+([^:：]+)[:：]")
        for line_no, raw_line in enumerate(read_text(MEMORY_ARCHIVE_FILE).splitlines(), 1):
            am = arch_re.search(raw_line)
            if not am:
                continue
            try:
                arch_day = date.fromisoformat(am.group(1))
            except ValueError:
                continue
            if not (window_start <= arch_day <= window_end):
                continue
            sm = slug_re.match(raw_line.strip())
            body_before_marker = raw_line[:am.start()]
            links = [l.split("|", 1)[0].split("#", 1)[0].strip() for l in PAGE_LINK_RE.findall(body_before_marker)]
            recent_archives.append({
                "line": line_no,
                "archived_date": am.group(1),
                "action": am.group(2).strip(),
                "slug": sm.group(2).strip() if sm else "",
                "entry_date": sm.group(1) if sm else "",
                "links": sorted(set(l for l in links if l)),
            })

    # 3. Changed Topic pages (both native journal/topics/*.md and registered topics/00-index.md)
    changed_topics: List[Dict[str, object]] = []
    seen_topic_paths: set[str] = set()
    root_resolved = ROOT.resolve()

    def _rel_str(p: Path) -> str:
        try:
            return p.resolve().relative_to(root_resolved).as_posix()
        except ValueError:
            return str(p)

    topics_root = page_dir("topics")
    if topics_root.is_dir():
        for page in sorted(topics_root.glob("*.md")):
            if page.name == "00-index.md":
                continue
            seen_topic_paths.add(str(page.resolve()))
            text = read_text(page)
            try:
                fields, _ = split_people_page(text)
            except ValueError:
                fields = {}
            matched_dates = _extract_iso_dates_in_range(text, window_start, window_end)
            updated_str = str(fields.get("updated") or "").strip()
            if updated_str:
                try:
                    u_day = date.fromisoformat(updated_str)
                    if window_start <= u_day <= window_end and updated_str not in matched_dates:
                        matched_dates = sorted(set(matched_dates + [updated_str]))
                except ValueError:
                    pass
            if matched_dates:
                aliases = [str(a) for a in (fields.get("aliases") or []) if str(a).strip()]
                changed_topics.append({
                    "slug": page.stem,
                    "name": str(fields.get("name") or page.stem),
                    "relpath": _rel_str(page),
                    "aliases": aliases,
                    "matched_dates": matched_dates,
                    "source": "native",
                })

    for reg in topic_registry_entries():
        if "error" in reg:
            continue
        reg_path = Path(str(reg["path"]))
        if str(reg_path.resolve()) in seen_topic_paths or not reg_path.is_file():
            continue
        seen_topic_paths.add(str(reg_path.resolve()))
        matched_dates = _extract_iso_dates_in_range(read_text(reg_path), window_start, window_end)
        if matched_dates:
            changed_topics.append({
                "slug": str(reg["slug"]),
                "name": str(reg["name"]),
                "relpath": str(reg["relpath"]),
                "aliases": list(reg.get("aliases") or []),  # type: ignore[arg-type]
                "matched_dates": matched_dates,
                "source": "registered",
            })

    # 4. Changed People & Book pages (frontmatter updated or trail ## YYYY-MM-DD sections)
    changed_people: List[Dict[str, object]] = []
    changed_books: List[Dict[str, object]] = []
    trail_day_re = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2})\b", re.MULTILINE)
    for kind, bucket in (("people", changed_people), ("books", changed_books)):
        pdir = page_dir(kind)
        if not pdir.is_dir():
            continue
        for page in sorted(pdir.glob("*.md")):
            if page.name == "00-index.md" or page.stem.endswith(TRAIL_SUFFIX):
                continue
            text = read_text(page)
            try:
                fields, _ = split_people_page(text)
            except ValueError:
                fields = {}
            matched_dates: List[str] = []
            updated_str = str(fields.get("updated") or "").strip()
            if updated_str:
                try:
                    u_day = date.fromisoformat(updated_str)
                    if window_start <= u_day <= window_end:
                        matched_dates.append(updated_str)
                except ValueError:
                    pass
            trail_file = pdir / f"{page.stem}{TRAIL_SUFFIX}.md"
            if trail_file.is_file():
                for day_str in trail_day_re.findall(read_text(trail_file)):
                    try:
                        t_day = date.fromisoformat(day_str)
                    except ValueError:
                        continue
                    if window_start <= t_day <= window_end:
                        matched_dates.append(day_str)
            matched_dates = sorted(set(matched_dates))
            if matched_dates:
                aliases = [str(a) for a in (fields.get("aliases") or []) if str(a).strip()]
                bucket.append({
                    "slug": page.stem,
                    "name": str(fields.get("name") or page.stem),
                    "relpath": _rel_str(page),
                    "aliases": aliases,
                    "matched_dates": matched_dates,
                })

    # 5. Changed or closed Disconfirmation sheets (reads both 00-readme.md status table and sheet conclusions)
    changed_disconfirmations: List[Dict[str, object]] = []
    ddir = disconfirmation_dir()
    readme_statuses: Dict[str, str] = {}
    readme_path = ddir / "00-readme.md"
    if readme_path.is_file():
        for raw_line in read_text(readme_path).splitlines():
            line = raw_line.strip()
            if not (line.startswith("|") and line.endswith("|")):
                continue
            cells = [c.strip() for c in re.split(r"\|(?![^\[]*\]\])", line.strip("|"))]
            if len(cells) < 4:
                continue
            link_hits = PAGE_LINK_RE.findall(cells[0])
            if not link_hits:
                continue
            slug_key = Path(link_hits[0].split("|", 1)[0].strip()).stem
            if slug_key and cells[3] and cells[3] != "状态":
                readme_statuses[slug_key] = cells[3]

    conclusion_re = re.compile(r"结论[^：:\n]*[：:]\s*(.+)")
    inline_status_markers = ("已作废", "已收掉", "已取消", "已结案", "进行中", "作废", "卷子到此收掉", "取消")
    if ddir.is_dir():
        for sheet in sorted(ddir.glob("*.md")):
            if sheet.name == "00-readme.md":
                continue
            body = read_text(sheet)
            matched_dates = _extract_iso_dates_in_range(body, window_start, window_end)
            if not matched_dates:
                continue
            heading_m = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
            status_hits: List[str] = []
            idx_status = readme_statuses.get(sheet.stem)
            if idx_status:
                status_hits.append(idx_status)
            for cm in conclusion_re.finditer(body):
                val = cm.group(1).strip()
                if not val or "到时候填" in val:
                    continue
                if val not in status_hits:
                    status_hits.append(val[:80])
            if not status_hits:
                for marker in inline_status_markers:
                    if marker in body and "到时候填" not in body:
                        status_hits.append(marker)
                        break
            changed_disconfirmations.append({
                "slug": sheet.stem,
                "title": heading_m.group(1).strip() if heading_m else sheet.stem,
                "relpath": _rel_str(sheet),
                "matched_dates": matched_dates,
                "status_signals": status_hits,
            })

    # 6. Recent insights.jsonl entries in window
    recent_insights: List[Dict[str, object]] = []
    if INSIGHTS_FILE.is_file():
        for raw_line in read_text(INSIGHTS_FILE).splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict) or "_schema" in rec:
                continue
            rec_date_raw = str(rec.get("date") or "").strip()
            try:
                rec_day = date.fromisoformat(rec_date_raw)
            except ValueError:
                continue
            if window_start <= rec_day <= window_end:
                recent_insights.append({
                    "id": str(rec.get("id") or ""),
                    "date": rec_date_raw,
                    "type": str(rec.get("type") or ""),
                    "name": str(rec.get("name") or ""),
                    "refs": list(rec.get("refs") or []),
                })

    # 7. Existing diary dates in [window_start, window_end] (no full-vault scan)
    window_diaries: List[str] = []
    if JOURNAL_DIR.is_dir():
        y, m = window_start.year, window_start.month
        end_ym = (window_end.year, window_end.month)
        while (y, m) <= end_ym:
            month_dir = JOURNAL_DIR / f"{y:04d}" / f"{m:02d}"
            if month_dir.is_dir():
                for dp in sorted(month_dir.glob("????-??-??.md")):
                    try:
                        d_val = date.fromisoformat(dp.stem)
                    except ValueError:
                        continue
                    if window_start <= d_val <= window_end:
                        window_diaries.append(dp.stem)
            if m == 12:
                y, m = y + 1, 1
            else:
                m += 1

    # 8. Deterministic candidate matching against Canonical entries
    #    High-precision signals: direct links to changed topic/people/book/disconfirmation pages,
    #    topic alias hits, and shared dated anchors from Active updates or non-promoted archives
    #    (skipping noisy generic person aliases like family terms and already-promoted archive shells).
    changed_pages_for_match: List[Tuple[str, Dict[str, object], Optional["re.Pattern[str]"]]] = []
    for kind_label, items in (
        ("topic", changed_topics),
        ("person", changed_people),
        ("book", changed_books),
    ):
        for item in items:
            pat = None
            if kind_label == "topic":
                names = [str(item["name"])] + [str(a) for a in item.get("aliases") or []]  # type: ignore[union-attr]
                valid_names = [n for n in names if n and not people_alias_problem(n)]
                pat = people_alias_pattern(valid_names) if valid_names else None
            changed_pages_for_match.append((kind_label, item, pat))

    active_link_dates: Dict[str, List[str]] = {}
    for act in active_updates:
        for link in act.get("links") or []:  # type: ignore[union-attr]
            for d_str in CANONICAL_ISO_DATE_RE.findall(str(link)):
                active_link_dates.setdefault(d_str, []).append(f"active:{act['slug']}")
    for arc in recent_archives:
        if arc.get("action") == "promote-canonical":
            continue
        for link in arc.get("links") or []:  # type: ignore[union-attr]
            for d_str in CANONICAL_ISO_DATE_RE.findall(str(link)):
                active_link_dates.setdefault(d_str, []).append(f"archived:{arc['slug'] or arc['action']}")

    candidate_canonical: List[Dict[str, object]] = []
    for entry in canonical_entries:
        reasons: List[str] = []
        canon_text = str(entry["full_text"])
        canon_targets = {
            str(l).split("|", 1)[0].split("#", 1)[0].strip()
            for l in (entry.get("wikilinks") or [])  # type: ignore[union-attr]
        }
        canon_targets_no_ext = {t[:-3] if t.endswith(".md") else t for t in canon_targets}

        for kind_label, item, pat in changed_pages_for_match:
            rel = str(item["relpath"])
            rel_no_ext = rel[:-3] if rel.endswith(".md") else rel
            slug = str(item["slug"])
            if rel in canon_targets or rel_no_ext in canon_targets_no_ext or slug in canon_targets_no_ext:
                reasons.append(f"linked_{kind_label}:{slug}")
            elif pat is not None and pat.search(canon_text):
                reasons.append(f"alias_{kind_label}:{slug}")

        for disc in changed_disconfirmations:
            rel = str(disc["relpath"])
            rel_no_ext = rel[:-3] if rel.endswith(".md") else rel
            slug = str(disc["slug"])
            if rel in canon_targets or rel_no_ext in canon_targets_no_ext or slug in canon_targets_no_ext:
                reasons.append(f"linked_disconfirmation:{slug}")

        for d_str in entry.get("dated_links") or []:  # type: ignore[union-attr]
            for src in active_link_dates.get(str(d_str), []):
                tag = f"shared_anchor:{d_str}({src})"
                if tag not in reasons:
                    reasons.append(tag)

        if reasons:
            candidate_canonical.append({
                "index": entry["index"],
                "line": entry["line"],
                "date": entry["date"],
                "title": entry["title"],
                "reasons": reasons,
            })

    return {
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "active_updates": active_updates,
        "recent_archives": recent_archives,
        "changed_topics": changed_topics,
        "changed_people": changed_people,
        "changed_books": changed_books,
        "changed_disconfirmations": changed_disconfirmations,
        "recent_insights": recent_insights,
        "window_diaries": window_diaries,
        "candidate_canonical": candidate_canonical,
    }


def audit_canonical_memory(
    target: date,
    force_scan: bool = False,
) -> Dict[str, object]:
    """Read-only check of Canonical weekly/monthly review schedule, hygiene, and delta signals."""
    state = load_canonical_review_state()
    schedule = evaluate_canonical_review_schedule(target, state)
    memory_exists = MEMORY_FILE.exists()
    memory_text = read_text(MEMORY_FILE) if memory_exists else ""
    memory_sha = sha256_text(memory_text) if memory_exists else None
    canonical_sha = canonical_section_sha256(memory_text) if memory_exists else None
    pending = inspect_canonical_pending_diff(canonical_sha)

    report: Dict[str, object] = {
        **schedule,
        "state_path": str(canonical_review_state_path()),
        "memory_exists": memory_exists,
        "memory_sha256": memory_sha,
        "canonical_sha256": canonical_sha,
        "pending_diff": pending,
        "hygiene": None,
        "changes": None,
        "canonical_inventory": None,
    }

    if not schedule["due"] and not force_scan:
        return report

    entries = parse_canonical_entries(memory_text) if memory_exists else []
    report["hygiene"] = inspect_canonical_hygiene(entries)
    win_start_raw = schedule.get("window_start")
    win_end_raw = schedule.get("window_end")
    win_start = parse_date_str(str(win_start_raw)) if win_start_raw else (target - timedelta(days=6))
    win_end = parse_date_str(str(win_end_raw)) if win_end_raw else target
    report["changes"] = scan_canonical_review_changes(win_start, win_end, entries)
    if schedule["mode"] == "monthly" or force_scan:
        report["canonical_inventory"] = [
            {
                "index": e["index"],
                "line": e["line"],
                "date": e["date"],
                "kind": e["kind"],
                "title": e["title"],
            }
            for e in entries
        ]
    return report


def complete_canonical_review(
    target: date,
    outcome: str,
    mode: Optional[str] = None,
    note: str = "",
    missing_evidence: Optional[List[str]] = None,
) -> Dict[str, object]:
    """Advance private Canonical review state after a clean, complete review."""
    cleaned_missing = [str(m).strip() for m in (missing_evidence or []) if str(m).strip()]
    if cleaned_missing:
        raise ValueError(
            "Cannot complete canonical review while evidence is missing; use --record-incomplete instead"
        )
    if outcome not in CANONICAL_REVIEW_OUTCOMES:
        raise ValueError(
            f"Unsupported canonical review outcome: {outcome!r} "
            f"(allowed: {', '.join(CANONICAL_REVIEW_OUTCOMES)})"
        )
    memory_text = read_text(MEMORY_FILE) if MEMORY_FILE.exists() else ""
    canonical_sha = canonical_section_sha256(memory_text) if memory_text else None
    if outcome == "staged_pending":
        pending = inspect_canonical_pending_diff(canonical_sha)
        if not pending["exists"] or int(pending["item_count"]) < 1:  # type: ignore[arg-type]
            raise ValueError(
                "Outcome 'staged_pending' requires a non-empty journal/canonical-review-pending.md"
            )
        if pending["stale"]:
            raise ValueError(
                "Cannot complete with 'staged_pending' while journal/canonical-review-pending.md is stale vs ## Canonical Memories"
            )

    state = load_canonical_review_state()
    schedule = evaluate_canonical_review_schedule(target, state)
    last_raw = state.get("last_completed_date")
    last_completed = parse_date_str(str(last_raw)) if last_raw else None
    if last_completed is not None and target < last_completed:
        raise ValueError(
            f"Cannot complete canonical review for {target.isoformat()} earlier than "
            f"last_completed_date {last_completed.isoformat()}"
        )
    if last_completed is not None and target == last_completed and not state.get("incomplete_run"):
        return {
            "date": target.isoformat(),
            "status": "already_completed_today",
            "changed": False,
            "mode": state.get("last_completed_mode"),
            "last_completed_date": state.get("last_completed_date"),
            "last_completed_month": state.get("last_completed_month"),
            "outcome": state.get("last_outcome"),
        }

    computed_mode = str(schedule["mode"])
    if not schedule["due"]:
        if mode is None:
            raise ValueError(
                f"Canonical review is not due on {target.isoformat()} ({schedule['status']}); "
                "pass --mode weekly|monthly only for an explicit ad-hoc review"
            )
        effective_mode = mode
    else:
        if mode is not None and computed_mode == "monthly" and mode == "weekly":
            raise ValueError(
                f"Monthly canonical review is due for {target.strftime('%Y-%m')}; "
                "cannot mark complete as weekly-only"
            )
        effective_mode = mode or computed_mode

    if effective_mode not in {"weekly", "monthly"}:
        raise ValueError(f"Canonical review mode must be weekly or monthly, got {effective_mode!r}")

    canonical_count = len(parse_canonical_entries(memory_text)) if memory_text else 0
    pending_info = inspect_canonical_pending_diff(canonical_sha)
    win_start = schedule.get("window_start") or (
        (last_completed + timedelta(days=1)).isoformat()
        if last_completed is not None
        else (target - timedelta(days=6)).isoformat()
    )
    win_end = target.isoformat()

    run_record: Dict[str, object] = {
        "date": target.isoformat(),
        "mode": effective_mode,
        "window_start": win_start,
        "window_end": win_end,
        "status": "completed",
        "outcome": outcome,
        "canonical_count": canonical_count,
        "staged_count": int(pending_info["item_count"]),  # type: ignore[arg-type]
        "missing_evidence": [],
        "recorded_at": datetime.now().astimezone().isoformat(),
    }
    if note.strip():
        run_record["note"] = note.strip()

    state["last_completed_date"] = target.isoformat()
    state["last_completed_mode"] = effective_mode
    if effective_mode == "monthly":
        state["last_completed_month"] = target.strftime("%Y-%m")
    state["last_outcome"] = outcome
    state["incomplete_run"] = None
    recent = list(state.get("recent_runs") or [])  # type: ignore[arg-type]
    recent.append(run_record)
    state["recent_runs"] = recent[-CANONICAL_REVIEW_MAX_RECENT_RUNS:]
    save_canonical_review_state(state)
    return {
        "date": target.isoformat(),
        "status": "completed",
        "changed": True,
        "mode": effective_mode,
        "last_completed_date": state["last_completed_date"],
        "last_completed_month": state["last_completed_month"],
        "outcome": outcome,
        "state_path": str(canonical_review_state_path()),
    }


def record_incomplete_canonical_review(
    target: date,
    reason: str,
    missing_evidence: Optional[List[str]] = None,
    mode: Optional[str] = None,
) -> Dict[str, object]:
    """Record a failed or incomplete Canonical review without advancing completion watermarks."""
    cleaned_reason = reason.strip()
    cleaned_missing = [str(m).strip() for m in (missing_evidence or []) if str(m).strip()]
    if not cleaned_reason and not cleaned_missing:
        raise ValueError("Recording an incomplete review requires --reason or --missing-evidence")

    state = load_canonical_review_state()
    last_raw = state.get("last_completed_date")
    last_completed = parse_date_str(str(last_raw)) if last_raw else None
    if last_completed is not None and target <= last_completed:
        raise ValueError(
            f"Cannot record incomplete canonical review on {target.isoformat()}; "
            f"already completed through {last_completed.isoformat()}"
        )

    schedule = evaluate_canonical_review_schedule(target, state)
    if not schedule["due"] and mode is None:
        raise ValueError(
            f"Canonical review is not due on {target.isoformat()} ({schedule['status']}); "
            "pass --mode weekly|monthly only when recording an explicit ad-hoc incomplete run"
        )
    existing_inc = state.get("incomplete_run")
    if isinstance(existing_inc, dict) and existing_inc.get("window_start"):
        win_start = str(existing_inc["window_start"])
    else:
        win_start = str(
            schedule.get("window_start")
            or (
                (last_completed + timedelta(days=1)).isoformat()
                if last_completed is not None
                else (target - timedelta(days=6)).isoformat()
            )
        )
    effective_mode = mode or (
        str(schedule["mode"]) if schedule["mode"] in {"weekly", "monthly"} else "weekly"
    )
    if effective_mode not in {"weekly", "monthly"}:
        raise ValueError(f"Canonical review mode must be weekly or monthly, got {effective_mode!r}")

    inc_record: Dict[str, object] = {
        "date": target.isoformat(),
        "mode": effective_mode,
        "window_start": win_start,
        "window_end": target.isoformat(),
        "status": "incomplete",
        "reason": cleaned_reason or "missing required primary evidence",
        "missing_evidence": cleaned_missing,
        "recorded_at": datetime.now().astimezone().isoformat(),
    }
    state["incomplete_run"] = inc_record
    recent = list(state.get("recent_runs") or [])  # type: ignore[arg-type]
    recent.append(inc_record)
    state["recent_runs"] = recent[-CANONICAL_REVIEW_MAX_RECENT_RUNS:]
    save_canonical_review_state(state)
    return {
        "date": target.isoformat(),
        "status": "incomplete",
        "changed": True,
        "mode": effective_mode,
        "last_completed_date": state["last_completed_date"],
        "last_completed_month": state["last_completed_month"],
        "incomplete_run": inc_record,
        "state_path": str(canonical_review_state_path()),
    }


def format_canonical_review_report(report: Dict[str, object]) -> List[str]:
    status = str(report.get("status") or "not_due")
    if not report.get("due") and report.get("changes") is None:
        line = f"Canonical review ({report['date']}): {status}"
        if report.get("last_completed_date"):
            line += (
                f" (covered through {report['last_completed_date']}, "
                f"last month={report.get('last_completed_month') or 'none'}, "
                f"last outcome={report.get('last_outcome') or 'none'})"
            )
        pending = report.get("pending_diff") or {}
        if pending.get("exists"):  # type: ignore[union-attr]
            stale_tag = " [STALE]" if pending.get("stale") else ""  # type: ignore[union-attr]
            line += f"; pending diff: {pending['item_count']} item(s){stale_tag}"  # type: ignore[index]
        return [line]

    reasons = ", ".join(report.get("reasons") or [])  # type: ignore[arg-type]
    lines = [
        f"Canonical review ({report['date']}): mode={report['mode']} "
        f"({reasons or 'manual_scan'}), window={report.get('window_start')}..{report.get('window_end')}"
    ]
    inc = report.get("incomplete_run")
    if isinstance(inc, dict):
        missing = ", ".join(inc.get("missing_evidence") or [])
        lines.append(
            f"- previous incomplete run ({inc.get('date')}): {inc.get('reason')}"
            + (f" | missing: {missing}" if missing else "")
        )
    hygiene = report.get("hygiene") or {}
    lines.append(
        f"- canonical entries: {hygiene.get('canonical_count', 0)}; "  # type: ignore[union-attr]
        f"duplicates={len(hygiene.get('duplicate_entries') or [])}, "  # type: ignore[union-attr]
        f"malformed={len(hygiene.get('malformed_entries') or [])}, "  # type: ignore[union-attr]
        f"missing_dated={len(hygiene.get('missing_dated_links') or [])}, "  # type: ignore[union-attr]
        f"broken_links={len(hygiene.get('broken_links') or [])}"  # type: ignore[union-attr]
    )
    changes = report.get("changes") or {}
    lines.append(
        f"- delta signals: active={len(changes.get('active_updates') or [])}, "  # type: ignore[union-attr]
        f"archived={len(changes.get('recent_archives') or [])}, "  # type: ignore[union-attr]
        f"topics={len(changes.get('changed_topics') or [])}, "  # type: ignore[union-attr]
        f"people={len(changes.get('changed_people') or [])}, "  # type: ignore[union-attr]
        f"books={len(changes.get('changed_books') or [])}, "  # type: ignore[union-attr]
        f"disconfirmations={len(changes.get('changed_disconfirmations') or [])}, "  # type: ignore[union-attr]
        f"insights={len(changes.get('recent_insights') or [])}, "  # type: ignore[union-attr]
        f"diaries={len(changes.get('window_diaries') or [])}"  # type: ignore[union-attr]
    )
    candidates = changes.get("candidate_canonical") or []  # type: ignore[union-attr]
    if candidates:
        preview = ", ".join(f"L{c['line']} {c['title']}" for c in candidates[:8])
        lines.append(f"- candidate canonical ({len(candidates)}): {preview}")
    pending = report.get("pending_diff") or {}
    if pending.get("exists"):  # type: ignore[union-attr]
        stale_tag = " [STALE vs current memory.md]" if pending.get("stale") else ""  # type: ignore[union-attr]
        lines.append(
            f"- pending diff: {pending['item_count']} item(s) at {pending['path']}{stale_tag}"  # type: ignore[index]
        )
    return lines


def cmd_audit_canonical_memory(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date) if args.date else date.today()
    action_flags = sum(
        bool(x)
        for x in (
            getattr(args, "complete", False),
            getattr(args, "record_incomplete", False),
            getattr(args, "stage_pending_file", None),
            getattr(args, "clear_pending", False),
        )
    )
    if action_flags > 1:
        raise ValueError(
            "Choose at most one action flag among --complete, --record-incomplete, "
            "--stage-pending-file, and --clear-pending"
        )

    if getattr(args, "stage_pending_file", None):
        payload_path = Path(args.stage_pending_file).expanduser()
        payload = json.loads(read_text(payload_path))
        result = stage_canonical_pending_diff(
            target,
            payload,
            dry_run=bool(getattr(args, "dry_run", False)),
        )
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(
                f"Canonical pending diff ({'dry-run' if result['dry_run'] else 'staged'}): "
                f"{result['staged_count']} item(s), changed={result['changed']}, path={result['path']}"
            )
        return

    if getattr(args, "clear_pending", False):
        cleared = clear_canonical_pending_diff()
        result = {
            "date": target.isoformat(),
            "cleared": cleared,
            "path": str(canonical_review_pending_path()),
        }
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(
                f"Cleared canonical pending diff: {result['path']}"
                if cleared
                else f"No canonical pending diff to clear: {result['path']}"
            )
        return

    if getattr(args, "complete", False):
        outcome = getattr(args, "outcome", None)
        if not outcome:
            raise ValueError("--complete requires --outcome (no_changes | updated | staged_pending)")
        result = complete_canonical_review(
            target,
            outcome=outcome,
            mode=getattr(args, "mode", None),
            note=getattr(args, "note", "") or "",
            missing_evidence=getattr(args, "missing_evidence", None),
        )
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(
                f"Canonical review {result['status']}: date={result['date']}, "
                f"mode={result['mode']}, outcome={result['outcome']}, changed={result['changed']}"
            )
        return

    if getattr(args, "record_incomplete", False):
        result = record_incomplete_canonical_review(
            target,
            reason=getattr(args, "reason", "") or "",
            missing_evidence=getattr(args, "missing_evidence", None),
            mode=getattr(args, "mode", None),
        )
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(
                f"Canonical review recorded incomplete ({result['date']}, mode={result['mode']}): "
                f"watermarks unchanged (last_completed_date={result['last_completed_date']})"
            )
        return

    report = audit_canonical_memory(target, force_scan=bool(getattr(args, "force_scan", False)))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    for line in format_canonical_review_report(report):
        print(line)


def cmd_compact_memory(args: argparse.Namespace) -> None:
    """Move expired Active Hypotheses from memory.md to memory-archive.md (manual safety CLI)."""
    if not MEMORY_FILE.exists():
        raise FileNotFoundError(f"Memory file not found: {MEMORY_FILE}")
    days = _validate_retention_days(getattr(args, "days", None))
    dry_run = bool(getattr(args, "dry_run", False))
    today = date.today()
    text = ensure_memory_sections(read_text(MEMORY_FILE))
    active_section = "Active Hypotheses (Last 30 Days)"
    active_start, active_end = _memory_section_bounds(text, active_section)
    active_body = text[active_start:active_end]
    cutoff = today - timedelta(days=days)
    to_archive_blocks: List[List[str]] = []

    def _stamp_archived(entry_lines: List[str]) -> List[str]:
        cleaned = list(entry_lines)
        while cleaned and not cleaned[-1].strip():
            cleaned.pop()
        if not cleaned:
            return []
        first = cleaned[0]
        if "(Archived:" not in first:
            first = f"{first} (Archived: [[{today.isoformat()}]]; action=compact-memory; reason=expired >{days}d)"
        return [first, *cleaned[1:]]

    active: List[str] = []
    current_entry: List[str] = []
    is_expired = False

    for line in active_body.splitlines():
        if re.match(r"^[-*]\s*\[\d{4}-\d{2}-\d{2}\]", line.strip()):
            if current_entry:
                if is_expired:
                    stamped = _stamp_archived(current_entry)
                    if stamped:
                        to_archive_blocks.append(stamped)
                else:
                    active.extend(current_entry)
            current_entry = [line]
            m = DATE_RE.search(line)
            if m:
                try:
                    is_expired = date.fromisoformat(m.group(1)) < cutoff
                except ValueError:
                    is_expired = False
            else:
                is_expired = False
        else:
            if current_entry:
                current_entry.append(line)
            else:
                active.append(line)

    if current_entry:
        if is_expired:
            stamped = _stamp_archived(current_entry)
            if stamped:
                to_archive_blocks.append(stamped)
        else:
            active.extend(current_entry)

    legacy_match = re.search(r"(?m)^## Legacy Stream \(Pre-v2\)\s*$", text)
    legacy_bounds: Optional[Tuple[int, int]] = None
    if legacy_match:
        legacy_body_start = legacy_match.end()
        next_h = re.search(r"(?m)^## ", text[legacy_body_start:])
        legacy_end = legacy_body_start + next_h.start() if next_h else len(text)
        legacy_bounds = (legacy_match.start(), legacy_end)
        for line in text[legacy_body_start:legacy_end].splitlines():
            if line.strip():
                to_archive_blocks.append([line])

    if dry_run:
        print(f"compact dry-run, would archive {len(to_archive_blocks)} entries (>{days}d) to memory-archive.md")
        for block in to_archive_blocks:
            print(f"  {block[0][:120]}")
        return

    if not to_archive_blocks:
        print("compact done, archived 0 entries to memory-archive.md")
        return

    # Surgically replace only Active (and strip migrated Legacy Stream);
    # leave Stable Profile, Canonical Memories, Compressed History, and any other sections byte-identical.
    updated_memory = _replace_memory_section_body(text, active_section, "\n".join(active).strip())
    if legacy_bounds is not None:
        lm = re.search(r"(?m)^## Legacy Stream \(Pre-v2\)\s*$", updated_memory)
        if lm:
            lb_start = lm.end()
            nh = re.search(r"(?m)^## ", updated_memory[lb_start:])
            lb_end = lb_start + nh.start() if nh else len(updated_memory)
            prefix = updated_memory[:lm.start()].rstrip("\n")
            suffix = updated_memory[lb_end:].lstrip("\n")
            updated_memory = (prefix + "\n\n" + suffix if suffix else prefix) + "\n"

    archive_existed = MEMORY_ARCHIVE_FILE.exists()
    original_archive = read_text(MEMORY_ARCHIVE_FILE) if archive_existed else ""
    archive_text = original_archive.rstrip()
    for block in to_archive_blocks:
        block_text = "\n".join(block).strip()
        if block_text and block_text not in archive_text:
            archive_text = (archive_text + "\n" + block_text) if archive_text else block_text
    updated_archive = archive_text + "\n"

    # Atomically persist deduplicable cold archive BEFORE updating hot memory.
    archive_written = False
    try:
        if updated_archive != original_archive:
            _write_text_atomic(MEMORY_ARCHIVE_FILE, updated_archive)
            archive_written = True
        _write_text_atomic(MEMORY_FILE, updated_memory)
    except Exception:
        if archive_written:
            if archive_existed:
                _write_text_atomic(MEMORY_ARCHIVE_FILE, original_archive)
            else:
                MEMORY_ARCHIVE_FILE.unlink(missing_ok=True)
        raise

    print(f"compact done, archived {len(to_archive_blocks)} entries to memory-archive.md")


def sha256_text(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def append_system_evolution_event(event: dict) -> None:
    record = {
        "schema_version": SYSTEM_EVOLUTION_SCHEMA_VERSION,
        "recorded_at": datetime.now().astimezone().isoformat(),
        **event,
    }
    SYSTEM_EVOLUTION_LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with SYSTEM_EVOLUTION_LEDGER.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


def read_system_evolution_ledger() -> List[dict]:
    if not SYSTEM_EVOLUTION_LEDGER.exists():
        return []
    records: List[dict] = []
    for line in read_text(SYSTEM_EVOLUTION_LEDGER).splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            records.append(value)
    return records


def latest_candidate_states(records: List[dict]) -> Dict[str, dict]:
    states: Dict[str, dict] = {}
    for record in records:
        candidate_id = record.get("candidate_id")
        if isinstance(candidate_id, str) and candidate_id:
            states[candidate_id] = record
    return states


def load_golden_case_ids() -> set[str]:
    if not SYSTEM_EVOLUTION_GOLDEN_CASES.exists():
        raise FileNotFoundError(
            f"Golden cases not found: {SYSTEM_EVOLUTION_GOLDEN_CASES}"
        )
    case_ids: set[str] = set()
    for line in read_text(SYSTEM_EVOLUTION_GOLDEN_CASES).splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        case_id = case.get("id")
        if isinstance(case_id, str) and case.get("hard", True):
            case_ids.add(case_id)
    if not case_ids:
        raise ValueError("Golden case suite has no hard cases")
    return case_ids


def candidate_manifest_path(candidate_file: Path) -> Path:
    resolved = candidate_file.expanduser().resolve()
    root = SYSTEM_EVOLUTION_CANDIDATES_DIR.resolve()
    if root not in resolved.parents:
        raise ValueError(
            "Candidate manifest must live under journal/system-evolution-candidates"
        )
    return resolved


def candidate_content(candidate: dict, manifest_path: Path) -> str:
    raw_path = candidate.get("candidate_content_file")
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("candidate_content_file is required")
    path = (manifest_path.parent / raw_path).resolve()
    candidate_root = SYSTEM_EVOLUTION_CANDIDATES_DIR.resolve()
    if candidate_root not in path.parents:
        raise ValueError("Candidate content must stay inside the candidate directory")
    if not path.exists():
        raise FileNotFoundError(f"Candidate content not found: {path}")
    return read_text(path)


def validate_system_rule_candidate(
    candidate_file: Path,
    *,
    require_evaluation: bool = True,
) -> Tuple[dict, Path, str]:
    """Validate a bounded L0/L1 candidate against immutable L2 controls."""
    manifest_path = candidate_manifest_path(candidate_file)
    candidate = json.loads(read_text(manifest_path))
    if not isinstance(candidate, dict):
        raise ValueError("Candidate manifest must be a JSON object")
    candidate_id = candidate.get("id")
    if not isinstance(candidate_id, str) or not re.fullmatch(
        r"[a-z0-9][a-z0-9-]{2,80}", candidate_id
    ):
        raise ValueError("Candidate id must be a lowercase kebab-case identifier")

    layer = candidate.get("layer")
    target_raw = candidate.get("target")
    if layer not in SYSTEM_EVOLUTION_EDITABLE_TARGETS:
        raise ValueError("Only L0 and L1 candidates may be automated; L2 is immutable")
    if target_raw not in SYSTEM_EVOLUTION_EDITABLE_TARGETS[layer]:
        raise ValueError(
            f"Target '{target_raw}' is outside the {layer} editable whitelist"
        )
    target = (ROOT / str(target_raw)).resolve()
    if ROOT.resolve() not in target.parents or not target.exists():
        raise ValueError(f"Candidate target is invalid or missing: {target_raw}")

    evidence = candidate.get("evidence")
    if not isinstance(evidence, list):
        raise ValueError("Candidate evidence must be a list")
    dates = {
        str(item.get("date"))
        for item in evidence
        if isinstance(item, dict)
        and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(item.get("date") or ""))
    }
    explicit = bool(candidate.get("explicit_system_design_request"))
    if not explicit and len(dates) < 2:
        raise ValueError(
            "Candidate needs an explicit system-design request or evidence "
            "from at least two different dates"
        )

    current = read_text(target)
    before_hash = candidate.get("before_sha256")
    if before_hash != sha256_text(current):
        raise ValueError("Candidate base hash does not match the current target")
    proposed = candidate_content(candidate, manifest_path)
    if proposed == current:
        raise ValueError("Candidate content is identical to the current rule")
    for phrase in SYSTEM_EVOLUTION_REQUIRED_PHRASES.get(str(target_raw), ()):
        if phrase not in proposed:
            raise ValueError(
                f"Candidate removes required L2-owned contract phrase: {phrase}"
            )

    if require_evaluation:
        evaluation = candidate.get("evaluation")
        if not isinstance(evaluation, dict):
            raise ValueError("Candidate evaluation is required")
        if evaluation.get("hard_constraints_passed") is not True:
            raise ValueError("All hard constraints must pass")
        if evaluation.get("target_improved") is not True:
            raise ValueError("The target case must improve before promotion")
        regressions = evaluation.get("regressions")
        if not isinstance(regressions, list) or regressions:
            raise ValueError("Non-target cases may not regress")
        passed = set(evaluation.get("passed_golden_cases") or [])
        missing = sorted(load_golden_case_ids() - passed)
        if missing:
            raise ValueError(
                "Candidate has not passed every hard golden case: "
                + ", ".join(missing)
            )
        trace_refs = evaluation.get("recent_trace_refs")
        if not isinstance(trace_refs, list) or not trace_refs:
            raise ValueError("Evaluation must include at least one recent trace")
        blind_ref = evaluation.get("blind_comparison_ref")
        if blind_ref is not None and (
            not isinstance(blind_ref, str) or not blind_ref.strip()
        ):
            raise ValueError(
                "blind_comparison_ref must be a non-empty string when provided"
            )

    return candidate, target, proposed


def git_target_is_dirty(target: Path) -> bool:
    relative = str(target.relative_to(ROOT))
    result = subprocess.run(
        ["git", "status", "--porcelain", "--", relative],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    )
    return bool(result.stdout.strip())


def run_system_rule_tests() -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test*.py"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=180,
        check=False,
    )


def cmd_audit_system_rules(args: argparse.Namespace) -> None:
    target = parse_date_str(args.date)
    model = args.model.strip()
    records = read_system_evolution_ledger()
    result: dict
    if getattr(args, "complete_review", False):
        if not args.review_evidence_file:
            raise ValueError("--review-evidence-file is required with --complete-review")
        evidence = json.loads(read_text(Path(args.review_evidence_file)))
        if not isinstance(evidence, dict):
            raise ValueError("Review evidence must be a JSON object")
        if evidence.get("hard_constraints_passed") is not True:
            raise ValueError("Compatibility review failed a hard constraint")
        regressions = evidence.get("regressions")
        if not isinstance(regressions, list) or regressions:
            raise ValueError("Compatibility review contains regressions")
        passed = set(evidence.get("passed_golden_cases") or [])
        missing = sorted(load_golden_case_ids() - passed)
        if missing:
            raise ValueError(
                "Compatibility review is missing hard golden cases: "
                + ", ".join(missing)
            )
        traces = evidence.get("recent_trace_refs")
        if not isinstance(traces, list) or not traces:
            raise ValueError("Compatibility review needs at least one recent trace")
        blind_ref = evidence.get("blind_comparison_ref")
        if blind_ref is not None and (
            not isinstance(blind_ref, str) or not blind_ref.strip()
        ):
            raise ValueError(
                "blind_comparison_ref must be a non-empty string when provided"
            )
        result = {
            "status": "complete",
            "model": model,
            "model_family": normalize_model_family(model),
            "passed_golden_cases": sorted(passed),
            "recent_trace_refs": traces,
        }
        if blind_ref is not None:
            result["blind_comparison_ref"] = blind_ref.strip()
        append_system_evolution_event({
            "event": "compatibility_audit",
            "date": target.isoformat(),
            **result,
        })
    elif args.candidate_file:
        candidate, rule_target, _ = validate_system_rule_candidate(
            Path(args.candidate_file)
        )
        result = {
            "status": "candidate_ready",
            "candidate_id": candidate["id"],
            "layer": candidate["layer"],
            "target": str(rule_target.relative_to(ROOT)),
        }
        append_system_evolution_event({
            "event": "candidate_audit",
            "date": target.isoformat(),
            "model": model,
            **result,
        })
    else:
        reviews = [
            record for record in records
            if record.get("event") == "compatibility_audit"
            and record.get("status") == "complete"
        ]
        last = reviews[-1] if reviews else None
        reasons: List[str] = []
        current_family = normalize_model_family(model)
        if last is None:
            reasons.append("no_previous_compatibility_audit")
        else:
            try:
                last_date = parse_date_str(str(last.get("date")))
                if (target - last_date).days >= SYSTEM_EVOLUTION_REVIEW_DAYS:
                    reasons.append("ninety_day_review_due")
            except ValueError:
                reasons.append("invalid_previous_audit_date")
            if current_family:
                recent_families = set()
                for rec in reviews:
                    try:
                        rec_date = parse_date_str(str(rec.get("date")))
                    except ValueError:
                        continue
                    if (target - rec_date).days < SYSTEM_EVOLUTION_REVIEW_DAYS:
                        rec_family = normalize_model_family(
                            str(rec.get("model_family") or rec.get("model") or "")
                        )
                        if rec_family:
                            recent_families.add(rec_family)
                if recent_families and current_family not in recent_families:
                    reasons.append("model_slug_changed")
        probation: List[dict] = []
        for candidate_id, state in latest_candidate_states(records).items():
            if state.get("status") != "probation":
                continue
            probation_until = str(state.get("probation_until") or "")
            if probation_until >= target.isoformat():
                probation.append(state)
            elif probation_until:
                append_system_evolution_event({
                    "event": "probation_complete",
                    "date": target.isoformat(),
                    "candidate_id": candidate_id,
                    "target": state.get("target", ""),
                    "status": "stable",
                    "commit": state.get("commit", ""),
                })
        result = {
            "status": "review_due" if reasons else "no_op",
            "reasons": reasons,
            "active_probation": [
                record.get("candidate_id") for record in probation
            ],
        }
        if reasons or args.record_noop:
            append_system_evolution_event({
                "event": "compatibility_audit",
                "date": target.isoformat(),
                "model": model,
                **result,
            })
    if args.json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    else:
        print(result["status"])
        for reason in result.get("reasons", []):
            print(f"- {reason}")


def cmd_promote_system_rule(args: argparse.Namespace) -> None:
    manifest_path = candidate_manifest_path(Path(args.candidate_file))
    candidate, target, proposed = validate_system_rule_candidate(manifest_path)
    today = date.today()
    for record in read_system_evolution_ledger():
        if record.get("event") != "promotion":
            continue
        record_date = str(record.get("date") or record.get("recorded_at") or "")[:10]
        if record_date == today.isoformat():
            raise ValueError(
                "A rule family was already promoted today; wait until the next close"
            )
    if git_target_is_dirty(target):
        append_system_evolution_event({
            "event": "promotion_paused",
            "candidate_id": candidate["id"],
            "status": "dirty_target",
            "target": str(target.relative_to(ROOT)),
        })
        raise ValueError("Target has uncommitted changes; promotion paused")

    before = read_text(target)
    before_snapshot = manifest_path.parent / f"{candidate['id']}-before.md"
    write_text(before_snapshot, before)
    write_text(target, proposed)
    tests = run_system_rule_tests()
    if tests.returncode != 0:
        write_text(target, before)
        append_system_evolution_event({
            "event": "promotion_rejected",
            "candidate_id": candidate["id"],
            "status": "tests_failed",
            "target": str(target.relative_to(ROOT)),
        })
        raise ValueError("Promotion tests failed; target restored\n" + tests.stdout[-2000:])

    relative = str(target.relative_to(ROOT))
    commit = subprocess.run(
        [
            "git",
            "commit",
            "--only",
            "-m",
            f"Promote Life Copilot rule {candidate['id']}",
            "--",
            relative,
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if commit.returncode != 0:
        write_text(target, before)
        raise ValueError("Promotion commit failed; target restored: " + commit.stderr.strip())
    commit_hash = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout.strip()
    candidate.update({
        "status": "probation",
        "promoted_at": today.isoformat(),
        "probation_until": (
            today + timedelta(days=SYSTEM_EVOLUTION_PROBATION_DAYS)
        ).isoformat(),
        "after_sha256": sha256_text(proposed),
        "commit": commit_hash,
        "before_snapshot": before_snapshot.name,
    })
    write_text(manifest_path, json.dumps(candidate, ensure_ascii=False, indent=2) + "\n")
    append_system_evolution_event({
        "event": "promotion",
        "date": today.isoformat(),
        "candidate_id": candidate["id"],
        "layer": candidate["layer"],
        "model": candidate.get("model", ""),
        "target": relative,
        "before_sha256": candidate["before_sha256"],
        "after_sha256": candidate["after_sha256"],
        "evaluation": candidate["evaluation"],
        "status": "probation",
        "commit": commit_hash,
        "probation_until": candidate["probation_until"],
    })
    print(commit_hash)


def cmd_rollback_system_rule(args: argparse.Namespace) -> None:
    manifests = sorted(
        SYSTEM_EVOLUTION_CANDIDATES_DIR.glob(f"**/{args.candidate_id}.json")
    )
    if len(manifests) != 1:
        raise ValueError(
            f"Expected exactly one manifest for candidate {args.candidate_id}"
        )
    manifest_path = manifests[0]
    candidate = json.loads(read_text(manifest_path))
    if candidate.get("status") != "probation":
        raise ValueError("Only a rule currently in probation can auto-rollback")
    target_raw = candidate.get("target")
    layer = candidate.get("layer")
    if target_raw not in SYSTEM_EVOLUTION_EDITABLE_TARGETS.get(str(layer), set()):
        raise ValueError("Rollback target is outside the editable whitelist")
    target = (ROOT / str(target_raw)).resolve()
    if git_target_is_dirty(target):
        raise ValueError("Target has uncommitted changes; rollback paused")
    if sha256_text(read_text(target)) != candidate.get("after_sha256"):
        raise ValueError("Target no longer matches the promoted version")
    before_path = manifest_path.parent / str(candidate.get("before_snapshot") or "")
    if not before_path.exists():
        raise FileNotFoundError("Rollback snapshot is missing")
    promoted = read_text(target)
    write_text(target, read_text(before_path))
    tests = run_system_rule_tests()
    if tests.returncode != 0:
        write_text(target, promoted)
        raise ValueError("Rollback tests failed; promoted version restored")
    relative = str(target.relative_to(ROOT))
    commit = subprocess.run(
        [
            "git",
            "commit",
            "--only",
            "-m",
            f"Rollback Life Copilot rule {candidate['id']}",
            "--",
            relative,
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if commit.returncode != 0:
        write_text(target, promoted)
        raise ValueError("Rollback commit failed; promoted version restored")
    commit_hash = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout.strip()
    candidate["status"] = "rolled_back"
    candidate["rollback_commit"] = commit_hash
    candidate["rollback_reason"] = args.reason
    write_text(manifest_path, json.dumps(candidate, ensure_ascii=False, indent=2) + "\n")
    append_system_evolution_event({
        "event": "rollback",
        "candidate_id": candidate["id"],
        "target": relative,
        "status": "rolled_back",
        "reason": args.reason,
        "commit": commit_hash,
    })
    print(commit_hash)


def cmd_sync_roadmap_stats(_args: argparse.Namespace) -> None:
    text = read_text(ROADMAP_FILE)
    lines = text.splitlines()
    checked = unchecked = 0
    current_h2 = current_h3 = first_h2 = first_h3 = ""

    for line in lines:
        stripped = line.strip()
        if line.startswith("## "):
            current_h2, current_h3 = line, ""
        elif line.startswith("### "):
            current_h3 = line
        if re.match(r"- \[[xX]\]", stripped):
            checked += 1
        elif re.match(r"- \[ \]", stripped):
            unchecked += 1
            if not first_h2:
                first_h2, first_h3 = current_h2, current_h3

    total = checked + unchecked
    pct = round(checked / total * 100) if total else 0
    lv_m = re.search(r"(Level \d+)", first_h2) if first_h2 else None
    emoji_map = {"Level 1": "🟢", "Level 2": "🟡", "Level 3": "🔴"}
    if lv_m:
        lv = lv_m.group(1)
        emoji = emoji_map.get(lv, "🟡")
        branch_m = re.search(r"Branch \w+[:\s]+([^\[#]+)", first_h3)
        phase_m = re.search(r"(Phase \d+[^(#\[]*)", first_h3)
        detail = (branch_m or phase_m).group(1).strip()[:45] if (branch_m or phase_m) else "in progress"
        status = f"{emoji} {lv} — {detail}"
    else:
        status = "🏁 All XPs Complete"

    new_lines = []
    for line in lines:
        if re.search(r"\*\*Total Readiness\*\*", line):
            line = re.sub(r"`\d+%`", f"`{pct}%`", line)
        elif re.search(r"\*\*Current Status\*\*", line):
            line = re.sub(r":.*$", f": {status}", line)
        new_lines.append(line)

    write_text(ROADMAP_FILE, "\n".join(new_lines) + "\n")
    print(f"Readiness: {pct}% ({checked}/{total} XPs) | Status: {status}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Life Copilot orchestration (lean)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("sync-quant-state")
    s.add_argument("--date", required=True, help="Journal date to inspect for filled Legacy Quant Feedback (old heading 'Quant Protocol Feedback' also accepted).")
    s.add_argument("--chat-note", default="", help="Explicit manual override note. Allows sync even without filled journal feedback.")
    s.add_argument(
        "--allow-missing-journal",
        action="store_true",
        help="Permit a missing journal only when --chat-note is also provided; blank journal templates do not count as filled feedback.",
    )
    s.set_defaults(func=cmd_sync_quant_state)

    s = sub.add_parser("update-schedule")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument(
        "--date",
        help="Base journal date. Refreshes the next day's schedule only when that journal has filled Legacy Quant Feedback (old heading also accepted).",
    )
    g.add_argument(
        "--target-date",
        help="Explicit manual override: generate or repoint the schedule for this date without journal-feedback gating.",
    )
    s.set_defaults(func=cmd_update_schedule)

    s = sub.add_parser("quant-mission")
    s.add_argument("--xp", required=True)
    s.add_argument("--date", required=False)
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_quant_mission)

    s = sub.add_parser(
        "quant-question-link",
        help="First-pass candidate retrieval for question links; inspect files before deciding.",
        description="First-pass candidate retrieval for question links; inspect files before deciding.",
    )
    s.add_argument("--question", required=True, help="The learning question to search for.")
    s.add_argument("--xp", default="", help="XP ID to boost in scoring (e.g. XP-31). Does not restrict search.")
    s.add_argument("--top", type=int, default=8, help="Number of top candidates to show. Default: 8.")
    s.add_argument("--json", action="store_true", help="Emit structured JSON instead of human-readable bullets.")
    s.set_defaults(func=cmd_quant_question_link)

    s = sub.add_parser("writeback-thought")
    s.add_argument("--date", required=True)
    s.add_argument("--title", required=True)
    s.add_argument("--input-file", required=True)
    s.set_defaults(func=cmd_writeback_thought)

    s = sub.add_parser(
        "writeback-diary-voice",
        help="Write Henry's transcribed voice-memo diary directly into Thoughts & Reflections.",
    )
    s.add_argument("--date", required=True)
    s.add_argument("--input-file", required=True)
    s.set_defaults(func=cmd_writeback_diary_voice)

    s = sub.add_parser(
        "writeback-diary-meta",
        help="Fill empty structured diary metadata (Daily Moment, Tomorrow Projection Input, Habits, Writing State) without overwriting handwritten content.",
    )
    s.add_argument("--date", required=True)
    s.add_argument("--input-file", required=True)
    s.set_defaults(func=cmd_writeback_diary_meta)

    s = sub.add_parser("writeback-chat-capture")
    s.add_argument("--date", required=True)
    s.add_argument("--title", default="对话补记")
    s.add_argument("--input-file", required=True)
    s.set_defaults(func=cmd_writeback_chat_capture)

    s = sub.add_parser("writeback-daily-suggestion")
    s.add_argument("--source-date", required=True, help="Date of the diary analysis that generated the suggestion (YYYY-MM-DD). Target diary is source-date + 1 day.")
    s.add_argument("--input-file", required=True, help="Path to file containing the suggestion content.")
    s.add_argument("--force", action="store_true", help="Overwrite existing suggestion even if it has different or missing provenance.")
    s.set_defaults(func=cmd_writeback_daily_suggestion)

    s = sub.add_parser("writeback-journal")
    s.add_argument("--date", required=True)
    s.add_argument("--input-file", required=True)
    s.set_defaults(func=cmd_writeback_journal)

    s = sub.add_parser("paint-day", help="Have Codex paint the day's colour from a brief and embed it in the diary.")
    s.add_argument("--date", help="Target diary date (YYYY-MM-DD); required unless --draft-out is used.")
    s.add_argument("--input-file", required=True, help="Brief: an optional `## Reading`, then `## Prompt` (sent verbatim).")
    s.add_argument("--draft-out", help="Generate the PNG to this path without touching journal/paintings or the diary.")
    s.add_argument("--use-image", help="Embed an already-generated PNG into the diary without calling image_gen again.")
    s.add_argument("--force", action="store_true", help="Paint again; the old image is kept with a timestamp suffix.")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_paint_day)

    s = sub.add_parser("audit-life-board")
    s.add_argument("--date", required=True, help="Diary date used to check board audit due/drift state (YYYY-MM-DD).")
    s.add_argument("--json", action="store_true", help="Emit structured JSON instead of human-readable output.")
    s.set_defaults(func=cmd_audit_life_board)

    s = sub.add_parser("check-read-budget")
    s.add_argument("--date", help="Also check that day's diary and AI traces (YYYY-MM-DD).")
    s.add_argument("--json", action="store_true", help="Emit structured JSON instead of human-readable output.")
    s.set_defaults(func=cmd_check_read_budget)

    s = sub.add_parser("writeback-life-board", help="Apply an evidence-based board update and save the previous version.")
    s.add_argument("--date", required=True, help="Date for the board Last updated line (YYYY-MM-DD).")
    s.add_argument("--input-file", required=True, help="Complete updated board Markdown.")
    s.add_argument("--base-sha256", help="Use board_sha256 from audit-life-board for routine writes. Omit only when explicitly applying a preview.")
    s.set_defaults(func=cmd_writeback_life_board)

    s = sub.add_parser("stage-life-board-patch", help="Save an optional preview when explicitly requested.")
    s.add_argument("--date", required=True, help="Proposal date to stamp into the pending patch (YYYY-MM-DD).")
    s.add_argument("--input-file", required=True, help="Path to the proposed minimal Life Board patch markdown.")
    s.set_defaults(func=cmd_stage_life_board_patch)

    s = sub.add_parser("clear-life-board-patch")
    s.set_defaults(func=cmd_clear_life_board_patch)

    s = sub.add_parser("flush-inbox", help="Move selected inbox files to private shelves and log each verified move.")
    s.add_argument("--date", required=True, help="Flush date (YYYY-MM-DD).")
    s.add_argument("--input-file", required=True, help="JSON moves array under 'moves': source, destination, reason, optional sha256.")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_flush_inbox)

    s = sub.add_parser("sort-flush-log", help="Order whole inbox log sections newest first without moving files.")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_flush_inbox, input_file=None, date=None)

    s = sub.add_parser("writeback-codex-thread")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--thread-id", help="Codex thread id from ~/.codex/session_index.jsonl. Defaults to latest.")
    g.add_argument("--session-file", help="Direct path to a Codex rollout jsonl file.")
    s.add_argument("--date", required=True)
    s.add_argument("--heading", help="Markdown h3 heading under From Kai. Defaults to the thread id.")
    s.add_argument("--user-name", default="Henry")
    s.add_argument("--assistant-name", default="Codex")
    s.add_argument("--include-commentary", action="store_true", help="Include assistant progress/status updates.")
    s.add_argument("--keep-memory-citation", action="store_true", help="Keep oai memory citation blocks in assistant messages.")
    s.add_argument("--replace", action="store_true", help="Replace the existing From Kai section instead of appending.")
    s.set_defaults(func=cmd_writeback_codex_thread)

    s = sub.add_parser("writeback-codex-day")
    s.add_argument("--date", required=True)
    s.add_argument("--heading", help="Markdown h3 heading under From Kai. Defaults to the date.")
    s.add_argument("--user-name", default="Henry")
    s.add_argument("--assistant-name", default="Codex")
    s.add_argument("--include-commentary", action="store_true", help="Include assistant progress/status updates.")
    s.add_argument("--keep-memory-citation", action="store_true", help="Keep oai memory citation blocks in assistant messages.")
    s.add_argument("--replace", action="store_true", help="Replace the existing From Kai section instead of appending.")
    s.set_defaults(func=cmd_writeback_codex_day)

    s = sub.add_parser("preview-ai-day")
    s.add_argument("--date", required=True)
    s.add_argument(
        "--allow-missing-openclaw",
        action="store_true",
        help="Allow an intentionally incomplete preview when OpenClaw/Kai is unreachable.",
    )
    s.set_defaults(func=cmd_preview_ai_day, web_chats=True)

    s = sub.add_parser("day-timeline")
    s.add_argument("--date", required=True, help="Day whose existing traces are put on one time axis (YYYY-MM-DD).")
    s.add_argument("--dry-run", action="store_true", help="Print the timeline instead of writing it.")
    s.set_defaults(func=cmd_day_timeline)

    s = sub.add_parser("import-wechat", help="Import locally shared WeChat ZIPs and add daily From WeChat indexes.")
    s.add_argument("--dry-run", action="store_true", help="Validate exports without writing archives or diaries.")
    s.set_defaults(func=cmd_import_wechat)

    s = sub.add_parser("writeback-ai-day")
    s.add_argument("--date", required=True)
    s.add_argument(
        "--create-journal",
        action="store_true",
        help="Create a missing diary from the daily template before archiving.",
    )
    s.add_argument(
        "--allow-missing-openclaw",
        action="store_true",
        help="Allow an intentionally incomplete writeback when OpenClaw/Kai is unreachable.",
    )
    s.add_argument(
        "--allow-missing-web-chats",
        action="store_true",
        help=(
            "Use the last local ChatGPT web archive when the browser sync fails. "
            "Claude, DeepSeek, and Gemini web are optional and never stop the run."
        ),
    )
    s.add_argument(
        "--force",
        action="store_true",
        help=(
            "Let regenerated traces drop archived messages that their source no longer "
            "has. Only with Henry's explicit approval."
        ),
    )
    s.add_argument(
        "--no-zshs",
        action="store_true",
        help=(
            "Do not read the optional internship host (zshs); its existing traces are "
            "left as they are."
        ),
    )
    s.set_defaults(func=cmd_writeback_ai_day, web_chats=True)

    s = sub.add_parser("refresh-ai-day")
    s.add_argument("--date", help="Day to refresh (YYYY-MM-DD). Defaults to today.")
    s.add_argument(
        "--no-openclaw",
        action="store_true",
        help="Do not connect to Kai on this run; the existing Kai trace is left as it is.",
    )
    s.add_argument(
        "--no-zshs",
        action="store_true",
        help="Do not connect to the optional internship host (zshs) on this run.",
    )
    s.add_argument("--verbose", action="store_true", help="Print the full writeback log.")
    s.set_defaults(func=cmd_refresh_ai_day)

    s = sub.add_parser(
        "backfill-zshs",
        help="Import every zshs session in a date range into one corpus and per-day traces.",
    )
    s.add_argument("--since", required=True, help="First date to import (YYYY-MM-DD).")
    s.add_argument("--until", help="Last date to import (YYYY-MM-DD). Defaults to today.")
    s.add_argument("--dry-run", action="store_true", help="List what would be fetched without writing.")
    s.set_defaults(func=cmd_backfill_zshs)

    s = sub.add_parser(
        "zshs-inventory",
        help="Read-only map of the agent app data on zshs (paths, sizes, file types).",
    )
    s.add_argument("--json", action="store_true", help="Emit the raw JSON instead of a report.")
    s.set_defaults(func=cmd_zshs_inventory)

    s = sub.add_parser("sync-web-chats")
    s.add_argument(
        "--provider",
        action="append",
        choices=sorted(WEB_CHAT_SOURCES),
        help="Limit the sync to one provider; repeat for several. Defaults to all.",
    )
    s.set_defaults(func=cmd_sync_web_chats)

    s = sub.add_parser("web-chats-status")
    s.set_defaults(func=cmd_web_chats_status)

    s = sub.add_parser("install-web-chats")
    s.set_defaults(func=cmd_install_web_chats)

    s = sub.add_parser("finalize-ai-day")
    s.add_argument("--hook-input-file", required=True)
    s.add_argument("--date", help="Override the local date from the hook payload.")
    s.set_defaults(func=cmd_finalize_ai_day)

    s = sub.add_parser("audit-system-rules")
    s.add_argument("--date", required=True)
    s.add_argument("--model", default="")
    s.add_argument("--candidate-file")
    s.add_argument("--complete-review", action="store_true")
    s.add_argument("--review-evidence-file")
    s.add_argument("--record-noop", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_audit_system_rules)

    s = sub.add_parser("promote-system-rule")
    s.add_argument("--candidate-file", required=True)
    s.set_defaults(func=cmd_promote_system_rule)

    s = sub.add_parser("rollback-system-rule")
    s.add_argument("--candidate-id", required=True)
    s.add_argument(
        "--reason",
        required=True,
        choices=["hard-constraint-failure", "henry-said-worse", "two-soft-regressions"],
    )
    s.set_defaults(func=cmd_rollback_system_rule)

    s = sub.add_parser("writeback-memory")
    s.add_argument("--date", required=True)
    s.add_argument("--kind", required=True)
    s.add_argument("--content", required=True)
    s.add_argument("--section", default="Active Hypotheses (Last 30 Days)")
    s.set_defaults(func=cmd_writeback_memory)

    s = sub.add_parser("maintain-memory")
    s.add_argument("--date", required=True)
    s.add_argument("--input-file", required=True)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_maintain_memory)

    s = sub.add_parser("maintain-page")
    s.add_argument("--kind", choices=list(PAGE_KINDS), default="people", help="people (journal/people/), books (journal/books/), or topics (journal/topics/).")
    s.add_argument("--slug", required=True, help="Page file name under the kind's folder, lowercase kebab-case.")
    s.add_argument("--input-file", help="The complete rewritten page.")
    s.add_argument("--base-sha256", help="sha256 of the page as it was read; required to rewrite an existing page.")
    s.add_argument("--day", help="Write this day's section of the page's trail (YYYY-MM-DD); needs --day-file.")
    s.add_argument("--day-file", help="The day's trail section: the account, then `- **J12** note` occasions with quotes.")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_maintain_page)

    s = sub.add_parser("audit-memory-aging")
    s.add_argument("--date", help="Reference date YYYY-MM-DD (defaults to today).")
    s.add_argument("--days", type=int, default=MEMORY_RETENTION_DAYS, help="Active retention window in days (default: 30).")
    s.add_argument("--json", action="store_true", help="Emit structured JSON report.")
    s.set_defaults(func=cmd_audit_memory_aging)

    s = sub.add_parser(
        "audit-canonical-memory",
        help="Lightweight weekly/monthly Canonical Memory review schedule, hygiene check, delta scan, and pending-diff staging.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Pending diff JSON schema for --stage-pending-file:\n"
            "  {\n"
            '    "base_canonical_sha256": "<canonical_sha256 from --json output>",\n'
            '    "items": [\n'
            "      {\n"
            '        "action": "supplement-canonical|revise-canonical|narrow-canonical|downgrade-canonical|retract-canonical|resolve-conflict",\n'
            '        "match": "[YYYY-MM-DD] canonical: <exact verbatim line in ## Canonical Memories>",\n'
            '        "new_evidence": ["[[YYYY-MM-DD]] ..."],\n'
            '        "what_changed": "what new material changed",\n'
            '        "proposed_change": "suggested revision or action",\n'
            '        "preserve": "original wording/provenance to retain",\n'
            '        "rationale": "evidence basis and why staged for review"\n'
            "      }\n"
            "    ]\n"
            "  }"
        ),
    )
    s.add_argument("--date", help="Reference date YYYY-MM-DD (defaults to today).")
    s.add_argument("--force-scan", action="store_true", help="Run read-only hygiene and delta scan even when not scheduled.")
    s.add_argument("--complete", action="store_true", help="Mark the review complete and update private review state.")
    s.add_argument("--outcome", choices=list(CANONICAL_REVIEW_OUTCOMES), help="Outcome recorded with --complete.")
    s.add_argument("--mode", choices=["weekly", "monthly"], help="Explicit review mode override when recording status.")
    s.add_argument("--note", default="", help="Optional brief note stored in private review state.")
    s.add_argument("--record-incomplete", action="store_true", help="Record a failed/incomplete review without advancing watermarks.")
    s.add_argument("--reason", default="", help="Reason for --record-incomplete.")
    s.add_argument("--missing-evidence", action="append", default=[], help="Missing evidence source(s) requiring follow-up (repeatable).")
    s.add_argument("--stage-pending-file", help="Private JSON file describing pending Canonical diffs to stage (never edits memory.md).")
    s.add_argument("--clear-pending", action="store_true", help="Remove journal/canonical-review-pending.md after Henry's review.")
    s.add_argument("--dry-run", action="store_true", help="Validate --stage-pending-file without writing.")
    s.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    s.set_defaults(func=cmd_audit_canonical_memory)

    s = sub.add_parser("migrate-page-trail")
    s.add_argument("--slug", required=True, help="The people page to split into a page and a trail.")
    s.add_argument("--plan", help="JSON: where undated answer paragraphs go, and which days count for a belief.")
    s.add_argument("--out-dir", help="Write the two files here for review instead of into the vault.")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_migrate_page_trail)

    s = sub.add_parser("append-insight")
    s.add_argument("--date", required=True)
    s.add_argument("--kind", required=True)
    s.add_argument("--content", required=True)
    s.set_defaults(func=cmd_append_insight)

    s = sub.add_parser("export-codex-thread")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--thread-id", help="Codex thread id from ~/.codex/session_index.jsonl. Defaults to latest.")
    g.add_argument("--session-file", help="Direct path to a Codex rollout jsonl file.")
    s.add_argument("--output-file", help="Write transcript to this markdown file.")
    s.add_argument("--output-dir", help="Directory for auto-named transcript output. Defaults to /tmp.")
    s.add_argument("--user-name", default="Henry")
    s.add_argument("--assistant-name", default="Codex")
    s.add_argument("--include-commentary", action="store_true", help="Include assistant progress/status updates.")
    s.add_argument("--keep-memory-citation", action="store_true", help="Keep oai memory citation blocks in assistant messages.")
    s.set_defaults(func=cmd_export_codex_thread)

    s = sub.add_parser("export-codex-day")
    s.add_argument("--date", required=True)
    s.add_argument("--output-file", help="Write combined transcript to this markdown file.")
    s.add_argument("--output-dir", help="Directory for auto-named transcript output. Defaults to /tmp.")
    s.add_argument("--user-name", default="Henry")
    s.add_argument("--assistant-name", default="Codex")
    s.add_argument("--include-commentary", action="store_true", help="Include assistant progress/status updates.")
    s.add_argument("--keep-memory-citation", action="store_true", help="Keep oai memory citation blocks in assistant messages.")
    s.set_defaults(func=cmd_export_codex_day)

    s = sub.add_parser("compact-memory")
    s.add_argument("--days", type=int, default=MEMORY_RETENTION_DAYS, help="Archive Active entries older than N days (default: 30).")
    s.add_argument("--dry-run", action="store_true", help="Preview entries that would be archived without modifying files.")
    s.set_defaults(func=cmd_compact_memory)

    s = sub.add_parser("sync-roadmap-stats")
    s.set_defaults(func=cmd_sync_roadmap_stats)

    return p


def main() -> int:
    args = build_parser().parse_args()
    try:
        args.func(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
