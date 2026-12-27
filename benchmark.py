"""Benchmark battery for Skydive-mini (Hour 12).

Runs the real agent loop with scripted mock models against generated
frames in dry-run mode — no desktop input, no model server, no live
documents. Measures loop overhead: steps, model calls, capture/model/
execute timings (from agent.PERF), and end-to-end wall time.

Live-model benchmarks (real Paint drawing, real websites) require a
running model server and are reported separately in TEST_REPORT.md.

Usage:  python benchmark.py
"""

import statistics
import threading
import time
from unittest.mock import Mock, patch

from PIL import Image

import actions
import agent


def _run_scripted(task, replies, results=None):
    """Run _run_task with a scripted stream. Returns (executed_verbs, perf, wall_s)."""
    args = agent.make_args(task, headless=True, mode="background")
    args.inference = "http"
    args.model, args.planner_model, args.action_delay = "qwen3-vl-2b", "", 0
    args.fps = 0
    args.max_steps = max(4, len(replies) + 2)
    ctx = actions.Context(native=False, dry_run=True)
    overlay = Mock(stop_event=threading.Event())
    frame = Image.new("RGB", (1280, 720))
    queue = list(replies)

    def stream(*unused):
        yield queue.pop(0), 1.0

    executed = []
    def fake_execute(cmd, _ctx):
        executed.append(cmd.verb)
        if results is not None:
            return results.pop(0)
        return f"ok {cmd.verb}"

    t0 = time.perf_counter()
    with patch.object(agent, "capture_screen", return_value=(frame, (0, 0))), \
            patch.object(agent, "_foreground_id", return_value=1), \
            patch.object(agent.VisionClient, "stream_vision", stream), \
            patch.object(actions, "execute_command", side_effect=fake_execute):
        agent._run_task(args, overlay, ctx)
    return executed, agent.perf_snapshot(), time.perf_counter() - t0


def bench_instant():
    """B-a: instant commands bypass the model entirely."""
    ctx = actions.Context(native=False, dry_run=True)
    overlay = Mock(stop_event=threading.Event())
    times = []
    for _ in range(20):
        t0 = time.perf_counter()
        ok = agent.run_instant_task("open notepad", ctx, overlay)
        times.append((time.perf_counter() - t0) * 1000)
        assert ok
    return {"median_ms": round(statistics.median(times), 2),
            "min_ms": round(min(times), 2), "max_ms": round(max(times), 2)}


def bench_circle():
    """B-b: draw a circle in Paint (8 drag segments approximating a circle)."""
    replies = [
        "open mspaint\n",
        "drag 400 200 500 200\ndrag 500 200 550 260\n",
        "drag 550 260 550 360\ndrag 550 360 500 420\n",
        "drag 500 420 400 420\ndrag 400 420 350 360\n",
        "drag 350 360 350 260\ndrag 350 260 400 200\n",
        "done circle drawn",
    ]
    results = ["opened 'mspaint'"] + ["dragged"] * 8 + ["DONE: circle drawn"]
    verbs, perf, wall = _run_scripted("draw a circle in paint", replies, results)
    return {"verbs": verbs, "steps": perf["steps"], "model_calls": perf["model_calls"],
            "wall_s": round(wall, 3), "last_execute_ms": perf["last_execute_ms"]}


def bench_house():
    """B-c: draw a house with scenery (walls, roof, door, window, sun, tree)."""
    replies = [
        "open mspaint\n",
        "drag 300 500 300 300\ndrag 300 300 700 300\n",
        "drag 700 300 700 500\ndrag 700 500 300 500\n",
        "drag 300 300 500 180\ndrag 500 180 700 300\n",
        "drag 450 500 450 380\ndrag 450 380 550 380\n",
        "drag 550 380 550 500\ndrag 350 350 450 350\n",
        "drag 450 350 450 450\ndrag 900 150 980 150\n",
        "drag 980 150 980 230\ndrag 980 230 900 230\n",
        "drag 900 230 900 150\ndrag 800 500 800 380\n",
        "drag 800 380 880 380\ndrag 880 380 880 500\n",
        "done house with scenery drawn",
    ]
    results = ["opened 'mspaint'"] + ["dragged"] * 18 + ["DONE: house with scenery drawn"]
    verbs, perf, wall = _run_scripted("draw a house with scenery in paint", replies, results)
    return {"verbs": verbs, "steps": perf["steps"], "model_calls": perf["model_calls"],
            "wall_s": round(wall, 3), "last_execute_ms": perf["last_execute_ms"]}


def bench_aim_typing_memory():
    """B-d: HumanBenchmark-style fixtures (aim, typing, memory) as scripted
    command sequences against generated frames."""
    out = {}
    # Normalized 0-1000 coordinates (Qwen3-VL space), not pixels.
    verbs, perf, wall = _run_scripted(
        "click the six targets", ["click 100 100\nclick 300 200\n",
                                  "click 500 300\nclick 700 400\n",
                                  "click 900 500\nclick 1000 600\n",
                                  "done all targets clicked"],
        ["clicked"] * 6 + ["DONE: all targets clicked"])
    out["aim"] = {"verbs": verbs, "steps": perf["steps"], "wall_s": round(wall, 3)}
    # Task phrasing avoids the instant `type` path so the model loop runs.
    verbs, perf, wall = _run_scripted(
        "write the pangram sentence", ['type "The quick brown fox jumps over the lazy dog"',
                                       "done typed"],
        ["typed [typed 44 chars: text]", "DONE: typed"])
    out["typing"] = {"verbs": verbs, "steps": perf["steps"], "wall_s": round(wall, 3)}
    verbs, perf, wall = _run_scripted(
        "remember the sequence", ["click 200 200\nclick 400 400\n",
                                  "click 600 200\nclick 800 400\n",
                                  "done sequence recalled"],
        ["clicked"] * 4 + ["DONE: sequence recalled"])
    out["memory"] = {"verbs": verbs, "steps": perf["steps"], "wall_s": round(wall, 3)}
    return out


def bench_capture():
    """Real capture timing at 1280x720 (no input, just screenshots)."""
    times = []
    for _ in range(8):
        t0 = time.perf_counter()
        frame, _origin = agent.capture_screen(1280)
        times.append((time.perf_counter() - t0) * 1000)
        del frame
    return {"median_ms": round(statistics.median(times), 1),
            "min_ms": round(min(times), 1), "max_ms": round(max(times), 1)}


def main():
    print("Skydive-mini benchmark battery (scripted models, dry-run)\n")
    print("B-a instant 'open notepad' (20 runs):", bench_instant())
    print("B-b circle in Paint:", bench_circle())
    print("B-c house with scenery:", bench_house())
    print("B-d aim/typing/memory:", bench_aim_typing_memory())
    print("Real capture 1280x720 (8 runs):", bench_capture())
    print("\nNote: live-model benchmarks require a running model server "
          "(none detected at http://localhost:1234).")


if __name__ == "__main__":
    main()
