#!/usr/bin/env python3
"""Mac Brain /ask service: small, local, read-only.

GET /health                      -> "ok" (no token)
GET /ask?q=...&max_chars=280     -> short answer from the wiki pages (plus a "you asked this before" line)
GET /recall?q=...&k=3            -> JSON list of similar past chats with outcomes
        &source=gemini            -> only chats from that assistant (claude, gemini, chatgpt, jarvis)
        &sort=recent              -> newest first instead of most similar first
GET /status                      -> line 1: active project count, line 2: newest update date
GET /context?q=...               -> JSON: me.md, active projects, and the 2 wiki pages that best match q (no AI)
GET /style                       -> the writing-style page, for drafting messages that sound like them (no AI)
GET /notes?q=...&k=3             -> JSON: their synced notes that best match q, with their text (no AI)

Jarvis HUD (live memory graph, open in any browser or iframe):
GET /hud?token=...               -> the HUD page
GET /graph                       -> JSON graph of the memory (pages, chats, notes, links)
GET /events?token=...            -> live events (Server-Sent Events): listening, recall, speaking, idle
POST /speak  (body = reply audio) -> measures the reply's loudness and tells every HUD to pulse with it
GET /speak?url=<reply audio>     -> same, fetching the audio from Jarvis (only if it needs no sign-in)
GET /event?type=listening|idle   -> lets the wake script report what it's doing
GET /desk/state                  -> desk voice status (proxied from jarvis-voice-ws :8770) for the HUD controls
POST /desk/cmd  (JSON body)      -> {"action": "toggle_mic"|"set_interject"|"desk_mute", ...} relayed to :8770

Token: X-Token header or token= parameter. Settings come from ask.env beside this file.
Never writes to the vault.
"""
import json
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_env(path):
    env = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


CFG = load_env(Path(os.environ.get("ASK_ENV", HERE / "ask.env")))
TOKEN = CFG.get("TOKEN", "")
MODEL = CFG.get("MODEL", "eriktonon/gemma4-uncensored:latest")
OLLAMA_URL = CFG.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
NUM_CTX = int(CFG.get("NUM_CTX", "65536"))          # must match everyone else, or Ollama loads a 2nd copy
VAULT = Path(CFG.get("VAULT", str(Path.home() / "mac-brain")))
PORT = int(CFG.get("PORT", "8787"))
TOOLS = Path(CFG.get("BRAIN_TOOLS", str(VAULT / "tools" / "brain-archive")))
LOG = Path(CFG.get("LOG", str(Path.home() / "Library" / "Logs" / "mac-brain-ask.log")))
RECALL_MIN = float(CFG.get("RECALL_MIN", "0.70"))
WORDS_CAP = 1500

sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(HERE))
import hud                         # noqa: E402  (HUD graph, events and voice envelopes)
GRAPH = hud.GraphCache(VAULT)
BROKER = hud.Broker()
OWNER = CFG.get("OWNER", "the owner")
DESK_URL = CFG.get("DESK_URL", "http://127.0.0.1:8770").rstrip("/")


def desk_call(path, body=None):
    """Proxy to the local jarvis-voice-ws server so the HUD stays same-origin (works over HA ingress / HTTPS)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(DESK_URL + path, data=data, method="POST" if data is not None else "GET",
                                 headers={"Content-Type": "application/json", "X-Remote-Origin": "brain-hud"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return 502, json.dumps({"ok": False, "connected": False, "error": f"voice server unreachable: {e}"}).encode()


SPEAK_HOSTS = {h.strip() for h in CFG.get("SPEAK_HOSTS", "").split(",") if h.strip()}
try:
    import brain_recall            # the archive search from the chat-archive tools
except Exception as e:             # service still answers /ask without it
    brain_recall = None
    print(f"recall unavailable: {e}", file=sys.stderr)
_recall_lock = threading.Lock()

STOP = set("""a an and are as at be by can could did do does for from had has have how i i'm in is it
its me my of on or so that the their them then there these they this to was we were what when where
which who why will with would you your about any some just get got like know want need tell
give show find please last time ever one did done much many""".split())


def log(entry):
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, m.group(2)


def words(text):
    return [w for w in re.findall(r"[a-z0-9][a-z0-9\-]+", text.lower()) if w not in STOP]


def pages():
    out = []
    for folder in ("entities", "concepts"):
        for p in (VAULT / folder).glob("*.md"):
            try:
                text = p.read_text(encoding="utf-8")
            except OSError:
                continue
            meta, body = frontmatter(text)
            out.append({"path": p, "name": f"{folder}/{p.stem}", "meta": meta, "body": body})
    return out


def pick_pages(q, n=2):
    qw = set(words(q))
    ql = q.lower()
    scored = []
    for pg in pages():
        tags = pg["meta"].get("tags", "").lower()
        head = f"{pg['path'].stem} {pg['meta'].get('title', '')} {tags}".lower()
        score = 3 * len(qw & set(words(head))) + len(qw & set(words(pg["body"])))
        if re.search(r"working on|projects?|busy", ql) and "project" in tags and "active" in tags:
            score += 4
        if score:
            scored.append((score, pg))
    scored.sort(key=lambda s: -s[0])
    return [pg for _, pg in scored[:n]]


def trim(text, max_words):
    w = text.split()
    return text if len(w) <= max_words else " ".join(w[:max_words]) + " ..."


def model_loaded():
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/ps", timeout=3) as r:
            return any(m.get("name") == MODEL or m.get("model") == MODEL for m in json.load(r).get("models", []))
    except Exception:
        return False


def first_sentences(text, n=2):
    body = re.sub(r"^#.*$", "", text, flags=re.M)
    sents = re.split(r"(?<=[.!?])\s+", " ".join(body.split()))
    return " ".join(sents[:n])


def recall(q, k):
    if brain_recall is None:
        return []
    with _recall_lock:
        try:
            hits = brain_recall.recall(q, k)
        except Exception as e:
            log({"t": time.time(), "recall_error": str(e)})
            return []
    BROKER.publish({"type": "recall", "query": q[:120], "nodes": hud.node_ids_for("recall", hits),
                    "labels": [h.get("title", "") for h in hits][:5]})
    return hits


def human_date(iso):
    try:
        return time.strftime("%-d %b %Y", time.strptime(iso[:10], "%Y-%m-%d"))
    except (ValueError, TypeError):
        return iso or "an earlier date"


def ask(q, max_chars):
    t0 = time.time()
    me = VAULT / "me.md"
    chosen = pick_pages(q)
    parts, used = [], []
    if me.exists():
        parts.append("### me.md\n" + trim(frontmatter(me.read_text(encoding="utf-8"))[1], 400))
        used.append("me")
    budget = WORDS_CAP - sum(len(p.split()) for p in parts)
    for pg in chosen:
        each = max(150, budget // max(1, len(chosen)))
        parts.append(f"### {pg['name']}\n" + trim(pg["body"], each))
        used.append(pg["name"])

    past = recall(q, 1)
    hint, recall_file = "", ""
    if past and (past[0].get("similarity") or 0) >= RECALL_MIN:
        h = past[0]
        hint = f"You asked this on {human_date(h.get('asked'))} in {h.get('source', '').title()} ({h.get('outcome')}). "
        recall_file = h.get("file", "")

    if not model_loaded():
        lines = [f"{pg['meta'].get('title', pg['name'])}: {first_sentences(pg['body'])}" for pg in chosen]
        answer = hint + "Model busy. Relevant pages: " + (" | ".join(lines) or "none found.")
        by = "pages-only"
    else:
        system = (f"Answer using only the context about {OWNER} below. If it doesn't say, answer "
                  f"'My memory doesn't cover that yet.' At most {max_chars} characters, plain text.\n\n"
                  + "\n\n".join(parts))
        body = {"model": MODEL, "stream": False, "keep_alive": -1,
                "options": {"temperature": 0.2, "num_ctx": NUM_CTX},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": q}]}
        req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            text = json.load(r)["message"]["content"]
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        answer = hint + text
        by = "model"
    log({"t": round(t0), "q": q, "sources": used, "recall": recall_file, "by": by,
         "ms": int((time.time() - t0) * 1000)})
    return answer, used, by, recall_file


def active_projects():
    out = []
    for p in sorted((VAULT / "entities").glob("*.md")):
        meta, _ = frontmatter(p.read_text(encoding="utf-8"))
        tags = meta.get("tags", "").lower()
        if "project" in tags and "active" in tags:
            out.append(meta.get("title", p.stem).strip('"'))
    return out


def context(q, n=2):
    me = VAULT / "me.md"
    me_text = trim(frontmatter(me.read_text(encoding="utf-8"))[1], 400) if me.exists() else ""
    chosen = pick_pages(q, n)
    log({"t": round(time.time()), "context": q, "sources": [pg["name"] for pg in chosen]})
    BROKER.publish({"type": "recall", "query": q[:120], "nodes": ["me"] + [pg["name"] for pg in chosen],
                    "labels": ["me"] + [pg["meta"].get("title", pg["name"]).strip('"') for pg in chosen]})
    return {"me": me_text, "active_projects": active_projects(),
            "pages": [{"name": pg["name"], "title": pg["meta"].get("title", pg["name"]).strip('"'),
                       "excerpt": trim(pg["body"], 350)} for pg in chosen]}


def notes(q, k=3):
    root = VAULT / "sources" / "nextcloud-notes"
    if not root.exists():
        return []
    qw = set(words(q))
    scored = []
    for p in root.rglob("*.md"):
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        name = str(p.relative_to(root))[:-3]
        in_name = qw & set(words(name))
        in_text = qw & set(words(text))
        score = 3 * len(in_name) + len(in_text)
        if score:
            scored.append((score, p.stat().st_mtime, name, text, sorted(in_name | in_text)))
    scored.sort(key=lambda s: (-s[0], -s[1]))
    # score and matched words let callers keep only strong matches when the user didn't ask for notes outright
    out = [{"note": name, "updated": time.strftime("%Y-%m-%d", time.localtime(mt)), "text": trim(text.strip(), 300),
            "score": sc, "matched": m}
           for sc, mt, name, text, m in scored[:k]]
    log({"t": round(time.time()), "notes": q, "hits": [o["note"] for o in out]})
    BROKER.publish({"type": "recall", "query": q[:120], "nodes": hud.node_ids_for("notes", out),
                    "labels": [o["note"] for o in out]})
    return out


def style():
    p = VAULT / "concepts" / "writing-style.md"
    BROKER.publish({"type": "recall", "query": "writing style", "nodes": ["concepts/writing-style"], "labels": ["writing style"]})
    return trim(frontmatter(p.read_text(encoding="utf-8"))[1], 900) if p.exists() else ""


_status_cache = {"t": 0, "v": ""}


def status():
    if time.time() - _status_cache["t"] < 60:
        return _status_cache["v"]
    count, newest = 0, ""
    for p in (VAULT / "entities").glob("*.md"):
        meta, _ = frontmatter(p.read_text(encoding="utf-8"))
        tags = meta.get("tags", "").lower()
        if "project" in tags and "active" in tags:
            count += 1
            newest = max(newest, meta.get("updated", ""))
    _status_cache.update(t=time.time(), v=f"{count}\n{newest}\n")
    return _status_cache["v"]


def _multipart(body, ctype):
    """Parts of a multipart/form-data body (what Shortcuts sends for a Form): {name: (bytes, is_file)}."""
    m = re.search(r'boundary="?([^";]+)"?', ctype)
    parts = {}
    if not m:
        return parts
    for part in body.split(b"--" + m.group(1).encode()):
        head, _, rest = part.partition(b"\r\n\r\n")
        if not rest or b"Content-Disposition" not in head:
            continue
        if rest.endswith(b"\r\n"):
            rest = rest[:-2]
        h = head.decode("utf-8", "replace")
        name = re.search(r'name="([^"]*)"', h)
        parts[name.group(1) if name else f"part{len(parts)}"] = (rest, "filename=" in h)
    return parts


class Handler(BaseHTTPRequestHandler):
    server_version = "MacBrainAsk/1.0"

    def log_message(self, *args):
        pass

    def send(self, code, text, ctype="text/plain; charset=utf-8", headers=None):
        data = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def stream_events(self):
        q = BROKER.subscribe()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        try:
            self.wfile.write(b"retry: 3000\n\n")
            self.wfile.flush()
            while True:
                try:
                    ev = q.get(timeout=15)
                    self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode())
                except Exception:                      # queue.Empty: keep the connection alive
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            BROKER.unsubscribe(q)

    def do_POST(self):
        """POST /speak with the reply audio as the body: the Shortcut sends the file it already downloaded."""
        url = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(url.query)
        token = self.headers.get("X-Token") or (qs.get("token") or [""])[0]
        if not TOKEN or token != TOKEN:
            return self.send(401, "bad token\n")
        if url.path == "/desk/cmd":
            try:
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size).decode("utf-8", "replace")) if 0 < size <= 65536 else None
            except Exception:
                body = None
            if not isinstance(body, dict) or body.get("action") not in ("toggle_mic", "set_interject", "desk_mute"):
                return self.send(400, json.dumps({"ok": False, "error": "bad action"}), "application/json")
            code, data = desk_call("/api/desk/remote", body)
            return self.send(code, data.decode("utf-8", "replace"), "application/json")
        if url.path == "/speak_envelope":
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 < size <= 2 * 1024 * 1024:
                    return self.send(400, "send JSON envelope body\n")
                payload = json.loads(self.rfile.read(size).decode("utf-8", "replace"))
                raw_env = payload.get("env")
                if not isinstance(raw_env, list):
                    return self.send(400, "env must be a list\n")
                env = [round(max(0.0, min(1.0, float(x))), 3) for x in raw_env[:15000]]
                step = max(0.01, min(0.5, float(payload.get("step") or 0.04)))
                duration = max(
                    0.0,
                    float(payload["duration"]) if payload.get("duration") is not None else round(len(env) * step, 2),
                )
                eff_qs = dict(qs)
                if "delay" in payload and payload["delay"] is not None:
                    eff_qs["delay"] = [str(payload["delay"])]
                text = str(payload.get("text") or (qs.get("text") or [""])[0])
                self.publish_speaking(env, step, duration, eff_qs, text)
                return self.send(200, json.dumps({"duration": duration, "frames": len(env)}), "application/json")
            except Exception as e:
                log({"t": round(time.time()), "error": str(e), "path": "POST /speak_envelope"})
                return self.send(500, f"error: {e}\n")
        if url.path != "/speak":
            return self.send(404, "not found\n")
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 < size <= 40 * 1024 * 1024:
                return self.send(400, "send the reply audio as the request body (up to 40 MB)\n")
            data = self.rfile.read(size)
            ctype = self.headers.get("Content-Type", "")
            text = (qs.get("text") or [""])[0]
            if ctype.startswith("multipart/form-data"):      # a Form body: the audio file, plus the reply text
                parts = _multipart(data, ctype)
                files = [v for v, is_file in parts.values() if is_file]
                data = files[0] if files else max((v for v, _ in parts.values()), key=len, default=b"")
                for key in ("text", "reply", "subtitle"):
                    if key in parts and not parts[key][1]:
                        text = parts[key][0].decode("utf-8", "replace")
                        break
            env, step, duration = hud.envelope_bytes(data)
            self.publish_speaking(env, step, duration, qs, text)
            return self.send(200, json.dumps({"duration": duration, "frames": len(env)}), "application/json")
        except Exception as e:
            log({"t": round(time.time()), "error": str(e), "path": "POST " + url.path})
            return self.send(500, f"error: {e}\n")

    def publish_speaking(self, env, step, duration, qs, text=""):
        try:
            delay = float((qs.get("delay") or [CFG.get("SPEAK_DELAY", "0.35")])[0])
        except ValueError:
            delay = 0.35
        BROKER.publish({"type": "speaking", "env": env, "step": step, "duration": duration,
                        "delay": max(0.0, min(delay, 3.0)), "text": (text or "").strip()[:6000]})
        log({"t": round(time.time()), "speak": duration})

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(url.query)
        if url.path == "/health":
            return self.send(200, "ok\n")
        if url.path == "/hud":
            page = HERE / "hud.html"
            return self.send(200, page.read_text(encoding="utf-8") if page.exists() else "hud.html missing\n",
                             "text/html; charset=utf-8")
        if url.path.startswith("/static/"):
            f = (HERE / "static" / url.path[len("/static/"):]).resolve()
            if f.is_file() and (HERE / "static").resolve() in f.parents:
                data = f.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/javascript" if f.suffix == ".js" else "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "max-age=86400")
                self.end_headers()
                return self.wfile.write(data)
            return self.send(404, "not found\n")
        token = self.headers.get("X-Token") or (qs.get("token") or [""])[0]
        if not TOKEN or token != TOKEN:
            return self.send(401, "unauthorized\n")
        q = (qs.get("q") or [""])[0].strip()
        try:
            if url.path == "/status":
                return self.send(200, status())
            if url.path == "/desk/state":
                code, data = desk_call("/api/desk/state")
                if code != 200:
                    log({"t": round(time.time()), "desk_state": code, "client": self.client_address[0],
                         "body": data[:120].decode("utf-8", "replace")})
                return self.send(code, data.decode("utf-8", "replace"), "application/json")
            if url.path == "/graph":
                return self.send(200, json.dumps(GRAPH.get(), ensure_ascii=False), "application/json")
            if url.path == "/events":
                return self.stream_events()
            if url.path == "/event":
                kind = (qs.get("type") or [""])[0]
                if kind not in ("listening", "thinking", "idle"):
                    return self.send(400, "type must be listening, thinking or idle\n")
                BROKER.publish({"type": kind})
                return self.send(200, "ok\n")
            if url.path == "/speak":
                audio = (qs.get("url") or [""])[0]
                if not audio:
                    return self.send(400, "missing url\n")
                if audio.startswith("/"):
                    audio = CFG.get("SPEAK_BASE", "").rstrip("/") + audio
                env, step, duration = hud.envelope(audio, SPEAK_HOSTS)
                self.publish_speaking(env, step, duration, qs, (qs.get("text") or [""])[0])
                return self.send(200, json.dumps({"duration": duration, "frames": len(env)}), "application/json")
            if url.path == "/style":
                return self.send(200, style())
            if url.path == "/notes":
                if not q:
                    return self.send(400, "missing q\n")
                k = max(1, min(6, int((qs.get("k") or ["3"])[0])))
                return self.send(200, json.dumps(notes(q, k), ensure_ascii=False), "application/json")
            if url.path == "/context":
                if not q:
                    return self.send(400, "missing q\n")
                n = max(1, min(4, int((qs.get("n") or ["2"])[0])))
                return self.send(200, json.dumps(context(q, n), ensure_ascii=False), "application/json")
            if url.path == "/recall":
                if not q:
                    return self.send(400, "missing q\n")
                k = max(1, min(10, int((qs.get("k") or ["3"])[0])))
                source = (qs.get("source") or [""])[0].lower().strip()
                sort = (qs.get("sort") or [""])[0].lower().strip()
                hits = recall(q, 40 if (source or sort == "recent") else k)
                if source:
                    hits = [h for h in hits if (h.get("source") or "").lower() == source]
                if sort == "recent":
                    hits.sort(key=lambda h: h.get("asked") or "", reverse=True)
                hits = hits[:k]
                return self.send(200, json.dumps(hits, ensure_ascii=False), "application/json")
            if url.path == "/ask":
                if not q:
                    return self.send(400, "missing q\n")
                max_chars = max(80, min(2000, int((qs.get("max_chars") or ["280"])[0])))
                answer, used, by, rfile = ask(q, max_chars)
                hdr = {"X-Sources": ",".join(used), "X-Answered-By": by}
                if rfile:
                    hdr["X-Recall"] = rfile
                return self.send(200, answer + "\n", headers=hdr)
            return self.send(404, "not found\n")
        except Exception as e:
            log({"t": round(time.time()), "error": str(e), "path": url.path})
            return self.send(500, f"error: {e}\n")


if __name__ == "__main__":
    if not TOKEN:
        sys.exit(f"No TOKEN in {HERE / 'ask.env'}")
    print(f"Mac Brain ask service on :{PORT} (vault {VAULT}, recall {'on' if brain_recall else 'off'})")
    ThreadingHTTPServer.daemon_threads = True          # open HUD connections never block a restart
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
