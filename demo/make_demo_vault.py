#!/usr/bin/env python3
"""Build a fake brain vault (no real data) for trying the HUD, screenshots and tests.

    python3 demo/make_demo_vault.py /tmp/demo-vault
"""
import random
import sys
from pathlib import Path

PROJECTS = ["assistant", "homelab", "brain", "scanner", "resume", "coding-agent", "image-gen",
            "k3s-cluster", "file-cloud", "vpn", "notes-vault", "wake-word"]
SOURCES = ["claude", "chatgpt", "gemini", "claude-code", "opencode"]


def build(root, seed=4, n_chats=400, n_notes=150, n_topics=30):
    rnd = random.Random(seed)
    root = Path(root)
    for d in ("entities", "concepts", "sources/nextcloud-notes/Notes"):
        (root / d).mkdir(parents=True, exist_ok=True)
    chats = []
    for i in range(n_chats):
        src = SOURCES[i % len(SOURCES)]
        f = Path("archive") / src / "2026" / f"{i % 12 + 1:02d}" / f"2026-{i % 12 + 1:02d}-{i % 28 + 1:02d}-demo-chat-{i}.md"
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        (root / f).write_text(f"---\ntitle: Demo chat {i}\nsource: {src}\n---\n# Demo chat {i}\n")
        chats.append(f.as_posix())
    notes = []
    for i in range(n_notes):
        f = Path("sources/nextcloud-notes/Notes") / f"Demo note {i}.md"
        (root / f).write_text(f"# Demo note {i}\n")
        notes.append(f.as_posix())
    topics = [f"topic-{i}" for i in range(n_topics)]
    (root / "me.md").write_text("---\ntitle: Demo Owner\n---\n# Me\n" + " ".join(f"[[{p}]]" for p in PROJECTS) + "\n")
    for p in PROJECTS:
        body = " ".join(f"[[{t}]]" for t in rnd.sample(topics, 4)) + "\n"
        body += "\n".join(f"- {c}" for c in rnd.sample(chats, 18)) + "\n"
        body += "\n".join(f"- {n}" for n in rnd.sample(notes, 5)) + "\n"
        title = p.replace("-", " ").title()
        (root / "entities" / f"{p}.md").write_text(f"---\ntitle: {title}\ntags: [project]\n---\n# {title}\n{body}")
    for t in topics:
        body = " ".join(f"[[{x}]]" for x in rnd.sample(topics, 2)) + "\n"
        body += "\n".join(f"- {c}" for c in rnd.sample(chats, 6)) + "\n"
        (root / "concepts" / f"{t}.md").write_text(f"---\ntitle: {t}\ntags: [concept]\n---\n# {t}\n{body}")
    for i in range(12):                      # a few small groups that link to nothing else
        nxt = f"[[stray-{i + 1}]]" if i % 3 != 2 else ""
        (root / "concepts" / f"stray-{i}.md").write_text(f"---\ntitle: stray {i}\ntags: [concept]\n---\n{nxt}\n")
    return root


if __name__ == "__main__":
    out = build(sys.argv[1] if len(sys.argv) > 1 else "demo-vault")
    print(f"demo vault written to {out}")
