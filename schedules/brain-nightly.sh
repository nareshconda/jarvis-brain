#!/bin/bash
# Mac, daily 23:45: collect the Pi's chat bundle (PI_HOST in brain.env, e.g. user@pi.local) (Jarvis, OpenCode, Antigravity, Claude Code) plus this Mac's own
# Claude Code / OpenCode / Antigravity history, make it all searchable, tidy. No AI, takes seconds.
export PATH="__PATH__"
[ -f "$HOME/.config/mac-brain/brain.env" ] && . "$HOME/.config/mac-brain/brain.env"
exec >>"$HOME/Library/Logs/brain-nightly.log" 2>&1
echo "=== $(date '+%F %T') nightly"
PI="$HOME/brain-exports/pi"; mkdir -p "$PI"
if [ -n "$PI_HOST" ] && scp -O -q -o BatchMode=yes -o ConnectTimeout=20 "$PI_HOST:brain-export.tgz" "$PI/brain-export.tgz"; then
  tar xzf "$PI/brain-export.tgz" -C "$PI"
else
  echo "could not fetch the Pi's bundle (Pi down?); using the last copy"
fi
B="$PI/brain-export"
args=()
[ -f "$B/jarvis.db" ] && args+=(--jarvis "$B/jarvis.db")
[ -f "$B/opencode.db" ] && args+=(--opencode "$B/opencode.db")
[ -f "$B/antigravity-summaries.db" ] && args+=(--antigravity "$B/antigravity-summaries.db")
[ -d "$B/claude-code" ] && args+=(--claude-code "$B/claude-code")
[ -d "$HOME/.claude/projects" ] && args+=(--claude-code "$HOME/.claude/projects")
cd "$HOME/mac-brain/tools/brain-archive" || exit 1
[ ${#args[@]} -gt 0 ] && python3 brain_import.py "${args[@]}"
for db in "$HOME/.local/share/opencode/opencode.db:--opencode" "$HOME/.gemini/antigravity/conversation_summaries.db:--antigravity"; do
  f="${db%%:*}"; flag="${db##*:}"
  [ -f "$f" ] && python3 brain_import.py "$flag" "$f" | head -1     # this Mac's own copies, read-only
done
python3 brain_notes_sync.py | head -1
python3 brain_index.py | tail -1
"$HOME/bin/brain-tidy.sh"
