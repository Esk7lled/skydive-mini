"""Headless self-test for Skydive-mini.

Run with:  python agent.py --selftest   (or: skydive-mini.exe --selftest)

Covers, without a mic and without any model:
  1. command parser        (commands.py)
  2. app/website resolver  (actions.py aliases + fuzzy match)
  3. coordinate mapping     (virtual-desktop bounds, clamping)
  4. clipboard round-trip   (wininput.py, incl. unicode)
  5. model-JSON -> command line conversion (agent.py)
  6. mock agent end-to-end  (scripted loop, dry-run: nothing is executed)

Prints one line per check and exits non-zero if anything fails.
"""

import sys
import traceback


_results: list = []


def _check(name: str, fn) -> bool:
    try:
        fn()
        _results.append((name, True, ""))
        print(f"  [ok]   {name}")
    except Exception as e:  # noqa: BLE001
        _results.append((name, False, str(e)))
        print(f"  [FAIL] {name}: {e}")
        traceback.print_exc(limit=3)


# ---------------- 1. parser ----------------

def test_parser() -> None:
    import commands

    cases = [
        ("type hello", "type", {"text": "hello"}),
        ('type "hello world"', "type", {"text": "hello world"}),
        ("press ctrl + s", "press", {"keys": "ctrl+s"}),
        ("press ctrl+shift+esc", "press", {"keys": "ctrl+shift+esc"}),
        ("open youtube", "open", {"name": "youtube"}),
        ("click 100 200", "click", {"x": 100, "y": 200}),
        ("click 100 200 right", "click", {"x": 100, "y": 200,
                                           "button": "right"}),
        ("scroll down", "scroll", {"dy": -3}),
        ("scroll up", "scroll", {"dy": 3}),
        ("say hi", "say", {"text": "hi"}),
        ("done ok", "done", {"text": "ok"}),
        ("fail nope", "fail", {"text": "nope"}),
        ("wait 500", "wait", {"ms": 500}),
        ("move 10 10", "move", {"x": 10, "y": 10}),
        ("drag 1 2 3 4", "drag", {"x1": 1, "y1": 2, "x2": 3, "y2": 4}),
        ("point 5 6", "point", {"x": 5, "y": 6}),
    ]
    for line, verb, expect in cases:
        r = commands.parse_line(line)
        assert r is not None and not isinstance(r, commands.Rejected), \
            f"{line!r} was rejected"
        assert r.verb == verb, f"{line!r}: verb {r.verb} != {verb}"
        for k, v in expect.items():
            assert r.args.get(k) == v, \
                f"{line!r}: arg {k}={r.args.get(k)!r} != {v!r}"

    # prose lines are dropped, not rejected-as-action
    assert commands.parse_line("I will now open the file.") is None

    # degenerate replies are capped (small models emit hundreds of clicks)
    degenerate = "\n".join(["click 100 200"] * 200)
    cmds, rej = commands.parse_lines(degenerate)
    assert len(cmds) == commands.MAX_COMMANDS_PER_RESPONSE, \
        f"cap failed: {len(cmds)} commands"
    assert rej, "truncation should be reported to the model"
    # quoted strings survive smart-quote normalisation
    r = commands.parse_line("type \u201chello\u201d")
    assert r is not None and r.args.get("text") == "hello"


# ---------------- 2. resolver ----------------

def test_resolver() -> None:
    import actions

    exact = [
        ("youtube", "https://www.youtube.com"),
        ("chatgpt", "https://chatgpt.com"),
        ("notepad", "notepad"),
        ("file manager", "explorer"),
    ]
    for name, expect in exact:
        got = actions._resolve_app_name(name)
        assert got == expect, f"{name!r} -> {got!r} != {expect!r}"

    # fuzzy match handles speech mishears
    got = actions._resolve_app_name("fil manager")
    assert got == "explorer", f"fuzzy 'fil manager' -> {got!r}"

    # paths / URLs pass through untouched
    assert actions._resolve_app_name("C:\\Windows") == "C:\\Windows"

    # learned aliases round-trip (in-memory only; no file writes here)
    actions.add_learned_alias("selftest-site", "https://example.com")
    assert actions._resolve_app_name("selftest-site") == "https://example.com"
    actions.remove_learned_alias("selftest-site")
    assert "selftest-site" not in actions.learned_aliases()


# ---------------- 3. coordinate mapping ----------------

def test_coordinates() -> None:
    import actions

    x0, y0, w, h = actions._virtual_bounds()
    assert w > 0 and h > 0, "virtual bounds must be positive"

    # _xy validates against the virtual desktop: in-bounds passes through,
    # out-of-bounds raises ActionError (the agent tells the model to retry)
    import actions as _a
    x, y = _a._xy({"x": x0 + 10, "y": y0 + 10})
    assert (x, y) == (x0 + 10, y0 + 10), f"in-bounds mapping failed: {x},{y}"
    try:
        _a._xy({"x": x0 - 5000, "y": y0})
        raise AssertionError("out-of-bounds x should raise ActionError")
    except _a.ActionError:
        pass
    try:
        _a._xy({"x": x0, "y": y0 + h + 5000})
        raise AssertionError("out-of-bounds y should raise ActionError")
    except _a.ActionError:
        pass


# ---------------- 4. clipboard ----------------

def test_clipboard() -> None:
    import wininput

    for text in ("skydive-selftest", "\u00e6\u00f8\u00e5 \u2713", "",
                 "multi\nline"):
        assert wininput.set_clipboard_text(text), "set_clipboard_text failed"
        got = wininput.get_clipboard_text()
        assert got == text, f"round-trip {text!r} -> {got!r}"


# ---------------- 5. model JSON -> command line ----------------

def test_json_actions() -> None:
    import agent

    cases = [
        ({"action": "type", "text": "hi"}, "type"),
        ({"action": "click", "x": 10, "y": 20}, "click"),
        ({"action": "press", "keys": "ctrl+s"}, "press"),
        ({"action": "key", "keys": "ctrl+s"}, "press"),
        ({"action": "scroll", "direction": "down"}, "scroll"),
        ({"action": "done", "message": "ok"}, "done"),
        ({"action": "fail", "message": "no"}, "fail"),
    ]
    for act, verb in cases:
        line = agent.json_action_to_line(act)
        assert line and verb in line.lower(), f"{act} -> {line!r}"


# ---------------- 6. mock agent end-to-end ----------------

def test_mock_e2e() -> None:
    """Run the full agent loop with the scripted MOCK_SCRIPT in dry-run
    mode: exercises parsing, dispatch, history and termination without
    touching the mouse/keyboard or any model."""
    import agent
    import overlay

    args = agent.make_args("selftest mock task", dry_run=True, mock=True,
                           headless=True)
    ov = overlay.Overlay()
    try:
        agent.run_agent(args, ov)  # must return without raising
    finally:
        try:
            ov.shutdown()
        except Exception:  # noqa: BLE001
            pass


def run_all() -> int:
    print("Skydive-mini self-test (headless — no mic, no model)\n")
    for name, fn in [
        ("command parser", test_parser),
        ("app/website resolver", test_resolver),
        ("coordinate mapping", test_coordinates),
        ("clipboard round-trip", test_clipboard),
        ("model JSON -> command line", test_json_actions),
        ("mock agent end-to-end (dry run)", test_mock_e2e),
    ]:
        _check(name, fn)

    failed = [n for n, ok, _ in _results if not ok]
    print(f"\n{len(_results) - len(failed)}/{len(_results)} checks passed")
    if failed:
        print("FAILED: " + ", ".join(failed))
        return 1
    print("ALL SELF-TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(run_all())