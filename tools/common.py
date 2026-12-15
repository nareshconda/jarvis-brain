"""Shared helpers for the Mac Brain chat archive (MIT)."""
import json
import os
import re
from pathlib import Path

ARCHIVE = Path(os.environ.get("BRAIN_ARCHIVE", Path.home() / "mac-brain" / "archive"))
STATE = Path(os.environ.get("BRAIN_STATE", Path.home() / ".local" / "state" / "mac-brain"))
DB_PATH = STATE / "archive.sqlite"
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "nomic-embed-text")

# Fields the classifier adds; an import keeps them when it rewrites a file.
CLASSIFY_KEYS = ("ai_summary", "topics", "projects", "outcome", "open_questions", "classified")


def slug(text, n=50):
    s = re.sub(r"[^A-Za-z0-9]+", "-", (text or "").lower()).strip("-")
    return (s[:n].rstrip("-") or "untitled")


def read_md(path):
    """Return (frontmatter dict, body) for a file written by write_md."""
    text = Path(path).read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end < 0:
        return {}, text
    meta = {}
    for line in text[4:end].splitlines():
        if ": " not in line:
            continue
        k, v = line.split(": ", 1)
        try:
            meta[k] = json.loads(v)
        except ValueError:
            meta[k] = v
    return meta, text[end + 5:]


def write_md(path, meta, body):
    """Frontmatter values are JSON, which is also valid YAML for Obsidian."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["---"] + [f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in meta.items()] + ["---", ""]
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + body, encoding="utf-8")
    tmp.replace(path)


def split_turns(body):
    """Split a conversation body into [(role, iso_time, text)]."""
    turns = []
    parts = re.split(r"^## (.+?) · (You|Assistant)\s*$", body, flags=re.M)
    # parts: [pre, time, role, text, time, role, text, ...]
    for i in range(1, len(parts) - 2, 3):
        turns.append(("user" if parts[i + 1] == "You" else "assistant", parts[i].strip(), parts[i + 2].strip()))
    return turns
