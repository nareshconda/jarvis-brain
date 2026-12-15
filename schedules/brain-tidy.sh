#!/bin/bash
# After every Hermes job: repair chat links, rebuild the index. No AI involved.
cd "$HOME/mac-brain/tools/brain-archive" || exit 1
python3 brain_fix_links.py | head -2
python3 brain_build_index.py | tail -1
