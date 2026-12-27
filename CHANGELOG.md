# Changelog

All notable changes to Skydive-mini are documented here.

## [0.2.0] — Desktop redesign, local acceleration and reliability

Skydive Mini 0.2.0 adds a redesigned launcher, a live voice panel, and optional GPU acceleration for local vision models.

- Start a voice session or type a task from the new sidebar layout. Choose Background, Drive, or Guide mode.
- Watch live speech previews, interrupt tasks, and track progress in the floating panel.
- Use adaptive screen waits, fresh screenshots after actions, optional planning and verification models, and improved recovery from interrupted tasks.
- Open known apps directly and inspect recent performance in Diagnostics.

### Enable local acceleration

Under **Settings → Behavior**, turn on local CUDA for the primary GGUF model and restart the app. This option uses a compatible LM Studio CUDA 12 backend already installed on your PC and a local vision model with its matching projector. The worker listens only on localhost. If startup fails, Skydive tries the built-in local runtime. GPU runtimes and model weights are separate downloads.

Existing installations keep their own preferences. You can also enable faster speech recognition and direct opening of known apps in Behavior.

### Added
- **Task planning** — multi-part tasks are tracked as subgoals; an early
  `done` is rejected once and a subgoal that fails 3 times ends the task
  with an honest FAIL naming the subgoal.
- **Outcome verification** — after `open`, the agent checks a new window
  actually appeared; after typing a URL and pressing Enter, it checks the
  foreground title. Unverified results are fed back to the model.
- **Performance counters** — real capture / model / time-to-first-token /
  execute timings in `agent.PERF`, shown in the new Diagnostics tab.
- **8-tab main window** — Agent, Activity (privacy-preserving task
  history), Models (capabilities + hardware), Voice, Memory, Diagnostics,
  Settings, About.
- **Blob states** — observing, acting, waiting (confirmation), paused,
  error and offline, in addition to idle/listening/working/speaking.
- **Win32 hierarchy probe** (`uia.py`, `"uia": true`, off by default) —
  read-only window/control enumeration as supplementary prompt context.
- **`capture_region`** — high-resolution sub-rectangle captures using the
  same coordinate contract as full-monitor captures.
- **Versioned memory store** — `{"version": 1, "aliases": …}` with legacy
  flat-format migration, sensitive-target guard (card numbers, PINs,
  credential keywords), and clear/export helpers.
- **Benchmark battery** (`benchmark.py`) — scripted-model, dry-run
  scenarios: instant commands, Paint circle, Paint house with scenery,
  aim/typing/memory fixtures, plus real capture timing.

### Fixed
- Held keys are now released promptly when the user stops mid-response,
  not only when the task ends.
- Terminal FAIL status is now posted consistently when error exhaustion
  ends a task.
- Blob transcript no longer echoes the user's words (`You: …`) — it
  shows only the assistant's replies.
- Settings "Search drive" now scans known model stores via
  `catalog.scan` instead of walking all of `C:\`.
- Language picker is now English first, then alphabetical by English name.

### Changed
- Explicit result classification (`actions.classify_result`) distinguishes
  safety refusals from retryable errors in the agent loop.
- Voice and memory controls moved from Settings into single-source Voice
  and Memory tabs.
- README rewritten to match current behavior and verified defaults.

### Tests
- Self-test suite: 22 → **43 checks**, all passing (source and packaged
  exe). `test_setup`: 7/7. Benchmark results in `TEST_REPORT.md`.

## [0.1.0] — Windows setup and signed updates

- Six-screen setup with local language flags, microphone playback, voice controls, hardware-aware model discovery, verified downloads, provider settings and confirmation controls.
- Per-user Windows installer and portable archive, credential migration, signed update checks and a Windows release workflow.

### Earlier development — first setup wizard

### Changed
- **Setup wizard redesigned into a real wizard** — the previous version was
  effectively a settings form. It is now a five-step guided flow: **Welcome**
  (branding + feather icon) → **Detecting your system** (live background scan
  of mic devices, TTS voices, GGUF models on disk, LM Studio reachability,
  internet and RAM, each ticking ✓/✗ as it finishes) → **Your choices**
  (pre-filled from the scan, ★ recommended badges on rows detection had an
  opinion on; Whisper size scales with RAM; direct mode recommended when GGUF
  files exist, HTTP when a server answers) → **Validate** (mic, TTS and a
  one-question model ping in one place) → **Ready** (summary + Launch).
  New pure, selftested helpers: `detect_environment` (injectable probes),
  `recommend`, `best_gguf_model`, `total_ram_gb`.
- The feather PNG is now bundled into the executable (`assets/`) so the
  welcome screen shows the real icon artwork.

### Earlier development — reliability pass (2026-12-26)

### Added
- **First-run setup wizard** (`wizard.py`) — a 6-step dark-themed walkthrough
  (language → speech input + mic test → voice output + test → model/inference
  → safety & behaviour → summary). Shown automatically on first launch and
  re-runnable from Settings → 🧙 Setup wizard… Writes the same config.json
  keys as the Settings tab via the pure, selftested `apply_selections` merge.
- **Persisted voice/safety toggles** — "Speak outcomes aloud" and "Ask before
  risky actions" on the Agent tab now save to `config.json` (`speak_outcome`,
  `confirmations`) instead of resetting every launch.

### Fixed
- **Echo guard / TTS tail used the wall clock** — `voice.py` mixed
  `time.time()` with `time.monotonic()`; an NTP resync, DST change or manual
  clock adjustment could disable the echo guard or wedge the mic shut. All
  voice timing is now monotonic.
- **Bare `400 Bad Request` from the model server** — the vision client now
  appends the server's error body to the exception, so the real reason
  (e.g. "model does not support images", context overflow, bad model id)
  shows in the status bar instead of an opaque status code.
- **Config / learned-alias corruption** — both JSON stores are now written
  atomically (temp file + `os.replace`), so a reader never sees a
  half-written file and a crash mid-write cannot corrupt personal settings
  or taught aliases.

### Changed
- **Multi-part tasks** — tasks that bundle several actions ("open youtube
  and search for X") now carry a checklist reminder in the model context
  ("say done only when EVERY part is visibly complete"), reducing early
  "done" from small models.
- Dropped the dead `frame_h` parameter from `instant._scroll_lines`.

### Tests
- selftest: 17 → 20 checks (monotonic-clock regression, multi-part note,
  HTTP error detail, atomic JSON persistence).

### Earlier development — voice feel, testing & robustness pass

### Added
- **Direct in-process model execution** — `"inference": "direct"` (or the
  **Run model** radiobuttons in Settings) loads GGUF models inside the app
  via `llama-cpp-python`; no LM Studio / HTTP server needed, fully offline.
  Model names resolve against `~/.lmstudio/models`; new config keys
  `inference`, `gguf`, `n_gpu_layers`, `n_ctx`, `main_gpu`; CLI flags
  `--inference`, `--gguf`. Only architectures the bundled llama.cpp
  supports load directly (Qwen3-VL/Qwen3/Qwen3.8 yes; Qwen4 no — use HTTP
  mode for those). Direct mode is CPU-only in the bundled build.
- **Barge-in** — talk over the agent's voice and the TTS stops and listens
  to you instead (energy watchdog + generation counter; `barge_in` setting,
  toggleable in Settings). Sentence-granular interruption, no new deps.
- **Echo guard** — transcripts of the agent's own voice leaking through the
  speakers are dropped instead of being treated as new instructions.
- **UI sounds (off by default)** — chime on task done, low tone on failure
  (`sounds` setting, toggleable in Settings; built-in beeps, no audio deps).
- **`--selftest` flag** — headless test suite: command parser, app/website
  resolver, coordinate mapping, clipboard round-trip, model-JSON conversion,
  and a mock agent end-to-end run. Exits non-zero on failure (CI-friendly).
- **Per-response command cap** (`MAX_COMMANDS_PER_RESPONSE = 40`) — small
  vision models sometimes degenerate into emitting the same click hundreds of
  times in one reply (observed with qwen3-vl-2b on "draw a circle in
  Paint"). The cap keeps the agent responsive and feeds the truncation back
  to the model so it can adapt.
- **Settings table in README** — every config.json key documented.

### Fixed
- **Clipboard save/restore returned garbage** — `c_wchar_p.from_address(...)`
  wrote a *pointer* into the clipboard block instead of the string; now uses
  `memmove` (write) and `wstring_at` (read). Unicode round-trips verified.
- **`scroll up` scrolled down** — the parser ignored direction words; both
  `scroll up` and `scroll down` produced dy=-3. Direction words are now
  honoured (DY positive = up, matching the wheel convention).
- **`json_action_to_line` dropped `press` actions** — models that emit
  `{"action": "press", ...}` got `None`; now accepted alongside `key`.
- **Opened apps stayed behind the user's window** — a background process
  cannot raise its window with `SetForegroundWindow` alone (Windows foreground
  lock silently ignores it), so `open "paint"` launched Paint *behind* whatever
  the user was looking at and every subsequent click landed on the wrong
  window. `open` now snapshots the window list, waits for the new window, and
  forces it to the foreground via the `AttachThreadInput` trick
  (`wininput.force_foreground` / `activate_app_window`). Verified: Paint now
  comes to the front and clicks/drag land on it.

### Earlier development — performance & polish pass

### Added
- **DPI awareness** — the launcher is now per-monitor DPI aware, so the UI
  renders crisply on high-resolution displays instead of being bitmap-scaled
  by Windows.
- **Window position memory** — the launcher remembers its size/position
  between runs (`window_geometry` in `config.json`).
- **Blob position memory + drag** — the floating blob can be dragged anywhere
  and remembers where you put it (`blob_pos` in `config.json`). A plain click
  still restores the main window.
- **Blob right-click menu** — Restore window / Stop task / Toggle voice /
  Reset position / Quit.
- **Global hotkeys** — `Ctrl+Alt+S` toggles listening, `Ctrl+Alt+X` stops the
  current task, even while the window is hidden or minimized.
- **Hover states** on the big START/STOP button.
- **Pulsing START button** — gently pulses while a task/listening is active so
  you can see at a glance that Skydive is live.
- **Color-coded status bar** — red = failure, green = done, cyan = listening,
  amber = info.
- **Whisper model picker** in Settings (`tiny` / `base` / `small` / `medium`)
  so you can trade speed for accuracy.
- **Screen-change detection** — the agent now tells the model each step whether
  the screen changed since the last action (cheap 16×16 perceptual hash), which
  helps it notice when an action had no effect and adapt.
- **Crash log** — unhandled agent crashes are appended to
  `%APPDATA%/skydive-mini/crash.log` for post-mortem diagnosis.
- **Benchmark harness** — `benchmarks/bench_startup.py` measures exe cold-start
  time.

### Changed
- Unified the launcher color palette behind theme constants (`BG`, `SURFACE`,
  `FG`, `MUTED`, `DIM`, `ACCENT`, `GREEN`, `RED`, `BLUE`, `FONT`).
- Smaller exe: dropped unused packages (matplotlib/scipy/pandas/etc.) and
  enabled bytecode optimization — ~222 MB → ~208 MB.

### Baseline benchmarks
- Cold start (onefile exe, first window visible): **~3.0–3.2 s** average.
- Exe size: **~208 MB** (was ~222 MB).