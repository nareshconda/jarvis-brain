#!/usr/bin/env python3
"""Find past questions similar to a new one.

    python3 brain_recall.py "how do I fix k3s disk pressure"
    python3 brain_recall.py --json "..."          # for scripts and the /ask service

Combines keyword (BM25) and meaning (embedding) search with reciprocal-rank fusion.
Uses numpy when installed (milliseconds); otherwise pure Python (a second or two).
"""
import argparse
import json
import re
import sqlite3
import sys
from array import array
from datetime import datetime, timedelta, timezone

from common import DB_PATH
from brain_index import embed

try:
    import numpy as np
except ImportError:
    np = None

_cache = {}
RECENT_DAYS = 14     # a 'dropped' chat this recent is probably just unfinished


def _outcome(outcome, updated):
    if outcome == "dropped" and updated:
        try:
            when = datetime.strptime(updated, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - when < timedelta(days=RECENT_DAYS):
                return "recent"
        except ValueError:
            pass
    return outcome or "unclassified"


def _vectors(db):
    count = db.execute("SELECT count(*) FROM chunks WHERE vec IS NOT NULL").fetchone()[0]
    if _cache.get("count") != count:
        rows = db.execute("SELECT id, vec FROM chunks WHERE vec IS NOT NULL").fetchall()
        ids = [r[0] for r in rows]
        if np is not None and rows:
            mat = np.frombuffer(b"".join(r[1] for r in rows), dtype=np.float32).reshape(len(rows), -1)
        else:
            mat = [array("f", r[1]) for r in rows]
        _cache.update(count=count, ids=ids, mat=mat)
    return _cache["ids"], _cache["mat"]


def _semantic(db, query, k):
    ids, mat = _vectors(db)
    if not ids:
        return []
    q = array("f", embed([f"search_query: {query}"])[0])
    if np is not None:
        scores = mat @ np.frombuffer(q.tobytes(), dtype=np.float32)
        top = np.argsort(-scores)[:k]
        return [(ids[i], float(scores[i])) for i in top]
    scored = [(cid, sum(a * b for a, b in zip(v, q))) for cid, v in zip(ids, mat)]
    return sorted(scored, key=lambda x: -x[1])[:k]


def _keyword(db, query, k):
    words = [w for w in re.findall(r"[A-Za-z0-9]{3,}", query.lower())]
    if not words:
        return []
    fts = " OR ".join(f'"{w}"' for w in words)
    return db.execute("SELECT rowid, bm25(chunks_fts) FROM chunks_fts WHERE chunks_fts MATCH ? "
                      "ORDER BY bm25(chunks_fts) LIMIT ?", (fts, k)).fetchall()


def recall(query, k=5, min_similarity=0.55):
    """Return up to k past exchanges, most relevant first."""
    db = sqlite3.connect(DB_PATH)
    sem = _semantic(db, query, 40)
    kw = _keyword(db, query, 40)
    best_sim = {cid: s for cid, s in sem}
    fused = {}
    for rank, (cid, _) in enumerate(sem):
        fused[cid] = fused.get(cid, 0) + 1 / (60 + rank)
    for rank, (cid, _) in enumerate(kw):
        fused[cid] = fused.get(cid, 0) + 1 / (60 + rank)
    out, seen_convs = [], set()
    for cid in sorted(fused, key=lambda c: -fused[c]):
        row = db.execute("""SELECT c.file, c.source, c.title, c.asked, c.question, c.answer,
                                   v.outcome, v.ai_summary, v.url, c.conv_id, v.updated
                            FROM chunks c LEFT JOIN convs v ON v.file = c.file WHERE c.id=?""", (cid,)).fetchone()
        if not row or row[9] in seen_convs:
            continue
        sim = best_sim.get(cid)
        if sim is not None and sim < min_similarity and cid not in dict(kw):
            continue
        seen_convs.add(row[9])
        out.append({"file": row[0], "source": row[1], "title": row[2], "asked": row[3],
                    "question": row[4][:400], "answer": (row[5] or "")[:600],
                    "outcome": _outcome(row[6], row[10]), "summary": row[7], "url": row[8],
                    "similarity": round(sim, 3) if sim is not None else None})
        if len(out) >= k:
            break
    db.close()
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("query")
    ap.add_argument("-k", type=int, default=5)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if not DB_PATH.exists():
        sys.exit(f"No index at {DB_PATH}. Run brain_index.py first.")
    hits = recall(args.query, args.k)
    if args.json:
        print(json.dumps(hits, ensure_ascii=False, indent=1))
        return
    if not hits:
        print("Nothing similar in the archive.")
    for h in hits:
        sim = f" · similarity {h['similarity']}" if h["similarity"] is not None else ""
        print(f"\n[{h['asked'][:10]}] {h['source']} · {h['title']} · {h['outcome']}{sim}")
        print(f"  You asked: {h['question'][:200].strip()}")
        print(f"  Answer:    {h['answer'][:200].strip()}")
        print(f"  File:      {h['file']}")


if __name__ == "__main__":
    main()
