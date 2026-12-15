#!/bin/bash
# After the weekly deep job: unload the big model, restart the services prep stopped, and suspend the GPU PC.
set -u
CFG="$HOME/.config/mac-brain/brain.env"; [ -f "$CFG" ] && . "$CFG"
GPU_OLLAMA="${GPU_OLLAMA:-}"; DEEP_MODEL="${DEEP_MODEL:-brain-qwen:64k}"
[ -n "$GPU_OLLAMA" ] && curl -sf -m 30 "$GPU_OLLAMA/api/generate" -d "{\"model\": \"$DEEP_MODEL\", \"keep_alive\": 0}" >/dev/null \
  && echo "restore: $DEEP_MODEL unloaded"
if [ -n "${GPU_HOST:-}" ]; then
  [ -n "${GPU_STOP_SERVICES:-}" ] && ssh -o BatchMode=yes -o ConnectTimeout=10 "$GPU_HOST" "sudo -n systemctl start $GPU_STOP_SERVICES" \
    && echo "restore: started $GPU_STOP_SERVICES"
  if [ "${GPU_SUSPEND_AFTER:-1}" = "1" ]; then
    # needs a sudoers rule on the GPU PC, e.g. /etc/sudoers.d/suspend (mode 0440):  youruser ALL=(root) NOPASSWD: /usr/bin/systemctl suspend
    ssh -o BatchMode=yes -o ConnectTimeout=10 "$GPU_HOST" "sudo -n systemctl suspend" >/dev/null 2>&1 &
    echo "restore: GPU PC suspending"
  fi
fi
