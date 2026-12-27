"""Action executor: turns parsed command lines into real mouse/keyboard
events.

Injection goes through `wininput` (tagged SendInput) when available, so the
physical-input guard can tell the agent's events from the user's; otherwise
it falls back to pyautogui.

Typed text never reaches the logs: it is remembered by `typed_text` and the
result string fed back to the model only carries `[typed N chars: kind]`.
Risky commands pass the `safety` gate first; a refused confirmation counts
as "no" and becomes feedback for the model.
"""

from __future__ import annotations

import ctypes
import difflib
import threading
import json
import os
import sys
import time
from pathlib import Path

import pyautogui

import safety
import typed_text
import wininput
from commands import Command

pyautogui.FAILSAFE = True          # slam mouse into a corner to abort
pyautogui.PAUSE = 0.15            # small pause between pyautogui calls


class ActionError(Exception):
    pass


class Context:
    """Everything the executor needs to know about the run."""

    def __init__(self, dry_run: bool = False, confirmations: bool = True,
                 confirmer=None, guide: bool = False, native: bool | None = None,
                 ask_commands=False, ask_files=False, mode: str = "background"):
        self.ask_commands = ask_commands
        self.ask_files = ask_files
        self.dry_run = dry_run
        self.confirmations = confirmations
        self.confirmer = confirmer
        self.guide = guide
        self.mode = mode
        self.native = wininput.available() if native is None else native
        self._held_keys: set = set()
        # Set by `detail` / `crop` commands; the agent loop reads and
        # clears them to capture the next frame at full resolution.
        self.detail_request = False
        self.crop_request = None  # (x1, y1, x2, y2) in physical pixels

    def release_held(self) -> None:
        """Let go of any keys the agent is holding (stop / abort)."""
        for vk in list(self._held_keys):
            try:
                wininput.key_up(vk)
            except Exception:  # noqa: BLE001
                pass
        self._held_keys.clear()


def execute_command(cmd: Command, ctx: Context) -> str:
    """Execute one parsed command line. Returns the result string that goes
    into the history fed back to the model (typed text is scrubbed)."""
    verb = cmd.verb

    # Terminal verbs never touch the machine.
    if verb == "done":
        return f"DONE: {typed_text.scrub(cmd.args.get('text', ''))}"
    if verb == "fail":
        return f"FAIL: {typed_text.scrub(cmd.args.get('text', ''))}"
    if verb == "note":
        return f"NOTE: {typed_text.scrub(cmd.args.get('text', ''))}"
    if verb == "say":
        text = typed_text.scrub(cmd.args.get("text", ""))
        if not ctx.dry_run:
            import voice
            voice.speak(text)
        return f"SPOKE: {text}"
    if verb == "point":
        # Guide mode shows, it never acts: move the agent cursor to the
        # target so the user can see what is being pointed at.
        try:
            import cursor
            cursor.CURSOR.moved(int(cmd.args["x"]), int(cmd.args["y"]))
        except Exception:  # noqa: BLE001 - cursor is cosmetic
            pass
        label = cmd.args.get("label", "")
        return (f"POINT: ({cmd.args['x']}, {cmd.args['y']})"
                + (f" \"{label}\"" if label else ""))
    if verb == "detail":
        # Observation only: ask the loop for a full-resolution frame next.
        if not ctx.dry_run:
            ctx.detail_request = True
        return "detail requested for next frame"
    if verb == "crop":
        x1, y1, x2, y2 = (cmd.args["x1"], cmd.args["y1"],
                          cmd.args["x2"], cmd.args["y2"])
        if x2 <= x1 or y2 <= y1:
            raise ActionError(f"crop needs x2 > x1 and y2 > y1, got {x1} {y1} {x2} {y2}")
        if not ctx.dry_run:
            ctx.crop_request = (x1, y1, x2, y2)
        return f"crop requested: ({x1}, {y1}) -> ({x2}, {y2})"

    # Guide mode refuses everything that changes the outside world.
    if ctx.guide:
        return f"GUIDE: would {cmd.raw} (guide mode never acts)"

    # Dry run shows the action without performing it.
    if ctx.dry_run:
        return f"[dry-run] would perform: {typed_text.scrub(cmd.raw)}"

    # Safety gate. Only sensitive typed content (card numbers,
    # credentials, payments, sending email) confirms; mouse and
    # keyboard actions never prompt. The legacy ask_files/ask_commands
    # Context flags are accepted but no longer gate basic actions.
    verdict = safety.check_command(cmd, ctx.confirmations)
    if verdict.decision == "deny":
        return f"ERROR: refused by safety gate ({verdict.reason})"
    reason = verdict.reason if verdict.decision == "confirm" else ""
    if reason:
        prompt = (f"Skydive-mini wants to run:\n\n    {cmd.raw}\n\n"
                  f"Reason: {reason}\n\nAllow? [y/N]")
        if not safety.ask(ctx.confirmer, prompt):
            return "ERROR: user refused the confirmation (counts as no)"

    try:
        return _dispatch(verb, cmd, ctx)
    except ActionError:
        raise
    except Exception as e:  # noqa: BLE001 - report back to the model
        return f"ERROR performing {verb}: {e}"


def classify_result(result: str) -> str:
    """Classify an `execute_command` result string for the agent loop.

    Returns one of: "done", "fail", "refused", "error", "ok".
    Refusals (safety gate deny / user declined a confirmation) are a
    distinct outcome from generic errors: the agent must stop the task
    on a refusal, not retry it. Anything that is not DONE:/FAIL:/ERROR:
    is treated as a successful action."""
    if not isinstance(result, str):
        return "ok"
    if result.startswith("DONE:"):
        return "done"
    if result.startswith("FAIL:"):
        return "fail"
    if result.startswith("ERROR:") or result.startswith("ERROR "):
        # Only the two refusal strings execute_command actually produces
        # count as refusals; a dispatch error that merely mentions
        # "refused" (e.g. "ERROR performing press: refused") is a
        # retryable error, not a safety decision.
        if "refused by safety gate" in result or "user refused" in result:
            return "refused"
        return "error"
    return "ok"


def _dispatch(verb: str, cmd: Command, ctx: Context) -> str:
    args = cmd.args

    if verb in ("move", "click", "double", "point"):
        x, y = _xy(args)
        if verb == "move":
            _move(x, y)
            return f"moved to ({x}, {y})"
        button = args.get("button", "left")
        count = args.get("count", 1)
        if verb == "double":
            _move(x, y)
            _click(button, 2)
            return f"double-clicked ({x}, {y})"
        _move(x, y)
        _click(button, count)
        return f"clicked ({x}, {y})" + (f" x{count}" if count > 1 else "")

    if verb == "drag":
        x1, y1 = _xy({"x": args["x1"], "y": args["y1"]})
        x2, y2 = _xy({"x": args["x2"], "y": args["y2"]})
        _move(x1, y1)
        time.sleep(0.04)
        _button("left", True)
        try:
            time.sleep(0.04)
            _move(x2, y2)
            time.sleep(0.05)
        finally:
            _button("left", False)
        return f"dragged ({x1}, {y1}) -> ({x2}, {y2})"

    if verb == "scroll":
        if args.get("x") is not None and args.get("y") is not None:
            x, y = _xy(args)
            _move(x, y)
        amount = int(args.get("dy", 0)) or int(args.get("dx", 0))
        if amount == 0:
            amount = -3
        _scroll(amount)
        return f"scrolled {amount:+d}"

    if verb == "type":
        text = str(args.get("text", ""))
        if not text:
            raise ActionError("empty type action")
        typed_text.remember(text)
        _type(text)
        return f"typed {typed_text.placeholder(text)}"

    if verb == "press":
        keys = str(args.get("keys", ""))
        if not keys:
            raise ActionError("empty press action")
        _press(keys)
        return f"pressed {typed_text.scrub(keys)!r}"

    if verb in ("hold", "release"):
        keys = str(args.get("keys", ""))
        if not keys:
            raise ActionError(f"empty {verb} action")
        for part in keys.split("+"):
            vk = wininput.vk_for(part.strip())
            if vk is None:
                raise ActionError(f"unknown key: {part!r}")
            if verb == "hold":
                wininput.key_down(vk)
                ctx._held_keys.add(vk)
            else:
                wininput.key_up(vk)
                ctx._held_keys.discard(vk)
        return f"{verb} {keys!r}"

    if verb == "wait":
        ms = min(int(args.get("ms", 1000)), 10_000)
        time.sleep(ms / 1000.0)
        return f"waited {ms}ms"

    if verb == "open":
        name = str(args.get("name", ""))
        resolved = _resolve_app_name(name)
        _open(resolved)
        if resolved.lower() != name.strip().lower():
            return f"opened {resolved!r} (interpreted {name.strip()!r})"
        return f"opened {name!r}"

    raise ActionError(f"unknown action type: {verb!r}")


# --- low-level helpers (native when available, pyautogui fallback) -----------

def _virtual_bounds() -> "tuple[int, int, int, int]":
    """(x, y, w, h) of the whole virtual desktop (all monitors combined).
    On multi-monitor setups the left/top monitor has negative coordinates,
    so validation must use these bounds, not the primary monitor's."""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        vx = user32.GetSystemMetrics(76)   # SM_XVIRTUALSCREEN
        vy = user32.GetSystemMetrics(77)   # SM_YVIRTUALSCREEN
        vw = user32.GetSystemMetrics(78)   # SM_CXVIRTUALSCREEN
        vh = user32.GetSystemMetrics(79)   # SM_CYVIRTUALSCREEN
        if vw > 0 and vh > 0:
            return vx, vy, vw, vh
    except Exception:  # noqa: BLE001
        pass
    w, h = pyautogui.size()
    return 0, 0, w, h


def _xy(args: dict) -> "tuple[int, int]":
    try:
        x = int(round(float(args["x"])))
        y = int(round(float(args["y"])))
    except (KeyError, TypeError, ValueError) as e:
        raise ActionError(f"bad coordinates in action: {args}") from e
    vx, vy, w, h = _virtual_bounds()
    # Clamp tiny overshoots (e.g. model says "right edge" as width instead
    # of width-1); reject anything wildly off so the model gets feedback.
    tol = 8
    if vx - tol <= x < vx + w + tol and vy - tol <= y < vy + h + tol:
        return min(max(x, vx), vx + w - 1), min(max(y, vy), vy + h - 1)
    raise ActionError(f"coordinates ({x}, {y}) off-screen "
                      f"(virtual screen is {w}x{h} at {vx},{vy})")


_last_move = (0, 0)  # last pointer position, for background clicks


def _move(x: int, y: int) -> None:
    global _last_move
    _last_move = (x, y)
    import cursor
    if ctx_native():
        if not wininput.mouse_move(x, y):
            raise ActionError("Windows rejected pointer movement")
    else:
        pyautogui.moveTo(x, y, duration=0.2)
    cursor.CURSOR.moved(x, y)


def _click(button: str, count: int) -> None:
    import cursor
    if ctx_native():
        # Background mode: click native child controls by posting
        # messages, without moving the real pointer. Falls back to
        # SendInput when there is no child control or posting fails.
        if _ctx.mode == "background" and wininput.background_click(
                _last_move[0], _last_move[1], button, count):
            cursor.CURSOR.clicked(button)
            return
        if not wininput.mouse_click(button, count):
            raise ActionError("Windows rejected the click")
    else:
        for _ in range(max(1, count)):
            if button == "left":
                pyautogui.click()
            elif button == "right":
                pyautogui.rightClick()
            else:
                pyautogui.middleClick()
    cursor.CURSOR.clicked(button)


def _button(button: str, down: bool) -> None:
    import cursor
    if down:
        cursor.CURSOR.clicked(button)
    if ctx_native():
        if not wininput.mouse_button(button, down):
            raise ActionError("Windows rejected a mouse button event")
    else:
        if button == "left":
            pyautogui.mouseDown(button="left") if down else pyautogui.mouseUp()
        else:
            pyautogui.mouseDown(button=button) if down else pyautogui.mouseUp()


def _scroll(amount: int) -> None:
    _show_cursor()
    if ctx_native():
        if not wininput.mouse_scroll(amount):
            raise ActionError("Windows rejected scrolling")
    else:
        pyautogui.scroll(amount)


def _show_cursor() -> None:
    """Show the agent cursor at the current pointer position, so it is
    visible during keyboard-driven actions too (not only mouse moves)."""
    try:
        import cursor
        x, y = pyautogui.position()
        cursor.CURSOR.moved(int(x), int(y))
    except Exception:  # noqa: BLE001 - cursor is cosmetic
        pass


def _press(keys: str) -> None:
    _show_cursor()
    if ctx_native():
        if not wininput.press_combo(keys):
            raise ActionError(f"could not press {keys!r}")
    else:
        pyautogui.hotkey(*[k.strip() for k in keys.split("+")])


def _type(text: str) -> None:
    _show_cursor()
    if ctx_native():
        # Long ASCII text (code, paragraphs) pastes atomically instead of
        # key-by-key: no dropped spaces or characters in Tkinter apps.
        if len(text) > 40 and text.isascii():
            try:
                _paste_clipboard(text)
                return
            except Exception:  # noqa: BLE001 - fall through to keystrokes
                pass
        if not wininput.type_string(text):
            _type_fallback(text)
    else:
        _type_fallback(text)


def _type_fallback(text: str) -> None:
    """pyautogui path: ASCII via typewrite, anything else via clipboard."""
    if text.isascii():
        pyautogui.typewrite(text, interval=0.01)
    else:
        _paste_clipboard(text)


def _paste_clipboard(text: str) -> None:
    """Paste `text` via the clipboard, SAVING and RESTORING whatever the
    user had on the clipboard first (the old code destroyed it silently —
    data loss)."""
    saved = wininput.get_clipboard_text()
    try:
        wininput.set_clipboard_text(text)
        if ctx_native():
            wininput.press_combo("ctrl+v")  # tagged, like all agent input
        else:
            pyautogui.hotkey("ctrl", "v")
        time.sleep(0.1)
    finally:
        if saved is not None:
            # small delay so the paste has definitely been consumed
            time.sleep(0.05)
            wininput.set_clipboard_text(saved)


# Common spoken names -> what Windows actually opens. Speech recognition
# mangles short phrases ("fil manager"), so we also fuzzy-match. Websites
# map to https URLs (opened in the default browser); apps map to exe names,
# URI schemes, or shell: targets.
_APP_ALIASES = {
    # --- Windows built-ins ---
    "file manager": "explorer",
    "file explorer": "explorer",
    "windows explorer": "explorer",
    "explorer": "explorer",
    "my computer": "explorer",
    "this pc": "explorer",
    "computer": "explorer",
    "files": "explorer",
    "documents": "shell:Personal",
    "documents folder": "shell:Personal",
    "downloads": "shell:Downloads",
    "downloads folder": "shell:Downloads",
    "desktop": "shell:Desktop",
    "desktop folder": "shell:Desktop",
    "pictures": "shell:My Pictures",
    "pictures folder": "shell:My Pictures",
    "music": "shell:My Music",
    "music folder": "shell:My Music",
    "videos": "shell:My Videos",
    "videos folder": "shell:My Videos",
    "mspaint": "mspaint",
    "calculator": "calc",
    "calc": "calc",
    "terminal": "wt",
    "windows terminal": "wt",
    "command prompt": "cmd",
    "cmd": "cmd",
    "powershell": "powershell",
    "settings": "ms-settings:",
    "windows settings": "ms-settings:",
    "task manager": "taskmgr",
    "paint": "mspaint",
    "microsoft paint": "mspaint",
    "ms paint": "mspaint",
    "notepad": "notepad",
    "wordpad": "write",
    "recycle bin": "shell:RecycleBinFolder",
    "trash": "shell:RecycleBinFolder",
    "control panel": "control",
    "device manager": "devmgmt.msc",
    "services": "services.msc",
    "registry": "regedit",
    "registry editor": "regedit",
    "disk management": "diskmgmt.msc",
    "event viewer": "eventvwr",
    "defragment": "dfrgui",
    "windows update": "ms-settings:windowsupdate",
    "bluetooth": "ms-settings:bluetooth",
    "wifi": "ms-settings:network-wifi",
    "sound settings": "ms-settings:sound",
    "display settings": "ms-settings:display",
    "network settings": "ms-settings:network",
    "apps": "ms-settings:appsfeatures",
    "installed apps": "ms-settings:appsfeatures",
    "storage": "ms-settings:storage",
    "store": "ms-windows-store:",
    "microsoft store": "ms-windows-store:",
    # --- browsers ---
    "edge": "msedge",
    "microsoft edge": "msedge",
    "chrome": "chrome",
    "google chrome": "chrome",
    "firefox": "firefox",
    "mozilla firefox": "firefox",
    "brave": "brave",
    "brave browser": "brave",
    "opera": "opera",
    # --- Microsoft / office ---
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "outlook": "https://outlook.live.com",
    "hotmail": "https://outlook.live.com",
    "live mail": "https://outlook.live.com",
    "office": "https://www.office.com",
    "office 365": "https://www.office.com",
    "microsoft 365": "https://www.office.com",
    "teams": "msteams:",
    "microsoft teams": "msteams:",
    "onedrive": "https://onedrive.live.com",
    "xbox": "https://www.xbox.com",
    # --- communication ---
    "discord": "discord://",
    "slack": "slack://",
    "telegram": "tg://",
    "telegram web": "https://web.telegram.org",
    "whatsapp": "https://web.whatsapp.com",
    "whatsapp web": "https://web.whatsapp.com",
    "signal": "signal://",
    "zoom": "https://zoom.us",
    # --- media & music ---
    "spotify": "spotify:",
    "spotify web": "https://open.spotify.com",
    "vlc": "vlc",
    "itunes": "itunes",
    "steam": "steam://",
    "epic games": "https://store.epicgames.com",
    "soundcloud": "https://soundcloud.com",
    "youtube music": "https://music.youtube.com",
    # --- dev ---
    "vs code": "code",
    "vscode": "code",
    "code": "code",
    "visual studio code": "code",
    # --- games ---
    "roblox": "https://www.roblox.com",
    "minecraft": "minecraft:",
    # --- search & portals ---
    "google": "https://www.google.com",
    "bing": "https://www.bing.com",
    "yahoo": "https://www.yahoo.com",
    "baidu": "https://www.baidu.com",
    "duckduckgo": "https://duckduckgo.com",
    "yandex": "https://yandex.com",
    "naver": "https://www.naver.com",
    "brave search": "https://search.brave.com",
    # --- social ---
    "facebook": "https://www.facebook.com",
    "instagram": "https://www.instagram.com",
    "insta": "https://www.instagram.com",
    "x": "https://x.com",
    "twitter": "https://x.com",
    "threads": "https://www.threads.net",
    "snapchat": "https://www.snapchat.com",
    "pinterest": "https://www.pinterest.com",
    "reddit": "https://www.reddit.com",
    "tumblr": "https://www.tumblr.com",
    "linkedin": "https://www.linkedin.com",
    "vk": "https://vk.com",
    "wechat": "https://web.wechat.com",
    "weibo": "https://www.weibo.com",
    "douyin": "https://www.douyin.com",
    "bilibili": "https://www.bilibili.com",
    "line": "https://line.me",
    # --- video ---
    "youtube": "https://www.youtube.com",
    "tiktok": "https://www.tiktok.com",
    "twitch": "https://www.twitch.tv",
    "netflix": "https://www.netflix.com",
    "hulu": "https://www.hulu.com",
    "dailymotion": "https://www.dailymotion.com",
    "vimeo": "https://vimeo.com",
    "prime video": "https://www.primevideo.com",
    "disney plus": "https://www.disneyplus.com",
    "disney+": "https://www.disneyplus.com",
    "max": "https://www.max.com",
    "hbo max": "https://www.max.com",
    "crunchyroll": "https://www.crunchyroll.com",
    # --- AI ---
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "gemini": "https://gemini.google.com",
    "copilot": "https://copilot.microsoft.com",
    "perplexity": "https://www.perplexity.ai",
    "hugging face": "https://huggingface.co",
    "deepseek": "https://www.deepseek.com",
    # --- shopping ---
    "amazon": "https://www.amazon.com",
    "ebay": "https://www.ebay.com",
    "etsy": "https://www.etsy.com",
    "aliexpress": "https://www.aliexpress.com",
    "temu": "https://www.temu.com",
    "shein": "https://www.shein.com",
    "walmart": "https://www.walmart.com",
    "target": "https://www.target.com",
    "best buy": "https://www.bestbuy.com",
    "booking": "https://www.booking.com",
    "airbnb": "https://www.airbnb.com",
    "expedia": "https://www.expedia.com",
    "tripadvisor": "https://www.tripadvisor.com",
    # --- news & reference ---
    "cnn": "https://www.cnn.com",
    "bbc": "https://www.bbc.com",
    "nytimes": "https://www.nytimes.com",
    "new york times": "https://www.nytimes.com",
    "guardian": "https://www.theguardian.com",
    "fox news": "https://www.foxnews.com",
    "dzen": "https://dzen.ru",
    "medium": "https://medium.com",
    "substack": "https://substack.com",
    "quora": "https://www.quora.com",
    "stack overflow": "https://stackoverflow.com",
    "fandom": "https://www.fandom.com",
    "9gag": "https://9gag.com",
    "buzzfeed": "https://www.buzzfeed.com",
    "news": "https://news.google.com",
    "wikipedia": "https://www.wikipedia.org",
    "wiki": "https://www.wikipedia.org",
    "archive": "https://archive.org",
    "imdb": "https://www.imdb.com",
    "goodreads": "https://www.goodreads.com",
    "wattpad": "https://www.wattpad.com",
    "github": "https://github.com",
    "gitlab": "https://gitlab.com",
    # --- finance ---
    "paypal": "https://www.paypal.com",
    "coinbase": "https://www.coinbase.com",
    "binance": "https://www.binance.com",
    "venmo": "https://venmo.com",
    "cash app": "https://cash.app",
    "wise": "https://wise.com",
    "revolut": "https://www.revolut.com",
    # --- companies & misc ---
    "microsoft": "https://www.microsoft.com",
    "apple": "https://www.apple.com",
    "samsung": "https://www.samsung.com",
    "msn": "https://www.msn.com",
    "weather": "https://weather.com",
    "accuweather": "https://www.accuweather.com",
    "canva": "https://www.canva.com",
    "figma": "https://www.figma.com",
    "notion": "https://www.notion.so",
    "trello": "https://trello.com",
    "dropbox": "https://www.dropbox.com",
    "mega": "https://mega.nz",
    "wetransfer": "https://wetransfer.com",
    "gmail": "https://mail.google.com",
    "mail": "https://mail.google.com",
    "email": "https://mail.google.com",
    "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com",
    "drive": "https://drive.google.com",
    "calendar": "https://calendar.google.com",
}

# --- learned (user-taught) aliases ---------------------------------------
# Names the user taught the app live in learned_aliases.json next to the
# exe/script. They merge into _APP_ALIASES at import and take precedence;
# removing a learned name restores the built-in mapping if one exists.

_BUILTIN_ALIASES = dict(_APP_ALIASES)
_learn_mode = False
_teach_hook = None  # callable(name) -> target|None, installed by the GUI


def _learned_path() -> Path:
    import preferences
    return preferences.directory() / "learned_aliases.json"


MEMORY_VERSION = 1


def _load_learned() -> dict:
    """Load taught aliases. Accepts the current versioned format
    ({"version": 1, "aliases": {...}}) and migrates the legacy flat
    {"name": "target"} format. Best-effort: corrupt files yield {}."""
    try:
        data = json.loads(_learned_path().read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("aliases"), dict):
            data = data["aliases"]
        return {str(k).lower(): str(v) for k, v in data.items()}
    except Exception:  # noqa: BLE001 - best-effort
        return {}


def atomic_write_json(path, obj) -> None:
    """Write JSON atomically: temp file in the same directory, then
    os.replace. Readers never see a half-written file, and a crash mid-write
    cannot corrupt the config or the learned-alias database."""
    import os
    import tempfile
    path = str(path)
    folder = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".sdtmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:  # noqa: BLE001
            pass
        raise


_memory_lock = threading.RLock()


def _save_learned(learned: dict) -> bool:
    try:
        atomic_write_json(_learned_path(),
                          {"version": MEMORY_VERSION, "aliases": learned})
    except OSError:
        return False
    return True


def _sensitive_target(target: str) -> bool:
    """Heuristic guard: never store secrets as taught names. Detects
    card numbers (Luhn), pure-digit codes (PINs/auth codes) and targets
    that name a credential. This is a guardrail, not a guarantee."""
    t = (target or "").strip()
    if not t:
        return True
    if typed_text.kind_of(t) in ("card number", "payment", "credential",
                                 "password"):
        return True
    if t.isdigit() and 4 <= len(t) <= 8:
        return True
    low = t.lower()
    return any(word in low for word in
               ("password", "passwd", "secret", "api key", "auth code",
                "verification code", "pin code"))


_LEARNED = _load_learned()
_APP_ALIASES.update(_LEARNED)  # user-taught names win over built-ins


def is_learn_mode() -> bool:
    return _learn_mode


def set_learn_mode(on: bool) -> None:
    global _learn_mode
    _learn_mode = bool(on)


def set_teach_hook(hook) -> None:
    """Install the callback used to teach unknown names (GUI provides it)."""
    global _teach_hook
    _teach_hook = hook


def learned_aliases() -> dict:
    """Snapshot of the user-taught name -> target mappings."""
    return dict(_LEARNED)


def add_learned_alias(name: str, target: str) -> bool:
    """Store a taught name. Returns False (and stores nothing) for empty
    or sensitive-looking targets."""
    name = (name or "").strip().lower()
    target = (target or "").strip()
    if _sensitive_target(name) or _sensitive_target(target):
        return False
    with _memory_lock:
        if _LEARNED.get(name) == target:
            return True
        if not _save_learned({**_LEARNED, name: target}):
            return False
        _LEARNED[name] = target
        _APP_ALIASES[name] = target
        return True


def clear_learned_aliases() -> bool:
    """Forget every taught name and restore built-in mappings."""
    with _memory_lock:
        return _forget(set(_LEARNED))


def export_learned_aliases(path) -> None:
    """Write the versioned memory store to `path` (atomic)."""
    atomic_write_json(path, {"version": MEMORY_VERSION,
                             "aliases": dict(_LEARNED)})


def remove_learned_alias(name: str) -> bool:
    name = (name or "").strip().lower()
    with _memory_lock:
        return _forget({name} & _LEARNED.keys())


def _forget(names) -> bool:
    if names and not _save_learned({k: v for k, v in _LEARNED.items() if k not in names}):
        return False
    for name in names:
        del _LEARNED[name]
        if name in _BUILTIN_ALIASES:
            _APP_ALIASES[name] = _BUILTIN_ALIASES[name]  # restore built-in
        else:
            _APP_ALIASES.pop(name, None)
    return True


def _resolve_app_name(name: str) -> str:
    """Map a spoken app name to something Windows can actually open.
    Exact alias first, then fuzzy match (handles speech mishears like
    "fil manager" -> "file manager" -> explorer). Paths/URLs pass through."""
    name = (name or "").strip().strip('"')
    if not name:
        return name
    key = name.lower()
    if key in _APP_ALIASES:
        return _APP_ALIASES[key]
    # Only fuzzy-match bare words (not paths, URLs, or shell: targets)
    if len(name) <= 40 and not any(c in name for c in "\\/:"):
        matches = difflib.get_close_matches(key, _APP_ALIASES.keys(),
                                            n=1, cutoff=0.8)
        if matches:
            return _APP_ALIASES[matches[0]]
        # Unknown name + learn mode on -> ask the user to teach it.
        if _learn_mode and _teach_hook is not None:
            try:
                target = _teach_hook(name)
            except Exception:  # noqa: BLE001
                target = None
            if target and target.strip() and add_learned_alias(name, target.strip()):
                return target.strip()
    return name


def _open(name: str) -> None:
    """Open an app, folder or file by name (ShellExecute, then os.startfile).
    Raises ActionError if both routes fail so the GUI shows feedback.

    Injection-safe: the old fallback ran `cmd /c start "" <name>` which
    passed a MODEL-CONTROLLED string through the shell (command injection:
    `open "calc & something"` would execute `something`). ShellExecuteW
    and os.startfile take the name as data, never as a shell command."""
    name = (name or "").strip()
    if not name:
        raise ActionError("open with empty name")
    # Snapshot existing windows so we can spot the one the open creates and
    # raise it to the foreground (a background process cannot do this on its
    # own — Windows foreground lock would leave the app behind the user's
    # current window, and every subsequent click would land on the wrong one).
    before = set()
    try:
        before = {w[0] for w in wininput.list_visible_windows()}
    except Exception:  # noqa: BLE001
        pass
    try:
        # HINSTANCE is a handle: declare restype so 64-bit handles are not
        # truncated to c_int (the default) before the > 32 error check.
        ctypes.windll.shell32.ShellExecuteW.restype = ctypes.c_void_p
        result = ctypes.windll.shell32.ShellExecuteW(None, "open", name, None,
                                                     None, 1)  # SW_SHOWNORMAL
        if result is not None and result > 32:
            _activate_opened(name, before)
            return  # SE_ERR_* codes are <= 32
    except Exception:  # noqa: BLE001
        pass
    try:
        os.startfile(name)  # no shell involved — safe with any name
    except Exception as e:  # noqa: BLE001
        raise ActionError(f"could not open {name!r}: {e}") from e
    _activate_opened(name, before)


def _activate_opened(name: str, before: set) -> None:
    """Best-effort: bring the just-opened app's window to the foreground."""
    try:
        wininput.activate_app_window(name, before, timeout=3.0)
    except Exception:  # noqa: BLE001
        pass


# The executor context is set by the agent before the run; module-level so
# the helpers above stay simple.
_ctx = Context()


def set_context(ctx: Context) -> None:
    global _ctx
    _ctx = ctx


def ctx_native() -> bool:
    return _ctx.native
