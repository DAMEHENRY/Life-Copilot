"""Push approved image types and consistent SQLite snapshots only from this Mac."""

import datetime
import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

B = Path(__file__).resolve().parent
F = B.parent / "life-recall-4b"
ROOT = Path(json.loads((F / "profile.json").read_text())["root"])
HOST = json.loads((B / "private.json").read_text())["host"]
if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", HOST):
    raise ValueError("use a private SSH alias")
SSH = "/usr/bin/ssh -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=2"
os.umask(0o077)


def push(src, dest, flags):
    subprocess.run(
        [
            "/usr/bin/rsync",
            "-rt",
            "--timeout=120",
            "-e",
            SSH,
            *flags,
            str(src) + "/",
            HOST + ":" + dest,
        ],
        check=True,
        timeout=1500,
    )


def digest(p):
    h = hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda: f.read(2**20), b""):
            h.update(block)
    return h.hexdigest()


def sync():
    if not (B / "sync-on").is_file():
        return "off"
    files = []
    for rel in ("journal/wechat/assets", "journal/paintings"):
        folder = ROOT / rel
        if folder.resolve() != folder or not folder.is_dir():
            raise ValueError("root")
        for p in folder.rglob("*"):
            if (
                p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic"}
                and p.is_file()
                and p.resolve() == p
                and not any(s.startswith(".") for s in p.relative_to(folder).parts)
            ):
                files.append(str(p.relative_to(ROOT)))
    if not files:
        raise RuntimeError("image folder unreadable")
    paths = B / "current.files"
    paths.write_bytes(b"\0".join(s.encode() for s in sorted(files)) + b"\0")
    push(ROOT, ".life-sync-staging/", ["--from0", "--files-from=" + str(paths)])
    inputs = [F / "index.sqlite", F / "pilot-v5/scope.json", F / "pilot-v5/scenes.npz"]
    marker = B / "published.json"

    def stamp():
        return [[i.stat().st_mtime_ns, i.stat().st_size] for i in inputs]

    ver = stamp()
    if marker.exists() and json.loads(marker.read_text()) == ver:
        return ["current", len(files)]
    stage = B / "payload"
    stage.mkdir(exist_ok=True)
    with (
        closing(sqlite3.connect(inputs[0].as_uri() + "?mode=ro", uri=True)) as db,
        closing(sqlite3.connect(stage / "next.sqlite")) as out,
    ):
        db.backup(out, pages=1024)
    (stage / "next.sqlite").replace(stage / "index.sqlite")
    for p in inputs[1:]:
        shutil.copyfile(p, stage / p.name)
    if stamp() != ver:
        return "retry-changed"
    manifest = {p.name: digest(stage / p.name) for p in inputs}
    (stage / "manifest.json").write_text(json.dumps(manifest))
    push(
        stage, ".local/share/kai-v5/incoming/", ["--copy-dest=../payload", "--checksum"]
    )
    subprocess.run(
        [
            *SSH.split(),
            HOST,
            "cd ~/.local/share/kai-v5 && ~/miniconda3/bin/python -B publish.py",
        ],
        check=True,
        timeout=240,
    )
    marker.write_text(json.dumps(ver))
    return ["published", len(files)]


if __name__ == "__main__":
    with (B / "relay.lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            s = sync()
        except Exception as err:  # noqa: BLE001 - keep private error details out of logs and replies
            s = type(err).__name__
        (B / "sync-status.json").write_text(
            json.dumps([datetime.datetime.now().isoformat(), s])
        )
        print(s)
        if isinstance(s, str) and s != "off":
            raise SystemExit(1)
