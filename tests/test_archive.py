"""Archive pipeline: import a tiny Claude export, index it (keyword search only, no Ollama), and recall it."""
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"

EXPORT = [{
    "uuid": "0000-demo-1", "name": "Fixing k3s disk pressure", "created_at": "2026-07-01T10:00:00Z",
    "updated_at": "2026-07-01T10:05:00Z",
    "chat_messages": [
        {"sender": "human", "created_at": "2026-07-01T10:00:00Z", "text": "My k3s pods keep getting evicted for disk pressure. How do I fix it?"},
        {"sender": "assistant", "created_at": "2026-07-01T10:01:00Z", "text": "Prune unused images with crictl and raise the eviction threshold."},
    ]}, {
    "uuid": "0000-demo-2", "name": "Sourdough starter", "created_at": "2026-08-02T09:00:00Z",
    "updated_at": "2026-08-02T09:03:00Z",
    "chat_messages": [
        {"sender": "human", "created_at": "2026-08-02T09:00:00Z", "text": "How often should I feed a sourdough starter?"},
        {"sender": "assistant", "created_at": "2026-08-02T09:01:00Z", "text": "Once a day at room temperature."},
    ]}]


class FakeOllama(BaseHTTPRequestHandler):
    """Stands in for Ollama's /api/embed: each word hashes into one of 64 dimensions."""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        texts = body["input"] if isinstance(body["input"], list) else [body["input"]]
        vecs = []
        for t in texts:
            v = [0.0] * 64
            for w in re.findall(r"[a-z0-9]+", t.lower()):
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1
            n = math.sqrt(sum(x * x for x in v)) or 1
            vecs.append([x / n for x in v])
        out = json.dumps({"embeddings": vecs}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(out))); self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


@pytest.fixture
def ollama():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def run(args, env):
    return subprocess.run([sys.executable, *args], cwd=TOOLS, env=env, capture_output=True, text=True, timeout=120)


def test_import_index_recall(tmp_path, ollama):
    export = tmp_path / "conversations.json"
    export.write_text(json.dumps(EXPORT))
    env = {**os.environ, "HOME": str(tmp_path), "BRAIN_ARCHIVE": str(tmp_path / "vault" / "archive"),
           "BRAIN_STATE": str(tmp_path / "state"), "OLLAMA_URL": ollama}
    r = run(["brain_import.py", "--claude", str(export)], env)
    assert r.returncode == 0, r.stdout + r.stderr
    files = sorted((tmp_path / "vault" / "archive" / "claude").rglob("*.md"))
    assert len(files) == 2 and "k3s" in files[0].read_text().lower() + files[1].read_text().lower()

    again = run(["brain_import.py", "--claude", str(export)], env)        # re-running changes nothing
    assert again.returncode == 0 and "unchanged 2" in again.stdout

    r = run(["brain_index.py"], env)
    assert r.returncode == 0, r.stdout + r.stderr
    r = run(["brain_recall.py", "--json", "pods evicted disk pressure"], env)
    assert r.returncode == 0, r.stdout + r.stderr
    hits = json.loads(r.stdout)
    assert hits and "k3s" in json.dumps(hits[0]).lower()
