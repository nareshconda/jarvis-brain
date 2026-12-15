#!/usr/bin/env python3
"""Build or update the search index for the chat archive.

Each of your questions plus the reply after it becomes one searchable chunk.
Keyword search: SQLite FTS5 (BM25). Meaning search: nomic-embed-text through Ollama.
Only new or changed chunks are embedded, so nightly runs take seconds.

    python3 brain_index.py              # update
    python3 brain_index.py --rebuild    # start the index from scratch
"""
import argparse
import hashlib
import json
import sqlite3
import sys
import time
import urllib.request
from array import array

from common import ARCHIVE, DB_PATH, EMBED_MODEL, OLLAMA_URL, read_md, split_turns

Q_CHARS = 2000      # question text kept per chunk
A_CHARS = 1500      # reply text kept per chunk
BATCH = 32


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS chunks (
        id INTEGER PRIMARY KEY, file TEXT, source TEXT, conv_id TEXT, title TEXT,
        asked TEXT, question TEXT, answer TEXT, hash TEXT UNIQUE, vec BLOB);
    CREATE INDEX IF NOT EXISTS idx_chunks_file ON chunks(file);
    CREATE TABLE IF NOT EXISTS convs (
        file TEXT PRIMARY KEY, source TEXT, conv_id TEXT, title TEXT, created TEXT, updated TEXT,
        outcome TEXT, ai_summary TEXT, topics TEXT, url TEXT, mtime REAL);
    CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
        title, question, answer, content='chunks', content_rowid='id', tokenize='porter unicode61');
    """)
    return db


def embed(texts):
    req = urllib.request.Request(f"{OLLAMA_URL}/api/embed",
                                 data=json.dumps({"model": EMBED_MODEL, "input": texts, "keep_alive": "10m"}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        vecs = json.load(r)["embeddings"]
    out = []
    for v in vecs:
        n = sum(x * x for x in v) ** 0.5 or 1.0
        out.append(array("f", (x / n for x in v)).tobytes())     # stored unit-length
    return out


def chunks_for(body):
    turns = split_turns(body)
    out = []
    for i, (role, when, text) in enumerate(turns):
        if role != "user":
            continue
        answer = turns[i + 1][2] if i + 1 < len(turns) and turns[i + 1][0] == "assistant" else ""
        out.append((when, text[:Q_CHARS], answer[:A_CHARS]))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rebuild", action="store_true")
    args = ap.parse_args()
    if args.rebuild and DB_PATH.exists():
        DB_PATH.unlink()
    db = connect()
    files = sorted(ARCHIVE.glob("*/*/*/*.md"))
    seen_files, changed = set(), 0
    for f in files:
        rel = str(f.relative_to(ARCHIVE))
        seen_files.add(rel)
        mtime = f.stat().st_mtime
        row = db.execute("SELECT mtime FROM convs WHERE file=?", (rel,)).fetchone()
        if row and row[0] == mtime:
            continue
        meta, body = read_md(f)
        db.execute("INSERT OR REPLACE INTO convs VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
            rel, meta.get("source"), meta.get("conversation_id"), meta.get("title"),
            meta.get("created"), meta.get("updated"), meta.get("outcome"), meta.get("ai_summary"),
            json.dumps(meta.get("topics") or []), meta.get("url"), mtime))
        wanted = set()
        for when, q, a in chunks_for(body):
            h = hashlib.sha1(f"{rel}|{when}|{q}|{a}".encode()).hexdigest()
            wanted.add(h)
            if not db.execute("SELECT 1 FROM chunks WHERE hash=?", (h,)).fetchone():
                cur = db.execute("INSERT INTO chunks(file,source,conv_id,title,asked,question,answer,hash) "
                                 "VALUES (?,?,?,?,?,?,?,?)", (rel, meta.get("source"), meta.get("conversation_id"),
                                                               meta.get("title"), when, q, a, h))
                db.execute("INSERT INTO chunks_fts(rowid,title,question,answer) VALUES (?,?,?,?)",
                           (cur.lastrowid, meta.get("title"), q, a))
        for cid, h, t, q, a in db.execute("SELECT id,hash,title,question,answer FROM chunks WHERE file=?", (rel,)).fetchall():
            if h not in wanted:      # conversation changed: drop chunks that no longer exist
                db.execute("INSERT INTO chunks_fts(chunks_fts,rowid,title,question,answer) VALUES('delete',?,?,?,?)",
                           (cid, t, q, a))
                db.execute("DELETE FROM chunks WHERE id=?", (cid,))
        changed += 1
    for (rel,) in db.execute("SELECT file FROM convs").fetchall():
        if rel not in seen_files:
            for cid, t, q, a in db.execute("SELECT id,title,question,answer FROM chunks WHERE file=?", (rel,)).fetchall():
                db.execute("INSERT INTO chunks_fts(chunks_fts,rowid,title,question,answer) VALUES('delete',?,?,?,?)",
                           (cid, t, q, a))
            db.execute("DELETE FROM chunks WHERE file=?", (rel,))
            db.execute("DELETE FROM convs WHERE file=?", (rel,))
    db.commit()
    todo = db.execute("SELECT id, title, question FROM chunks WHERE vec IS NULL").fetchall()
    print(f"{len(files)} conversations ({changed} new or changed); embedding {len(todo)} chunks with {EMBED_MODEL}")
    t0 = time.time()
    for i in range(0, len(todo), BATCH):
        batch = todo[i:i + BATCH]
        vecs = embed([f"search_document: {t or ''}\n{q}" for _, t, q in batch])
        db.executemany("UPDATE chunks SET vec=? WHERE id=?", [(v, cid) for v, (cid, _, _) in zip(vecs, batch)])
        db.commit()
        done = i + len(batch)
        if done % (BATCH * 10) == 0 or done == len(todo):
            rate = done / max(time.time() - t0, 0.01)
            print(f"  {done}/{len(todo)} ({rate:.0f}/s)", flush=True)
    total = db.execute("SELECT count(*) FROM chunks").fetchone()[0]
    print(f"Index: {DB_PATH} · {total} chunks")


if __name__ == "__main__":
    try:
        main()
    except urllib.error.URLError as e:
        sys.exit(f"Can't reach Ollama at {OLLAMA_URL} ({e}). Is it running, and is {EMBED_MODEL} pulled?")
