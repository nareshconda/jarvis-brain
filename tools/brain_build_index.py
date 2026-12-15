#!/usr/bin/env python3
"""Rebuild index.md from the wiki pages themselves, so it can never drift or be lost.

Reads every page in entities/, concepts/, comparisons/ and queries/, groups it by type and
status tag, and writes index.md in the SCHEMA order. Each line keeps the description it had in
the current index.md (or in a file given with --descriptions); new pages get their first sentence.
The previous index.md is kept as ~/.local/state/mac-brain/index.md.prev.

    python3 brain_build_index.py --dry-run
    python3 brain_build_index.py
    python3 brain_build_index.py --descriptions old-index-lines.txt   # recover old descriptions
"""
import argparse
import os
import re
from pathlib import Path

VAULT = Path(os.environ.get("BRAIN_VAULT", Path.home() / "mac-brain"))
STATE = Path(os.environ.get("BRAIN_STATE", Path.home() / ".local" / "state" / "mac-brain"))
LINE = re.compile(r"^\s*-\s*\[\[([^\]|]+)(?:\|[^\]]*)?\]\]\s*[—–-]+\s*(.+)$")


def frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    if not m:
        return {}, text
    meta, key = {}, None
    for raw in m.group(1).splitlines():
        line = raw.replace('\\"', '"')
        if re.match(r"^\s+-\s+", line) and key:
            meta.setdefault(key, [])
            if isinstance(meta[key], list):
                meta[key].append(line.split("-", 1)[1].strip().strip('"\''))
            continue
        if ":" in line and not line.startswith(" "):
            key, val = line.split(":", 1)
            key, val = key.strip(), val.strip()
            if val.startswith("["):
                meta[key] = [v.strip().strip('"\'') for v in val.strip("[]").split(",") if v.strip()]
            elif val:
                meta[key] = val.strip('"\'')
            else:
                meta[key] = []
    return meta, m.group(2)


def first_sentence(body):
    for para in re.split(r"\n\s*\n", body):
        p = "\n".join(l for l in para.splitlines() if not l.lstrip().startswith("#")).strip()
        if not p or p.startswith(("#", "-", "*", "|", ">", "```")) or p.lower().startswith("status"):
            continue
        p = " ".join(p.split())
        cut = re.split(r"(?<=[.!?])\s", p, maxsplit=1)[0]
        return (cut[:157] + "...") if len(cut) > 160 else cut
    return ""


def load_descriptions(*files):
    desc = {}
    for f in files:
        if f and Path(f).exists():
            for line in Path(f).read_text(encoding="utf-8").splitlines():
                m = LINE.match(line)
                if m:
                    desc.setdefault(m.group(1).strip(), m.group(2).strip())
    return desc


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--descriptions", help="extra file with '- [[page]] — description' lines")
    args = ap.parse_args()
    index = VAULT / "index.md"
    desc = load_descriptions(index, args.descriptions)

    groups = {k: [] for k in ("active", "paused", "done", "uncertain", "people", "topics", "comparisons", "queries")}
    for folder in ("entities", "concepts", "comparisons", "queries"):
        for p in sorted((VAULT / folder).glob("*.md")):
            meta, body = frontmatter(p.read_text(encoding="utf-8", errors="replace"))
            tags = [t.lower() for t in (meta.get("tags") or [])] if isinstance(meta.get("tags"), list) else []
            name = p.stem
            text = desc.get(name) or first_sentence(body) or meta.get("title", name)
            entry = f"- [[{name}]] — {text}"
            ptype = str(meta.get("type", "")).lower()
            if folder == "comparisons" or ptype == "comparison":
                groups["comparisons"].append(entry)
            elif folder == "queries" or ptype == "query":
                groups["queries"].append(entry)
            elif "person" in tags:
                groups["people"].append(entry)
            elif folder == "entities" or "project" in tags:
                status = next((s for s in ("active", "paused", "done") if s in tags), "uncertain")
                groups[status].append(entry)
            else:
                groups["topics"].append(entry)

    none = lambda what: [f"(no {what} yet)"]
    me_line = f"- [[me]] — {desc.get('me', 'who the owner is, under 400 words, sourced')}"
    out = ["# Mac Brain Index", "", "Personal context wiki for the owner. Rebuilt from the pages by brain_build_index.py.", "",
           "## Me", "", me_line, "", "## Projects", ""]
    for status in ("active", "paused", "done", "uncertain"):
        out += [f"### {status.title()}", ""] + (groups[status] or none(f"{status} projects")) + [""]
    for title, key in (("People", "people"), ("Topics", "topics"), ("Comparisons", "comparisons"), ("Queries", "queries")):
        out += [f"## {title}", ""] + (groups[key] or none(f"{title.lower()} pages")) + [""]
    text = "\n".join(out).rstrip() + "\n"
    counts = ", ".join(f"{k} {len(v)}" for k, v in groups.items())
    if args.dry_run:
        print(text[:1500] + ("\n..." if len(text) > 1500 else ""))
        print(f"\nWould write index.md: {counts}")
        return
    STATE.mkdir(parents=True, exist_ok=True)
    if index.exists():
        (STATE / "index.md.prev").write_text(index.read_text(encoding="utf-8"), encoding="utf-8")
    index.write_text(text, encoding="utf-8")
    print(f"Wrote index.md: {counts}")


if __name__ == "__main__":
    main()
