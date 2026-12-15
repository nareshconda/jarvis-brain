"""End-to-end: run the brain service on a demo vault and drive it like the Shortcut and the HUD do."""
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "demo"))
sys.path.insert(0, str(Path(__file__).parent))
import make_demo_vault  # noqa: E402
from test_hud import tone_wav, HAVE_DECODER  # noqa: E402

TOKEN = "test-token"


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


@pytest.fixture(scope="module")
def service(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("svc")
    vault = make_demo_vault.build(tmp / "vault")
    port = free_port()
    env_file = tmp / "ask.env"
    env_file.write_text(f"TOKEN={TOKEN}\nVAULT={vault}\nBRAIN_TOOLS={ROOT / 'tools'}\nPORT={port}\n"
                        f"LOG={tmp / 'svc.log'}\nOLLAMA_URL=http://127.0.0.1:9\n")
    proc = subprocess.Popen([sys.executable, str(ROOT / "service" / "server.py")],
                            env={**os.environ, "ASK_ENV": str(env_file), "HOME": str(tmp)},
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            urllib.request.urlopen(base + "/health", timeout=1); break
        except Exception:
            time.sleep(0.1)
    yield base
    proc.terminate(); proc.wait(5)


def get(url, **kw):
    try:
        with urllib.request.urlopen(url, timeout=10, **kw) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_token_required(service):
    assert get(service + "/graph")[0] == 401
    assert get(service + f"/graph?token={TOKEN}")[0] == 200


def test_hud_page_served(service):
    status, body = get(service + "/hud")
    assert status == 200 and b"J.A.R.V.I.S." in body


class Events:
    """Collect Server-Sent Events in the background, like an open HUD does."""

    def __init__(self, base):
        self.items = []
        self.resp = urllib.request.urlopen(f"{base}/events?token={TOKEN}", timeout=20)
        threading.Thread(target=self.read, daemon=True).start()
        time.sleep(0.3)

    def read(self):
        for line in self.resp:
            if line.startswith(b"data:"):
                self.items.append(json.loads(line[5:]))

    def wait(self, kind, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            for e in self.items:
                if e["type"] == kind:
                    return e
            time.sleep(0.05)
        raise AssertionError(f"no {kind} event; got {[e['type'] for e in self.items]}")


def test_wake_events_reach_the_hud(service):
    ev = Events(service)
    assert get(service + f"/event?type=listening&token={TOKEN}")[0] == 200
    ev.wait("listening")
    assert get(service + f"/event?type=bogus&token={TOKEN}")[0] == 400


@pytest.mark.skipif(not HAVE_DECODER, reason="needs ffmpeg or afconvert")
def test_posted_audio_and_text_make_the_hud_speak(service):
    ev = Events(service)
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"r.wav\"\r\n"
            f"Content-Type: audio/wav\r\n\r\n").encode() + tone_wav() + \
           (f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"text\"\r\n\r\n"
            f"Good evening. All systems nominal.\r\n--{boundary}--\r\n").encode()
    req = urllib.request.Request(f"{service}/speak?token={TOKEN}", data=body, method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    status, out = get(req)
    assert status == 200 and json.loads(out)["duration"] > 1.5
    e = ev.wait("speaking")
    assert e["text"] == "Good evening. All systems nominal." and len(e["env"]) > 40


def test_raw_audio_body_works_too(service):
    if not HAVE_DECODER:
        pytest.skip("needs ffmpeg or afconvert")
    req = urllib.request.Request(f"{service}/speak?token={TOKEN}", data=tone_wav(), method="POST",
                                 headers={"Content-Type": "audio/wav"})
    assert get(req)[0] == 200
