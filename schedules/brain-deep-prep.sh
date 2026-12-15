#!/bin/bash
# Before the weekly deep job: wake the GPU PC, free its GPU, and preload the big model.
#   1. power it on through Home Assistant (a smart plug / Wake-on-LAN switch), if it isn't answering
#   2. stop GPU-hungry services listed in GPU_STOP_SERVICES (image/video generation, say)
#   3. load DEEP_MODEL into Ollama with a 6-hour keep-alive, so Hermes never waits on a cold start
# Settings: ~/.config/mac-brain/brain.env (see config/brain.env.example).
set -u
CFG="$HOME/.config/mac-brain/brain.env"; [ -f "$CFG" ] && . "$CFG"
GPU_OLLAMA="${GPU_OLLAMA:-}"; DEEP_MODEL="${DEEP_MODEL:-brain-qwen:64k}"
[ -n "$GPU_OLLAMA" ] || { echo "prep: GPU_OLLAMA not set in $CFG"; exit 1; }
up() { curl -sf -m 5 "$GPU_OLLAMA/api/version" >/dev/null; }

if ! up; then
  if [ -n "${HA_URL:-}" ] && [ -n "${HA_TOKEN:-}" ] && [ -n "${HA_GPU_SWITCH:-}" ]; then
    echo "prep: waking the GPU PC via Home Assistant ($HA_GPU_SWITCH)"
    curl -sf -m 10 -X POST -H "Authorization: Bearer $HA_TOKEN" -H "Content-Type: application/json" \
      -d "{\"entity_id\": \"$HA_GPU_SWITCH\"}" "$HA_URL/api/services/switch/turn_on" >/dev/null || echo "prep: Home Assistant call failed"
  fi
  for _ in $(seq 1 60); do up && break; sleep 5; done        # up to 5 minutes to boot
fi
up || { echo "prep: the GPU PC's Ollama isn't answering; the weekly job will use what it can"; exit 1; }

if [ -n "${GPU_HOST:-}" ] && [ -n "${GPU_STOP_SERVICES:-}" ]; then
  ssh -o BatchMode=yes -o ConnectTimeout=10 "$GPU_HOST" "sudo -n systemctl stop $GPU_STOP_SERVICES" \
    && echo "prep: stopped $GPU_STOP_SERVICES" || echo "prep: couldn't stop $GPU_STOP_SERVICES (check sudoers)"
fi
curl -sf -m 600 "$GPU_OLLAMA/api/generate" -d "{\"model\": \"$DEEP_MODEL\", \"keep_alive\": \"6h\"}" >/dev/null \
  && echo "prep: $DEEP_MODEL loaded" || echo "prep: couldn't preload $DEEP_MODEL"
