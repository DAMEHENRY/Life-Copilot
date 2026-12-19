"""Move selected inbox files without clobbering a destination, and index runs by date."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable

HEADER = "# inbox/flush-log\n\nLatest entries first.\n\n---\n\n"


def ordered_log(text: str, entry: str = "") -> str:
    """Order whole H2 sections. Preserve the preamble, intra-run order and spacing."""
    prefix, *sections = re.split(r"(?m)(?=^##[ \t]+)", text)
    records = []
    gaps = []
    for section in sections:
        match = re.match(r"##[ \t]+(\d{4}-\d{2}-\d{2})(?=\s|$)", section)
        if not match:
            raise ValueError(f"Unrecognized flush log heading: {section.splitlines()[0]}")
        body = section.rstrip("\r\n")
        records.append((date.fromisoformat(match[1]), body))
        gaps.append(section[len(body):])

    # The old log was append-only. Reverse its same-day batches exactly once.
    dates = [key for key, _ in records]
    if dates and dates[0] < dates[-1] and dates == sorted(dates):
        records.reverse()
    if entry:
        prefix = prefix.rstrip("\r\n") + "\n\n" if prefix.strip() else HEADER
        records.insert(0, (date.fromisoformat(entry.split()[1]), entry))
        gaps.insert(0, "\n\n" if sections else "\n")
    records.sort(key=lambda pair: pair[0], reverse=True)
    return prefix + "".join(body + gap for (_, body), gap in zip(records, gaps))


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _relative_file(root: Path, value: str) -> Path:
    if not isinstance(value, str):
        raise ValueError("Expected a vault-relative file name")
    path = Path(value)
    if (path.is_absolute() or len(path.parts) < 2 or any(p.startswith(".") for p in path.parts)
            or any(c in value for c in "\r\n`") or value != path.as_posix()):
        raise ValueError(f"Expected a plain vault-relative path: {value!r}")
    full = root / path
    if full.resolve() != full:
        raise ValueError(f"Symlinks are not allowed: {value}")
    return full


@dataclass(frozen=True)
class Move:
    source: Path
    destination: Path
    reason: str
    sha256: str


def plan_moves(root: Path, manifest: dict) -> list[Move]:
    """Check the entire plan before touching any source or destination."""
    items = manifest.get("moves") if isinstance(manifest, dict) else None
    if not isinstance(items, list) or not items:
        raise ValueError("Expected a nonempty moves array")
    root = root.resolve()
    plan = []
    used = set()
    for item in items:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str)
                                                 for k in ("source", "destination", "reason")):
            raise ValueError("Each move requires source, destination and reason strings")
        src = _relative_file(root, item["source"])
        dst = _relative_file(root, item["destination"])
        reason = item["reason"].strip()
        if not reason or len(reason.splitlines()) != 1:
            raise ValueError("A short single-line filing reason is required")
        if (src.relative_to(root).parts[0] != "inbox" or not src.is_file()
                or src.name.casefold() in {"00-readme.md", "flush-log.md"}):
            raise ValueError(f"Expected an inbox item: {src}")
        shelf = dst.relative_to(root).parts[0]
        if shelf not in {"resources", "seeds", "journal", "quant"}:
            raise ValueError(f"Unknown destination shelf: {shelf}")
        if dst.exists() or dst.is_symlink():
            raise FileExistsError(f"Destination already exists: {dst}")
        if (root / ".git").exists():
            ignored = subprocess.run(["git", "check-ignore", "-q", "--", str(dst.relative_to(root))], cwd=root)
            if ignored.returncode:
                raise ValueError(f"Destination must be private and git-ignored: {dst}")
        if src in used or dst in used:
            raise ValueError("A source or destination appears twice")
        used.update((src, dst))
        digest = _file_hash(src)
        if item.get("sha256", digest) != digest:
            raise ValueError(f"Inbox file changed: {src}")
        plan.append(Move(src, dst, reason, digest))
    return plan


def _move(source: Path, destination: Path) -> None:
    # Reserve the target exclusively. Rename on the same volume to keep file metadata.
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as placeholder:
        try:
            os.replace(source, destination)
        except OSError:
            if os.path.samestat(os.fstat(placeholder.fileno()), destination.stat()):
                destination.unlink()
            raise


def flush(root: Path, target: date, plan: list[Move], write: Callable[[Path, str], None],
          *, dry_run: bool = False) -> str:
    root = root.resolve()
    log = _relative_file(root, "inbox/flush-log.md")
    original = log.read_bytes() if log.exists() else b""
    entry = ""
    if plan:
        lines = [f"## {target} Flush", ""]
        for move in plan:
            src = move.source.relative_to(root)
            dst = move.destination.relative_to(root)
            lines.append(f"- `{src}` → `{dst}` ({move.reason}, SHA-256 `{move.sha256}`)")
        entry = "\n".join(lines)
    updated = ordered_log(original.decode("utf-8"), entry)
    if updated.encode("utf-8") == original:
        return "unchanged"
    if dry_run:
        return "preview"

    moved = []
    try:
        for move in plan:
            if (move.source.resolve() != move.source or move.destination.resolve() != move.destination
                    or _file_hash(move.source) != move.sha256):
                raise ValueError(f"Path or source changed: {move.source}")
            _move(move.source, move.destination)
            moved.append(move)
            if _file_hash(move.destination) != move.sha256:
                raise OSError(f"Failed to verify {move.destination}")
        if (log.read_bytes() if log.exists() else b"") != original:
            raise ValueError("Flush log changed. Reread and retry.")
        write(log, updated)
    except BaseException as exc:
        failures = []
        for move in reversed(moved):
            try:
                _move(move.destination, move.source)
            except OSError as error:
                failures.append(f"{move.destination} -> {move.source}: {error}")
        if failures:
            raise OSError("Check files after incomplete rollback:\n" + "\n".join(failures)) from exc
        raise
    if log.read_bytes() != updated.encode("utf-8"):
        raise OSError("Flush log changed after writing. Verify logged moves before retrying.")
    return "updated"
