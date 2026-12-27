# Skydive-mini — Architecture

Unofficial, independent desktop AI assistant. Dark-themed Windows app:
speak or type a task → the agent observes the screen → plans → acts
through a safety gate → verifies → reports. Offline-capable via local
Whisper STT and direct in-process GGUF inference.

## Component map

```
gui.py (Launcher, Tk) ──► agent.run_agent ──► _run_task loop
   │                        │                    │
   │                        ├─► EscKiller       ├─► capture_screen (GDI)
   │                        ├─► wininput.InputGuard (drive mode)
   │                        └─► actions.Context
   │
   ├─► voice.ContinuousListener ──► finals → _on_voice → _utterances / _voice_queue
   ├─► blob.BlobOverlay (minimized state)
   ├─► updates.UpdateUI (signed GitHub releases)
   └─► setup_ui.SetupWizard (first run / Settings)

_run_task per step:
  perceive (capture_screen → _mask_overlay → _frame_hash)
  decide   (_response → _planned_stream → _commands → scale_command)
  act      (actions.execute_command → safety gate → _dispatch → wininput/pyautogui)
  verify   (_wait_for_stability, focus-change check, repeat blocking)
```

## Key modules

| Module | Responsibility |
|---|---|
| `agent.py` | Agent loop, capture, coordinate scaling, streaming, planning, CLI/GUI entry |
| `commands.py` | Line-command grammar parser (lenient; caps: 40 cmds/response, 10 s wait, 2000 type chars) |
| `instant.py` | Pre-model instant commands (scroll/tabs/zoom/open/type/press/again) — safety-gated |
| `actions.py` | Command execution, app/website alias resolution, learned aliases, clipboard save/restore |
| `safety.py` | allow / confirm / deny gate; file-sharing heuristics |
| `typed_text.py` | Scrubbing of typed values from logs/history/model feedback |
| `wininput.py` | Tagged SendInput injection (`dwExtraInfo = "SKYD"`), physical-input guard hooks, foreground activation |
| `vision.py` | OpenAI-compatible + Anthropic vision clients, streaming, error-body surfacing |
| `localmodel.py` | Direct in-process GGUF via llama-cpp-python (`find_gguf`, `find_mmproj`, `LocalModelClient`) |
| `voice.py` | Whisper STT (faster-whisper), SAPI TTS, VAD, barge-in, echo guard |
| `gui.py` | Launcher: Agent + Settings tabs, START→STOP toggle, model picker, learn mode |
| `blob.py` | Floating blob overlay (minimized state, mic meter, transcript) |
| `cursor.py` | Layered click-through agent cursor + click ripple |
| `overlay.py` | Headless/CLI HUD (status + STOP) |
| `catalog.py` | Model discovery (`scan`), pinned downloads, hardware detection, `test_model` |
| `wizard.py` / `setup_ui.py` / `setup_text.py` | Six-step setup wizard + localization |
| `preferences.py` | Config boundary; credentials in Windows Credential Manager, scoped per base URL |
| `updates.py` | Ed25519-signed release verification, download, install |
| `theme.py` | Shared dark palette |

## Data flow & state

- **Config**: `preferences.directory()` — `%LOCALAPPDATA%\Skydive Mini\Settings`
  for installed builds, source folder otherwise. `preferences.read` migrates
  legacy `api_key` from JSON into Credential Manager; `save` merges and
  validates endpoints (HTTPS required for remote).
- **Learned aliases**: `learned_aliases.json` next to the config, atomic
  writes via `actions.atomic_write_json`.
- **Agent state**: per-task `history`, `prev_hash`, `last_action`,
  `blocked_repeats`, `consecutive_errors`, `model_errors`. No global
  mutable state except `_coord_mode_override` (set once per task) and
  `actions._ctx`.
- **Threading**: GUI poll (100 ms) drains queues; agent runs on its own
  thread; model streaming via reader thread + bounded queue (maxsize 64);
  voice capture on its own thread with a bounded frame queue (300).
  All Tk widget updates go through `after`/queues, never direct calls
  from worker threads.

## Safety invariants

- Every action path goes through `actions.execute_command` → `safety`.
- Guide mode: only `say`/`note`/`point`. Dry-run: never executes.
- Refusals and dispatch failures return `ERROR:`-prefixed results; the
  agent loop breaks the current response on any `ERROR:` result and
  stops the task on safety refusals.
- Stop: STOP button, double-ESC (`EscKiller`), drive-mode physical input
  (`InputGuard`). Cancellation releases held keys via
  `Context.release_held()` on every exit path.
- Typed text is scrubbed before reaching logs, history, or the model.

## Coordinate systems

- Models may emit normalized 0–1000 coordinates (Qwen3-VL heuristic) or
  real pixels. `coordinate_mode` config: `auto` | `normalized` | `pixels`.
- `scale_command` maps model coordinates → physical pixels using the
  capture scale and monitor origin; out-of-range raises `InvalidReply`.
- `wininput.mouse_move` maps physical pixels → 0–65535 normalized over
  the whole virtual desktop (`MOUSEEVENTF_VIRTUALDESK`), so negative
  monitor origins work.

## Inference backends

- **Direct** (`inference: direct`): `LocalModelClient` loads GGUF
  in-process via llama-cpp-python; `MTMDChatHandler` when an `mmproj`
  projector is present. CPU-only in the bundled build (CUDA unverified).
- **HTTP** (`inference: http`): `VisionClient` against any
  OpenAI-compatible server (LM Studio, OpenAI, Ollama…) or Anthropic
  Messages format. Streaming with non-stream fallback on 400/415/422/501.
- Optional second **planner** model on the same endpoint (off by default).

## Known limitations (honest)

- No task planner with subgoal tracking or outcome verification yet
  (Hours 3–4 of the 12-hour plan).
- No UI Automation; vision only.
- No GPU acceleration verified.
- `test_installer.py` cannot run in a profile with an existing install.
- Packaged GUI launch of the final trimmed exe not yet smoke-tested.
