#!/usr/bin/env python3
"""Mirror your Nextcloud Notes into the brain, read-only, with sensitive notes left out.

    python3 brain_notes_sync.py                         # copy and filter
    python3 brain_notes_sync.py --dry-run               # show what would happen, change nothing

Source (never written to): NOTES_SRC (required), e.g. ~/Nextcloud/Notes or a Nextcloud data folder
Mirror in the vault:       ~/mac-brain/sources/nextcloud-notes/
ONLY notes you list in ~/.config/mac-brain/notes-include.txt are copied (one path or pattern per
line, * matches anything, e.g. "To study.md" or "Notes/Career goal.md"). Without that file, nothing
is copied. Phone notes mix shopping lists with PINs and private messages, so the default is no.
Even a listed note is left out (and listed for you) when:
  - its path matches a pattern in ~/.config/mac-brain/notes-exclude.txt (e.g. "Notes/IDs*"),
  - it contains a word from ~/.config/mac-brain/exclude.txt (unless listed in notes-always.txt), or
  - it looks like it holds a secret: a password/PIN/sort code line, an NI number, an NHS number,
    a card number, a long key or token.
Notes removed or newly excluded at the source are removed from the mirror too.
"""
import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
from pathlib import Path

SRC = Path(os.environ.get("NOTES_SRC", str(Path.home() / "Nextcloud" / "Notes")))
VAULT = Path(os.environ.get("BRAIN_VAULT", Path.home() / "mac-brain"))
DEST = VAULT / "sources" / "nextcloud-notes"
CFG = Path.home() / ".config" / "mac-brain"
STATE = Path(os.environ.get("BRAIN_STATE", Path.home() / ".local" / "state" / "mac-brain"))
EXTS = {".md", ".txt"}

SECRET_PATTERNS = [
    (r"(?i)\b(password|passcode|passphrase|pass|pwd|pin|sort\s*code|account\s*(no|number)|cvv|iban)\b\s*(is\s*)?[:=\-]?\s*\S*\d\S*", "password/PIN/bank line"),
    (r"(?i)\b(password|passcode|passphrase|pass|pwd)\b\s*(is\s*)?[:=]\s*\S+", "password line"),
    (r"\b[A-CEGHJ-PR-TW-Z]{2}\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D]\b", "NI number"),
    (r"(?i)\bnhs\b.{0,30}\b\d{3}\s?\d{3}\s?\d{4}\b", "NHS number"),
    (r"\b(?:\d{4}[ -]?){3}\d{4}\b", "card-like number"),
    (r"(?i)\b(api[_ -]?key|secret|token|bearer)\b\s*[:=]\s*\S{12,}", "key or token"),
    (r"\b(sk|pk|ghp|gho|xox[abp])[-_][A-Za-z0-9]{16,}\b", "key or token"),
]


def load_lines(path):
    if not path.exists():
        return []
    return [l.strip() for l in path.read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.strip().startswith("#")]


def matches(rel, patterns):
    return any(fnmatch.fnmatch(rel.lower(), p.lower()) or fnmatch.fnmatch(Path(rel).name.lower(), p.lower())
               for p in patterns)


def reason_to_skip(rel, text, path_patterns, work_words, always=()):
    for pat in path_patterns:
        if fnmatch.fnmatch(rel.lower(), pat.lower()) or fnmatch.fnmatch(Path(rel).name.lower(), pat.lower()):
            return f"excluded by notes-exclude.txt ({pat})"
    low = f"{rel}\n{text}".lower()
    if not matches(rel, always):                  # notes-always.txt skips the word filter, not the secret check
        for w in work_words:
            if w in low:
                return f"blocked word: {w}"
    for pattern, label in SECRET_PATTERNS:
        if re.search(pattern, text):
            return f"looks sensitive: {label}"
    return ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--list", action="store_true", help="print every note's path (to pick from) and stop")
    args = ap.parse_args()
    if not SRC.is_dir():
        raise SystemExit(f"Notes folder not found: {SRC} (is the HDD mounted?)")
    include = load_lines(CFG / "notes-include.txt")
    if not include:
        print(f"No notes listed in {CFG / 'notes-include.txt'}; nothing copied. Run with --list to see all note names.")
    path_patterns = load_lines(CFG / "notes-exclude.txt")
    work_words = [w.lower() for w in load_lines(CFG / "exclude.txt")]
    always = load_lines(CFG / "notes-always.txt")
    kept, skipped = {}, []
    if args.list:
        for f in sorted(SRC.rglob("*")):
            if f.is_file() and f.suffix.lower() in EXTS and not f.name.startswith("."):
                print(f.relative_to(SRC))
        return
    for f in sorted(SRC.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in EXTS or f.name.startswith("."):
            continue
        rel = str(f.relative_to(SRC))
        if not any(fnmatch.fnmatch(rel.lower(), p.lower()) or fnmatch.fnmatch(f.name.lower(), p.lower()) for p in include):
            continue                                  # not on your list: never copied
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            skipped.append((rel, f"unreadable: {e}"))
            continue
        why = reason_to_skip(rel, text, path_patterns, work_words, always)
        if why:
            skipped.append((rel, why))
            continue
        kept[rel] = (f, hashlib.sha256(text.encode()).hexdigest())

    added = changed = removed = 0
    if not args.dry_run:
        DEST.mkdir(parents=True, exist_ok=True)
    for rel, (f, digest) in kept.items():
        target = DEST / rel
        if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
            continue
        added += not target.exists()
        changed += target.exists()
        if not args.dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)
    if DEST.exists():
        for t in sorted(DEST.rglob("*"), reverse=True):
            rel = str(t.relative_to(DEST))
            if t.is_file() and rel not in kept:
                removed += 1
                if not args.dry_run:
                    t.unlink()
            elif t.is_dir() and not any(t.iterdir()) and not args.dry_run:
                t.rmdir()

    if not args.dry_run:
        STATE.mkdir(parents=True, exist_ok=True)
        (STATE / "notes-skipped.json").write_text(json.dumps(skipped, indent=1, ensure_ascii=False))
    mode = "Would" if args.dry_run else "Did"
    print(f"{mode} keep {len(kept)} notes ({added} new, {changed} changed, {removed} removed) in {DEST}")
    print(f"Left out {len(skipped)}:")
    for rel, why in skipped:
        print(f"  - {rel}  ({why})")


if __name__ == "__main__":
    main()
