#!/bin/bash
# Mac, Sunday 02:30: the deep weekly job on the GPU PC's Qwen, then put everything back.
export PATH="__PATH__"
exec >>"$HOME/Library/Logs/brain-weekly.log" 2>&1
echo "=== $(date '+%F %T') weekly"
if pgrep -f "hermes .*brain-deep" >/dev/null; then echo "a brain-deep session is open; skipping this week"; exit 0; fi
"$HOME/bin/brain-snapshot.sh"
"$HOME/bin/brain-deep-prep.sh"
cd "$HOME/mac-brain/tools/brain-archive" || exit 1
python3 brain_classify.py --hours 1.5 --redo-stale        # label new chats, and ones that changed since (answered/dropped/...)
python3 brain_index.py | tail -1
python3 brain_digest.py | head -1
HOURS=2.5 "$HOME/bin/brain-digest-fill.sh"                 # file digests that gained chats
cd "$HOME/mac-brain/tools/brain-archive"
python3 brain_notes_sync.py | head -2                      # your allow-listed notes (needs Full Disk Access for python3)
HOURS=1 "$HOME/bin/brain-notes-fill.sh"                    # file notes that are new or changed
cd "$HOME/mac-brain"
if [ -n "$(ls -A raw/inbox 2>/dev/null | grep -v '^\.')" ]; then   # notes other assistants dropped in
  hermes -p brain-deep chat --oneshot -Q -q "Use llm-wiki to ingest every new file in raw/inbox following SCHEMA.md: update or create pages with citations, move processed files to raw/YYYY/MM with sidecars, update log.md. Never write health details. Copy archive/ paths exactly." </dev/null
fi
hermes -p brain-deep chat --oneshot -Q -q "Weekly lint, following SCHEMA.md. Fix only safe things: broken [[links]] to renamed pages, missing frontmatter fields, duplicate History lines. Trim concepts/open-questions.md to at most 3 questions per subject that are still open and were asked in the last 6 months; move the rest into each page's Open problems section. Never change a project status: list any status questions (for example active projects not updated in 60 days) in log.md instead. Copy archive/ paths exactly. Write a short summary of what you changed to log.md." </dev/null
"$HOME/bin/brain-tidy.sh"
"$HOME/bin/brain-deep-restore.sh"
echo "=== $(date '+%F %T') weekly done"
