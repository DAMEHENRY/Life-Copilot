"""Synthetic regression tests for the private, optional recall supplement."""
import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.recall import recall as r, recall_pilot as p, recall_scene as scene
sys.path.pop(0)


@pytest.fixture
def conversation(tmp_path):
    data = b"synthetic attachment"
    sha = hashlib.sha256(data).hexdigest()
    path = tmp_path / "journal/wechat/assets" / (sha + ".jpg")
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    photo = dict(image=True, sha256=sha, path=path.relative_to(tmp_path).as_posix())
    return [
        dict(id=str(i), chat="test", participants=["A", "B"], sender=sender,
             sources=["export"], at="2020-01-01T" + time, body=body,
             attachments=[photo] if i == 0 else [])
        for i, (sender, time, body) in enumerate([
            ("A", "10:00", "[Photo]"), ("A", "10:01", "哪张海报？"),
            ("B", "11:11", "第二张"), ("B", "11:12", "颜色很亮"),
        ])
    ]


def test_delayed_pointer_is_separate_from_adjacent_messages(conversation, tmp_path):
    context = p.attach(conversation, 3, 3, tmp_path)
    assert [m["id"] for m in context["adjacent"]] == ["2"]
    link = context["possible_reply"]
    assert link["type"] == "possible_delayed_reply"
    assert link["minutes"] == 70 and link["question"]["id"] == "1"
    assert link["photos"][0]["id"] == "0"


@pytest.mark.parametrize("field,value", [
    ("chat", "another"), ("participants", ["A", "C"]), ("sources", ["other"]),
    ("at", "2019-12-31T23:50"), ("at", "2020-01-01T06:00"),
    ("body", "[转发] 哪张海报？"), ("body", "发来一张海报"),
])
def test_reject_unsafe_link(conversation, tmp_path, field, value):
    conversation[1][field] = value
    assert not p.delayed(conversation, 3, tmp_path)


def test_reject_ambiguous_question_and_changed_image(conversation, tmp_path):
    duplicate = dict(conversation[1], id="other")
    assert not p.delayed(conversation[:2] + [duplicate] + conversation[2:], 4, tmp_path)
    (tmp_path / conversation[0]["attachments"][0]["path"]).write_bytes(b"changed")
    assert not p.delayed(conversation, 3, tmp_path)


def test_identity_requires_one_known_person():
    scope = {"alias-A": ["P1", "2020-04-01"], "alias-B": ["P2", "2020-01-01"]}
    assert p.identify("alias-A", scope, "2020-03-31") is None
    assert p.identify("alias-A", scope, "2020-04-01") == "P1"
    assert p.identify("alias-A alias-B", scope, None) is None


def test_reviewed_scene_dictionary():
    assert scene.tags("红色 synthetic@example.invalid 00000000000") == ["红色"]
    assert not scene.tags(None)
    assert not scene.tags("猫" * 1025)


def test_missing_supplement_keeps_primary_results(monkeypatch, tmp_path):
    original = [dict(query="station", hits=[])]
    monkeypatch.setattr(r, "PILOT_DIR", tmp_path)
    monkeypatch.setattr(r, "default_engine", lambda: "qwen")
    monkeypatch.setattr(r, "pilot_enabled", lambda: True)
    monkeypatch.setattr(r.qwen_backend(), "search", lambda *args: original)
    assert r.search(["station"], no_update=True) == original
    monkeypatch.setattr(r, "pilot_backend", lambda: pytest.fail("unexpected supplement"))
    assert r.search(["station"], engine="qwen", no_update=True) == original
    assert r.search(["station"], kinds={"trace"}, no_update=True) == original
