#!/usr/bin/env python3
"""Label each archived conversation with a summary, topics and an outcome.

Runs Qwen on the Light PC (brain-qwen:64k) one conversation at a time and writes
the result into the file's frontmatter. Safe to stop and restart: finished files
are skipped. Run it with ~/bin/brain-deep-prep.sh before and the restore script after.

    python3 brain_classify.py                  # everything not yet classified
    python3 brain_classify.py --limit 20       # a small test batch
    python3 brain_classify.py --source gemini --hours 6
Outcomes: answered, dropped, ongoing, superseded, chit-chat.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone

from common import ARCHIVE, read_md, write_md

URL = os.environ.get("CLASSIFY_URL", "http://127.0.0.1:11434").rstrip("/")
MODEL = os.environ.get("CLASSIFY_MODEL", "brain-qwen:64k")
HEAD, TAIL = 16000, 6000          # characters of the conversation sent to the model
OUTCOMES = {"answered", "dropped", "ongoing", "superseded", "chit-chat"}

PROMPT = """You label one past conversation between the owner and an AI assistant, for their private archive.
Return only JSON with these keys:
"summary": one or two plain sentences on what the owner wanted and what came of it.
"topics": 1-5 short lowercase topic tags (for example "k3s", "resume", "home assistant").
"projects": names of the owner's own projects involved (for example "Jarvis", "secscan"), or [].
"outcome": one of answered (they got a usable answer or finished), dropped (they asked or started
something and the conversation ended without it being resolved or followed up), ongoing (work
clearly continuing elsewhere), superseded (replaced by a later approach within the conversation),
chit-chat (no real question).
"open_questions": up to 3 things they asked that were left unresolved, or [].
Never include passwords, tokens, keys, IP addresses, account numbers or health details."""


def classify(text):
    body = text if len(text) <= HEAD + TAIL else text[:HEAD] + "\n\n[... middle omitted ...]\n\n" + text[-TAIL:]
    payload = {"model": MODEL, "stream": False, "format": "json", "keep_alive": "30m",
               "options": {"temperature": 0.1, "num_ctx": 65536},
               "messages": [{"role": "system", "content": PROMPT}, {"role": "user", "content": body}]}
    req = urllib.request.Request(f"{URL}/api/chat", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as r:
        content = json.load(r)["message"]["content"]
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.S)
    data = json.loads(content[content.find("{"):content.rfind("}") + 1])
    outcome = str(data.get("outcome", "")).lower().strip()
    return {"ai_summary": str(data.get("summary", ""))[:500],
            "topics": [str(t).lower()[:40] for t in (data.get("topics") or [])][:5],
            "projects": [str(p)[:40] for p in (data.get("projects") or [])][:5],
            "outcome": outcome if outcome in OUTCOMES else "unclear",
            "open_questions": [str(q)[:200] for q in (data.get("open_questions") or [])][:3]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=0, help="stop after this many")
    ap.add_argument("--hours", type=float, default=0, help="stop after this long")
    ap.add_argument("--source", help="only claude, gemini, jarvis or chatgpt")
    ap.add_argument("--redo-stale", action="store_true", help="also redo conversations that changed since labelling")
    args = ap.parse_args()
    files = sorted(ARCHIVE.glob(f"{args.source or '*'}/*/*/*.md"))
    todo = []
    for f in files:
        meta, _ = read_md(f)
        c = meta.get("classified")
        if not c or (args.redo_stale and c == "stale"):
            todo.append(f)
    print(f"{len(todo)} of {len(files)} conversations to label with {MODEL} at {URL}", flush=True)
    deadline = time.time() + args.hours * 3600 if args.hours else None
    done = failed = 0
    t0 = time.time()
    for f in todo:
        if (args.limit and done >= args.limit) or (deadline and time.time() > deadline):
            break
        meta, body = read_md(f)
        try:
            meta.update(classify(body))
            meta["classified"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            write_md(f, meta, body)
            done += 1
        except Exception as e:                    # keep going; it's retried next run
            failed += 1
            print(f"  ! {f.name}: {e}", flush=True)
            if failed > 10 and done == 0:
                sys.exit("Too many failures before any success; is the Light PC up with the model loaded?")
        if done and done % 10 == 0:
            per = (time.time() - t0) / done
            print(f"  {done} labelled · {per:.0f}s each · about {per * (len(todo) - done) / 3600:.1f} h left", flush=True)
    print(f"Labelled {done}, failed {failed}. Run brain_index.py to refresh the outcomes in search.")


if __name__ == "__main__":
    main()
