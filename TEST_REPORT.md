# Skydive-mini — Test Report

Record of every test run. Status vocabulary: **Passed**, **Failed**,
**Skipped**, **Not tested**, **Requires Windows hardware**,
**Requires external API credentials**.

## Baseline — 2026-12-27 (before any 12-hour-plan changes)

| Suite | Command | Result |
|---|---|---|
| Self-test | `python selftest.py` | **Passed — 22/22** |
| Setup/integrity | `python -m unittest test_setup` | **Passed — 7 tests OK** |
| Installer | `python test_installer.py` | **Not tested** — requires a profile with no existing Skydive Mini installation |
| Packaged exe `--selftest` | (earlier session) | **Passed** on the trimmed build |
| Packaged GUI smoke test | — | **Not tested** — pending Hour 9/12 |

Environment: Windows 10.0.26300, Python 3.14, 82 GB free on C:,
HEAD `16b76d5`, clean tree.

## Hour 1 — Bug inventory (2026-12-27)

| ID | Suspect | Verdict | Evidence |
|---|---|---|---|
| B1 | Refused/failed action continues plan | **Not reproduced** — handled | `actions.execute_command` returns `ERROR: refused by safety gate` / `ERROR: user refused…`; `_run_task` breaks the response on any `ERROR:` result and sets terminal FAIL on refusals. Dispatch failures raise `ActionError` → caught → `ERROR:` → break. |
| B2 | Stale plan after foreground change | **Mitigated** | `_run_task` checks `_foreground_id()` before each command; on change, releases held keys and re-observes. Delayed-open handling via `activate_app_window` (3 s poll). Needs a live test (Hour 4). |
| B3 | Duplicate clicks | **Mitigated** | Repeat-on-unchanged-screen blocking (`blocked_repeats >= 2` → FAIL); stall detection on identical `raw_lines` ×3. Needs a mock test (Hour 2). |
| B4 | Partial SSE stream executed | **Not reproduced** — handled | `_complete_lines` flushes a partial line only at clean stream end; interrupted streams raise before `_commands` yields it. |
| B5 | Drive search walks all of `C:\` | **Confirmed** | `gui.py _search_models_worker` used `os.walk("C:\\")` with 60 s/300-file caps instead of `catalog.scan` known stores. **Fixed Hour 7.** |
| B6 | Blob shows `You: …` | **Confirmed** | `gui.py _on_voice` set blob text to `f"You: {text}"`. **Fixed Hour 8** (blob shows only assistant replies). |
| B7 | `_voice_queue` race | **Not reproduced** | `_on_start` creates `self._voice_queue` before setting `self._agent_running = True`. |

## Results by hour

- **Hour 2 — core reliability** (commit `6d2621d`): explicit
  `actions.classify_result` outcome contract; prompt held-key release on
  stop; consistent terminal FAIL on error exhaustion. Selftest **26/26**,
  test_setup **7/7**. New checks: result classification, partial stream
  not executed, invalid reply continues, stop releases held keys.
- **Hour 3 — planner** (commit `301226d`): `TaskPlan` subgoal tracking,
  early-`done` rejection (multi-part only), per-subgoal retry budget (3).
  Selftest **28/28**. New checks: planner subgoals, per-subgoal retry budget.
- **Hour 4 — verification** (commit `a00b718`): deterministic
  window-appeared and navigation-title checks feed back to the model
  instead of claiming success. Selftest **31/31**. New checks:
  window-appeared verification, open unverified feedback, navigation
  unverified feedback.
- **Hour 5 — vision** (commit `5548369`): `capture_region` crop helper;
  Win32 window-hierarchy probe (`uia.py`, flag-off by default — honest
  scope: Win32 enumeration, not the UIA COM tree); coordinate fixture
  tests. Selftest **35/35**. New checks: normalized coordinate fixture,
  pixel-space coordinate mode, capture_region contract, Win32 hierarchy probe.
- **Hour 6 — performance** (commit `6ef5a3f`): real capture/model/TTFT/
  execute counters in `agent.PERF` + `perf_snapshot()`. Selftest **37/37**.
  New checks: performance counters, frame-hash change detection.
- **Hour 7 — models** (commit `509ada7`): `Model.capabilities()` flags
  from verified metadata only; `LocalModelClient.unload()` called on task
  end; GPU settings verified to reach the `Llama` constructor; drive
  search now uses `catalog.scan`. Selftest **40/40**. New checks:
  capability flags, GPU settings reach Llama, drive search uses known stores.
  **GPU acceleration itself remains unverified** — the bundled llama.cpp
  build's CUDA support was not confirmed, so CPU-only is the advertised
  path (documented in README).
- **Hour 8 — voice** (commit `5500e74`): blob shows only the assistant's
  reply (B6 fixed); existing voice-pipeline tests already cover previews,
  echo guard, duplicates, and monotonic-clock behavior. Selftest **41/41**.
  New check: blob shows only the reply.
- **Hour 9 — UI** (commit `ed62530`): blob states observing/acting/
  waiting/paused/error/offline; 8-tab main window (Agent, Activity,
  Models, Voice, Memory, Diagnostics, Settings, About); voice and memory
  controls moved to single-source tabs. GUI smoke test (source): 8 tabs
  built, refreshers OK, clean shutdown. Selftest **41/41**.
- **Hour 10 — memory** (commit `37c3b61`): versioned store
  (`{"version": 1, "aliases": …}`) with legacy flat-format migration;
  sensitive-target guard (card numbers, PINs/codes, credential keywords);
  `clear_learned_aliases` / `export_learned_aliases`. Selftest **42/42**.
  New check: versioned memory store.
- **Hour 11 — setup/docs** (commit `37c974c`): language picker now
  English first, then alphabetical by English name (was native-name
  order); README rewritten to match current behavior and verified
  defaults. Selftest **43/43**. New check: language picker order.
  Installer/spec/workflow verified in audit: asset name
  `Skydive-Mini-setup.exe`, trimmed spec, pinned Inno Setup checksum.
  `test_installer.py` still **Not tested** (existing installation in
  this profile).
- **Hour 12 — final validation** (this commit): full suite green;
  benchmark battery (`benchmark.py`, scripted models, dry-run, no
  desktop input); rebuilt exe passes packaged `--selftest` 43/43 and
  launches (stayed alive under a 4 s timeout). See benchmark table below.

## Benchmark battery — 2026-12-27

Scripted mock models against generated frames, dry-run mode. No model
server was running (`http://localhost:1234` connection refused), so
live-model benchmarks (real Paint drawing, real websites) are
**Requires external API credentials / model server** and were not run.
`last_execute_ms` is 0.0 because dry-run dispatch returns immediately —
it measures dispatch overhead, not real input.

| Scenario | Result |
|---|---|
| B-a instant `open notepad` (20 runs) | median **0.02 ms**, max 0.30 ms — no model call |
| B-b circle in Paint (8 drags) | 6 steps, 6 model calls, **0.010 s** wall |
| B-c house with scenery (18 drags) | 11 steps, 11 model calls, **0.012 s** wall |
| B-d aim (6 clicks) | 4 steps, **0.005 s** wall |
| B-d typing (pangram) | 2 steps, **0.002 s** wall |
| B-d memory (4 clicks) | 3 steps, **0.004 s** wall |
| Real capture 1280×720 (8 runs) | median **24.1 ms**, min 21.8, max 36.4 |

A first aim run took 1.02 s because the fixture used pixel coordinate
1100 with a normalized (0–1000) model — `scale_command` correctly raised
`InvalidReply` and the loop backed off. The fixture was fixed to
normalized coordinates; the agent behavior was correct.

## Final state

- Selftest: **43/43 passed** (source and packaged exe).
- test_setup: **7/7 passed**.
- test_installer: **Not tested** (requires a clean profile).
- Packaged GUI launch: **Passed** (source smoke test + exe stayed alive
  under timeout).
- Live model task completion: **Not tested** — no model server running.
  This is the main remaining verification gap.
- Build: `dist/skydive-mini.exe` rebuilt 2026-12-27 (166,512,422 bytes).
  The installed copy in the `d49037d8…` workspace was **not** overwritten
  in this session.
