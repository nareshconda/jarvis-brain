"""Jarvis HUD support for the Mac Brain service: the memory graph, live events, and voice envelopes.

- build_graph(vault): nodes for me.md, projects, topics, chats and notes; links from [[wikilinks]]
  and from the archive/ and sources/ paths that pages cite.
- Broker: fan-out of live events to every open HUD (Server-Sent Events).
- envelope(url): fetches Jarvis's reply audio and measures its loudness every 40 ms, so the HUD can
  pulse in step with the real voice.
"""
import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import wave
from array import array
from pathlib import Path

WIKILINK = re.compile(r"\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]")
CHAT_REF = re.compile(r"archive/(?:claude-code|claude|gemini|chatgpt|jarvis|opencode|antigravity)/\d{4}/\d{2}/[^\s)\"'\]\[,`|]+?\.md")
NOTE_REF = re.compile(r"sources/nextcloud-notes/[^\n)\"'\]\[`|]+?\.md")


def _title(path, text):
    m = re.search(r"^title:\s*\"?(.+?)\"?\s*$", text[:600], re.M)
    if m:
        return m.group(1).strip()
    m = re.search(r"^#\s+(.+)$", text, re.M)
    return m.group(1).strip() if m else path.stem


def _tags(text):
    m = re.search(r"^tags:\s*(.+)$", text[:600], re.M)
    return m.group(1).lower() if m else ""


class GraphCache:
    def __init__(self, vault, ttl=120):
        self.vault, self.ttl, self.t, self.data = Path(vault), ttl, 0, None
        self.lock = threading.Lock()

    def get(self):
        with self.lock:
            if self.data is None or time.time() - self.t > self.ttl:
                self.data = build_graph(self.vault)
                self.t = time.time()
            return self.data


def build_graph(vault):
    vault = Path(vault)
    nodes, links = {}, set()

    def add(nid, label, kind):
        nodes.setdefault(nid, {"id": nid, "label": label[:80], "kind": kind})

    pages = []
    me = vault / "me.md"
    if me.exists():
        pages.append((me, "me"))
    for folder, kind in (("entities", "project"), ("concepts", "topic"), ("comparisons", "topic"), ("queries", "topic")):
        for p in sorted((vault / folder).glob("*.md")):
            pages.append((p, kind))
    by_stem = {}
    for p, kind in pages:
        text = p.read_text(encoding="utf-8", errors="replace")
        tags = _tags(text)
        if kind == "project" and "person" in tags:
            kind = "person"
        if kind == "project" and "project" not in tags and "person" not in tags:
            kind = "topic"
        if p.stem == "writing-style":
            kind = "style"
        nid = str(p.relative_to(vault))[:-3]
        add(nid, _title(p, text), kind)
        by_stem[p.stem.lower()] = nid
        nodes[nid]["_text"] = text
    for nid, n in list(nodes.items()):
        text = n.pop("_text", "")
        for target in WIKILINK.findall(text):
            t = by_stem.get(target.strip().lower().replace(" ", "-")) or by_stem.get(target.strip().lower())
            if t and t != nid:
                links.add(tuple(sorted((nid, t))))
        for ref in set(CHAT_REF.findall(text)):
            if (vault / ref).exists():
                cid = ref[:-3]
                add(cid, Path(ref).stem.split("-", 3)[-1].replace("-", " ")[:60], "chat")
                links.add((nid, cid))
        for ref in set(NOTE_REF.findall(text)):
            if (vault / ref).exists():
                cid = ref[:-3]
                add(cid, Path(ref).stem[:60], "note")
                links.add((nid, cid))
    # every chat and note is a node; ones no page cites yet hang off a hub for their source,
    # so they form regions of the brain instead of drifting loose
    cited = {b for _, b in links} | {a for a, _ in links}
    NAMES = {"claude": "Claude", "claude-code": "Claude Code", "gemini": "Gemini", "chatgpt": "ChatGPT",
             "jarvis": "Jarvis chats", "opencode": "OpenCode", "antigravity": "Antigravity"}

    def hang(cid, label, kind, hub, hub_label):
        add(cid, label, kind)
        if cid not in cited:
            add(hub, hub_label, "hub")
            links.add((hub, cid))

    for p in (vault / "archive").glob("*/*/*/*.md"):
        src = p.relative_to(vault).parts[1]
        hang(str(p.relative_to(vault))[:-3], p.stem.split("-", 3)[-1].replace("-", " ")[:60], "chat",
             "hub/" + src, NAMES.get(src, src.title()))
    notes_root = vault / "sources" / "nextcloud-notes"
    if notes_root.exists():
        for p in notes_root.rglob("*.md"):
            hang(str(p.relative_to(vault))[:-3], p.stem[:60], "note", "hub/notes", "Notes")
    if "me" in nodes:                               # anchor projects to the core so the brain has a centre
        for nid, n in nodes.items():
            if n["kind"] in ("project", "style", "hub"):
                links.add(tuple(sorted(("me", nid))))
    if "me" in nodes:                               # every separate group of pages hangs off the core too
        parent = {nid: nid for nid in nodes}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for a_, b_ in links:
            parent[find(a_)] = find(b_)
        groups = {}
        for nid in nodes:
            groups.setdefault(find(nid), []).append(nid)
        core = find("me")
        for root, members in groups.items():
            if root == core:
                continue
            count = {}
            for a_, b_ in links:
                if a_ in members:
                    count[a_] = count.get(a_, 0) + 1
                    count[b_] = count.get(b_, 0) + 1
            best = max(members, key=lambda m: (nodes[m]["kind"] not in ("chat", "note"), count.get(m, 0)))
            links.add(tuple(sorted(("me", best))))
    deg = {}
    for a, b in links:
        deg[a] = deg.get(a, 0) + 1
        deg[b] = deg.get(b, 0) + 1
    for nid, n in nodes.items():
        n["deg"] = deg.get(nid, 0)
    return {"nodes": list(nodes.values()), "links": [{"source": a, "target": b} for a, b in sorted(links)],
            "built": time.strftime("%Y-%m-%dT%H:%M:%S")}


class Broker:
    """Every open HUD gets its own queue; publish() fans an event out to all of them."""

    def __init__(self):
        self.clients, self.lock = set(), threading.Lock()

    def subscribe(self):
        q = queue.Queue(maxsize=200)
        with self.lock:
            self.clients.add(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            self.clients.discard(q)

    def publish(self, event):
        event = dict(event, t=time.time())
        with self.lock:
            dead = []
            for q in self.clients:
                try:
                    q.put_nowait(event)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self.clients.discard(q)


def _decode_to_wav(src, dst):
    """mp3/m4a/wav -> 8 kHz mono 16-bit WAV, using macOS afconvert or ffmpeg."""
    if shutil.which("afconvert"):
        cmd = ["afconvert", "-f", "WAVE", "-d", "LEI16@8000", "-c", "1", src, dst]
    elif shutil.which("ffmpeg"):
        cmd = ["ffmpeg", "-loglevel", "error", "-y", "-i", src, "-ac", "1", "-ar", "8000", "-sample_fmt", "s16", dst]
    else:
        raise RuntimeError("needs afconvert (macOS) or ffmpeg to read the audio")
    subprocess.run(cmd, check=True, timeout=30, capture_output=True)


def envelope_bytes(data, step=0.04):
    """Loudness per step for audio the Shortcut sent us directly (mp3, m4a or wav bytes)."""
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "in.audio")
        with open(src, "wb") as f:
            f.write(data)
        return _measure(src, tmp, step)


def _measure(src, tmp, step):
    dst = os.path.join(tmp, "out.wav")
    _decode_to_wav(src, dst)
    with wave.open(dst, "rb") as w:
        rate, frames = w.getframerate(), w.readframes(w.getnframes())
    return _env_from_pcm(frames, rate, step)


def envelope(url, allowed_hosts, step=0.04):
    """Download Jarvis's reply audio and return (loudness per step, seconds per step, duration)."""
    host = urllib.parse.urlparse(url).hostname or ""
    if urllib.parse.urlparse(url).scheme not in ("http", "https") or host not in allowed_hosts:
        raise ValueError(f"audio host not allowed: {host or url[:40]}")
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "in.audio")
        req = urllib.request.Request(url, headers={"User-Agent": "mac-brain-hud"})
        with urllib.request.urlopen(req, timeout=20) as r, open(src, "wb") as f:
            shutil.copyfileobj(r, f, length=1 << 16)
        return _measure(src, tmp, step)


def _env_from_pcm(frames, rate, step):
    samples = array("h", frames)
    hop = max(1, int(rate * step))
    env = []
    for i in range(0, len(samples), hop):
        chunk = samples[i:i + hop]
        if chunk:
            env.append((sum(s * s for s in chunk) / len(chunk)) ** 0.5)
    peak = max(env) if env else 1.0
    env = [round(min(1.0, (e / peak) ** 0.8), 3) for e in env] if peak > 0 else env
    return env, step, round(len(samples) / rate, 2)


def node_ids_for(kind, items):
    """Map brain-service results to graph node ids, so the HUD can light them up."""
    out = []
    for it in items or []:
        if kind == "recall" and it.get("file"):
            out.append("archive/" + it["file"][:-3] if it["file"].endswith(".md") else "archive/" + it["file"])
        elif kind == "notes" and it.get("note"):
            out.append("sources/nextcloud-notes/" + it["note"])
        elif kind == "pages" and it.get("name"):
            out.append(it["name"])
    return out
