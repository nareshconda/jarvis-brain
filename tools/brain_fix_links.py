#!/usr/bin/env python3
"""Repair chat citations in wiki pages that point at the wrong archive path.

Hermes sometimes drops the YYYY/MM/ folders, e.g. archive/claude/2026-08-12-x.md instead of
archive/claude/2026/08/2026-08-12-x.md. This finds each archive/... reference in me.md, index.md,
entities/, concepts/, comparisons/ and queries/, and if the file doesn't exist, replaces it with
the real path of the file with that name. Never touches archive/, raw/, sources/ or tools/.

    python3 brain_fix_links.py --dry-run    # show what would change
    python3 brain_fix_links.py              # fix, and add one line to log.md
"""
import argparse
import re
from datetime import date

from common import ARCHIVE

VAULT = ARCHIVE.parent
REF = re.compile(r"archive/(?:claude-code|claude|gemini|chatgpt|jarvis|opencode|antigravity)/[^\s)\"'\]\[,`|]+?\.md")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    by_name = {}
    for f in ARCHIVE.glob("*/*/*/*.md"):
        by_name.setdefault(f.name, []).append(str(f.relative_to(VAULT)))
    pages = [VAULT / "me.md", VAULT / "index.md"] + [p for d in ("entities", "concepts", "comparisons", "queries")
                                                    for p in (VAULT / d).glob("*.md")]
    fixed_refs = fixed_pages = 0
    unresolved = set()
    for page in pages:
        if not page.exists():
            continue
        text = page.read_text(encoding="utf-8")
        cache = {}

        def repair(m):
            ref = m.group(0)
            if ref in cache:
                return cache[ref]
            if (VAULT / ref).exists():
                cache[ref] = ref
                return ref
            source = ref.split("/")[1]
            name = ref.rsplit("/", 1)[-1]
            candidates = [name, re.sub(r"^\d{4}-\d{2}-(?=\d{4}-\d{2}-\d{2})", "", name)]
            for c in candidates:
                hits = [h for h in by_name.get(c, []) if h.startswith(f"archive/{source}/")] or by_name.get(c, [])
                if len(hits) == 1:
                    cache[ref] = hits[0]
                    return hits[0]
            unresolved.add(f"{page.relative_to(VAULT)}: {ref}")
            cache[ref] = ref
            return ref

        new = REF.sub(repair, text)
        changes = sum(1 for k, v in cache.items() if k != v)
        if new != text:
            fixed_pages += 1
            fixed_refs += changes
            if args.dry_run:
                print(f"{page.relative_to(VAULT)}: {changes} path(s), e.g. "
                      + next(f"{k} -> {v}" for k, v in cache.items() if k != v))
            else:
                page.write_text(new, encoding="utf-8")
    mode = "Would fix" if args.dry_run else "Fixed"
    print(f"{mode} {fixed_refs} chat path(s) on {fixed_pages} page(s); {len(unresolved)} couldn't be matched.")
    for u in sorted(unresolved)[:20]:
        print("  ?", u)
    if fixed_refs and not args.dry_run:
        with (VAULT / "log.md").open("a", encoding="utf-8") as f:
            f.write(f"\n- {date.today()}: brain_fix_links.py repaired {fixed_refs} chat citation paths "
                    f"(missing YYYY/MM folders) on {fixed_pages} pages.\n")


if __name__ == "__main__":
    main()
