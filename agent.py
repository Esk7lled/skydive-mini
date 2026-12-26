"""Skydive-mini: a minimal computer-use agent in the spirit of ChatGPT Skydive,
with Freefall's core features: line-command grammar, safety gate, typed-text
scrubbing, instant commands, input guard ("your input wins") and modes.

Loop: capture screen -> ask a vision model for command LINES -> run each
line through the safety gate -> execute -> repeat until done/fail, you hit
Stop, or max steps is reached.

Usage:
    (no arguments)                        -> GUI window (double-click mode)
    python agent.py --task "open Notepad and type hello world"
    python agent.py --task "..." --dry-run          # show actions, don't run
    python agent.py --task "..." --mock             # scripted actions, no model
    python agent.py --task "..." --mode drive       # your input stops it
    python agent.py --task "..." --mode guide       # show, never act
    python agent.py --task "scroll down"            # instant command, no model

Safety:
    - ESC pressed twice within 1 second stops the agent (global hook).
    - drive mode: any physical mouse/keyboard input stops the agent.
    - safety gate: risky actions (send, delete, pay, credentials) ask first.
    - typed text never reaches the logs, only its length and kind.
    - pyautogui failsafe (fallback path): corner slam aborts.
"""

import argparse
import json
import re
import sys
import threading
import time
from pathlib import Path

# Windowed (no-console) mode: PyInstaller sets sys.stdout/sys.stderr to None,
# which would crash every print(). Give them a harmless sink instead.
if sys.stdout is None or sys.stderr is None:
    import io
    _null = io.StringIO()
    if sys.stdout is None:
        sys.stdout = _null
    if sys.stderr is None:
        sys.stderr = _null

import mss
import pyautogui
from PIL import Image

import actions
import commands as cmd_mod
import instant
import typed_text
import wininput
from overlay import Overlay
from vision import VisionClient, extract_action_json

pyautogui.FAILSAFE = True

SYSTEM_PROMPT = """You are Skydive-mini, a computer-use agent controlling a Windows desktop.
You receive a screenshot of the current screen and a task. Respond with command LINES \u2014
one command per line, no markdown, no prose, no JSON:

move X Y
click X Y [left|right|middle] [xN]
double X Y
drag X1 Y1 X2 Y2
scroll X Y DX DY
type "text to type into the focused field"
press KEY[+KEY]            e.g. press ctrl+s, press enter, press alt+tab
hold KEY | release KEY
wait MS                    milliseconds, max 10000
open "Notepad"             open an app, folder or file by name
say "short spoken reply"
point X Y "label"          guide mode only: show, never act
done "summary"             the task is visibly complete on screen
fail "reason"              the task cannot continue

Rules:
- Coordinates are PIXEL coordinates in the screenshot you see, and MUST be
  inside it: 0 <= x < width, 0 <= y < height. Never output coordinates
  outside the screenshot bounds.
- A few lines per turn is fine; they run top to bottom. One `done` line ends
  the task.
- If the screen changed since your last action, adapt.
- Use "done" only when the task is visibly complete on screen.
- Tasks often come from speech and may contain informal or slightly wrong
  app names: map them to the real Windows app. Examples: "microsoft paint"
  or "ms paint" -> open "mspaint"; "file manager"/"this pc"/"my computer"
  -> open "explorer"; "terminal"/"command prompt" -> open "cmd";
  "settings" -> open "ms-settings:"; "task manager" -> open "taskmgr".
- If the user names a WEBSITE (youtube, gmail, github, netflix, spotify,
  reddit, ...), it is NOT an installed app: open it in the browser, e.g.
  open "https://www.youtube.com", open "https://mail.google.com".
- A local resolver maps ~160 common spoken names (youtube, tiktok, whatsapp,
  amazon, netflix, spotify, discord, telegram, wikipedia, imdb, ...) to the
  right app or website. Emit the common name in `open` and it resolves.
- "USER SPOKE" notes in the task are live instructions from the user while
  you work: treat them as fresh guidance and adapt (they may change or
  extend the task).
- A task can have MULTIPLE parts joined by "and"/"then" (e.g. "open youtube
  and search for mrbeast"). Finish EVERY part before saying done: open the
  site, then click its search box, type the query, press enter. Opening an
  app or website is rarely the whole task — after it appears, keep going.
- If the task is NOT a computer task — a greeting ("hello", "hi"), small
  talk, or a question about you — reply verbally: emit one line
  say "your friendly spoken reply"  followed by  done "your reply".
  Never just say done with an empty or generic summary for conversation.
"""

_SAY_RE = re.compile(r'\s*say\s+"(.*)"\s*$')


def _pretty_status(raw_lines):
    """Show the agent's spoken replies as plain text, not raw command lines."""
    out = []
    for raw in raw_lines:
        m = _SAY_RE.match(raw)
        out.append(m.group(1) if m else raw)
    return " | ".join(out)[:160]


MOCK_SCRIPT = [
    "wait 500",
    "press win",
    "wait 500",
    "type notepad",
    "wait 1000",
    "press enter",
    "wait 1500",
    'type "Hello from Skydive-mini!"',
    "wait 500",
    'done "typed greeting into Notepad (mock script)"',
]


class EscKiller:
    """Double-tap ESC within 1s to stop the agent (global hook via
    the `keyboard` package; degrades gracefully if unavailable)."""

    def __init__(self, overlay):
        self.overlay = overlay
        self.last_esc = 0.0
        try:
            import keyboard
            keyboard.on_press(self._on_key)
        except Exception:  # noqa: BLE001
            print("[!] keyboard hook unavailable; use the Stop button "
                  "or Ctrl+C instead.")

    def _on_key(self, e) -> None:
        if e.name == "esc":
            now = time.time()
            if now - self.last_esc < 1.0:
                self.overlay.request_stop()
            self.last_esc = now


# One shared mss handle for the whole process: creating an MSS() opens a
# GDI screen DC, and the old code created TWO per step (capture + monitor
# enumeration). Reusing one cuts per-step latency noticeably.
_mss_instance = None
_mss_lock = threading.Lock()


def _mss() -> "mss.MSS":
    global _mss_instance
    with _mss_lock:
        if _mss_instance is None:
            _mss_instance = mss.MSS()
        return _mss_instance


def _foreground_window():
    """(title, monitor_index) of the currently focused window, best-effort.
    monitor_index is an index into mss monitors (1-based; 0 is the union)."""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None, None
        length = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if length:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value
        rect = wintypes.RECT()
        idx = None
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            cx = (rect.left + rect.right) // 2
            cy = (rect.top + rect.bottom) // 2
            for i, m in enumerate(_mss().monitors):
                if i == 0:
                    continue  # skip the virtual union
                if (m["left"] <= cx < m["left"] + m["width"]
                        and m["top"] <= cy < m["top"] + m["height"]):
                    idx = i
                    break
        return title, idx
    except Exception:  # noqa: BLE001
        return None, None


_last_target_monitor: "int | None" = None


def capture_screen():
    """Capture the monitor that contains the focused window (so the model
    sees whatever app/browser the agent is acting on, even on a secondary
    monitor). Returns (image, origin) where origin is the captured
    monitor's top-left in virtual-screen coordinates; coordinates the model
    reports must be offset by it before clicking."""
    global _last_target_monitor
    sct = _mss()
    mons = sct.monitors
    title, idx = _foreground_window()
    is_own = bool(title) and "skydive" in title.lower()
    if is_own and _last_target_monitor is not None \
            and _last_target_monitor < len(mons):
        idx = _last_target_monitor  # keep showing the target monitor
    if idx is None:
        idx = 1 if len(mons) > 1 else 0
    if not is_own:
        _last_target_monitor = idx
    m = mons[idx]
    shot = sct.grab(m)
    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    return img, (m["left"], m["top"])


def _frame_hash(img) -> str:
    """Perceptual fingerprint of a frame using a 32x32 difference hash
    (dHash): each pixel is compared with its right neighbour, giving 32x31
    gradient bits packed into a hex string. More sensitive than the old
    16x16 md5 (which missed small changes like a typed character), so the
    'screen changed' signal the model receives is trustworthy."""
    try:
        import hashlib
        small = img.convert("L").resize((33, 32))
        px = small.load()
        bits = 0
        for y in range(32):
            for x in range(32):
                bits = (bits << 1) | (1 if px[x, y] < px[x + 1, y] else 0)
        return f"{bits:064x}"
    except Exception:  # noqa: BLE001 - hashing is best-effort
        return ""


def log_crash(exc: BaseException, context: str = "") -> None:
    """Append a timestamped crash entry to %APPDATA%/skydive-mini/crash.log
    so problems can be diagnosed after the fact. Never raises."""
    try:
        import os
        import traceback
        from pathlib import Path
        base = Path(os.environ.get("APPDATA",
                                   str(Path.home()))) / "skydive-mini"
        base.mkdir(parents=True, exist_ok=True)
        log = base / "crash.log"
        with log.open("a", encoding="utf-8") as f:
            f.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} "
                    f"{context} ===\n")
            f.write("".join(traceback.format_exception(
                type(exc), exc, exc.__traceback__))[:4000])
    except Exception:  # noqa: BLE001 - logging is best-effort
        pass


def default_config_path() -> Path:
    """Where to look for config.json: next to the exe/script, else cwd."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "config.json"
    return Path(__file__).parent / "config.json"


def load_config(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


# Models that are obviously not vision LLMs (audio, image-gen, embeddings)
_EXCLUDE = ("flux", "wan", "image", "embed", "phonon", "audio", "tts",
            "whisper", "muse", "glimmer")
# Name fragments that usually indicate vision capability
_INCLUDE = ("vl", "vision", "4v", "qwen", "glm", "internvl", "ovis",
            "minicpm", "llava", "gpt-4o", "claude", "gemini")


_VL = ("vl", "vision", "4v", "internvl", "ovis", "llava")


def _model_score(name: str) -> int:
    ml = name.lower()
    if any(x in ml for x in _EXCLUDE):
        return 3
    # Explicitly vision-capable names win over generic "qwen"-style names,
    # which may be text-only (e.g. qwen4-35b-a3b).
    if any(x in ml for x in _VL):
        return 0
    if any(x in ml for x in _INCLUDE):
        return 1
    return 2


def resolve_model(client: VisionClient, explicit: str | None) -> str:
    if explicit:
        return explicit
    try:
        models = client.list_models()
    except Exception as e:  # noqa: BLE001
        print(f"[!] Could not list models from {client.base_url}: {e}")
        models = []
    if models:
        # Prefer likely vision-capable models; stable sort keeps server order
        # among equal scores.
        best = min(range(len(models)), key=lambda i: _model_score(models[i]))
        print(f"[i] Auto-selected model: {models[best]} "
              f"(of {len(models)} available; pass --model to override)")
        return models[best]
    print("[!] No model specified and none discovered. "
          "Pass --model or start an LM Studio server.")
    sys.exit(1)


def json_action_to_line(action: dict) -> str | None:
    """Convert a legacy JSON action dict into a command line (fallback for
    models that ignore the line grammar and answer in JSON). Every branch
    emits a line the parser accepts — including a verb for type/done/fail."""
    kind = str(action.get("action", "")).lower().strip()
    if kind == "click":
        return f"click {action.get('x')} {action.get('y')}"
    if kind == "double_click":
        return f"double {action.get('x')} {action.get('y')}"
    if kind == "right_click":
        return f"click {action.get('x')} {action.get('y')} right"
    if kind == "move":
        return f"move {action.get('x')} {action.get('y')}"
    if kind == "type":
        return f'type {cmd_mod.quote(str(action.get("text", "")))}'
    if kind in ("key", "press", "keys"):
        keys = str(action.get("keys", action.get("key", "")))
        keys = keys.replace(" ", "")
        return f"press {keys}" if keys else None
    if kind == "scroll":
        # JSON "amount" is positive = scroll down (conventional); the line
        # grammar's DY is positive = scroll up, so negate it
        amount = int(action.get("amount", 3))
        return f"scroll 0 0 0 {-amount}"
    if kind == "wait":
        return f"wait {int(float(action.get('seconds', 1.0)) * 1000)}"
    if kind == "done":
        return f'done {cmd_mod.quote(str(action.get("summary", "")))}'
    if kind == "fail":
        return f'fail {cmd_mod.quote(str(action.get("reason", "")))}'
    return None


def scale_command(cmd: "cmd_mod.Command", scale: float,
                  origin: "tuple[int, int]" = (0, 0)) -> None:
    """Map model coordinates back to real screen (virtual-desktop) pixels:
    undo the downscale, then add the captured monitor's origin offset."""
    ox, oy = origin
    if scale == 1.0 and ox == 0 and oy == 0:
        return
    for k in ("x", "x1", "x2"):
        if k in cmd.args and isinstance(cmd.args[k], (int, float)):
            cmd.args[k] = round(float(cmd.args[k]) * scale) + ox
    for k in ("y", "y1", "y2"):
        if k in cmd.args and isinstance(cmd.args[k], (int, float)):
            cmd.args[k] = round(float(cmd.args[k]) * scale) + oy


# A single persistent reader thread services terminal confirmations. The
# old design spawned one input() thread per prompt: on timeout the blocked
# thread leaked and EAT THE NEXT PROMPT'S ANSWER, silently answering "no"
# forever. The reader thread lives for the whole process; stale answers are
# discarded via a generation counter.
_conf_lock = threading.Lock()
_conf_generation = 0


def _confirmer_reader() -> None:  # pragma: no cover - daemon thread
    while True:
        try:
            prompt = input()
        except Exception:  # noqa: BLE001 - stdin closed / EOF
            return
        with _conf_lock:
            gen = _conf_generation
        # only the newest pending confirmation may consume this answer
        try:
            answer = prompt.strip().lower()
        except Exception:  # noqa: BLE001
            answer = ""
        _CONF_RESULT["answer"] = answer if gen == _conf_generation else None
        _CONF_RESULT["answered"].set()


_CONF_RESULT: dict = {"answer": None, "answered": threading.Event()}
_conf_reader_started = False


def cli_confirmer(prompt: str) -> bool:
    """Terminal confirmation with a 30 s timeout; no answer counts as no.
    Stale answers from timed-out prompts are discarded, so a timeout can
    never corrupt the NEXT confirmation."""
    global _conf_generation, _conf_reader_started
    with _conf_lock:
        _conf_generation += 1
        _CONF_RESULT["answer"] = None
        _CONF_RESULT["answered"].clear()
        if not _conf_reader_started:
            _conf_reader_started = True
            threading.Thread(target=_confirmer_reader, daemon=True).start()
    print(prompt + "\n> ", end="", flush=True)
    answered = _CONF_RESULT["answered"].wait(timeout=30.0)
    answer = _CONF_RESULT["answer"]
    return bool(answered and answer in ("y", "yes"))


def run_instant_task(task: str, ctx: actions.Context, overlay) -> bool:
    """Try to run the user's task as an instant command (no model call).
    Returns True when a match ran."""
    sw, sh = pyautogui.size()
    lines = instant.match(task, frame_h=sh)
    if not lines:
        return False
    print(f"[i] Instant command match (no model needed): {lines}")
    overlay.post_status(f"instant: {lines[0]}")
    for line in lines:
        parsed = cmd_mod.parse_line(line)
        if isinstance(parsed, cmd_mod.Command):
            result = actions.execute_command(parsed, ctx)
            print(f"     -> {result}")
            overlay.post_status(result[:160])
    return True


def _drain_voice(voice_queue) -> list:
    """Pull any pending voice instructions (from the continuous listener)
    so the model sees them on the next step."""
    if voice_queue is None:
        return []
    notes: list = []
    try:
        while True:
            notes.append(str(voice_queue.get_nowait())[:200])
    except Exception:  # noqa: BLE001 - queue.Empty
        pass
    return notes


def run_agent(args, overlay) -> None:
    task = args.task
    mode = getattr(args, "mode", "background")
    client = None
    if not args.mock:
        client = VisionClient(args.base_url, args.model or "", args.api_key,
                              max_image_width=args.max_image_width)
        args.model = resolve_model(client, args.model)
        print(f"[i] Using model: {args.model} via {args.base_url}")

    confirmer = getattr(args, "confirmer", None) or cli_confirmer
    ctx = actions.Context(dry_run=args.dry_run,
                          confirmations=getattr(args, "confirmations", True),
                          confirmer=confirmer, guide=(mode == "guide"))
    actions.set_context(ctx)

    # Skydive's own on-screen cursor: shows where the agent moves/clicks
    import cursor
    cursor.CURSOR.start()

    esc = EscKiller(overlay)
    guard = None
    if mode == "drive":
        guard = wininput.InputGuard(on_physical=overlay.request_stop)
        if guard.start():
            print("[i] drive mode: your physical input stops the agent "
                  "(your input wins)")
        else:
            print("[!] input guard unavailable; drive mode acts like "
                  "background mode")
    if mode == "guide":
        print("[i] guide mode: the agent shows, it never acts")

    history: list = []
    step = 0
    consecutive_errors = 0
    model_errors = 0  # consecutive model-call failures (for backoff)
    last_scroll: "tuple[float, int] | None" = None
    last_raw: "list | None" = None
    repeat_count = 0
    prev_hash = ""  # perceptual hash of the previous frame (screen-change)

    print(f"[i] Task: {task}")
    print("[i] Press ESC twice (or click STOP) to abort.\n")

    # Instant commands: a task like "scroll down" or "next tab" runs locally
    # without touching the model at all.
    if not args.mock and run_instant_task(task, ctx, overlay):
        if getattr(args, "speak", False):
            import voice
            voice.speak("Done.")
        ctx.release_held()
        if guard:
            guard.stop()
        return

    while step < args.max_steps and not overlay.stop_event.is_set():
        step += 1
        overlay.post_status(f"step {step}/{args.max_steps}")
        voice_notes = _drain_voice(getattr(args, "voice_queue", None))

        # 1. Perceive
        img, origin = capture_screen()
        cur_hash = _frame_hash(img)
        screen_changed = (prev_hash != "" and cur_hash != prev_hash)
        prev_hash = cur_hash

        # 2. Decide
        t_decide = time.time()
        if args.mock:
            lines = [MOCK_SCRIPT[(step - 1) % len(MOCK_SCRIPT)]]
            scale = 1.0
        else:
            # Dimensions of the image the model actually sees (possibly
            # downscaled) so it can keep coordinates in bounds.
            sent_w = (min(img.width, args.max_image_width)
                      if args.max_image_width else img.width)
            sent_h = max(1, round(img.height * sent_w / img.width))
            user_text = (f"TASK: {task}\n\n"
                         f"Screenshot size: {sent_w}x{sent_h}. Every click "
                         f"coordinate must satisfy 0<=x<{sent_w} and "
                         f"0<=y<{sent_h}.\n\n"
                         + ("SCREEN CHANGED since your last action — react "
                            "to what is new on screen.\n\n"
                            if screen_changed else
                            "No large screen change detected since your last "
                            "action (small changes may still have happened) — "
                            "if your last action had no visible effect, try a "
                            "different approach.\n\n")
                         + f"Recent action results:\n"
                         + ("\n".join(history[-args.history_size:])
                            or "(none yet)")
                         + (("\n\nUSER SPOKE (live instruction while you "
                            "work — adapt to it): "
                            + " | ".join(voice_notes)) if voice_notes else "")
                         + "\n\nRespond with command lines "
                           "(one command per line):")
            try:
                reply, scale = client.chat_vision(SYSTEM_PROMPT, user_text, img)
                model_errors = 0
            except Exception as e:  # noqa: BLE001
                model_errors += 1
                overlay.post_status(f"model error: {e}", severity="error")
                print(f"[!] Model error ({model_errors}): {e}")
                # exponential backoff: 1s, 2s, 4s, 8s ... cap 15s; give up
                # after 5 consecutive failures instead of burning all steps
                if model_errors >= 5:
                    overlay.post_status("FAIL: model unreachable after 5 "
                                       "attempts — check the server/model",
                                       severity="error")
                    break
                time.sleep(min(15.0, 1.0 * (2 ** (model_errors - 1))))
                continue
            lines, rejected = cmd_mod.parse_lines(reply)
            if not lines:
                # JSON fallback: models that answer in the old JSON format
                action = extract_action_json(reply)
                if action:
                    line = json_action_to_line(action)
                    if line:
                        lines = [line]
            for r in rejected:
                history.append(f"ERROR: refused line {r.raw!r}: {r.reason}")
            if not lines:
                overlay.post_status("model returned no commands; retrying")
                history.append("ERROR: previous reply contained no command lines")
                continue

        raw_lines = [c.raw if isinstance(c, cmd_mod.Command) else str(c)
                     for c in lines]
        print(f"[{step:02d}] " + " | ".join(raw_lines))
        overlay.post_status(_pretty_status(raw_lines))

        # Stall detection: the same commands over and over means the model
        # is stuck (often it opened the app/site and stopped). Nudge it.
        if last_raw is not None and raw_lines == last_raw:
            repeat_count += 1
        else:
            last_raw, repeat_count = list(raw_lines), 1
        if repeat_count >= 3:
            history.append(
                "STALLED: you sent the same command(s) "
                f"{repeat_count} times in a row. Re-read the TASK: it may "
                "have more parts. Do the NEXT part now (e.g. after opening "
                "a site: click the search box, type the query, press enter). "
                "Do not repeat the same action again.")
            last_raw, repeat_count = None, 0

        # 3. Act (bad actions become feedback, never a crash)
        terminal = None
        for line in lines:
            if isinstance(line, str):
                parsed = cmd_mod.parse_line(line)
                if not isinstance(parsed, cmd_mod.Command):
                    history.append(f"ERROR: could not parse {line!r}")
                    continue
                cmd = parsed
            else:
                cmd = line
            scale_command(cmd, scale, origin)
            try:
                result = actions.execute_command(cmd, ctx)
            except actions.ActionError as e:
                result = f"ERROR: {e}"
            except Exception as e:  # noqa: BLE001
                result = f"ERROR: {e}"
            result = typed_text.scrub(result)
            print(f"     -> {result}")
            history.append(result)
            if result.startswith("DONE:") or result.startswith("FAIL:"):
                terminal = result
                break
            if result.startswith("ERROR:"):
                consecutive_errors += 1
                if consecutive_errors >= 5:
                    print("[!] Too many consecutive errors; aborting.")
                    overlay.post_status("FAIL: too many consecutive errors")
                    break
            else:
                consecutive_errors = 0

        if consecutive_errors >= 5:
            break

        # 4. Terminal states
        if terminal or overlay.stop_event.is_set():
            if terminal and terminal.startswith("DONE:"):
                summary = terminal[5:].strip()
                print(f"\n[i] Task reported DONE: {summary}")
                overlay.post_status(f"DONE: {summary}", severity="done")
                if getattr(args, "speak", False):
                    import voice
                    voice.speak(f"Task done. {summary}")
            elif terminal:
                reason = terminal[5:].strip()
                print(f"\n[!] Task reported FAIL: {reason}")
                overlay.post_status(f"FAIL: {reason}", severity="error")
                if getattr(args, "speak", False):
                    import voice
                    voice.speak(f"Task failed. {reason}")
            break

        # Adaptive inter-step delay: the fixed sleep is dead time when the
        # model call already took seconds (the model is the bottleneck).
        # Skip it when the decision took > 2 s or the screen already changed.
        decide_s = time.time() - t_decide
        if decide_s < 2.0 and not screen_changed:
            time.sleep(args.action_delay)

    ctx.release_held()
    if guard:
        guard.stop()

    if overlay.stop_event.is_set():
        print("\n[i] Stopped by user.")
    elif step >= args.max_steps:
        print(f"\n[!] Hit max steps ({args.max_steps}).")


def make_args(task: str, dry_run: bool = False, mock: bool = False,
              headless: bool = False, mode: str | None = None,
              confirmations: bool | None = None) -> argparse.Namespace:
    """Build an args namespace with config.json defaults applied."""
    args = argparse.Namespace(
        task=task, dry_run=dry_run, mock=mock, headless=headless,
        speak=False, mode="background", confirmations=True,
        confirmer=None, config=str(default_config_path()), base_url=None,
        model=None, api_key=None, max_steps=None, action_delay=None,
        history_size=None, max_image_width=None, voice_queue=None)
    if mode is not None:
        args.mode = mode
    if confirmations is not None:
        args.confirmations = confirmations
    cfg = load_config(Path(args.config))
    for name in ("base_url", "model", "api_key", "max_image_width",
                 "max_steps", "action_delay", "history_size", "mode",
                 "confirmations"):
        if name in cfg:
            setattr(args, name, cfg[name])
    args.base_url = args.base_url or cfg.get("base_url",
                                              "http://localhost:1234/v1")
    args.max_steps = args.max_steps or cfg.get("max_steps", 30)
    args.action_delay = args.action_delay if args.action_delay is not None \
        else cfg.get("action_delay", 0.4)
    args.history_size = args.history_size or cfg.get("history_size", 8)
    args.max_image_width = args.max_image_width if args.max_image_width \
        is not None else cfg.get("max_image_width", 1280)
    return args


def gui_mode() -> None:
    from gui import Launcher
    Launcher(make_args).run()


def main() -> None:
    if len(sys.argv) == 1:
        gui_mode()  # double-click / no args -> GUI window
        return

    p = argparse.ArgumentParser(description="Skydive-mini computer-use agent")
    p.add_argument("--task", default=None, help="what the agent should do")
    p.add_argument("--config", default=str(default_config_path()))
    p.add_argument("--base-url", default=None,
                   help="OpenAI-compatible API base URL")
    p.add_argument("--model", default=None,
                   help="model id (auto-discovered if omitted)")
    p.add_argument("--api-key", default=None)
    p.add_argument("--max-steps", type=int, default=None)
    p.add_argument("--action-delay", type=float, default=None)
    p.add_argument("--history-size", type=int, default=None)
    p.add_argument("--max-image-width", type=int, default=None)
    p.add_argument("--mode", choices=("background", "drive", "guide"),
                   default=None,
                   help="background: agent acts; drive: your input stops it; "
                        "guide: show, never act")
    p.add_argument("--no-confirmations", action="store_true",
                   help="turn the safety gate's confirmations off "
                        "(credentials/payments still ask)")
    p.add_argument("--dry-run", action="store_true",
                   help="print actions without executing them")
    p.add_argument("--mock", action="store_true",
                   help="run a scripted demo sequence, no model needed")
    p.add_argument("--headless", action="store_true",
                   help="no HUD overlay window (logs to console only)")
    p.add_argument("--voice", action="store_true",
                   help="take the task from the microphone (speech-to-text)")
    p.add_argument("--stt", choices=("whisper", "google"), default=None,
                   help="speech-to-text engine: local Whisper (offline) or "
                        "Google Web Speech (needs internet)")
    p.add_argument("--language", default=None,
                   help="language code for speech input (e.g. en, no); "
                        "default: auto-detect (whisper)")
    p.add_argument("--stt-selftest", action="store_true",
                   help="load the local speech-to-text model and exit")
    p.add_argument("--selftest", action="store_true",
                   help="run the headless self-test suite and exit "
                        "(parser, resolver, clipboard, mock agent)")
    p.add_argument("--speak", action="store_true",
                   help="speak the final outcome aloud (text-to-speech)")
    cli = p.parse_args()

    if cli.selftest:
        import selftest
        sys.exit(selftest.run_all())

    if cli.stt_selftest:
        import voice
        try:
            print(f"[i] STT self-test: {voice.selftest()}")
        except voice.VoiceError as e:
            p.error(f"STT self-test failed: {e}")
        return

    if cli.voice:
        import voice
        try:
            cli.task = voice.listen_once(language=cli.language,
                                         engine=cli.stt)
            print(f"[i] You said: {cli.task}")
        except voice.VoiceError as e:
            p.error(f"voice input failed: {e}")

    if cli.task is None:
        p.error("the following arguments are required: --task "
                 "(or use --voice, or run with no arguments for GUI mode)")

    args = make_args(cli.task, dry_run=cli.dry_run, mock=cli.mock,
                     headless=cli.headless)
    args.speak = cli.speak
    if cli.mode:
        args.mode = cli.mode
    if cli.no_confirmations:
        args.confirmations = False
    # CLI flags override config.json
    for name in ("config", "base_url", "model", "api_key", "max_steps",
                 "action_delay", "history_size", "max_image_width"):
        val = getattr(cli, name)
        if val is not None:
            setattr(args, name, val)

    overlay = Overlay()
    if args.headless:
        run_agent(args, overlay)
        return

    def _agent_wrapper():
        try:
            run_agent(args, overlay)
        finally:
            overlay.shutdown()  # close the HUD (and exit) when the task ends

    agent_thread = threading.Thread(target=_agent_wrapper, daemon=True)
    agent_thread.start()
    try:
        overlay.run()  # tkinter main loop on the main thread
    except KeyboardInterrupt:
        overlay.request_stop()


if __name__ == "__main__":
    main()