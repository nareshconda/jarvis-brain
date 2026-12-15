#!/bin/bash
# Mac: install the brain's scripts into ~/bin and schedule them with launchd.
set -e
LABEL_PREFIX="${LABEL_PREFIX:-local.jarvis-brain}"
HERE="$(cd "$(dirname "$0")" && pwd)"
HDIR="$(dirname "$(command -v hermes)")"; [ -n "$HDIR" ] || { echo "hermes not found in PATH"; exit 1; }
PATHLINE="$HDIR:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
mkdir -p "$HOME/bin" "$HOME/Library/Logs"
for s in brain-snapshot.sh brain-tidy.sh brain-digest-fill.sh brain-notes-fill.sh brain-nightly.sh brain-weekly.sh brain-deep-prep.sh brain-deep-restore.sh; do
  sed "s#__PATH__#$PATHLINE#" "$HERE/$s" > "$HOME/bin/$s"; chmod +x "$HOME/bin/$s"
done
# the fill script now remembers name + content hash: mark every current digest as filed
DONE="$HOME/.local/state/mac-brain/digests-done.txt"; : > "$DONE.new"
for f in "$HOME"/mac-brain/archive/_digest/*.md; do
  n=$(basename "$f"); [ "$n" = index.md ] && continue
  echo "$n $(shasum -a 256 "$f" | cut -c1-16)" >> "$DONE.new"
done
mv "$DONE.new" "$DONE"
plist() {   # label, script, calendar dict
  cat > "$HOME/Library/LaunchAgents/${LABEL_PREFIX}.$1.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>${LABEL_PREFIX}.$1</string>
  <key>ProgramArguments</key><array><string>$HOME/bin/$2</string></array>
  <key>WorkingDirectory</key><string>$HOME</string>
  <key>StartCalendarInterval</key><dict>$3</dict>
</dict></plist>
PL
  launchctl unload "$HOME/Library/LaunchAgents/${LABEL_PREFIX}.$1.plist" 2>/dev/null || true
  launchctl load "$HOME/Library/LaunchAgents/${LABEL_PREFIX}.$1.plist"
}
plist brain-nightly brain-nightly.sh "<key>Hour</key><integer>23</integer><key>Minute</key><integer>45</integer>"
plist brain-weekly brain-weekly.sh "<key>Weekday</key><integer>0</integer><key>Hour</key><integer>2</integer><key>Minute</key><integer>30</integer>"
# remove the older archive-only jobs from the guide, if they were set up
for old in brain-archive-nightly brain-archive-weekly; do
  [ -f "$HOME/Library/LaunchAgents/${LABEL_PREFIX}.$old.plist" ] && launchctl unload "$HOME/Library/LaunchAgents/${LABEL_PREFIX}.$old.plist" && rm "$HOME/Library/LaunchAgents/${LABEL_PREFIX}.$old.plist" && echo "removed old $old"
done
echo "Installed. hermes at $HDIR. $(wc -l < "$DONE") digests marked as filed."
launchctl list | grep "$LABEL_PREFIX"
