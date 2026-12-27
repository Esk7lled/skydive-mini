# Skydive-mini — Progress

## Current phase

**Phase 1 — Repository audit: complete.** The 12-hour plan is written in
[DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md). Next: Hour 1 bug inventory
(re-read `agent.py` `_run_task`/`_response`/`_commands` and
`localmodel.py` in full), then Phase 2 core reliability.

## Baseline (verified 2026-12-27)

- `python selftest.py` → **22/22 passed**
- `python -m unittest test_setup` → **7 tests OK**
- `python test_installer.py` → cannot run here (existing installation
  present in this profile)
- Git: HEAD `16b76d5`, clean tree, pushed to `Esk7lled/skydive-mini`
- Disk: 82 GB free on C:

## Completed

- Full source audit: agent, commands, instant, safety, typed_text,
  wininput, actions, vision, overlay, gui, blob, voice, wizard,
  setup_ui, setup_text, catalog, localmodel, preferences, updates,
  cursor, theme, tests, installer, spec, workflow, README, RELEASE,
  PRIVACY, CHANGELOG.
- Installed exe replaced with the fixed build and hash-verified
  (earlier session); desktop shortcut targets the AppData install.
- `DEVELOPMENT_PLAN.md` created (12-hour plan).

## In progress

- Hour 1 bug inventory (see plan). Suspects, not yet confirmed:
  refused/failed action mid-plan continuing to later actions; stale plan
  after foreground change; `gui.py` full-`C:\` drive search; blob
  transcript `You: …` prefix.

## Remaining (in order)

Hours 2–12 per DEVELOPMENT_PLAN.md: core reliability → planner/loop
detection → outcome verification → vision/coordinates → performance →
model infra/GPU → voice → UI → memory → setup/installer/docs → final
validation + benchmark battery.

## Modified files (this session)

- `DEVELOPMENT_PLAN.md` (new)
- `PROGRESS.md` (new)

## Architectural decisions

- Keep the existing line-command grammar and safety gate as the single
  action pathway; planner/verification wrap the loop, they do not replace
  it.
- Planner model stays off by default (memory pressure caused server
  errors in earlier trials).
- No new dependencies unless a phase proves one necessary.
- Direct (in-process) GGUF mode is the offline path; HTTP mode remains
  for servers/LM Studio and newer architectures (e.g. Qwen4).

## Known bugs

- None confirmed this session yet — Hour 1 inventory pending.
- README still describes earlier behavior (stale: e.g. caret glyphs,
  wizard description). Fix in Hour 11.
- Packaged GUI launch of the final trimmed exe not yet smoke-tested.

## Test results

See baseline above. `TEST_REPORT.md` to be created in Hour 1 with the
full record; updated after every phase.

## Build results

No build this session. Last known good: trimmed exe ~154 MB, unpacked
~358 MB, packaged `--selftest` passed (earlier session).

## Exact next step

Re-read `agent.py` lines ~700–1241 (`_run_task`, `_response`,
`_commands`) and `localmodel.py` in full; write the ranked bug list into
this file; then implement the Hour 2 failure-semantics fix with new
selftests.

## Blockers

- None. Publishing a release requires explicit user authorization.
- GPU acceleration depends on whether the bundled llama.cpp build
  supports CUDA — to be verified in Hour 7, not assumed.
