"""Validate a transferred, self-contained set before publishing under the reader lock."""

import fcntl
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

B = Path(__file__).resolve().parent
names = ("index.sqlite", "scope.json", "scenes.npz")


def sha(p):
    h = hashlib.sha256()
    with p.open("rb") as f:
        for data in iter(lambda: f.read(2**20), b""):
            h.update(data)
    return h.hexdigest()


def verify(root, manifest):
    if set(manifest) != set(names):
        raise ValueError("manifest")
    for name in names:
        file = root / name
        if file.is_symlink() or sha(file) != manifest[name]:
            raise ValueError("transfer")
    with closing(
        sqlite3.connect((root / names[0]).as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as db:
        if db.execute("pragma quick_check").fetchone() != ("ok",):
            raise ValueError("database")
        version = (
            B / "models/Qwen3-Embedding-4B/revision"
        ).read_text().strip() + "-bf16-last-512-v1"
        if db.execute("select v from meta where k='revision'").fetchone() != (version,):
            raise ValueError("model revision")
        n = db.execute("select count(*) from passages").fetchone()[0]
        if (
            not n
            or db.execute(
                "select count(*) from passages join vectors on k=key where length(v)=5120"
            ).fetchone()[0]
            != n
        ):
            raise ValueError("incomplete vectors")
    import numpy as np
    from recall_scene import WORDS

    with np.load(root / "scenes.npz", allow_pickle=False) as f:
        if str(f["version"]) != version.removesuffix("-bf16-last-512-v1"):
            raise ValueError("scene revision")
        meta = json.loads(str(f["info"]))
        if f["v"].shape != (len(meta), 2560) or not all(
            set(w) <= WORDS for h, w in meta
        ):
            raise ValueError("scene tags")
    a, k = json.loads((root / "scope.json").read_text())
    if not isinstance(a, dict) or not isinstance(k, dict):
        raise TypeError("scope")
    return n


def publish(pending):
    manifest = json.loads((pending / "manifest.json").read_text())
    n = verify(pending, manifest)
    target = B / "payload"
    with (B / "snapshot.lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        target.mkdir(exist_ok=True)
        prev = B / "previous"
        prev.mkdir(exist_ok=True)
        if any((target / name).exists() for name in names):
            for name in names:
                temp = prev / (name + ".tmp")
                temp.unlink(missing_ok=True)
                os.link(target / name, temp)
                temp.replace(prev / name)
        changed = []
        try:
            for name in names:
                (pending / name).replace(target / name)
                changed.append(name)
        except BaseException:
            for name in changed:
                if (prev / name).exists():
                    os.replace(prev / name, target / name)
                else:
                    (target / name).unlink()
            raise
    return n


if __name__ == "__main__":
    os.umask(0o077)
    print(publish(B / "incoming"))
