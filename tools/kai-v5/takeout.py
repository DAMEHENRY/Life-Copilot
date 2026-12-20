import hashlib
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path

B = Path(__file__).resolve().parent
cfg = json.loads((B / "archive.json").read_text())
root = Path.home() / ".openclaw/workspace/life/journal/ai-conversations"


def catalog():
    d = cfg["directory"]
    if Path(d).name != d or d in ("", "..", "."):
        raise ValueError("folder")
    return json.loads((root / d / "archive-index.json").read_text())["files"]


def retrieve(name, save=False):
    files = catalog()
    if name not in files or not name or Path(name).name != name or name in (".", ".."):
        raise ValueError("unknown")
    size, digest = files[name]
    if not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("digest")
    with zipfile.ZipFile(cfg["archive"]) as z:
        if z.getinfo(name).file_size != size:
            raise ValueError("size")
        sha = hashlib.sha256()
        dest = B / "verified"
        if save:
            dest.mkdir(mode=0o700, exist_ok=True)
        with (
            tempfile.NamedTemporaryFile(dir=dest if save else B, delete=True) as tmp,
            z.open(name) as f,
        ):
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                sha.update(chunk)
                if save:
                    tmp.write(chunk)
            if sha.hexdigest() != digest:
                raise ValueError("hash")
            if save:
                ext = Path(name).suffix.lower()
                if ext not in [
                    ".jpg",
                    ".jpeg",
                    ".gif",
                    ".png",
                    ".pdf",
                    ".webp",
                    ".wav",
                    ".mp4",
                ]:
                    ext = ".bin"
                target = dest / (digest + ext)
                tmp.flush()
                try:
                    os.link(tmp.name, target)
                except FileExistsError:
                    if (
                        target.is_symlink()
                        or hashlib.sha256(target.read_bytes()).hexdigest() != digest
                    ):
                        raise ValueError("local mismatch")
                return str(target)
    return True
