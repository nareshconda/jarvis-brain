#!/bin/bash
# File new or CHANGED digests into the wiki: one fresh brain-deep run per digest, biggest first.
# Remembers each digest by name + content hash, so a digest that gains chats is filed again.
cd "$HOME/mac-brain" || exit 1
DONE="$HOME/.local/state/mac-brain/digests-done.txt"; touch "$DONE"
LOG="$HOME/Library/Logs/brain-digest-fill.log"
END=$(( $(date +%s) + ${HOURS:-6} * 3600 )); n=0
for f in $(ls -S archive/_digest/*.md | grep -v '/index.md$'); do
  name=$(basename "$f"); h=$(shasum -a 256 "$f" | cut -c1-16)
  grep -qx "$name $h" "$DONE" && continue                       # unchanged since last filed
  [ "$(date +%s)" -gt "$END" ] && { echo "time's up"; break; }
  [ -n "$LIMIT" ] && [ "$n" -ge "$LIMIT" ] && break
  echo "=== $(date '+%F %T') $name" | tee -a "$LOG"
  hermes -p brain-deep chat --oneshot -Q -q "Read SCHEMA.md, index.md and $f. This digest lists past chats on one subject. Put it in the wiki: a project page in entities/ or a topic page in concepts/. If a page for this subject or a near-duplicate already exists (check the folders), update that page instead of making a new one, adding only History entries it doesn't already have. History entries are dated one-liners, oldest first, each citing the original archive/<source>/YYYY/MM/ chat file listed in the digest (copy each Source: path exactly), never the digest. Mark anything a later chat resolved as resolved. Add at most 3 questions to concepts/open-questions.md, only ones still open after the latest chat, asked in the last 6 months and still relevant; keep others in the page's Open problems section. Project status: Jarvis is active; otherwise set a status only if the digest makes it clear, else Status: uncertain; never change an existing status, log a question instead. If the subject is a trivial one-off, create no page and log it as skipped. Never write health or medical details; never copy IPs, hostnames, tokens or passwords. Never edit archive/, raw/, sources/ or tools/. Update log.md. Reply with one line: the page created or updated, or skipped." </dev/null >>"$LOG" 2>&1 \
    && { grep -v "^$name " "$DONE" > "$DONE.tmp"; echo "$name $h" >> "$DONE.tmp"; mv "$DONE.tmp" "$DONE"; n=$((n+1)); }
  grep -v '^session_id' "$LOG" | tail -1
done
echo "$n digest(s) filed this run"
