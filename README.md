# jarvis-brain

**A fully local memory for a self-hosted voice assistant.** It gathers years of AI conversations and personal notes into
one searchable archive, has a local LLM keep an Obsidian wiki about your life and projects up to date, feeds that memory
to your assistant before every reply, and shows it all as a live HUD that pulses with the assistant's voice.

No cloud APIs: everything runs on your own machines (a Mac mini, a Raspberry Pi and a GPU PC in the reference setup).

![The HUD while the assistant speaks: recalled memories glow gold, subtitles follow the voice](docs/img/hud-speaking.jpg)
<sub>The HUD, rendered from the bundled demo memory (no real data).</sub>

[![CI](https://github.com/nareshconda/jarvis-brain/actions/workflows/ci.yml/badge.svg)](https://github.com/nareshconda/jarvis-brain/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue) ![MIT](https://img.shields.io/badge/licence-MIT-green)
![Standard library only](https://img.shields.io/badge/runtime%20deps-standard%20library-lightgrey)

## What it does

- **One archive from seven sources.** Claude, ChatGPT and Gemini exports, Claude Code, OpenCode and Google Antigravity
  sessions, and the assistant's own chat log become one Markdown file per conversation. Re-runs are idempotent:
  unchanged chats are skipped, changed ones rewritten, labels kept.
- **Hybrid search.** Each question and its answer is a chunk, indexed with SQLite FTS5 (BM25) and `nomic-embed-text`
  embeddings, merged with reciprocal-rank fusion. Only new chunks are embedded, so the nightly run takes seconds.
- **A wiki that maintains itself.** Following Karpathy's *LLM Wiki* pattern, [Hermes Agent](https://hermes-agent.nousresearch.com)
  with a local Qwen model labels chats (answered, dropped, ongoing, superseded), digests them by topic and files project,
  person and topic pages with dated, cited history, all inside an Obsidian vault.
- **Memory the assistant actually uses.** A small token-protected service answers `/recall`, `/context`, `/notes` and
  `/style`. The assistant's client turns those into one system note per reply: *"you asked this before, on 3 March, and
  it was left unresolved"*, answers to *"what did I ask Claude Code last week?"*, context about your projects, and drafts
  written in your own style.
- **A live HUD.** `/hud` serves a force-directed graph of the whole memory. When the assistant speaks, the reply audio is
  decoded into a 40 ms loudness envelope and streamed to every open HUD over Server-Sent Events, so the graph pulses with
  each syllable, recalled memories light up gold, and subtitles appear word by word. It works in any browser or a Home
  Assistant iframe, with a low-CPU mode for Raspberry Pi kiosks.
- **Privacy by default.** Notes are copied only if allow-listed. Anything matching exclude words, path rules or secret
  patterns (passwords, PINs, UK NI and NHS numbers, card numbers, API keys) is left out and reported. Wiki jobs are told
  never to copy health details, IPs or tokens, and every run is snapshotted first.
- **Runs itself.** launchd runs a nightly import (no AI, seconds) and a weekly deep job that powers the GPU PC on through
  Home Assistant, pauses its image services, runs the LLM work, then restores everything and suspends it.

## Architecture

![Architecture](docs/architecture.svg)

| Part | Where | What |
|---|---|---|
| `tools/` | Mac | importer, indexer, hybrid recall, classifier, digests, notes sync, link repair, index builder, style sampler |
| `service/` | Mac | brain service (`server.py`), HUD graph, events and audio envelopes (`hud.py`), the HUD page (`hud.html`) |
| `schedules/` | Mac + Pi | nightly and weekly jobs, GPU PC wake/restore, snapshots, launchd installer, Pi export |
| `integrations/jarvis/` | assistant | `brain_client.py`: one call that builds the memory note for each reply |
| `integrations/wake-word/` | Mac | openWakeWord listener with auto-gain that runs a Shortcut and reports listening/idle to the HUD |
| `demo/` | anywhere | builds a fake vault for trying the HUD and for the tests |

## Quick start: try the HUD on demo data

```bash
git clone https://github.com/nareshconda/jarvis-brain && cd jarvis-brain
python3 demo/make_demo_vault.py /tmp/demo-vault
printf 'TOKEN=demo\nVAULT=/tmp/demo-vault\nBRAIN_TOOLS=%s/tools\nPORT=8787\n' "$PWD" > /tmp/demo.env
ASK_ENV=/tmp/demo.env python3 service/server.py
```

Open <http://127.0.0.1:8787/hud?token=demo>, then make it speak from another terminal (needs `ffmpeg` or macOS `afconvert`):

```bash
curl -F "file=@some-reply.mp3" -F "text=Good evening. All systems nominal." "http://127.0.0.1:8787/speak?token=demo"
curl "http://127.0.0.1:8787/event?type=listening&token=demo"
```

## Full setup

**Requirements:** Python 3.10+ (standard library only), [Ollama](https://ollama.com) with `nomic-embed-text`, and
[Hermes Agent](https://hermes-agent.nousresearch.com) for the wiki. Optional: a GPU PC with a 64k-context Qwen model
(`config/Modelfile.brain-qwen`), Home Assistant to wake it, Syncthing to carry the vault to phones.

1. **Config.** Copy `config/brain.env.example` to `~/.config/mac-brain/brain.env`, and the `config/*.txt.example` notes
   rules to `~/.config/mac-brain/` without the `.example` suffix. Copy `config/ask.env.example` to `service/ask.env` and set
   a long random `TOKEN`.
2. **Import and index.**
   ```bash
   cd tools
   python3 brain_import.py --claude ~/exports/claude/conversations.json --chatgpt ~/exports/chatgpt \
       --gemini "~/exports/Takeout/My Activity/Gemini Apps/My Activity.html" --claude-code ~/.claude/projects
   python3 brain_index.py
   python3 brain_recall.py "how did I fix the k3s disk pressure"
   ```
3. **Wiki.** Create two Hermes profiles, a light one for everyday questions and `brain-deep` on the GPU model. Point each at
   the vault with `WIKI_PATH` and set `context_length: 65536` in its `config.yaml`, since Hermes needs at least 64k. Then run
   `python3 brain_classify.py`, `python3 brain_digest.py` and `schedules/brain-digest-fill.sh`.
4. **Service.** Run `python3 service/server.py` under launchd (or systemd) and check `/health`.
5. **Schedules.** `schedules/install-schedules.sh` installs the nightly and weekly launchd jobs. On the Pi, add
   `schedules/brain-pi-export.sh` to cron about 15 minutes before the nightly job.
6. **Assistant.** Copy `integrations/jarvis/brain_client.py` next to your assistant, set `BRAIN_ASK_URL` and
   `BRAIN_ASK_TOKEN`, and add `brain_recall_block(chat_id, text, is_voice)` to the system messages you build for each reply.

### Making the HUD react to the assistant's voice

Whatever plays the reply audio should also POST it to the service just before playback, as a form with a `file` part
(the audio) and a `text` part (the reply, for subtitles):

```
POST /speak?token=…     multipart/form-data: file=<reply.mp3>, text=<reply text>
```

With an Apple Shortcut, that's one *Get Contents of URL* action (Method POST, Request Body Form) between downloading the
reply audio and *Play Sound*. Wrap it in *If Device Model is Mac* if the same Shortcut also runs on a phone away from home.
The wake-word listener sends `listening` and `idle` events on its own.

HUD link options: `glow`, `subsize`, `sublag`, `lag`, `gravity`, `ring=0`, `subs=0`, `minimal=1`, `follow=0`, and
`lite=1` (6 fps at rest, 20 while speaking: about 4% of one core instead of 27% in testing).

## Endpoints

| Endpoint | Purpose |
|---|---|
| `GET /recall?q=&k=&source=&sort=recent` | similar past questions (hybrid search), optionally from one app or newest first |
| `GET /context?q=` | `me.md` plus the best-matching wiki pages |
| `GET /notes?q=` | best-matching synced notes, with their text |
| `GET /style` | writing-style samples, for drafting in the owner's voice |
| `GET /ask?q=` | short answer from a small local model, using only the wiki |
| `GET /graph` | the memory as nodes and links, for the HUD |
| `GET /events` | Server-Sent Events: `listening`, `recall`, `speaking`, `idle` |
| `POST /speak` | reply audio (and text): measures loudness, tells every HUD to pulse |
| `GET /desk/state`, `POST /desk/cmd` | what the [Jarvis](https://github.com/nareshconda/jarvis) voice program is doing, and its mute button |
| `GET /event?type=` | `listening`, `thinking` or `idle`, from the wake-word listener |

All endpoints except `/health`, `/hud` and `/static` need the token (`X-Token` header or `token=` parameter).

## Tests

```bash
pip install pytest && pytest -q
```

The tests build a demo vault, run the real service, import and index a small Claude export against a stand-in embedding
server, check that every graph node connects to the core, and verify the voice envelope, the form upload and the live
event stream. CI runs them on Python 3.10, 3.12 and 3.13.

## Design notes

- **Plain files first.** The archive and wiki are Markdown in an Obsidian vault, so they're readable, diffable and
  syncable without the service. SQLite is only the search index and can be rebuilt at any time.
- **Two model tiers.** Nightly work needs no model at all. A small always-loaded model answers quick questions. The large
  model runs once a week on hardware that's otherwise asleep or busy generating images.
- **The model only gets to edit pages.** Archive, sources and tools are read-only to the agent, links are repaired and the
  index rebuilt by scripts after every run, and a snapshot is taken before each job.
- **Measured, not guessed.** The HUD pulses with the real synthesised speech instead of a microphone, so it stays in sync
  wherever it's displayed.

## Licence

MIT. Bundles [force-graph](https://github.com/vasturiano/force-graph) (MIT) so the HUD works offline.
