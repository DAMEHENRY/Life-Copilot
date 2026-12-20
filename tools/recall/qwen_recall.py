"""Mac-only local 4B retrieval. The experimental database is never a write target."""
import collections
import datetime
import functools
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np

HOME = Path.home() / ".local/share/life-recall-4b"
MODELS = HOME.parent / "life-recall-lab"
INDEX = HOME / "index.sqlite"
EMBED = "Qwen3-Embedding-4B"
RANK = "Qwen3-Reranker-0.6B"
TASK = "Retrieve the original passages that directly answer a question about a personal event, preserving dates, speakers and corrections."


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def tokens(text):
    for word in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", text.lower()):
        if word.isascii() or len(word) == 1:
            yield word
        else:
            for i in range(len(word) - 1):
                yield word[i:i+2]


def extras(root, cached):
    journal = root / "journal"
    for path in sorted((journal / "wechat").glob("20??/??/*-wechat.json")):
        if path.is_symlink():
            continue
        raw = path.read_text()
        data = json.loads(raw)
        lines = {m[1]: i for i, line in enumerate(raw.splitlines(), 1)
                 if (m := re.match(r'\s*"id"\s*:\s*"([^"]+)"', line))}
        rel = path.relative_to(root).as_posix()

        def parts(kind, text, first, last, asset=None):
            for i in range(0, len(text), 280):
                chunk = text[i:i+320].strip()
                if chunk:
                    yield dict(path=rel, kind=kind, date=data["date"], text=chunk, key=first,
                               asset=asset, section=kind, line_start=lines.get(first),
                               line_end=lines.get(last))

        block, length, previous = [], 0, None
        for msg in data["messages"]:
            identity = msg["chat"], msg["at"][:13]
            text = msg["at"][11:] + " " + msg["sender"] + " " + msg["body"]
            if block and (identity != previous or length + len(text) > 270):
                yield from parts("wechat", "\n".join(t for _, t in block), block[0][0], block[-1][0])
                block, length = [], 0
            block.append((msg["id"], text))
            previous = identity
            length += len(text)
            for attachment in msg["attachments"]:
                asset = attachment["path"]
                body = cached.get(asset, "")
                if len(body) >= 4 and (root / asset).is_file():
                    yield from parts("ocr", text[:80] + " OCR " + body, msg["id"], msg["id"], asset)
        if block:
            yield from parts("wechat", "\n".join(t for _, t in block), block[0][0], block[-1][0])

    pages = [journal / "memory.md", journal / "memory-archive.md"]
    for folder in ("people", "books", "topics"):
        pages.extend(p for p in sorted((journal / folder).glob("*.md")) if not p.name.startswith("00-"))
    for path in pages:
        if not path.is_file() or path.is_symlink():
            continue
        for line, text in enumerate(path.read_text().splitlines(), 1):
            if len(text) <= 12 or text.startswith(("---", "<!--")):
                continue
            body = path.stem + " " + text
            for i in range(0, len(body), 280):
                chunk = body[i:i+320].strip()
                if chunk:
                    yield dict(path=path.relative_to(root).as_posix(), kind="derived", date="",
                               text=chunk, key=line, section="derived", line_start=line, line_end=line)


@functools.lru_cache(maxsize=2)
def component(name):
    import torch
    from transformers import AutoModel, AutoTokenizer
    path = MODELS / name
    tok = AutoTokenizer.from_pretrained(str(path), padding_side="left", local_files_only=True)
    model = AutoModel.from_pretrained(str(path), dtype=torch.bfloat16, attn_implementation="eager",
                                      local_files_only=True).eval().to("mps")
    return tok, model


def encode(texts):
    import torch
    tok, model = component(EMBED)
    with torch.inference_mode():
        batch = tok(texts, padding=True, truncation=True, max_length=512, return_tensors="pt").to("mps")
        z = model(**batch, use_cache=False).last_hidden_state[:, -1, :].float()
        out = torch.nn.functional.normalize(z).cpu().numpy()
    if out.shape != (len(texts), 2560) or not np.allclose(np.linalg.norm(out, axis=1), 1, atol=.002):
        raise ValueError("invalid 4B embeddings")
    return out


def rerank(query, texts):
    import torch
    tok, model = component(RANK)
    prompt = ('<|im_start|>system\nJudge whether the Document meets the requirements based on the Query '
              'and the Instruct provided. Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n')
    prefix = tok.encode(prompt + f"<Instruct>: {TASK}\n<Query>: {query}\n<Document>: ", add_special_tokens=False)
    suffix = tok.encode("<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n", add_special_tokens=False)
    seq = [prefix + tok.encode(t, add_special_tokens=False)[:384] + suffix for t in texts]
    if max(map(len, seq)) >= 2048:
        raise ValueError("query too long for local reranking")
    out = []
    with torch.inference_mode():
        weight = model.get_input_embeddings().weight[tok.convert_tokens_to_ids(["no", "yes"])].float()
        for i in range(0, len(seq), 6):
            batch = tok.pad({"input_ids": seq[i:i+6]}, padding=True, return_tensors="pt").to("mps")
            z = model(**batch, use_cache=False).last_hidden_state[:, -1, :].float()
            out.extend(torch.softmax(z @ weight.T, dim=1)[:, 1].cpu().tolist())
    if not np.isfinite(out).all():
        raise ValueError("invalid reranker scores")
    return out


def connect(write=False):
    if not INDEX.is_file():
        raise FileNotFoundError("4B index unavailable. Use --engine harrier for the base journal index.")
    db = sqlite3.connect(INDEX.as_uri() + ("?mode=rw" if write else "?mode=ro"), uri=True, timeout=30)
    revision = (MODELS / EMBED / "revision").read_text().strip() + "-bf16-last-512-v1"
    if db.execute("select v from meta where k='revision'").fetchone() != (revision,):
        db.close()
        raise ValueError("4B index revision mismatch")
    return db


def refresh(r):
    # Serialize publication with the diary chunker. Interrupted batches only add
    # reusable vectors. The prior document list stays searchable until commit.
    with r.index_lock(), closing(connect(True)) as db:
        base = r.load_index()[0]
        if not base:
            raise ValueError("missing source index")
        with closing(sqlite3.connect((MODELS / "cache.sqlite").as_uri() + "?mode=ro", uri=True)) as cache:
            cached = dict(cache.execute("select path,body from ocr"))
        rows = base + list(extras(r.ROOT, cached))
        entries = {}
        for x in rows:
            raw = json.dumps(x, ensure_ascii=False, separators=(",", ":"))
            entries[digest(raw)] = (raw, digest(x["text"]), x["text"])
        stamp = digest("full-v1:" + "".join(entries))
        if db.execute("select v from meta where k='production'").fetchone() == (stamp,):
            return
        known = {k for k, in db.execute("select key from vectors")}
        need = {k: t for _, k, t in entries.values() if k not in known}
        if need and (MODELS / "qwen4b.sqlite").is_file():
            # The independent night job may already have computed new chunks.
            with closing(sqlite3.connect((MODELS / "qwen4b.sqlite").as_uri() + "?mode=ro", uri=True)) as src:
                if src.execute("select v from meta where k='revision'").fetchone() == db.execute(
                        "select v from meta where k='revision'").fetchone():
                    for k in list(need):
                        hit = src.execute("select v from vectors where key=?", (k,)).fetchone()
                        if hit and len(hit[0]) == 5120 and abs(np.linalg.norm(np.frombuffer(
                                hit[0], dtype=np.float16).astype(np.float32)) - 1) < .002:
                            db.execute("insert into vectors values(?,?)", (k, hit[0]))
                            del need[k]
                    db.commit()
        pairs = sorted(need.items(), key=lambda item: (len(item[1]), item[0]))
        for i in range(0, len(pairs), 5):
            part = pairs[i:i+5]
            vec = encode([t for _, t in part])
            with db:
                db.executemany("insert into vectors values(?,?)",
                               [(k, v.astype(np.float16).tobytes()) for (k, _), v in zip(part, vec)])
        db.execute("create table if not exists passages(id integer primary key, signature text unique, doc text, k text)")
        db.execute("create virtual table if not exists lexical using fts5(t, detail=full)")
        old = {sig: i for i, sig in db.execute("select id,signature from passages")}
        with db:
            db.execute("begin immediate")
            for sig in old.keys() - entries.keys():
                db.execute("delete from lexical where rowid=?", (old[sig],))
                db.execute("delete from passages where id=?", (old[sig],))
            for sig, (raw, key, text) in entries.items():
                if sig not in old:
                    i = db.execute("insert into passages(signature,doc,k) values(?,?,?)", (sig, raw, key)).lastrowid
                    db.execute("insert into lexical(rowid,t) values(?,?)", (i, " ".join(tokens(text))))
            if db.execute("select count(*) from passages join vectors on k=key").fetchone()[0] != len(entries):
                raise ValueError("incomplete 4B index")
            if db.execute("select count(*) from lexical").fetchone()[0] != len(entries):
                raise ValueError("incomplete keyword index")
            stats = dict(model=EMBED, reranker=RANK, updated=datetime.datetime.now().isoformat(timespec="seconds"),
                         chunks=len(entries), files=len({x["path"] for x in rows}),
                         by_kind=collections.Counter(json.loads(raw)["kind"] for raw, _, _ in entries.values()))
            db.executemany("insert or replace into meta values(?,?)",
                           [("production", stamp), ("stats", json.dumps(stats))])


def status():
    with closing(connect()) as db:
        row = db.execute("select v from meta where k='stats'").fetchone()
        if not row:
            raise ValueError("no published 4B index")
        return json.loads(row[0])


def allowed(row, before, kinds):
    if before and (not row["date"] or row["date"] > before):
        return False
    return not kinds or row["kind"] in kinds


def group(row):
    kind = row["kind"]
    return kind if kind in ("wechat", "ocr", "derived", "trace", "copilot") else "journal"


def fusion(dense, lexical, rows, size):
    weights = collections.Counter()
    for weight, order in [(1, dense[:300]), (.65, lexical[:200])]:
        for rank, i in enumerate(order):
            weights[i] += weight / (25 + rank)
    pool = sorted(weights, key=weights.get, reverse=True)
    result, used = [], collections.Counter()
    for cap in (size // 2, size):
        for i in pool:
            kind = group(rows[i])
            if i in result or used[kind] >= cap:
                continue
            result.append(i)
            used[kind] += 1
            if len(result) == size:
                return result
    return result


def keyword(db, query, indices, limit):
    terms = list(dict.fromkeys(list(tokens(query))[:40]))
    if not terms:
        return []
    match = " OR ".join('"' + term + '"' for term in terms)
    results = []
    for i, in db.execute("select rowid from lexical where lexical match ? order by rank", (match,)):
        if i in indices:
            results.append(indices[i])
            if len(results) == limit:
                break
    return results


def search(r, queries, k, before, kinds, engine):
    if engine != "bm25":
        # Phase out the compatibility encoder before loading the two MPS models.
        if getattr(r, "_MODEL", None) is not None:
            import torch
            r._MODEL = None
            torch.mps.empty_cache()
    with closing(connect()) as db:
        db.execute("begin")
        total = db.execute("select count(*) from passages").fetchone()[0]
        if not total:
            raise ValueError("no published 4B index")
        indices, rows = {}, []
        matrix = np.empty((total, 2560), dtype=np.float32) if engine != "bm25" else None
        sql = ("select id,doc,null from passages order by id" if matrix is None else
               "select id,doc,v from passages join vectors on k=key order by id")
        count = 0
        for i, doc, vector in db.execute(sql):
            count += 1
            row = json.loads(doc)
            if not allowed(row, before, kinds):
                continue
            indices[i] = len(rows)
            if matrix is not None:
                matrix[len(rows)] = np.frombuffer(vector, dtype=np.float16)
            rows.append(row)
        if count != total:
            raise ValueError("incomplete 4B index")
        lex = [keyword(db, q, indices, max(200, k)) if engine in ("bm25", "hybrid") else [] for q in queries]
    results = []
    for query, lexical in zip(queries, lex):
        if not rows:
            hits = []
        elif matrix is None:
            hits = [dict(rows[i], score=1/(j+1)) for j, i in enumerate(lexical[:k])]
        else:
            q = encode([f"Instruct: {r.QUERY_TASK}\nQuery: {query}"])[0]
            scores = np.einsum("ij,j->i", matrix[:len(rows)], q, optimize=False)
            if not np.isfinite(scores).all():
                raise ValueError("non-finite 4B scores")
            size = max(24, k)
            dense = np.argsort(-scores, kind="stable")[:max(300, size)].tolist()
            pool = fusion(dense, lexical, rows, size) if engine == "hybrid" else dense[:size]
            values = rerank(query, [rows[i]["text"] for i in pool])
            order = sorted(range(len(pool)), key=lambda j: -values[j])
            ranks = {j: pos for pos, j in enumerate(order)}
            cost = [.75 * ranks[j] + .25 * j for j in range(len(pool))]
            hits = [dict(rows[pool[j]], score=1/(1+cost[j]), cosine=float(scores[pool[j]]),
                         rerank=values[j]) for j in sorted(range(len(pool)), key=cost.__getitem__)[:k]]
        results.append(dict(query=query, hits=hits, engine=engine))
    return results
