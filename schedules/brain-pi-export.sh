#!/bin/bash
# Pi, daily 23:30: safe read-only copies of every chat history, bundled into ~/brain-export.tgz for the Mac.
OUT="$HOME/brain-export"; mkdir -p "$OUT/claude-code"
backup() {   # source db, name in bundle
  [ -f "$1" ] || return 0
  python3 - "$1" "$OUT/$2.tmp" <<'PY' && mv "$OUT/$2.tmp" "$OUT/$2"
import sqlite3, sys
try:
    src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True); src.execute("select 1")
except sqlite3.Error:
    src = sqlite3.connect(sys.argv[1])          # WAL databases sometimes need a normal (still read-only use) open
dst = sqlite3.connect(sys.argv[2]); src.backup(dst); dst.close(); src.close()
PY
}
backup "${JARVIS_DB:-$HOME/jarvis/jarvis.db}" jarvis.db   # your assistant's chat database, if any
backup "$HOME/.local/share/opencode/opencode.db" opencode.db
backup "$HOME/.gemini/antigravity/conversation_summaries.db" antigravity-summaries.db
if [ -d "$HOME/.claude/projects" ]; then
  rm -rf "$OUT/claude-code"; mkdir -p "$OUT/claude-code"
  (cd "$HOME/.claude/projects" && find . -name '*.jsonl' -exec cp --parents {} "$OUT/claude-code/" \;)
fi
cp -f "$OUT/jarvis.db" "$HOME/jarvis-export.db" 2>/dev/null     # kept for anything still using the old name
tar czf "$HOME/brain-export.tgz.tmp" -C "$HOME" brain-export && mv "$HOME/brain-export.tgz.tmp" "$HOME/brain-export.tgz"
echo "$(date '+%F %T') exported $(du -h "$HOME/brain-export.tgz" | cut -f1)" >> "$HOME/brain-export.log"
