# Skydive-mini

> **Unofficial project.** Inspired by ChatGPT Skydive and
> [Freefall](https://github.com/walidboulanouar/freefall). Not affiliated
> with, endorsed by, or connected to OpenAI or the Freefall project. See
> [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) for attribution.

A minimal, hackable clone of ChatGPT Skydive's core idea — a computer-use
agent that watches your screen and acts on it — now with **Freefall's core
features** ported in: line-command grammar, safety gate, typed-text
scrubbing, instant commands, input guard and modes.

**Loop:** capture screen → ask a vision model for command **lines** → run
each line through the safety gate → execute with tagged native input →
repeat until `done`, `fail`, you press **ESC twice**, or max steps.

## Freefall features included

| Feature | What it does | Where |
|---|---|---|
| Line-command grammar | One command per line (`move X Y`, `click X Y`, `type "..."`, `press ctrl+s`, `open "Notepad"`, `wait MS`, `done "..."`); lenient parsing (bullets, code fences, `click(10,20)`, smart quotes) | `commands.py` |
| Safety gate | Asks before risky actions: typed text mentioning send/delete/pay/credentials, line breaks in typed text, close/quit key combos (alt+f4, ctrl+w, ctrl+q, shift+delete). Hard-denies `curl x \| sh`-style and destructive shell text. Credentials/payments always ask, even with confirmations off | `safety.py` |
| Typed-text scrubbing | Typed content never reaches logs or history — only `[typed 12 chars: password]` | `typed_text.py` |
| Input guard ("your input wins") | `drive` mode: any physical mouse/keyboard input stops the agent. Agent's own events are tagged via SendInput `dwExtraInfo` and ignored | `wininput.py` |
| Instant commands | `scroll down`, `page down`, `next tab`, `zoom in`, `press ctrl+t`, `open notepad`, `again` run locally with **no model call** | `instant.py` |
| Modes | `background` (default), `drive` (your input stops it), `guide` (show, never act), plus `--dry-run` | `agent.py`, GUI dropdown |
| Voice I/O | 🎤 speech-to-text task input (local Whisper — offline), TTS outcomes (`say` command speaks mid-task) | `voice.py` |
| Agent cursor | Skydive's own on-screen cursor: a click-through marker shows where the agent moves, with a ripple on every click; hides when the agent goes quiet (`"agent_cursor": false` to disable) | `cursor.py` |
| Multi-monitor | The agent captures the monitor that contains the focused window (so it sees apps/browser on any screen), and clicks are mapped across the whole virtual desktop — including monitors with negative coordinates | `agent.py`, `wininput.py`, `actions.py` |

## Files

| File | Purpose |
|---|---|
| `agent.py` | CLI + agent loop (perceive → decide → act), modes, instant commands |
| `commands.py` | Line-command grammar parser (ported from Freefall) |
| `instant.py` | Instant command matching (no model call) |
| `safety.py` | Safety gate: allow / confirm / deny |
| `typed_text.py` | Typed-text scrubbing (ported from Freefall) |
| `wininput.py` | Tagged SendInput injection + physical-input guard hooks |
| `actions.py` | Executes command lines (native when available, pyautogui fallback) |
| `vision.py` | OpenAI-compatible vision client (LM Studio, OpenAI, ollama, ...) |
| `overlay.py` | Always-on-top HUD showing the current action + Stop button |
| `gui.py` | Double-click GUI: Agent tab (task box, one big START/STOP button, mode dropdown, safety-gate dialogs) + Settings tab (model picker, drive search, learn mode, taught-name manager) |
| `blob.py` | Floating blob overlay: minimize the window and Skydive becomes an animated blob (idle / listening / speaking) with a live transcript box |
| `voice.py` | Speech-to-text (mic → local Whisper, offline; Google optional) and text-to-speech (Windows SAPI) |
| `wizard.py`, `setup_ui.py`, `setup_text.py` | Six-step configuration for the installer and Settings |
| `config.json` | Default endpoint / model / limits / mode |
| `learned_aliases.json` | Names you taught the app (created on first teach; next to the exe) |

## Setup

```bash
pip install -r requirements.txt
```

### Install or run setup

Download [the Windows installer](https://github.com/Esk7lled/skydive-mini/releases/latest/download/Skydive-Mini-setup.exe) or the portable ZIP from [Releases](https://github.com/Esk7lled/skydive-mini/releases). The installer includes the Python runtime. Source builds require Python dependencies and a C++ compiler for llama.cpp.

The wizard opens after installation or on first launch. Reopen it from Settings or run `skydive-mini.exe --setup`. Choose a language, check the live mic meter and playback, preview SAPI voices, and select a vision model. The scanner checks common local folders, Hugging Face caches, LM Studio and Ollama. A raw SafeTensors file requires a compatible server. The catalog downloads version-pinned Qwen3-VL model and projector pairs with SHA-256 checks. Retry a cancelled download to resume where supported.

The last page controls prompts for commands and possible file sharing. A click in another program has no reliable upload label, so stricter protection can prompt on ordinary clicks too. See [privacy](PRIVACY.txt) and [build and signing instructions](RELEASE.md).

Installed settings and aliases live in `%LOCALAPPDATA%\Skydive Mini\Settings`. The source and portable versions use their own folder. Keep personal settings out of commits. Keys belong in Windows Credential Manager and are scoped to the API base URL. The app migrates legacy keys from JSON on read.

Voice needs: `faster-whisper`, `sounddevice`, `numpy` (speech-to-text —
local Whisper, fully offline after the first model download) and
`pyttsx3` (text-to-speech, uses installed Windows SAPI voices — offline).
Note: PyAudio has no Python 3.14 wheels yet, so we capture the mic with
`sounddevice` instead.

Point it at any OpenAI-compatible server with a **vision-capable** model:

- **LM Studio (local):** `lms server start`, then use
  `http://localhost:1234/v1` (default in `config.json`).
- **OpenAI or Anthropic** — use Online services in setup, supply a provider API key and choose a vision model.

### Choosing the model

`config.json` pins the model (`"model": "qwen3-vl-8b"` — a ~6 GB vision
model built for GUI agent work). Empty string = auto-pick (prefers
vision-capable names, skips audio/image-gen models). If LM Studio evicts
the model from memory, the *first* request is slow while it JIT-loads.
Want lighter? `"model": "qwen3-vl-2b"` (~1.9 GB).

### Running the model directly (no LM Studio)

Set `"inference": "direct"` in `config.json` (or flip **Run model: directly
(in-process)** in Settings) and Skydive loads the GGUF file itself via
`llama-cpp-python` — no server, no LM Studio, works fully offline. Model
names are resolved against `~/.lmstudio/models` (so any GGUF you have
downloaded works), or point `"gguf"` at an explicit `.gguf` path.

- Direct mode currently runs **CPU-only** (the bundled llama.cpp build has
  no CUDA). Qwen3-VL models are usable; very large models will be slow and
  may page if they exceed free RAM.
- Only architectures the bundled llama.cpp supports can load directly.
  Qwen3-VL / Qwen3 / Qwen3.8 work; newer architectures (e.g. Qwen4) need
  a newer llama.cpp — use `"inference": "http"` with LM Studio for those.
- Extra keys: `"n_gpu_layers"` (default -1), `"n_ctx"` (default 8192),
  `"main_gpu"`. CLI: `--inference direct|http`, `--gguf PATH`.

## Usage

**Double-click `skydive-mini.exe`** (or run `python agent.py` with no
arguments) to open the GUI window. One big **▶ START** button begins
continuous listening — just talk, and every utterance runs as a task
(no START press needed per task). It turns into **■ STOP** while active.
You can also type a task and press Enter. Stop with the STOP button or
ESC twice. **Minimize the window** and Skydive shrinks into a floating
animated blob (it pulses cyan while listening, glows while speaking) with
a small transcript box underneath.

```bash
# CLI: real run (agent will actually control your mouse/keyboard!)
python agent.py --task "Open Notepad and type hello world"

# Modes: background (default) | drive (your input stops it) | guide (show only)
python agent.py --task "..." --mode drive
python agent.py --task "..." --mode guide

# See what it would do, without doing it
python agent.py --task "..." --dry-run

# Scripted demo, no model needed
python agent.py --task "demo" --mock

# Console only, no HUD window
python agent.py --task "..." --headless

# Voice: task comes from your microphone
python agent.py --voice --dry-run

# Speak the final outcome aloud
python agent.py --task "..." --speak

# Turn the safety gate off (credentials/payments still ask)
python agent.py --task "..." --no-confirmations
```

### Instant commands (no model call)

These tasks run locally in ~1 ms without touching the model:

- `scroll up` / `scroll down 5` / `page down` / `scroll down 2 pages`
- `next tab` / `previous tab`
- `zoom in` / `zoom out`
- `find` / `go back` / `go forward` / `reload` / `new tab` / `undo`
- `press ctrl+t`
- `click` / `double click` / `right click` (at the pointer)
- `type hello` / `open notepad`
- `again` (repeat the last scroll within 15 s)

Anything longer or task-shaped ("open the settings and turn on dark mode")
goes to the model as usual.

## Safety

- **ESC twice** within 1 second stops the agent (global hook).
- **drive mode:** any physical mouse/keyboard input stops the agent —
  "your input wins". The agent's own injected events are tagged and ignored.
- **Safety gate:** risky actions ask first (GUI dialog or terminal prompt);
  no answer counts as "no". Typed text is never logged, only its length/kind.
- **guide mode:** the agent may only say/note/point — it never acts.
- **pyautogui failsafe** (fallback path): slamming the mouse into a screen
  corner aborts.

## Voice mode

- **GUI:** press the big **▶ START** button once — the mic stays open and
  every utterance runs as a task automatically (no per-task press needed).
  The button flips to **■ STOP** while active. With "Speak outcomes aloud"
  ticked, DONE/FAIL/STOPPED messages are read out via Windows SAPI; untick
  it and the blob's transcript box shows the text only.
- **Continuous listening:** while listening, every utterance is transcribed
  and routed: while a task is running it becomes a "USER SPOKE" note in the
  model's prompt (the agent adapts mid-task); while idle it starts a new
  task. The agent's own TTS output is ignored (no echo loops).
- **Spoken app names:** "open microsoft paint" → Paint, "open file manager"
  → File Explorer, "open youtube" → youtube.com in your browser. Informal
  or mangled names are mapped by an alias table + fuzzy matching
  (`actions.py`), and the system prompt teaches the model the same.
- **Settings tab & learn mode:** the window now has an **⚙ Settings** tab.
  Tick **🧠 Remember new names** and Skydive will ask *what* an unknown
  spoken name means the first time you say it, then remember it forever
  (`learned_aliases.json` next to the exe). This teaches it new websites
  *and* app actions. You can also add/remove taught names manually in the
  same tab.
- **Model picker:** the Settings tab has a **MODEL** section — change the
  model, API base URL and API key (any OpenAI-compatible endpoint: LM
  Studio, ollama, OpenAI, OpenRouter, ...). **🔍 Search drive** scans your
  disk for usable model files (`.gguf` / `.ggml` / `.safetensors`) and lists
  them; the **‹ / ⌄ / ›** caret expands the available-models list (server +
  drive-found) — press it until the arrow points down (⌄) to see the list,
  press again to collapse. Hit **use** on a row, then **💾 Save** to keep it.
- **Top-100 name resolution:** the alias table covers ~160 spoken names —
  the most-used websites (google, youtube, tiktok, whatsapp, instagram,
  chatgpt, amazon, netflix, spotify, reddit, wikipedia, github, ...) and
  common apps (browsers, VS Code, terminal, Discord, Telegram, Steam,
  Spotify, Windows settings pages, ...). Websites open in your default
  browser; apps open natively. Fuzzy matching handles speech mishears
  ("fil manager" → File Explorer).
- **Barge-in:** talk over the agent's voice and it stops listening-to-itself
  and listens-to-you instead (energy-based watchdog; `"barge_in": true` in
  config.json, toggleable in Settings). An echo guard drops transcripts of the
  agent's own voice leaking through your speakers.
- **UI sounds (optional, off by default):** a chime on task done, a low tone
  on failure (`"sounds": true` in config.json, toggleable in Settings).
- **CLI:** `--voice` records the mic until you stop talking and uses the
  transcript as the task; `--speak` reads the outcome aloud.
- The model can also speak mid-task with a `say "..."` command line.
- **Offline speech-to-text:** the default engine is local Whisper
  (`faster-whisper`, `base` model, ~145 MB). The first time you use it,
  the model downloads from Hugging Face and is cached — after that,
  speech-to-text works with no internet at all. Pick a different size with
  the `whisper_model` config key (`tiny`, `base`, `small`, ...).
- **Google fallback:** `--stt google` (or `"stt": "google"` in
  config.json) uses the free Google Web Speech endpoint instead — smaller,
  but needs internet.
- **Language:** `--language no` (or any code) forces a language; the
  default auto-detects (whisper engine).

## Self-test

```bash
python agent.py --selftest        # or: skydive-mini.exe --selftest
```

Runs the whole test suite headless — no mic, no model, nothing is executed:
command parser, app/website resolver, coordinate mapping, clipboard
round-trip, model-JSON conversion, and a mock agent end-to-end run
(scripted `MOCK_SCRIPT` in dry-run mode). Exits non-zero on failure, so it
doubles as a CI check.

## Settings (config.json)

| Key | Default | What it does |
|---|---|---|
| `base_url` | `http://localhost:1234/v1` | Any OpenAI-compatible endpoint |
| `model` | `qwen/qwen3-vl-2b` | Model id; `""` = auto-pick |
| `coordinate_mode` | `auto` | Force the coordinate system: `auto` (name heuristic), `normalized` (model emits 0–1000), or `pixels` (model emits real pixels). Set this if clicks land in the wrong place with a model whose coordinate space differs from its name |
| `api_format` | `openai` | OpenAI-compatible or `anthropic` Messages format |
| `auto_update` | `true` | Check GitHub for signed releases at startup |
| `ask_commands`, `ask_files` | enabled in setup | Ask about commands and potential file sharing |
| `voice_speed`, `voice_volume` | 190, 100 | Speech rate and volume percentage |
| `max_image_width` | `1280` | Screenshots are downscaled to this width |
| `max_steps` | `60` | Agent loop cap per task |
| `action_delay` | `0.35` | Base pause between actions (adaptive: skipped when the screen changed or the model was slow) |
| `fps` | `1` | Target frame rate for the agent loop (frames per second). `0` = unlimited (event-driven). The model call is blocking, so this is a floor: it stops the loop running faster than the target but cannot make a slow model faster |
| `history_size` | `12` | Command lines kept in the model's context |
| `mode` | `background` | `background` / `drive` / `guide` |
| `confirmations` | `true` | Safety gate on/off (credentials always ask) |
| `stt` | `whisper` | `whisper` (offline) or `google` (needs internet) |
| `whisper_model` | `base` | `tiny` / `base` / `small` / `medium` |
| `language` | `null` | Pin the spoken language (`"en"`, `"no"`, ...); null = auto |
| `agent_cursor` | `true` | Show the agent's own on-screen cursor |
| `learn_mode` | `false` | Ask + remember unknown spoken names |
| `barge_in` | `true` | Stop the TTS when you talk over it |
| `bargein_rms` | `1500` | Mic energy threshold for barge-in |
| `sounds` | `false` | UI chime/tone feedback |
| `window_geometry` | auto | Launcher window position/size memory |
| `blob_pos` | auto | Floating blob position memory |

## License

MIT — see [LICENSE](LICENSE). Parts of this project are derivatives of
[Freefall](https://github.com/walidboulanouar/freefall) (MIT, © 2026
Freefall contributors); attribution and the full license text live in
[THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).