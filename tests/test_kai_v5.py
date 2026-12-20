"""Synthetic fixtures only. No access to a real mirror, models or SSH."""

import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import patch

import numpy as np

TOOLS = Path(__file__).resolve().parents[1] / "tools"
SOURCE = TOOLS / "kai-v5"


def load_module(base, name):
    path = base / (name + ".py")
    path.write_bytes((SOURCE / path.name).read_bytes())
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class KaiRelease(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.publisher = load_module(self.base, "publish")
        models = self.base / "models/Qwen3-Embedding-4B"
        models.mkdir(parents=True)
        (models / "revision").write_text("sample")
        self.incoming = self.base / "incoming"
        self.incoming.mkdir()

    def snapshot(self, tag, version="sample"):
        d = self.incoming
        with sqlite3.connect(d / "index.sqlite") as db:
            db.executescript("""
                CREATE TABLE meta(k,v);
                INSERT INTO meta VALUES('revision','sample-bf16-last-512-v1');
                CREATE TABLE passages(k);
                INSERT INTO passages VALUES(1);
                CREATE TABLE vectors(key,v);
                INSERT INTO vectors VALUES(1,zeroblob(5120));
            """)
        db.close()
        np.savez(d / "scenes.npz", version=version, info="[]", v=np.empty((0, 2560)))
        (d / "scope.json").write_text(json.dumps([{}, {"id": tag}]))
        (d / "manifest.json").write_text(
            json.dumps({n: self.publisher.sha(d / n) for n in self.publisher.names})
        )

    def publish(self):
        with patch.object(sys, "path", [str(TOOLS / "recall"), *sys.path]):
            return self.publisher.publish(self.incoming)

    def test_first_publish_and_previous(self):
        self.snapshot("first")
        self.assertEqual(self.publish(), 1)
        self.snapshot("second")
        self.publish()
        for folder, key in [("previous", "first"), ("payload", "second")]:
            self.assertEqual(
                json.loads((self.base / folder / "scope.json").read_text())[1]["id"],
                key,
            )

    def test_bad_transfer_keeps_prior_snapshot(self):
        self.snapshot("original")
        self.publish()
        self.snapshot("broken")
        (self.incoming / "scope.json").write_text("[]")
        with self.assertRaisesRegex(ValueError, "transfer"):
            self.publish()
        self.assertIn("original", (self.base / "payload/scope.json").read_text())

    def test_stale_scene_revision(self):
        self.snapshot("test", version="old")
        with self.assertRaisesRegex(ValueError, "scene revision"):
            self.publish()
        self.assertFalse((self.base / "payload").exists())

    def test_disabled_cli_falls_back_without_starting_service(self):
        result = subprocess.run(
            [sys.executable, str(SOURCE / "cli.py"), "search", "example"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["fallback"], "memory_search")

    def test_restore_by_exact_name_and_digest(self):
        archive = self.base / "example.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("example.png", b"test")
        (self.base / "archive.json").write_text(
            json.dumps({"archive": str(archive), "directory": "sample"})
        )
        module = load_module(self.base, "takeout")
        module.root = self.base
        (self.base / "sample").mkdir()
        index = self.base / "sample/archive-index.json"
        for digest in ["0" * 64, hashlib.sha256(b"test").hexdigest()]:
            index.write_text(json.dumps({"files": {"example.png": [4, digest]}}))
            if digest == "0" * 64:
                with self.assertRaisesRegex(ValueError, "hash"):
                    module.retrieve("example.png", True)
                self.assertFalse(list((self.base / "verified").iterdir()))
        with self.assertRaises(ValueError):
            module.retrieve("../example.png", True)
        self.assertEqual(
            Path(module.retrieve("example.png", True)).read_bytes(), b"test"
        )
