"""HUD support: memory graph, voice envelopes and form parsing."""
import io
import math
import shutil
import struct
import sys
import wave
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "service"))
sys.path.insert(0, str(ROOT / "demo"))
import hud  # noqa: E402
import make_demo_vault  # noqa: E402

HAVE_DECODER = bool(shutil.which("ffmpeg") or shutil.which("afconvert"))


def tone_wav(seconds=2.0, rate=8000):
    """A tone that swells to full volume halfway, then fades: the envelope should peak in the middle."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        n = int(seconds * rate)
        frames = b"".join(struct.pack("<h", int(20000 * (1 - abs(2 * i / n - 1)) * math.sin(2 * math.pi * 220 * i / rate)))
                          for i in range(n))
        w.writeframes(frames)
    return buf.getvalue()


@pytest.fixture(scope="module")
def vault(tmp_path_factory):
    return make_demo_vault.build(tmp_path_factory.mktemp("vault"))


def test_graph_has_core_kinds_and_hubs(vault):
    g = hud.build_graph(vault)
    kinds = {n["kind"] for n in g["nodes"]}
    assert {"me", "project", "topic", "chat", "note", "hub"} <= kinds
    ids = {n["id"] for n in g["nodes"]}
    assert "hub/notes" in ids and "hub/claude" in ids


def test_every_node_connects_to_the_core(vault):
    g = hud.build_graph(vault)
    adj = {}
    for l in g["links"]:
        adj.setdefault(l["source"], set()).add(l["target"])
        adj.setdefault(l["target"], set()).add(l["source"])
    seen, todo = {"me"}, ["me"]
    while todo:
        for nxt in adj.get(todo.pop(), ()):
            if nxt not in seen:
                seen.add(nxt); todo.append(nxt)
    assert seen == {n["id"] for n in g["nodes"]}


def test_node_ids_for_maps_results_to_graph_ids():
    assert hud.node_ids_for("recall", [{"file": "claude/2026/07/x.md"}]) == ["archive/claude/2026/07/x"]
    assert hud.node_ids_for("notes", [{"note": "Notes/To buy"}]) == ["sources/nextcloud-notes/Notes/To buy"]
    assert hud.node_ids_for("pages", [{"name": "entities/jarvis"}]) == ["entities/jarvis"]


@pytest.mark.skipif(not HAVE_DECODER, reason="needs ffmpeg or afconvert")
def test_envelope_follows_loudness():
    env, step, duration = hud.envelope_bytes(tone_wav())
    assert abs(duration - 2.0) < 0.1 and step == 0.04
    peak = env.index(max(env))
    assert len(env) * 0.35 < peak < len(env) * 0.65          # loudest in the middle
    assert env[0] < 0.2 and env[-1] < 0.2                     # quiet at both ends


def test_envelope_refuses_unlisted_hosts():
    with pytest.raises(ValueError):
        hud.envelope("http://evil.example/x.mp3", {"assistant.example.com"})


def test_broker_fans_out_to_every_client():
    b = hud.Broker()
    q1, q2 = b.subscribe(), b.subscribe()
    b.publish({"type": "listening"})
    assert q1.get_nowait()["type"] == "listening" and q2.get_nowait()["type"] == "listening"
    b.unsubscribe(q1)
    b.publish({"type": "idle"})
    assert q1.empty() and q2.get_nowait()["type"] == "idle"
