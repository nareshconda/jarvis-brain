#!/usr/bin/env python3
"""Convert chat exports into one Markdown file per conversation.

Sources: Claude (conversations.json), Gemini (Takeout "My Activity.html"),
Jarvis (jarvis.db copy), ChatGPT (conversations*.json). Standard library only.

    python3 brain_import.py --claude ~/brain-exports/claude/parts/conversations-000/conversations.json \
        --gemini "~/brain-exports/gemini/unpacked/Takeout/My Activity/Gemini Apps/My Activity.html" \
        --jarvis ~/brain-exports/jarvis/jarvis-export.db \
        --chatgpt ~/brain-exports/chatgpt

Output: ~/mac-brain/archive/<source>/YYYY/MM/<date>-<title>-<id>.md (change with BRAIN_ARCHIVE).
Re-running is safe: unchanged conversations are skipped, changed ones rewritten,
and any classification fields already added are kept.
"""
import argparse
import glob
import html
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from common import ARCHIVE, CLASSIFY_KEYS, read_md, slug, write_md

ROLE_LABEL = {"user": "You", "assistant": "Assistant"}


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else ""


def save(source, conv_id, title, turns, extra=None, stats=None):
    """turns: [(role, datetime, text)] in time order."""
    turns = [(r, t, (x or "").replace("\r\n", "\n").replace("\r", "\n").strip())   # \r never survives a read-back
             for r, t, x in turns if r in ROLE_LABEL and (x or "").strip()]
    if not turns:
        stats["empty"] += 1
        return
    start = min((t for _, t, _ in turns if t), default=None)
    end = max((t for _, t, _ in turns if t), default=None)
    day = start or datetime(1970, 1, 1, tzinfo=timezone.utc)
    path = ARCHIVE / source / day.strftime("%Y") / day.strftime("%m") / \
        f"{day.strftime('%Y-%m-%d')}-{slug(title, 40)}-{slug(str(conv_id), 12)[-8:]}.md"
    meta = {"source": source, "conversation_id": str(conv_id), "title": title or "Untitled",
            "created": iso(start), "updated": iso(end),
            "user_messages": sum(1 for r, _, _ in turns if r == "user"),
            "messages": len(turns)}
    meta.update(extra or {})
    body = f"# {title or 'Untitled'}\n\n" + "\n\n".join(
        f"## {iso(t) or 'unknown time'} · {ROLE_LABEL[r]}\n\n{x}" for r, t, x in turns) + "\n"
    suffix = slug(str(conv_id), 12)[-8:]
    moved = [q for q in (ARCHIVE / source).glob(f"*/*/*-{suffix}.md")
             if q != path and read_md(q)[0].get("conversation_id") == str(conv_id)]
    if moved and not path.exists():       # same chat under an old file name (date or title changed)
        path.parent.mkdir(parents=True, exist_ok=True)
        moved[0].rename(path)
        moved = moved[1:]
    for q in moved:
        q.unlink()
    if path.exists():
        old_meta, old_body = read_md(path)
        if old_body == body:
            stats["unchanged"] += 1
            return
        for k in CLASSIFY_KEYS:          # keep classification; it may be stale, so flag it
            if k in old_meta:
                meta[k] = old_meta[k]
        if "classified" in meta:
            meta["classified"] = "stale"
        stats["updated"] += 1
    else:
        stats["new"] += 1
    write_md(path, meta, body)


def parse_dt(value):
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


# ----------------------------------------------------------------------------- Claude
def claude_text(msg):
    text = msg.get("text") or ""
    if not text.strip():
        parts = []
        for c in msg.get("content") or []:
            if isinstance(c, dict) and c.get("type") == "text" and c.get("text"):
                parts.append(c["text"])
        text = "\n\n".join(parts)
    names = [a.get("file_name") for a in (msg.get("attachments") or []) + (msg.get("files") or [])
             if isinstance(a, dict) and a.get("file_name")]
    if names:
        text += "\n\n[attachments: " + ", ".join(names) + "]"
    return text


def import_claude(path, stats):
    for conv in json.load(open(path, encoding="utf-8")):
        turns = [("user" if m.get("sender") == "human" else "assistant" if m.get("sender") == "assistant" else "",
                  parse_dt(m.get("created_at")), claude_text(m)) for m in conv.get("chat_messages") or []]
        extra = {"source_summary": conv["summary"]} if conv.get("summary") else {}
        save("claude", conv.get("uuid"), conv.get("name") or "Untitled", turns, extra, stats)


# ----------------------------------------------------------------------------- Gemini
GEM_ENTRY = re.compile(r'<div class="outer-cell')
GEM_CELL = re.compile(r'<div class="content-cell mdl-cell mdl-cell--6-col mdl-typography--body-1">(.*?)'
                      r'</div><div class="content-cell mdl-cell mdl-cell--6-col mdl-typography--body-1 '
                      r'mdl-typography--text-right">', re.S)
GEM_SPLIT = re.compile(r'^(.*?)<br>\s*(\d{1,2} \w{3,9} \d{4}, \d{1,2}:\d{2}:\d{2}(?: [A-Z]{2,5}(?:[+-]\d{1,2})?)?)\s*<br>(.*)$', re.S)
GEM_LINK = re.compile(r'https://gemini\.google\.com/app/([0-9a-zA-Z_-]+)')
TZ = {"GMT": 0, "UTC": 0, "BST": 1, "CET": 1, "CEST": 2, "IST": 5.5, "EST": -5, "EDT": -4, "PST": -8, "PDT": -7}


def gem_time(s):
    s = re.sub(r"\bSept\b", "Sep", s.replace("\u202f", " ").replace("\xa0", " "))
    parts = s.rsplit(" ", 1)
    stamp, zone = (parts[0], parts[1]) if len(parts) == 2 and parts[1].isalpha() else (s, "UTC")
    for fmt in ("%d %b %Y, %H:%M:%S", "%d %B %Y, %H:%M:%S"):
        try:
            dt = datetime.strptime(stamp, fmt)
            return dt.replace(tzinfo=timezone(timedelta(hours=TZ.get(zone, 0))))
        except ValueError:
            continue
    return None


def html_to_md(h):
    """Small HTML-to-Markdown for Gemini replies: keeps paragraphs, lists, headings, code."""
    h = re.sub(r"<pre><code[^>]*>(.*?)</code></pre>", lambda m: "\n```\n" + m.group(1) + "\n```\n", h, flags=re.S)
    h = re.sub(r"<h(\d)[^>]*>", lambda m: "\n" + "#" * min(6, int(m.group(1)) + 1) + " ", h)
    h = re.sub(r"</h\d>", "\n", h)
    h = re.sub(r"<li[^>]*>", "\n- ", h)
    h = re.sub(r"</t[dh]>", " | ", h)
    h = re.sub(r"</tr>", "\n", h)
    h = re.sub(r"<(br|/p|/ul|/ol|/table|hr)[^>]*>", "\n", h)
    h = re.sub(r"</?(strong|b)>", "**", h)
    h = re.sub(r"</?(em|i)>", "*", h)
    h = re.sub(r"</?code>", "`", h)
    h = re.sub(r"<[^>]+>", "", h)
    h = html.unescape(h).replace("\xa0", " ")
    return re.sub(r"\n{3,}", "\n\n", h).strip()


def import_gemini(path, stats):
    h = open(path, encoding="utf-8").read()
    starts = [m.start() for m in GEM_ENTRY.finditer(h)] + [len(h)]
    convs, skipped = {}, 0
    for a, b in zip(starts, starts[1:]):
        entry = h[a:b]
        cell = GEM_CELL.search(entry)
        m = GEM_SPLIT.match(cell.group(1)) if cell else None
        if not m:
            skipped += 1
            continue
        head = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).replace("\xa0", " ").strip()
        if not head.startswith("Prompted"):
            skipped += 1            # Cleared / Branched / Created ... are events, not questions
            continue
        prompt = head[len("Prompted"):].strip()
        when = gem_time(m.group(2))
        reply = html_to_md(m.group(3))
        link = GEM_LINK.search(entry)
        key = link.group(1) if link else None
        convs.setdefault(key, []).append((when, prompt, reply))
    stats["gemini_skipped_events"] = skipped
    # Entries without a conversation link: group by gaps of over 30 minutes
    loose = sorted(convs.pop(None, []), key=lambda x: x[0] or datetime.min.replace(tzinfo=timezone.utc))
    groups, cur = [], []
    for e in loose:
        if cur and e[0] and cur[-1][0] and e[0] - cur[-1][0] > timedelta(minutes=30):
            groups.append(cur); cur = []
        cur.append(e)
    if cur:
        groups.append(cur)
    for g in groups:
        convs["session-" + (g[0][0].strftime("%Y%m%d%H%M") if g[0][0] else "unknown")] = g
    for key, entries in convs.items():
        entries.sort(key=lambda x: x[0] or datetime.min.replace(tzinfo=timezone.utc))
        turns = []
        for when, prompt, reply in entries:
            turns.append(("user", when, prompt))
            turns.append(("assistant", when, reply))
        title = (entries[0][1].strip().splitlines() or ["Untitled"])[0][:80]
        extra = {"url": f"https://gemini.google.com/app/{key}"} if not key.startswith("session-") else {}
        save("gemini", key, title, turns, extra, stats)


# ----------------------------------------------------------------------------- Jarvis
def import_jarvis(path, stats):
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    for chat in db.execute("SELECT * FROM chats ORDER BY created_at"):
        rows = db.execute("SELECT role, content, created_at FROM messages WHERE chat_id=? ORDER BY id",
                          (chat["id"],)).fetchall()
        turns = [(r["role"], parse_dt(r["created_at"]), r["content"]) for r in rows]
        save("jarvis", chat["id"], chat["title"] or "Untitled", turns, {}, stats)
    db.close()


# ----------------------------------------------------------------------------- OpenCode
def _ms(v):
    return parse_dt(int(v) / 1000) if v not in (None, "", "None") else None


def import_opencode(path, stats):
    """OpenCode's opencode.db (session_v2 / session_message / session_part). Skips throwaway /tmp sessions."""
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    sessions = db.execute("SELECT id, title, directory FROM session_v2 WHERE parent_id IS NULL "
                          "AND COALESCE(directory, '') NOT LIKE '/tmp/%' ORDER BY time_created").fetchall()
    for ses in sessions:
        turns = []
        for m in db.execute("SELECT id, type, time_created, data FROM session_message WHERE session_id=? "
                            "ORDER BY seq", (ses["id"],)):
            try:
                data = json.loads(m["data"] or "{}")
            except ValueError:
                data = {}
            role = "user" if m["type"] == "user" else "assistant" if m["type"] == "assistant" else None
            text = data.get("text") if isinstance(data.get("text"), str) else ""
            if not text:
                parts = []
                for part in db.execute("SELECT data FROM session_part WHERE message_id=? AND type='text' ORDER BY ordinal",
                                       (m["id"],)):
                    try:
                        parts.append(json.loads(part["data"]).get("text", ""))
                    except ValueError:
                        pass
                text = "\n\n".join(x for x in parts if x)
            if role:
                turns.append((role, _ms(m["time_created"]), text))
        save("opencode", ses["id"], ses["title"] or "Untitled", turns, {"directory": ses["directory"] or ""}, stats)
    db.close()


# ----------------------------------------------------------------------------- Antigravity
def _split_offsets(body, offsets):
    """Split text at the byte offsets Antigravity stores for each step; fall back to the whole text."""
    body = body or ""
    raw = body.encode("utf-8")
    offs = sorted({int(x) for x in re.findall(r"\d+", str(offsets or "")) if int(x) <= len(raw)})
    if not offs:
        return [body.strip()] if body.strip() else []
    if offs[0] != 0:
        offs = [0] + offs
    pieces = [raw[a:b] for a, b in zip(offs, offs[1:] + [len(raw)])]
    return [p.decode("utf-8", "replace").strip() for p in pieces if p.strip()]


def import_antigravity(path, stats):
    """Antigravity's conversation_summaries.db: titles plus the plain text kept in its search index."""
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    for conv in db.execute("SELECT conversation_id, title, last_modified_time, last_user_input_time, workspace_uris "
                           "FROM conversation_summaries ORDER BY last_modified_time"):
        try:
            chunks = db.execute("SELECT chunk_index, user_body, agent_body, user_step_byte_offsets, agent_step_byte_offsets "
                                "FROM conversations_fts WHERE conversation_id=?", (conv["conversation_id"],)).fetchall()
        except sqlite3.Error:
            chunks = db.execute("SELECT c1 AS chunk_index, c13 AS user_body, c14 AS agent_body, c8 AS user_step_byte_offsets, "
                                "c9 AS agent_step_byte_offsets FROM conversations_fts_content WHERE c0=?",
                                (conv["conversation_id"],)).fetchall()
        when = parse_dt(str(conv["last_user_input_time"] or conv["last_modified_time"] or "")[:26].replace(" ", "T"))
        turns = []
        for ch in sorted(chunks, key=lambda c: int(c["chunk_index"] or -1)):
            users = _split_offsets(ch["user_body"], ch["user_step_byte_offsets"])
            agents = _split_offsets(ch["agent_body"], ch["agent_step_byte_offsets"])
            for i in range(max(len(users), len(agents))):
                if i < len(users):
                    turns.append(("user", when, users[i]))
                if i < len(agents):
                    turns.append(("assistant", when, agents[i]))
        save("antigravity", conv["conversation_id"], conv["title"] or "Untitled", turns,
             {"workspace": conv["workspace_uris"] or ""}, stats)
    db.close()


# ----------------------------------------------------------------------------- Claude Code
def _cc_text(content, role):
    if isinstance(content, str):
        return "" if content.lstrip().startswith("<") else content
    out = []
    for block in content or []:
        if isinstance(block, dict) and block.get("type") == "text":
            t = block.get("text", "")
            if not (role == "user" and t.lstrip().startswith("<")):
                out.append(t)
    return "\n\n".join(out)


def import_claude_code(folder, stats):
    """Claude Code's ~/.claude/projects/<project>/<session>.jsonl files (text only; tool calls skipped)."""
    for f in sorted(Path(folder).expanduser().glob("**/*.jsonl")):
        title, turns, sid = "", [], f.stem
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") == "summary" and e.get("summary"):
                title = title or e["summary"]
                continue
            if e.get("isSidechain") or e.get("isMeta") or e.get("type") not in ("user", "assistant"):
                continue
            msg = e.get("message") or {}
            text = _cc_text(msg.get("content"), e["type"])
            if text.strip():
                sid = e.get("sessionId") or sid
                turns.append((e["type"], parse_dt(e.get("timestamp")), text))
        first = next((x for r, _, x in turns if r == "user"), "")
        save("claude-code", sid, title or " ".join(first.split())[:60] or "Untitled", turns,
             {"project": f.parent.name}, stats)


# ----------------------------------------------------------------------------- ChatGPT
def chatgpt_text(msg):
    content = msg.get("content") or {}
    parts = content.get("parts")
    if parts:
        return "\n\n".join(p for p in parts if isinstance(p, str))
    if content.get("text"):
        return content["text"]
    return ""


def import_chatgpt(folder, stats):
    files = sorted(glob.glob(str(Path(folder) / "**" / "conversations*.json"), recursive=True))
    if not files:
        raise SystemExit(f"No conversations*.json under {folder}")
    for f in files:
        for conv in json.load(open(f, encoding="utf-8")):
            mapping = conv.get("mapping") or {}
            node, chain = conv.get("current_node"), []
            while node and node in mapping:           # walk the branch you ended on, back to the start
                msg = mapping[node].get("message")
                if msg:
                    chain.append(msg)
                node = mapping[node].get("parent")
            turns = []
            for msg in reversed(chain):
                role = (msg.get("author") or {}).get("role")
                if role not in ("user", "assistant"):
                    continue
                if (msg.get("metadata") or {}).get("is_visually_hidden_from_conversation"):
                    continue
                turns.append((role, parse_dt(msg.get("create_time")), chatgpt_text(msg)))
            save("chatgpt", conv.get("conversation_id") or conv.get("id"), conv.get("title") or "Untitled",
                 turns, {}, stats)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--claude", help="Claude conversations.json")
    ap.add_argument("--gemini", help='Gemini Takeout "My Activity.html"')
    ap.add_argument("--jarvis", help="copy of jarvis.db")
    ap.add_argument("--chatgpt", help="folder containing ChatGPT conversations*.json")
    ap.add_argument("--opencode", help="copy of OpenCode's opencode.db")
    ap.add_argument("--antigravity", help="copy of Antigravity's conversation_summaries.db")
    ap.add_argument("--claude-code", action="append", default=[], help="a Claude Code projects folder (repeatable)")
    args = ap.parse_args()
    jobs = [(n, f, p) for n, f, p in (("claude", import_claude, args.claude), ("gemini", import_gemini, args.gemini),
                                      ("jarvis", import_jarvis, args.jarvis), ("chatgpt", import_chatgpt, args.chatgpt),
                                      ("opencode", import_opencode, args.opencode),
                                      ("antigravity", import_antigravity, args.antigravity)) if p]
    jobs += [("claude-code", import_claude_code, p) for p in args.claude_code if Path(p).expanduser().exists()]
    if not jobs:
        ap.error("give at least one source")
    for name, fn, p in jobs:
        stats = {"new": 0, "updated": 0, "unchanged": 0, "empty": 0}
        fn(str(Path(p).expanduser()), stats)
        print(f"{name}: " + ", ".join(f"{k} {v}" for k, v in stats.items()))
    print(f"Archive: {ARCHIVE}")


if __name__ == "__main__":
    main()
