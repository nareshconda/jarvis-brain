#!/bin/bash
# File each new or changed note from sources/nextcloud-notes into the wiki: one fresh brain-deep run per note.
cd "$HOME/mac-brain" || exit 1
[ -d sources/nextcloud-notes ] || { echo "no notes synced"; exit 0; }
DONE="$HOME/.local/state/mac-brain/notes-done.txt"; touch "$DONE"
LOG="$HOME/Library/Logs/brain-notes-fill.log"
END=$(( $(date +%s) + ${HOURS:-2} * 3600 )); n=0
while IFS= read -r -d '' f; do
  h=$(shasum -a 256 "$f" | cut -c1-16)
  grep -qxF "$h $f" "$DONE" && continue                          # unchanged since last filed
  [ "$(date +%s)" -gt "$END" ] && { echo "time's up"; break; }
  echo "=== $(date '+%F %T') $f" | tee -a "$LOG"
  hermes -p brain-deep chat --oneshot -Q -q "Read SCHEMA.md, index.md and the note \"$f\" (the owner's own note, synced read-only; notes are primary sources and beat chat summaries). If it has lasting value, update the matching project, person or topic pages, or me.md, creating pages if needed, and cite the note's path. If this note was filed before and has changed, update what it says rather than adding duplicates. Shopping lists, one-off reminders and empty notes: create nothing, just log them as skipped. Never write health or medical details; never copy passwords, numbers, addresses or contact details. Never edit sources/, archive/, raw/ or tools/. Update log.md. Reply with one line: what you updated, or skipped." </dev/null >>"$LOG" 2>&1 \
    && { grep -vF " $f" "$DONE" > "$DONE.tmp"; echo "$h $f" >> "$DONE.tmp"; mv "$DONE.tmp" "$DONE"; n=$((n+1)); }
  grep -v '^session_id' "$LOG" | tail -1
done < <(find sources/nextcloud-notes -type f -name '*.md' -print0)
echo "$n note(s) filed this run"
