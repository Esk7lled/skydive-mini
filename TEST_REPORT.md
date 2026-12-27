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
| B5 | Drive search walks all of `C:\` | **Confirmed** | `gui.py _search_models_worker` uses `os.walk("C:\\")` with 60 s/300-file caps instead of `catalog.scan` known stores. Fix in Hour 7. |
| B6 | Blob shows `You: …` | **Confirmed** | `gui.py _on_voice` sets blob text to `f"You: {text}"`. User asked for only the assistant's reply. Fix in Hour 8. |
| B7 | `_voice_queue` race | **Not reproduced** | `_on_start` creates `self._voice_queue` before setting `self._agent_running = True`. |

## Results by hour

_(Filled in as hours complete. Each entry: date, command, result,
new checks added, failures with root cause.)_

- **Hour 2** — pending.
- **Hour 3** — pending.
- **Hour 4** — pending.
- **Hour 5** — pending.
- **Hour 6** — pending.
- **Hour 7** — pending.
- **Hour 8** — pending.
- **Hour 9** — pending.
- **Hour 10** — pending.
- **Hour 11** — pending.
- **Hour 12** — pending (includes benchmark battery results).
