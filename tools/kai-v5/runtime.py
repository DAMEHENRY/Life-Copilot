"""Single-reader, local-only ranking cache for the same index and scoring rules."""

import datetime
import json
from pathlib import Path
from types import SimpleNamespace

import native
import numpy as np
from recall_pilot import supplement

q = native.q

b = Path(__file__).resolve().parent
r = SimpleNamespace(
    ROOT=Path.home() / ".openclaw/workspace/life",
    QUERY_TASK="Given a question about something that happened in the author's life, retrieve diary or conversation passages that describe it",
)


class Cache:
    def __init__(self):
        self.db = q.connect()
        self.db.execute("pragma query_only=ON")
        n = self.db.execute("select count(*) from passages").fetchone()[0]
        self.rows = []
        self.ids = {}
        self.v = np.empty((n, 2560), np.float32)
        for i, s, v in self.db.execute(
            "select id,doc,v from passages join vectors on k=key order by id"
        ):
            j = len(self.rows)
            self.ids[i] = j
            self.rows.append(json.loads(s))
            self.v[j] = np.frombuffer(v, dtype=np.float16)
        if len(self.rows) != n or not n:
            raise ValueError("incomplete index")
        self.version = q.INDEX.stat().st_ino
        self.days = np.array([int(d["date"].replace("-", "") or 0) for d in self.rows])
        self.last = None

    def search(self, r, queries, k, before, kinds, engine):
        if kinds or engine not in ("hybrid", "qwen"):
            raise ValueError()
        mask = None
        if before:
            num = int(datetime.date.fromisoformat(before).strftime("%Y%m%d"))
            mask = (self.days > 0) & (self.days <= num)
        results = []
        for s in queries:
            key = (s, before)
            if not self.last or self.last[0] != key:
                v = q.encode([f"Instruct: {r.QUERY_TASK}\nQuery: {s}"])[0]
                scores = np.einsum("ij,j->i", self.v, v, optimize=False)
                if mask is not None:
                    scores[~mask] = -np.inf
                n = 300 if mask is None else min(300, int(mask.sum()))
                dense = np.argsort(-scores, kind="stable")[:n].tolist()
                self.last = (key, scores, dense)
            _, scores, dense = self.last
            if not dense:
                results.append({"query": s, "hits": [], "engine": engine})
                continue
            if engine == "hybrid":
                idx = (
                    self.ids
                    if mask is None
                    else {i: j for i, j in self.ids.items() if mask[j]}
                )
                pool = q.fusion(dense, q.keyword(self.db, s, idx, 200), self.rows, 24)
            else:
                pool = dense[:24]
            values = q.rerank(s, [self.rows[i]["text"] for i in pool])
            order = sorted(range(len(pool)), key=lambda j: -values[j])
            ranks = {j: pos for pos, j in enumerate(order)}
            cost = [0.75 * ranks[j] + 0.25 * j for j in range(len(pool))]
            hits = [
                dict(
                    self.rows[pool[j]],
                    score=1 / (1 + cost[j]),
                    cosine=float(scores[pool[j]]),
                    rerank=values[j],
                )
                for j in sorted(range(len(pool)), key=cost.__getitem__)[:k]
            ]
            results.append({"query": s, "hits": hits, "engine": engine})
        return results


cache = None


def hot():
    global cache
    if cache is None or cache.version != q.INDEX.stat().st_ino:
        if cache:
            cache.db.close()
            cache = None
        cache = Cache()
    q.search = cache.search


def request(s, cut=None, k=5):
    if not isinstance(s, str) or not 0 < len(s) <= 1200 or not 1 <= k <= 10:
        raise ValueError()
    if cut:
        cut = datetime.date.fromisoformat(cut).isoformat()
    hot()
    old = q.search(r, [s], k, cut, None, "qwen")
    try:
        return supplement(r, q, old, k, cut, b / "payload")[0]
    finally:
        cache.last = None
