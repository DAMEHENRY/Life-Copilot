"""Offline invariants for the optional Mac retrieval backend, using synthetic data."""
import json
import sqlite3
import sys
from contextlib import nullcontext, closing
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.recall import qwen_recall as q, recall as r
sys.path.pop(0)


def test_local_profile_is_vault_specific(monkeypatch, tmp_path):
    path = tmp_path / "profile.json"
    monkeypatch.setattr(r, "PROFILE", path)
    assert r.default_engine() == "harrier"
    path.write_text(json.dumps(dict(root=str(tmp_path), engine="qwen")))
    assert r.default_engine() == "harrier"
    monkeypatch.setattr(r, "ROOT", tmp_path)
    assert r.default_engine() == "qwen"


def test_message_and_asset_provenance(tmp_path):
    path = tmp_path / "journal/wechat/2020/01/2020-01-01-wechat.json"
    path.parent.mkdir(parents=True)
    (tmp_path / "photo.png").touch()
    data = {"date": "2020-01-01", "messages": [
        dict(id=str(i), chat=g, at="2020-01-01 11:05", sender="A", body="test",
             attachments=[] if i else [{"path": "photo.png"}])
        for i, g in enumerate(["one", "one", "two"])]}
    path.write_text(json.dumps(data, indent=2))
    rows = list(q.extras(tmp_path, {"photo.png": "synthetic"}))
    assert [x["kind"] for x in rows] == ["ocr", "wechat", "wechat"]
    assert rows[0]["asset"] == "photo.png"
    assert rows[1]["line_start"] < rows[1]["line_end"] < rows[2]["line_start"]
    assert rows[1]["key"] == "0" and rows[2]["key"] == "2"


def test_mixed_source_cap_and_refill():
    rows = [{"kind": "trace"}] * 28 + [{"kind": "wechat"}] * 4
    pool = q.fusion(list(range(32)), [], rows, 24)
    assert pool[:12] == list(range(12))
    assert pool[12:16] == list(range(28, 32))
    assert len(set(pool)) == 24


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(q, "INDEX", tmp_path / "index.sqlite")
    monkeypatch.setattr(q, "MODELS", tmp_path)
    (tmp_path / q.EMBED).mkdir()
    (tmp_path / q.EMBED / "revision").write_text("local")
    with closing(sqlite3.connect(tmp_path / "cache.sqlite")) as db:
        db.execute("create table ocr(path,body)")
    for name in ("index.sqlite", "qwen4b.sqlite"):
        with closing(sqlite3.connect(tmp_path / name)) as db:
            db.executescript("""
                create table vectors(key text primary key,v blob);
                create table meta(k text primary key,v text);
                insert into meta values('revision','local-bf16-last-512-v1');
            """)
    rows = [dict(path=str(i), text=text, date=day, kind=kind)
            for i, (text, day, kind) in enumerate([
                ("garden", "2020-01-01", "trace"), ("garden", "2020-01-02", "wechat"),
                ("garden", "", "derived"), ("orange", "2020-02-01", "ocr"),
                ("苹果新品", "2020-01-01", "handwritten")])]
    calls = []

    def fake(texts):
        calls.extend(texts)
        return np.eye(1, 2560, dtype=np.float32).repeat(len(texts), axis=0)

    monkeypatch.setattr(q, "encode", fake)
    monkeypatch.setattr(q, "rerank", lambda query, docs: list(range(len(docs))))
    source = SimpleNamespace(ROOT=tmp_path, index_lock=nullcontext, QUERY_TASK="test",
                             load_index=lambda: (rows.copy(), None, {}))
    q.refresh(source)
    return source, rows, calls


def test_refresh_is_incremental_and_private(store):
    source, rows, calls = store
    q.refresh(source)
    assert len(calls) == 3
    rows.pop()
    rows[0]["text"] = "revised"
    q.refresh(source)
    assert len(calls) == 4
    with closing(q.connect()) as db:
        assert db.execute("select count(*) from lexical").fetchone()[0] == 4
        assert not db.execute("select rowid from lexical where lexical match '苹果'").fetchall()
        assert db.execute("select rank from lexical where lexical match 'revised'").fetchone()[0] < 0


@pytest.mark.parametrize("engine", ["qwen", "hybrid", "bm25"])
def test_filter_before_ranking(store, engine):
    source, _, _ = store
    hits = q.search(source, ["garden"], 10, "2020-01-01", {"trace", "wechat", "derived"}, engine)[0]["hits"]
    assert [h["path"] for h in hits] == ["0"]
    assert not q.search(source, ["garden"], 10, "2019-01-01", None, engine)[0]["hits"]


def test_failed_embedding_keeps_old_snapshot(store, monkeypatch):
    source, rows, _ = store
    rows[0]["text"] = "never published"
    monkeypatch.setattr(q, "encode", lambda texts: pytest.fail("interrupted"))
    with pytest.raises(pytest.fail.Exception):
        q.refresh(source)
    assert q.search(source, ["garden"], 1, None, {"trace"}, "bm25")[0]["hits"][0]["text"] == "garden"
