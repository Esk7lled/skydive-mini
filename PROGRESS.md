# Skydive-mini — Progress

## Current phase

**All 12 hours complete (2026-12-27).** The plan in
[DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) was executed hour by hour;
every hour's exit gate passed. Final state: selftest **43/43** (source
and packaged exe), test_setup **7/7**, benchmark battery recorded in
[TEST_REPORT.md](TEST_REPORT.md). Commits are local only — **nothing
was pushed or published** (no authorization given in this session).

## Baseline (verified 2026-12-27)

- `python selftest.py` → **22/22 passed** (start) → **43/43** (end)
- `python -m unittest test_setup` → **7 tests OK**
- `python test_installer.py` → cannot run here (existing installation
  present in this profile)
- Git: HEAD `16b76d5` (start) → `37c974c` + Hour 12 commit (end)
- Disk: 82 GB free on C: (81 GB at rebuild)

## Completed (all 12 hours)

1. **Audit + tracking** — DEVELOPMENT_PLAN.md, PROGRESS.md,
   ARCHITECTURE.md, TEST_REPORT.md; ranked bug inventory (B1–B7).
2. **Core reliability** — `actions.classify_result` outcome contract,
   prompt held-key release on stop, consistent terminal FAIL.
3. **Planner** — `TaskPlan` subgoals, early-done rejection, per-subgoal
   retry budget (3).
4. **Verification** — deterministic window-appeared / navigation-title
   checks feed back to the model.
5. **Vision** — `capture_region` crop helper; Win32 hierarchy probe
   (`uia.py`, flag-off); coordinate fixture tests.
6. **Performance** — real capture/model/TTFT/execute counters in
   `agent.PERF` + `perf_snapshot()`.
7. **Models** — capability flags, `unload()` on task end, GPU settings
   verified to reach `Llama`, drive search via `catalog.scan`.
8. **Voice** — blob shows only the assistant's reply (B6 fixed).
9. **UI** — blob states (observing/acting/waiting/paused/error/offline);
   8-tab main window (Agent, Activity, Models, Voice, Memory,
   Diagnostics, Settings, About).
10. **Memory** — versioned store with legacy migration, sensitive-target
    guard, clear/export helpers.
11. **Setup/docs** — language picker English-first then alphabetical by
    English name; README rewritten and verified against config.json.
12. **Final validation** — full suite green; benchmark battery
    (`benchmark.py`); rebuilt exe passes packaged `--selftest` 43/43
    and launches.

## Remaining / known weaknesses

- **Live model task completion not verified** — no model server was
  running during the 12 hours. Start LM Studio (or use direct mode with
  a loadable GGUF) and run a real task; this is the top next step.
- **GPU acceleration unverified** — bundled llama.cpp CUDA support was
  not confirmed; CPU-only is the advertised path.
- **UI Automation** is a Win32 hierarchy probe, not the full UIA COM
  tree (flag-off by default).
- **test_installer.py** not run (needs a clean profile).
- **Installed copy** in the `d49037d8…` workspace was not overwritten;
  the new build is in `dist/skydive-mini.exe` only.
- Planner-model (second model) behavior not benchmarked live.

## Modified files (12-hour effort)

`agent.py`, `actions.py`, `catalog.py`, `gui.py`, `blob.py`,
`localmodel.py`, `setup_text.py`, `selftest.py`, `benchmark.py` (new),
`uia.py` (new), `README.md`, `DEVELOPMENT_PLAN.md` (new),
`PROGRESS.md` (new), `ARCHITECTURE.md` (new), `TEST_REPORT.md` (new).

## Architectural decisions

- Keep the existing line-command grammar and safety gate as the single
  action pathway; planner/verification wrap the loop, they do not replace
  it.
- Planner model stays off by default (memory pressure caused server
  errors in earlier trials).
- No new dependencies: the UIA probe uses only win32gui/ctypes.
- Direct (in-process) GGUF mode is the offline path; HTTP mode remains
  for servers/LM Studio and newer architectures (e.g. Qwen4).
- Verification failures feed back to the model ("unverified"), they do
  not fail the task outright — the model gets a second chance.

## Test results

See [TEST_REPORT.md](TEST_REPORT.md) for the full record. Final:
selftest 43/43 (source + packaged), test_setup 7/7, benchmark battery
recorded, GUI smoke passed (source + packaged launch).

## Build results

`dist/skydive-mini.exe` rebuilt 2026-12-27 (166,512,422 bytes);
packaged `--selftest` 43/43; GUI launch stayed alive under a 4 s
timeout. Installed copy untouched.

## Exact next step

Start a model server (LM Studio) or set `"inference": "direct"` with a
loadable GGUF (e.g. Qwen3-VL-2B), then run one real task end-to-end
(e.g. "open Notepad and type hello world") and record the result in
TEST_REPORT.md. Then decide on installing the new build (back up the
existing exe first, hash-verify after).

## Blockers

- None for source work. Publishing a release requires explicit user
  authorization.
