#!/bin/bash
# Snapshot the wiki pages (not archive/raw/sources/tools) before any Hermes job; keep the newest 30.
SNAP="$HOME/.local/state/mac-brain/snapshots"; mkdir -p "$SNAP"
cd "$HOME/mac-brain" || exit 1
tar czf "$SNAP/wiki-$(date +%Y%m%d-%H%M).tgz" --exclude='.obsidian' \
  me.md index.md log.md SCHEMA.md AGENTS.md entities concepts comparisons queries 2>/dev/null
ls -1t "$SNAP"/wiki-*.tgz | tail -n +31 | xargs rm -f 2>/dev/null
echo "snapshot: $(ls -1t "$SNAP"/wiki-*.tgz | head -1)"
