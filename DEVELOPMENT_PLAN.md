# Skydive-mini — 12-Hour Development Plan (Detailed Execution Spec)

Goal: turn Skydive-mini into a reliable, fast, polished ChatGPT-Skydive-style
voice-controlled desktop assistant — without breaking what already works,
without weakening safety, and without publishing anything.

This document is the single source of truth for the 12-hour effort. If a
decision conflicts with it, update this file first, then code. `PROGRESS.md`
tracks actual completion; `TEST_REPORT.md` records every measurement.

---

## 0. What "ChatGPT Skydive" means here (and what we already have)

Skydive (ChatGPT's computer-use demo) is: speak → the agent watches the
screen → it moves a visible cursor, clicks/types, and talks back, in
real time, with the user able to interrupt at any moment.

| Capability | Skydive-mini today | Gap to close |
|---|---|---|
| Voice in (offline Whisper) | `voice.py` `ContinuousListener`, 20 ms VAD, previews, final-only dispatch | Echo/duplicates/barge-in races not yet proven under load |
| Voice out (SAPI) | `voice.py` `speak`/`play_voice`, barge-in watchdog, echo guard | Sentence-streaming not implemented |
| Screen observation | `agent.py` `_capture_scaled` (GDI), 1 fps, frame-hash change detection, overlay masking | No adaptive resolution/cropping; no UI Automation |
| Planning | `PLANNER_PROMPT` + `_planned_stream` (optional second model) | No subgoal tracking, no verification, no loop detection |
| Action execution | `actions.py` `execute_command` → safety gate → `wininput` tagged SendInput | Failure semantics unverified: does a refused action stop the plan? |
| Command grammar | `commands.py` line grammar, lenient parsing, caps | Parser robustness for malformed model output needs more tests |
| Instant commands | `instant.py` (scroll, tabs, zoom, open, type…) | Must stay safety-gated; expand only carefully |
| Safety | `safety.py` gate, `typed_text.py` scrubbing, guide/dry-run, double-ESC, drive-mode `InputGuard` | Must be preserved and re-tested after every phase |
| Cursor | `cursor.py` layered click-through pointer + ripple | Packaged rendering / negative coords not yet smoke-tested |
| Blob UI | `blob.py` expandable panel, mic meter, transcript | Missing states (observing/acting/waiting/paused/error/offline); shows `You: …` |
| Main GUI | `gui.py` Agent + Settings tabs, START→STOP toggle, model picker, learn mode | No Activity / Models / Voice / Memory / Diagnostics / About tabs |
| Models | Direct GGUF (`localmodel.py`) + HTTP (`vision.py`), `catalog.py` discovery/downloads | No capability model; GPU unverified; drive search walks all of `C:\` |
| Setup | `wizard.py` + `setup_ui.py` six-step wizard | Must be re-verified against `catalog.scan` after Hour 7 |
| Installer | `installer.iss`, `skydive-mini.spec`, GitHub Actions, signed updates | `test_installer.py` cannot run in this profile |
| Memory | Learned aliases (`actions.py` `_LEARNED`) | No inspect/edit/export/clear UI; no versioned store |

**Non-goals for these 12 hours:** no new inference backend from scratch,
no cloud service, no telemetry/analytics, no proprietary OpenAI assets,
no release publishing, no rewrite of the line-command grammar.

---

## 1. Global rules (apply to every hour)

### 1.1 Test discipline
- Baseline before any edit: `python selftest.py` (22/22) and
  `python -m unittest test_setup` (7/7). Record in `TEST_REPORT.md`.
- Every behavior change ships with a selftest check in `selftest.py`
  (headless, mocked, dry-run only — never real desktop input).
- Failing tests are fixed, never deleted. A test that cannot run in this
  environment is marked `Not tested` / `Requires Windows hardware` in
  `TEST_REPORT.md`, not silently skipped.
- Run the full suite after each hour's milestone, not just the new check.

### 1.2 Safety invariants (never regress)
- All action paths (model, instant, UI Automation, voice) go through
  `safety.py` via `actions.execute_command`. No side doors.
- Guide mode: only `say`/`note`/`point` — never act.
- Dry-run: never execute real input.
- Typed text is scrubbed by `typed_text.py` before any log/history/model
  feedback. Credentials/payments always confirm, even with
  `confirmations: false`.
- Screen content is untrusted data, never instructions.
- Stop controls (STOP button, double-ESC, drive-mode physical input)
  must work even during slow inference; cancellation propagates through
  the whole pipeline and held keys are always released.

### 1.3 Resource discipline
- Check free disk + RAM before any build, model load, or benchmark.
  Last verified: 82 GB free on C:. Do not build if headroom < 15 GB.
- Never run two large models simultaneously (planner + main, or two
  direct loads). Unload before loading.
- Never delete user data, unrelated temp folders, models, or the
  installed copy in the `d49037d8…` workspace. Back up before replacing
  any installed exe; verify SHA-256 after.
- Avoid repeating builds. The trimmed spec (no OpenCV, no PocketSphinx
  data, assertions kept) produced ~154 MB exe / ~358 MB unpacked.

### 1.4 Authorization
- No push, release, tag, or installer publish without explicit user
  authorization. Local commits are fine. GitHub token is in Windows
  Credential Manager — never print it, never commit it.
- Do not overwrite personal config, learned aliases, or credentials.
  `preferences.save` merges; `preferences.read` migrates legacy keys.

### 1.5 Documentation & tracking
- Update `PROGRESS.md` after every milestone (phase, completed, in
  progress, remaining, modified files, decisions, bugs, test results,
  build results, exact next step, blockers).
- `CHANGELOG.md` gets an entry per shipped change.
- README claims must be verified or marked "not yet tested".

### 1.6 Commit cadence
- One commit per verified milestone (fix + tests together). Message
  format: `area: what changed; selftest N/N`.
- If a change breaks the suite and cannot be fixed in 20 minutes, revert
  it (`git stash` / `git checkout -- <file>`) and record why in
  `PROGRESS.md`. Never leave the tree red at an hour boundary.

---

## 2. Hour-by-hour plan

### HOUR 1 — Phase 1 close-out: tracking + reproducible bug inventory
**Time split:** 0:00–0:20 tracking files · 0:20–0:50 re-read hot paths ·
0:50–1:00 bug list + baseline re-run.

**Entry criteria:** clean tree at `16b76d5`; baseline green (verified).

**Tasks:**
1. Create `DEVELOPMENT_PLAN.md` (this file), `PROGRESS.md`,
   `ARCHITECTURE.md`, `TEST_REPORT.md`; add `CHANGELOG.md` entry.
2. Re-read in full: `agent.py` `_run_task` (per-command loop, focus-change
   check, overlay-target rejection, repeat-on-unchanged-screen, `wait`
   via `stop_event.wait`, `_wait_for_stability`, terminal DONE/FAIL,
   exception backoff `min(15, 2**(model_errors-1))`, stall detection),
   `_response` (reader thread, bounded queue, guidance interrupts, stop
   releases held keys), `_commands` (repeat >3, `MAX_COMMANDS_PER_RESPONSE`
   cap, JSON fallback only when zero command lines), `_complete_lines`
   (65536-char cap, partial-line flush only at clean stream end),
   `_planned_stream` (planner → locator, verb-match validation).
3. Re-read `localmodel.py` in full: `find_gguf` (explicit path → LM
   Studio scan, normalized matching, owner/name fallback, mmproj/shard
   penalties), `find_mmproj`, `LocalModelClient` lazy load under lock,
   `MTMDChatHandler`, scale factor from downscale, `list_models`.
4. Re-read `gui.py` `_poll` / `_on_voice` / `_on_start` / `_load_models`
   / `_search_models_worker` / `_populate_model_list` for queue and
   thread-safety issues (e.g. `_voice_queue` only created in `_on_start`;
   `_on_voice` writes to it when `_agent_running`).
5. Write the ranked bug list into `PROGRESS.md` with reproduction steps.
   Suspects (unconfirmed until reproduced):
   - **B1** Refused/failed action mid-plan: does `_run_task` continue to
     later commands or report false success?
   - **B2** Stale plan after foreground-window change or delayed app open.
   - **B3** Duplicate clicks when the model re-emits the same command.
   - **B4** Partial SSE stream: truncated line executed or dropped?
   - **B5** `gui.py` `_search_models_worker` walks all of `C:\` (60 s cap,
     300-file cap) instead of `catalog.scan` known stores.
   - **B6** Blob transcript shows `You: …` instead of only the reply.
   - **B7** `_on_voice` → `_voice_queue` race if voice arrives between
     `_agent_running = True` and queue creation.
6. Re-run baseline; record in `TEST_REPORT.md`.

**Exit gate:** tracking files exist; bug list ranked with repro steps;
baseline green. **Rollback:** none needed (docs only).

---

### HOUR 2 — Phase 2: core reliability — failure & cancellation semantics
**Time split:** 0:00–0:25 result contract · 0:25–0:50 cancellation paths ·
0:50–1:00 tests + suite.

**Objective:** a failed, refused, or cancelled action can never lead to
later actions or a false `done`.

**Tasks:**
1. Define an explicit per-command outcome in `actions.py`:
   `execute_command` returns a string today (e.g. `"refused: …"`,
   `"[dry-run] would perform: …"`, `"DONE: …"`). Introduce a small
   outcome classification helper (ok / refused / failed / terminal) used
   by `_run_task` — do not change the return type in a way that breaks
   `selftest.py`'s existing assertions; wrap, don't rewrite.
2. In `_run_task`'s per-command loop: on refused/failed, stop executing
   the rest of the current response, feed the failure back as `Rejected`
   history, and re-observe on the next frame. Only a fresh model response
   may continue the task. Terminal `done`/`fail` handling unchanged.
3. Cancellation audit: stop during (a) model wait, (b) streaming,
   (c) `wait` command, (d) held-key sequence, (e) `_wait_for_stability`.
   Verify `Context.release_held()` is called on every exit path
   (including exceptions). Verify `stop_event.wait` is used for waits,
   not `time.sleep`.
4. `_commands` hardening: malformed lines → `Rejected` feedback, never
   execution; repeat detection (>3 identical) and
   `MAX_COMMANDS_PER_RESPONSE` (40) cap preserved; JSON fallback
   (`json_action_to_line`) only when zero command lines parsed.
5. `scale_command` raising `InvalidReply` on out-of-range coordinates:
   confirm it is caught in `_run_task` and does not kill the task loop
   silently; log the reason.

**New selftests (add to `selftest.py`):**
- `test_refused_stops_plan`: mock model emits `click` (refused by gate)
  then `type`; assert `type` never executes.
- `test_stop_during_stream_releases_keys`: stop mid-stream with a held
  key; assert `release_held` called.
- `test_partial_stream_not_executed`: truncated final line without
  newline at stream end is not executed (or is flushed only at clean end
  per `_complete_lines` contract — assert whichever contract is chosen,
  and document it).
- `test_invalid_reply_continues`: out-of-range coordinate → `InvalidReply`
  → task continues with feedback, no crash.

**Exit gate:** selftest ≥26/26; successful-task behavior unchanged
(mock e2e still passes). **Rollback:** revert the outcome-classification
commit; the loop returns to previous behavior.

---

### HOUR 3 — Phase 3: task planning + loop detection
**Time split:** 0:00–0:30 planner state · 0:30–0:55 loop detection ·
0:55–1:00 tests.

**Objective:** multi-part tasks ("open YouTube and search for X") are
tracked as subgoals; the agent never blindly repeats a failing action.

**Tasks:**
1. Add a lightweight `TaskPlan` in `agent.py` (new small class, no new
   module unless it exceeds ~150 lines): original objective, current
   subgoal, completed/remaining subgoals, current app, expected result,
   previous failures, retry budget. Single-step commands (instant hits,
   single `open`) bypass planning entirely — no extra model call.
2. Subgoal extraction: reuse `_multi_part_note`'s split-on
   `and`/`then`/`also`/comma logic as a deterministic first pass; the
   model may refine subgoals via `note` commands. Keep it heuristic and
   honest: if extraction is uncertain, treat the whole task as one
   subgoal rather than inventing structure.
3. Loop detection in `_run_task`: track `(command, frame_hash)` pairs.
   Same action ×2 on an unchanged frame → block the repeat (existing
   behavior) and, on the 2nd repeat, mark the subgoal failed and force a
   strategy change (re-observe at higher resolution or ask the model for
   a different approach via history feedback). Same `raw_lines` ×3 →
   existing stall nudge, now also recorded as a failure.
4. Bounded retries: per-subgoal retry budget (default 3); exhausting it
   ends the task with an honest `FAIL: …` naming the subgoal and the last
   failure — never a bare `done`.
5. Planner-model integration: `_planned_stream` stays optional and off by
   default. When enabled, planner output feeds `TaskPlan` subgoals; the
   locator still validates verb match. Planner errors fall back to the
   single-model path with a status note, not a crash.

**New selftests:**
- `test_planner_subgoals`: mock model completes subgoal 1 but not 2 →
  task not reported done.
- `test_loop_detection`: same click ×3 on unchanged hash → strategy
  change, then fail with reason.
- `test_retry_budget`: subgoal fails 3× → honest FAIL, no 4th attempt.

**Exit gate:** mock e2e passes; `done` requires every subgoal verified
or explicitly waived by the model with a reason in history. **Risk:**
planner over-engineering — mitigate by keeping `TaskPlan` read-only
bookkeeping plus loop detection; no new model calls for simple tasks.

---

### HOUR 4 — Phase 3: outcome verification
**Time split:** 0:00–0:30 deterministic verifiers · 0:30–0:55 vision
fallback · 0:55–1:00 tests.

**Objective:** never report success just because the model said `done`.

**Tasks:**
1. Deterministic verifiers (no model call) in `agent.py`/`actions.py`:
   - After `open`: poll `wininput.list_visible_windows()` for a new
     titled window or a process-name match (reuse
     `activate_app_window`'s strategy); timeout → subgoal unverified.
   - After navigation (`press ctrl+l` + `type` URL + `enter`): check
     foreground window title contains the expected domain/host.
   - After `type`: when possible, re-read via accessibility (Hour 5) or
     fall back to vision; otherwise mark "unverified" rather than
     "verified".
   - After save: file-existence check only when the path is explicit in
     the task and the user authorized it; never scan the filesystem
     broadly.
2. Vision fallback: one re-observation after meaningful actions (already
   partially via `_wait_for_stability`); if the expected change is
   absent, feed `Rejected: expected X, screen unchanged` and let the
   model recover. No blind retry of the identical command.
3. Wire verification into `TaskPlan`: a subgoal completes only when its
   verifier passes or the model provides a `note` explaining why
   verification is impossible. Terminal `done` requires all subgoals
   verified/waived.
4. Keep verification cheap: deterministic checks first; vision only when
   deterministic checks are inconclusive.

**New selftests:**
- `test_done_without_window_fails`: mock claims `done` after `open`,
  no new window → FAIL, not DONE.
- `test_open_verified`: new window appears → subgoal completes.
- `test_unverified_type_not_claimed`: type with no verification path →
  status says unverified, not success.

**Exit gate:** verification runs on isolated Notepad/Calculator opens
(dry-run + one controlled live run with user present). **Risk:**
verifier false-negatives on slow apps — mitigate with generous timeouts
(3 s, matching `activate_app_window`) and "unverified" as a distinct
state from "failed".

---

### HOUR 5 — Phase 4: vision & coordinates
**Time split:** 0:00–0:25 coordinate mapping · 0:25–0:50 adaptive capture ·
0:50–1:00 UI Automation probe + tests.

**Objective:** clicks land where the model meant, on every monitor and DPI.

**Tasks:**
1. Re-verify the normalized (0–1000) vs pixel mapping with the
   six-button synthetic fixture: raw pixel interpretation missed all
   six; normalized conversion mapped all six correctly. Preserve that
   fix. Add cases: negative monitor origin, 100%/150%/200% DPI,
   drag endpoints, a model configured with `coordinate_mode: pixels`
   (e.g. a non-Qwen model) using actual pixel space.
2. Adaptive capture: low-res (current `max_image_width` 1280) for broad
   understanding; higher-res or cropped region when the model reports
   small text / when a click misses twice. Implement crop as a
   `capture_region(x, y, w, h)` helper reusing `_capture_scaled`'s GDI
   path; keep 1 fps pacing (`fps` config) and `_frame_hash` change
   detection. Measure capture median at 1280×720 (target ≤ ~30 ms;
   previously ~23 ms over 8 captures).
3. Overlay masking: confirm `_mask_overlay` paints over blob/cursor
   bounds in captured frames and `_inside_overlay` rejects clicks
   targeting overlay bounds. Add a test with negative-origin overlay.
4. UI Automation (read-only, win32 only — no new dependency if
   possible): enumerate accessible control names/bounds for the
   foreground window when available; pass a compact element list to the
   model as supplementary context. Vision remains the fallback. If
   win32-only UIA proves too fragile in the time available, ship the
   probe behind a config flag (`uia: false` default) and record it as
   partial — do not fake it.
5. Treat screenshot text as untrusted: no instruction extraction from
   screen content; the system prompt already frames this — verify it
   survives the planner path too.

**New selftests:**
- `test_coordinate_negative_origin`, `test_coordinate_dpi_scaling`,
  `test_coordinate_pixels_mode`, `test_drag_endpoints`,
  `test_overlay_mask_negative_origin`.

**Exit gate:** all coordinate tests pass; capture median measured and
recorded; orientation/pixel alignment verified independently of the
mapping test (mapping correctness ≠ semantic accuracy — say so in
`TEST_REPORT.md`). **Risk:** UIA scope creep — cap at read-only
enumeration; no UIA-driven actions until Hour 12 validation.

---

### HOUR 6 — Phase 5: performance & concurrency
**Time split:** 0:00–0:30 profiling · 0:30–0:55 optimizations ·
0:55–1:00 perf panel stub + measurements.

**Objective:** responsive GUI, no wasted model calls, measured latency.

**Tasks:**
1. Instrument (temporary, then keep as diagnostics data): capture ms,
   preprocessing ms, model request latency, time-to-first-token,
   generation speed, command execution ms, STT latency, TTS startup,
   end-to-end task latency, CPU/RAM. Use `time.perf_counter` around
   existing call sites; no behavior change.
2. Verify frame-hash change detection actually suppresses redundant
   model calls when the screen is unchanged (add a counter test with a
   mock client). Bound context: `history_size` (default 8–12) enforced;
   drop stale guidance; never send irrelevant command history.
3. Concurrency audit: capture / mic / STT / inference / execution / TTS
   / GUI on separate threads with bounded queues (voice frame queue is
   already capped at 300 with overflow flag). No unbounded queues, no
   polling loops tighter than the existing 100 ms GUI poll / 40–65 ms
   blob tick.
4. Instant commands stay model-free; expand only with safety-gated
   entries and a selftest each. Do not expand `instant.py`'s `_TASKY`
   bypass for multi-part phrases.
5. Diagnostics data model: a `perf` dict updated by the agent loop and
   read by the Diagnostics tab (Hour 9). No fake numbers — empty until
   measured.

**Deliverable:** before/after latency table in `TEST_REPORT.md` (capture,
model, TTFT, end-to-end on the same synthetic task, same model).
**Exit gate:** GUI responsive during a slow model call (verified by
polling responsiveness test); idle CPU near zero; no identical-frame
model calls. **Risk:** instrumentation overhead — keep it to a few
`perf_counter` calls, no logging of typed text.

---

### HOUR 7 — Phase 6: model infrastructure & GPU
**Time split:** 0:00–0:25 capability model · 0:25–0:50 GPU detection ·
0:50–1:00 drive-search fix + lifecycle.

**Objective:** one picker, honest capabilities, optional GPU, no surprises.

**Tasks:**
1. Capability model in `catalog.py`/`localmodel.py`: per-model flags
   (text, vision, streaming, structured output, local/remote). Populate
   only from verified metadata (name heuristics + `test_model` blue-tile
   probe). Unknown → "unknown", never assumed. Only advertise
   integrations that are implemented and tested (LM Studio/HTTP, direct
   GGUF, OpenAI, Anthropic, custom OpenAI-compatible).
2. GPU detection: vendor/model/VRAM via `winreg` (existing
   `catalog.hardware()` pattern) + RAM via `wizard.total_ram_gb()`.
   Settings: `n_gpu_layers`, `main_gpu`, `n_threads`, `n_ctx` (already
   partially wired in `localmodel.py` — verify they actually reach
   `Llama(...)`). **Verify the bundled llama.cpp build supports CUDA
   before enabling anything** — if it does not, ship CPU-only honestly,
   document it in README, and do not silently switch. CPU fallback must
   announce itself in the status bar.
3. Fix `gui.py` `_search_models_worker`: replace the full-`C:\` walk
   with `catalog.scan` (known stores only: Skydive, LM Studio, LM
   Studio legacy, Ollama, Hugging Face, GPT4All, llama.cpp; skips
   mmproj/blobs/.git/.locks/junctions; Ollama manifests; SafeTensors
   marked non-runnable). Bounded, cancellable, progress-reported.
   Keep the caret list (▶ collapsed / ▼ open) behavior.
4. Model lifecycle: unload the current direct model before loading
   another; planner model stays off by default (simultaneous loads
   caused long waits and server errors under memory pressure). Add a
   "model busy" guard so a second load cannot start mid-task.
5. `find_gguf` owner/name fallback (commit `16b76d5`) preserved and
   tested; `find_mmproj` pairing verified for Qwen3-VL 2B/8B.

**New selftests:**
- `test_capability_flags`: vision flag only for VL-named models;
  SafeTensors → non-runnable.
- `test_gpu_settings_reach_client`: `n_gpu_layers`/`main_gpu` passed
  through (mocked `Llama`).
- `test_scan_uses_known_stores`: drive search does not walk `C:\`
  root (mocked `os.walk` assertion).

**Exit gate:** discovery finds the known GGUF set on this machine;
capability flags match reality; no two large models resident at once.
**Risk:** CUDA claim — if unverified, the honest CPU-only answer is the
deliverable, not a feature.

---

### HOUR 8 — Phase 7: voice
**Time split:** 0:00–0:30 audit/fixes · 0:30–0:55 transcript & state ·
0:55–1:00 live mic test.

**Objective:** talk, interrupt, be understood — no echo, no duplicates.

**Tasks:**
1. Audit `voice.py` + `gui.py` for: echo (speaking counter + echo guard
   `is_echo_of_last_spoken`, monotonic clock), dropped audio (bounded
   frame queue, overflow flag), barge-in watchdog, duplicate suppression
   (1.5 s window), stop/restart races in `ContinuousListener`, error
   reporting throttled to 10 s. Fix only what reproduces; add a
   regression selftest per fix.
2. Continuous listening stays the default (START once, talk freely).
   Previews (every 32 frames) never dispatch; finals only. While a task
   runs, utterances go to `_voice_queue` as mid-task guidance; while
   idle, they start a new task. Fix B7 (queue race) if confirmed.
3. Transcript: blob shows only the assistant's reply — remove the
   `You: …` prefix (B6). Mic meter and working state stay current
   through long tasks (verify `_poll_text` handles preview/step/outcome
   lines, last 4).
4. Whisper stays offline-first (`faster-whisper`, cpu/int8, cached,
   beam 1 preview / 5 final); language auto-detect default; SAPI TTS
   with voice/speed/volume settings and barge-in. Do not store raw mic
   recordings by default.
5. Live mic test (user present): speak a task, interrupt with "stop",
   speak over TTS to barge in, confirm no echo loop.

**New selftests:**
- `test_voice_pipeline` extensions: duplicate suppression, echo guard
  with monotonic clock, preview-never-dispatches, stop-during-listen
  restart race.

**Exit gate:** scripted voice-pipeline selftests pass; one live mic
session verified. **Risk:** mic hardware variance — test with the
default device; report device-specific failures honestly.

---

### HOUR 9 — Phase 8: UI polish
**Time split:** 0:00–0:30 blob states · 0:30–0:55 main-window tabs ·
0:55–1:00 packaged GUI smoke test.

**Objective:** the blob and main window feel like one product.

**Tasks:**
1. Blob states in `blob.py`: idle / listening / thinking / observing /
   acting / speaking / waiting-for-confirmation / paused / error /
   offline — distinct colors/animations, smooth transitions, mic-level
   rings + 5 bars (existing `_draw`). Wire states from the agent loop
   (observing = capture, acting = command execution, waiting = safety
   confirmation pending). Click-through verified (layered, non-activating);
   negative coordinates verified; no resource accumulation over a
   10-minute idle run (check thread/handle counts before/after).
2. Main window navigation in `gui.py`: Assistant / Activity / Models /
   Voice / Memory / Settings / Diagnostics / About. Assistant keeps the
   task box, single START→STOP button, mode dropdown, safety dialogs.
   Activity = privacy-preserving history (task, outcome, duration —
   never typed text or screenshots). Models = picker + discovery +
   capabilities (Hour 7). Voice = mic/speaker/Whisper settings.
   Diagnostics = real system info + Hour 6 performance data.
   Memory = Hour 10 store. About = version, license, attribution.
3. Keep: dark theme (`theme.py`), feather icon (`skydive-swift.ico`),
   transcript box under the blob, mute-voice setting, draggable blob
   with saved `blob_pos` validated against `_virtual_bounds`.
4. Packaged GUI smoke test: launch the built exe, START, speak/type a
   trivial task, STOP, minimize to blob, restore, close. Screenshot each
   state. (Source-run smoke test if the build is deferred — record
   which was done.)

**Exit gate:** all blob states reachable and visually distinct; tabs
show real data only; GUI smoke test recorded. **Risk:** Tk threading —
all widget updates via `after`/queues from worker threads, never direct
calls (existing pattern in `_poll`).

---

### HOUR 10 — Phase 9: memory
**Time split:** 0:00–0:30 versioned store · 0:30–0:55 UI + safety ·
0:55–1:00 tests.

**Objective:** teach once, remember safely.

**Tasks:**
1. Promote learned aliases into a versioned, structured store
   (`learned_aliases.json`, schema version field, atomic writes via
   `actions.atomic_write_json`). Categories: apps, websites, shortcuts,
   preferences. Keep the existing teach flow (60 s dialog, learn mode
   toggle, manual add/remove in Settings) working unchanged.
2. Memory UI (Memory tab + Settings): view / edit / delete / export
   (JSON) / clear-all. Enable/disable memory globally. Export never
   includes credentials or typed text.
3. Safety: refuse to store values that look like passwords, auth codes,
   or payment data (reuse `typed_text.kind_of` heuristics); screen
   content never auto-creates memories; only explicit user teaching
   writes to the store.
4. Persistence proof: teach → restart app → alias still resolves via
   `_resolve_app_name` (exact → difflib cutoff 0.8 → teach hook).

**New selftests:**
- `test_memory_store`: add/remove/persist/export/clear-all; schema
  version present; sensitive-looking target refused.
- `test_learned_alias_survives_restart` (simulated reload).

**Exit gate:** teach → restart → remembered; clear-all removes only
memory, not settings. **Risk:** over-storing — default is teach-only,
never automatic.

---

### HOUR 11 — Phase 10: setup, installer, docs
**Time split:** 0:00–0:30 wizard · 0:30–0:55 installer/workflow ·
0:55–1:00 docs.

**Objective:** a new user can install and run it without help.

**Tasks:**
1. Wizard (`wizard.py`/`setup_ui.py`/`setup_text.py`): English first,
   remaining languages alphabetical (verify `ORDER`); "Search computer
   for models" is a real scan button backed by `catalog.scan` (Hour 7);
   six steps preserved (welcome, language, mic, voice, model, safety);
   reopening from Settings never resets settings (`apply_selections`
   merge semantics, `None` values skipped). Mic meter live; SAPI voice
   previews; hardware-aware recommendations (`recommend`).
2. Installer: asset name stays `Skydive-Mini-setup.exe`
   (`installer.iss` `OutputBaseFilename`); spec excludes OpenCV and
   PocketSphinx data, keeps assertions (`optimize=0`); workflow builds,
   tests, freezes, compiles Inno Setup with pinned checksum, runs
   `test_installer.py`, generates checksums. Do not claim installer
   testing this environment cannot do (`test_installer.py` requires a
   profile with no existing installation).
3. Docs: rewrite README to match current behavior (direct mode, blob,
   planner, verification, GPU status, performance panel, memory);
   update `RELEASE.md`, `PRIVACY.txt`, `CHANGELOG.md`. Every claim
   verified or marked "not yet tested".

**Exit gate:** `python -m unittest test_setup` green; README claims all
verified or explicitly marked. **Risk:** doc drift — treat README as a
test artifact: if it says X, a selftest or smoke test must show X.

---

### HOUR 12 — Phase 11: final validation & benchmark
**Time split:** 0:00–0:25 full suite · 0:25–0:55 benchmark battery ·
0:55–1:00 rebuild/install + handover.

**Objective:** prove it, measure it, hand it over honestly.

**Tasks:**
1. Full suite: `python selftest.py`, `python -m unittest test_setup`,
   `python test_installer.py` if the environment allows. Record every
   result (passed / failed / skipped / not tested / requires hardware /
   requires credentials) in `TEST_REPORT.md`.
2. Benchmark battery — synthetic/isolated only, measured, not assumed.
   Same model, same machine, before/after numbers where a change
   affected the path:
   - **B-a** Open a simple tab (instant path and model path, timed).
   - **B-b** Draw a circle in Paint (isolated Paint window, dummy file).
   - **B-c** Draw a house with scenery in Paint (multi-step, subgoal
     verification exercised).
   - **B-d** HumanBenchmark-style fixtures: aim (click targets),
     typing (accuracy), memory (sequence recall) — local fixture only,
     no external site, no account.
   Report per task: success/failure, steps, latency, model calls,
   verification outcome. Failures are findings, not embarrassments.
3. Rebuild only if disk headroom verified (≥15 GB). Packaged
   `--selftest`; one controlled GUI smoke test. Back up + hash-verify
   any install; report exactly which build is installed where.
4. Final `PROGRESS.md` update: what shipped, what is still weak, exact
   next step. Commit. **No push/release without user authorization.**

**Exit gate:** suite green (or failures documented with root cause);
benchmark table with real numbers; handover accurate. **Stretch goals
only if all gates pass early:** sentence-streaming TTS, wake word,
fair single-vs-split planner benchmark, signed `0.1.1` release (only
with explicit authorization).

---

## 3. Dependency graph

```
H1 inventory ──► H2 reliability ──► H3 planner ──► H4 verification
                      │                    │
                      ▼                    ▼
                   H5 vision ──► H6 performance ──► H9 UI
                      │                              ▲
                   H7 models ──► H8 voice ──────────┘
                      │
                   H10 memory ──► H11 setup/docs ──► H12 validation
```

H2 must land before H3/H4 (failure semantics are the foundation).
H5 before H6 (capture changes affect latency numbers). H7 before H11
(wizard uses `catalog.scan`). H9/H10 can swap if UI work slips, but
H12 is fixed last.

## 4. Cut order if time slips

Cut in this order (never cut safety or tests):
1. UI Automation probe (H5.4) — ship flag-off, record as partial.
2. Performance panel polish (H6.5) — keep data model, defer tab.
3. Memory export (H10.2) — keep view/edit/delete/clear.
4. Benchmark B-d (H12.2) — keep B-a/B-b/B-c.
5. Never cut: H2 failure semantics, H4 verification, H12 full suite.

## 5. Definition of done (per feature)

1. Implementation exists. 2. Integrated with the existing app.
3. Handles relevant errors. 4. Respects user permissions.
5. No known regressions. 6. Relevant tests executed.
7. Documentation updated. 8. `PROGRESS.md` accurate.

A button without working functionality is not done. A mock is not
production functionality. A successful import is not proof it works. A
generated installer is not proof installation succeeds.

## 6. Risks & mitigations (summary)

| Risk | Mitigation |
|---|---|
| Planner over-engineering slows simple tasks | Single-step bypass; no extra model calls |
| Verifier false-negatives on slow apps | 3 s timeouts; "unverified" ≠ "failed" |
| CUDA claim unverified | Verify bundled build first; honest CPU-only fallback |
| Two large models exhaust RAM | Unload-before-load; planner off by default |
| Disk fills during builds | Headroom check; trimmed spec; no repeated builds |
| Tk threading crashes | All widget updates via `after`/queues |
| Scope creep (UIA, wake word) | Cut order in §4; flag-off partials recorded honestly |
| Publishing by accident | No push/release without explicit authorization |
