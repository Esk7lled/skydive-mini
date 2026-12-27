"""Windows native input: tagged SendInput injection + physical-input guard.

This is Freefall's "your input wins" feature, in two halves:

1. Injection: mouse and keyboard events the agent sends go through
   `SendInput` with `dwExtraInfo = OUR_TAG`, so they are identifiable.
2. Guard: low-level hooks (WH_MOUSE_LL + WH_KEYBOARD_LL) watch for input.
   Tagged (agent) events are ignored; untagged (physical) events call
   `on_physical`, which the agent uses to stop itself in drive mode.

Everything is best-effort: if the hooks or SendInput fail, `available()`
returns False and the caller falls back to pyautogui (whose events are
untagged, so the guard must be off in that case).
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes

OUR_TAG = 0x534B5944  # "SKYD"

# --- SendInput structures -------------------------------------------------

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

WHEEL_DELTA = 120


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUTUNION)]


_user32 = None
_send_input = None


def _init():
    global _user32, _send_input
    if _user32 is not None:
        return True
    try:
        _user32 = ctypes.WinDLL("user32", use_last_error=True)
        _send_input = _user32.SendInput
        _send_input.restype = wintypes.UINT
        _send_input.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT),
                                ctypes.c_int]
        return True
    except Exception:  # noqa: BLE001
        return False


def available() -> bool:
    return _init()


def _virtual_bounds() -> "tuple[int, int, int, int]":
    """(x, y, w, h) of the whole virtual desktop (all monitors combined).
    MOUSEEVENTF_ABSOLUTE normalizes over the virtual desktop, NOT the primary
    monitor — on multi-monitor setups the left/top monitor has negative
    coordinates, so we must map against these bounds."""
    user32 = ctypes.windll.user32
    vx = user32.GetSystemMetrics(76)   # SM_XVIRTUALSCREEN
    vy = user32.GetSystemMetrics(77)   # SM_YVIRTUALSCREEN
    vw = user32.GetSystemMetrics(78)   # SM_CXVIRTUALSCREEN
    vh = user32.GetSystemMetrics(79)   # SM_CYVIRTUALSCREEN
    if vw > 0 and vh > 0:
        return vx, vy, vw, vh
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def _send(inputs: list) -> bool:
    if not _init():
        return False
    arr = (INPUT * len(inputs))(*inputs)
    sent = _send_input(len(inputs), arr, ctypes.sizeof(INPUT))
    return sent == len(inputs)


def _mouse(flags: int, dx: int = 0, dy: int = 0, mouse_data: int = 0) -> INPUT:
    return INPUT(type=INPUT_MOUSE,
                 union=_INPUTUNION(mi=MOUSEINPUT(
                     dx=dx, dy=dy, mouseData=mouse_data & 0xFFFFFFFF,
                     dwFlags=flags, time=0, dwExtraInfo=OUR_TAG)))


def _key(vk: int, up: bool = False, extended: bool = False) -> INPUT:
    flags = KEYEVENTF_KEYUP if up else 0
    if extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    return INPUT(type=INPUT_KEYBOARD,
                 union=_INPUTUNION(ki=KEYBDINPUT(
                     wVk=vk, wScan=0, dwFlags=flags, time=0,
                     dwExtraInfo=OUR_TAG)))


# --- virtual key codes ----------------------------------------------------

_VK = {
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10,
    "win": 0x5B, "cmd": 0x5B, "super": 0x5B, "meta": 0x5B,
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B,
    "escape": 0x1B, "space": 0x20, "backspace": 0x08, "delete": 0x2E,
    "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "printscreen": 0x2C, "capslock": 0x14,
}
for _i in range(1, 13):
    _VK[f"f{_i}"] = 0x6F + _i
# Media / browser keys (VK codes, no keyboard-layout lookup needed).
_VK.update({
    "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD,
    "playpause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1,
    "stop": 0xB2, "browserback": 0xA6, "browserforward": 0xA7,
    "browserrefresh": 0xA8, "browserstop": 0xA9, "browserhome": 0xAC,
})
for _c in "abcdefghijklmnopqrstuvwxyz":
    _VK[_c] = ord(_c.upper())
for _d in "0123456789":
    _VK[_d] = ord(_d)
_EXTENDED = {0x26, 0x28, 0x25, 0x27, 0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22,
             0x2C, 0x2D, 0x5B, 0x5C, 0x2D, 0x6E, 0x6F}


def vk_for(name: str) -> "int | None":
    """Virtual-key code for a key name (ctrl, enter, f5, a, 7, +)."""
    n = (name or "").strip().lower()
    if not n:
        return None
    if n in _VK:
        return _VK[n]
    if len(n) == 1:
        try:
            user32 = ctypes.windll.user32
            scan = user32.VkKeyScanW(ctypes.c_char(n.encode("latin-1")))
            vk = scan & 0xFF
            if vk != 0xFF:
                return vk
        except Exception:  # noqa: BLE001
            pass
    return None


def vk_shift_state(name: str) -> int:
    """Shift-state bits (1 shift, 2 ctrl, 4 alt) VkKeyScanW reports."""
    n = (name or "").strip().lower()
    if len(n) != 1:
        return 0
    try:
        scan = ctypes.windll.user32.VkKeyScanW(
            ctypes.c_char(n.encode("latin-1")))
        return (scan >> 8) & 0xFF
    except Exception:  # noqa: BLE001
        return 0


# --- public injection API --------------------------------------------------

def mouse_move(x: int, y: int) -> bool:
    vx, vy, vw, vh = _virtual_bounds()
    dx = int((x - vx + 0.5) * 65535 / max(vw - 1, 1))
    dy = int((y - vy + 0.5) * 65535 / max(vh - 1, 1))
    # MOUSEEVENTF_VIRTUALDESK makes the normalized 0-65535 coordinates span
    # the WHOLE virtual desktop; without it Windows maps them to the primary
    # monitor only, which breaks clicks on secondary monitors (negative coords).
    return _send([_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE
                         | MOUSEEVENTF_VIRTUALDESK,
                         min(max(dx, 0), 65535), min(max(dy, 0), 65535))])


_BUTTON_DOWN = {"left": MOUSEEVENTF_LEFTDOWN, "right": MOUSEEVENTF_RIGHTDOWN,
                "middle": MOUSEEVENTF_MIDDLEDOWN}
_BUTTON_UP = {"left": MOUSEEVENTF_LEFTUP, "right": MOUSEEVENTF_RIGHTUP,
              "middle": MOUSEEVENTF_MIDDLEUP}


WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_RBUTTONDBLCLK = 0x0206
MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002


def _child_window_at(x: int, y: int):
    """The child window under (x, y), or None if the point is over the
    top-level window itself (no real child control there)."""
    user32 = ctypes.windll.user32
    hwnd = user32.ChildWindowFromPoint(wintypes.POINT(x, y), True)
    if not hwnd:
        return None
    # ChildWindowFromPoint returns the top-level window when there is no
    # child control at the point; only a real child qualifies.
    if user32.GetParent(hwnd) == 0:
        return None
    return int(hwnd)


def _screen_to_client(hwnd: int, x: int, y: int):
    user32 = ctypes.windll.user32
    pt = wintypes.POINT(x, y)
    if not user32.ScreenToClient(hwnd, ctypes.byref(pt)):
        return None
    return pt.x, pt.y


def _post_message(hwnd: int, msg: int, wparam: int, lparam: int) -> bool:
    return bool(ctypes.windll.user32.PostMessageW(
        hwnd, msg, wparam, lparam))


def background_click(x: int, y: int, button: str = "left",
                     count: int = 1) -> bool:
    """Click without moving the real pointer, by posting button messages
    to the native child window under (x, y). Returns False when there is
    no child control there or the messages fail, so the caller falls
    back to SendInput. Works for classic Win32 controls (buttons, list
    items, dialogs); web pages and custom-drawn apps fall back."""
    if button not in ("left", "right"):
        return False
    try:
        hwnd = _child_window_at(x, y)
        if not hwnd:
            return False
        client = _screen_to_client(hwnd, x, y)
        if client is None:
            return False
        cx, cy = client
        lparam = (cy << 16) | (cx & 0xFFFF)
        if button == "left":
            down, up, dbl = WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK
            mask = MK_LBUTTON
        else:
            down, up, dbl = WM_RBUTTONDOWN, WM_RBUTTONUP, WM_RBUTTONDBLCLK
            mask = MK_RBUTTON
        for _ in range(max(1, count)):
            if not _post_message(hwnd, down, mask, lparam):
                return False
            if count > 1:
                if not _post_message(hwnd, dbl, mask, lparam):
                    return False
            if not _post_message(hwnd, up, 0, lparam):
                return False
        return True
    except Exception:  # noqa: BLE001 - caller falls back to SendInput
        return False


def mouse_click(button: str = "left", count: int = 1) -> bool:
    inputs = []
    for _ in range(max(1, count)):
        inputs.append(_mouse(_BUTTON_DOWN[button]))
        inputs.append(_mouse(_BUTTON_UP[button]))
    return _send(inputs)


def mouse_button(button: str, down: bool) -> bool:
    """Press (down=True) or release (down=False) a mouse button."""
    flags = _BUTTON_DOWN[button] if down else _BUTTON_UP[button]
    return _send([_mouse(flags)])


def mouse_scroll(amount: int) -> bool:
    """Positive = scroll up (wheel clicks * WHEEL_DELTA)."""
    return _send([_mouse(MOUSEEVENTF_WHEEL,
                         mouse_data=int(amount) * WHEEL_DELTA & 0xFFFFFFFF)])


def key_down(vk: int, extended: bool = False) -> bool:
    return _send([_key(vk, up=False, extended=extended)])


def key_up(vk: int, extended: bool = False) -> bool:
    return _send([_key(vk, up=True, extended=extended)])


def press_combo(keys: str) -> bool:
    """Press a chord like "ctrl+shift+tab": modifiers down, key, all up."""
    parts = [p.strip().lower() for p in (keys or "").split("+") if p.strip()]
    if not parts:
        return False
    inputs = []
    mods = []
    for p in parts[:-1]:
        vk = vk_for(p)
        if vk is None:
            return False
        mods.append(vk)
        inputs.append(_key(vk))
    vk = vk_for(parts[-1])
    if vk is None:
        return False
    inputs.append(_key(vk, extended=vk in _EXTENDED))
    inputs.append(_key(vk, up=True, extended=vk in _EXTENDED))
    for m in reversed(mods):
        inputs.append(_key(m, up=True))
    return _send(inputs)


def type_string(text: str) -> bool:
    """Type a string: mapped characters via SendInput, anything the keyboard
    layout cannot produce (emoji, CJK, ...) via a tagged ctrl+v paste.

    Events are sent incrementally, in order, in small chunks with a short
    pause between chunks: one giant SendInput batch drops characters in
    Tkinter apps (IDLE), and pasting unmappable runs before the preceding
    keystrokes scrambles the text."""
    if not text:
        return True
    pending: list = []
    ok = True

    def flush() -> bool:
        nonlocal pending, ok
        if pending:
            if not _send(pending):
                ok = False
            pending = []
            time.sleep(0.012)  # let the target app process the chunk
        return ok

    def emit(ev) -> None:
        pending.append(ev)
        if len(pending) >= 8:
            flush()

    def paste_run(run: str) -> None:
        if run:
            flush()  # preceding keystrokes first, then the paste
            if not _paste(run):
                ok = False

    run = ""  # buffer of unmappable characters
    for ch in text:
        if ch == "\n":
            paste_run(run)
            run = ""
            emit(_key(0x0D))
            emit(_key(0x0D, up=True))
            continue
        vk = vk_for(ch)
        if vk is None:
            run += ch
            continue
        paste_run(run)
        run = ""
        shift = vk_shift_state(ch)
        if shift & 1:
            emit(_key(0x10))  # shift down
        emit(_key(vk, extended=vk in _EXTENDED))
        emit(_key(vk, up=True, extended=vk in _EXTENDED))
        if shift & 1:
            emit(_key(0x10, up=True))  # shift up
    paste_run(run)
    flush()
    return ok


def _declare_clipboard_prototypes() -> None:
    """Declare the clipboard API prototypes so 64-bit handles/pointers are
    not truncated to c_int (the ctypes default) — without this, GlobalLock
    returns a truncated pointer and GetClipboardData returns garbage."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL


def get_clipboard_text() -> "str | None":
    """Current clipboard text (CF_UNICODETEXT), or None if unavailable.
    Used to save/restore the user's clipboard around agent pastes."""
    try:
        _declare_clipboard_prototypes()
        user32 = ctypes.windll.user32
        if not user32.OpenClipboard(None):
            return None
        try:
            handle = user32.GetClipboardData(13)  # CF_UNICODETEXT
            if not handle:
                return None
            ptr = ctypes.windll.kernel32.GlobalLock(handle)
            if not ptr:
                return None
            try:
                # wstring_at reads until the NUL terminator — the canonical way
                # to read a CF_UNICODETEXT block. c_wchar_p.from_address(...).value
                # would misinterpret the block contents as a pointer.
                return ctypes.wstring_at(ptr)
            finally:
                ctypes.windll.kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()
    except Exception:  # noqa: BLE001
        return None


def set_clipboard_text(text: str) -> bool:
    """Put `text` (CF_UNICODETEXT) on the clipboard."""
    try:
        _declare_clipboard_prototypes()
        cf_unicode = 13
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        if not user32.OpenClipboard(None):
            return False
        try:
            mem = kernel32.GlobalAlloc(0x0002, (len(text) + 1) * 2)
            ptr = kernel32.GlobalLock(mem)
            if not ptr:
                kernel32.GlobalFree(mem)
                return False
            try:
                # memmove copies the actual UTF-16 bytes into the block.
                # (c_wchar_p.from_address(ptr).value = text would write a
                # POINTER into the block instead of the string — the old bug.)
                buf = ctypes.create_unicode_buffer(text)
                ctypes.memmove(ptr, buf, ctypes.sizeof(buf))
            finally:
                kernel32.GlobalUnlock(mem)
            user32.EmptyClipboard()
            user32.SetClipboardData(cf_unicode, mem)
            return True
        finally:
            user32.CloseClipboard()
    except Exception:  # noqa: BLE001
        return False


def _paste(text: str) -> bool:
    """Put `text` on the clipboard and send a tagged ctrl+v. The user's
    previous clipboard text is saved and restored afterwards (no data loss)."""
    saved = get_clipboard_text()
    try:
        if not set_clipboard_text(text):
            return False
        return press_combo("ctrl+v")
    except Exception:  # noqa: BLE001
        return False
    finally:
        if saved is not None:
            time.sleep(0.05)
            set_clipboard_text(saved)


# --- physical input guard --------------------------------------------------

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_QUIT = 0x0012

WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
WM_MOUSEMOVE = 0x0200
WM_MOUSEWHEEL = 0x020A


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM,
                              wintypes.LPARAM)


class InputGuard:
    """Listen-only low-level hooks: calls `on_physical()` for untagged
    (human) mouse and keyboard events. The agent's own injected events carry
    OUR_TAG and are ignored."""

    def __init__(self, on_physical):
        self.on_physical = on_physical
        self._stop = threading.Event()
        self._thread = None
        self._thread_id = 0
        self._hooks = []
        self._proc_refs = []  # keep ctypes callbacks alive
        self._ok = False

    def start(self) -> bool:
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.SetWindowsHookExW.argtypes = [
                ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
            user32.SetWindowsHookExW.restype = wintypes.HANDLE
            user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
            user32.CallNextHookEx.argtypes = [
                wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM,
                wintypes.LPARAM]
            user32.CallNextHookEx.restype = ctypes.c_ssize_t
            user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG),
                                           wintypes.HWND, wintypes.UINT,
                                           wintypes.UINT]
            user32.PostThreadMessageW.argtypes = [
                wintypes.DWORD, wintypes.UINT, wintypes.WPARAM,
                wintypes.LPARAM]

            def kb_hook(nCode, wParam, lParam):
                if nCode >= 0 and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    info = ctypes.cast(lParam,
                                       ctypes.POINTER(KBDLLHOOKSTRUCT)
                                       ).contents
                    if int(info.dwExtraInfo) != OUR_TAG:
                        self._fire()
                return user32.CallNextHookEx(None, nCode, wParam, lParam)

            def mouse_hook(nCode, wParam, lParam):
                if nCode >= 0 and wParam in (WM_MOUSEMOVE, WM_MOUSEWHEEL,
                                             0x0201, 0x0204, 0x0207, 0x020B):
                    info = ctypes.cast(lParam,
                                       ctypes.POINTER(MSLLHOOKSTRUCT)
                                       ).contents
                    if int(info.dwExtraInfo) != OUR_TAG:
                        self._fire()
                return user32.CallNextHookEx(None, nCode, wParam, lParam)

            kb_proc = HOOKPROC(kb_hook)
            mouse_proc = HOOKPROC(mouse_hook)
            self._proc_refs += [kb_proc, mouse_proc]
            self._hooks.append(user32.SetWindowsHookExW(
                WH_KEYBOARD_LL, kb_proc, None, 0))
            self._hooks.append(user32.SetWindowsHookExW(
                WH_MOUSE_LL, mouse_proc, None, 0))
            if not any(self._hooks):
                return False
            self._ok = True
            self._thread = threading.Thread(target=self._pump, daemon=True)
            self._thread.start()
            return True
        except Exception:  # noqa: BLE001
            self.stop()
            return False

    def _fire(self):
        if not self._stop.is_set():
            try:
                self.on_physical()
            except Exception:  # noqa: BLE001
                pass

    def _pump(self):
        msg = wintypes.MSG()
        user32 = ctypes.windll.user32
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        while not self._stop.is_set():
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                break

    def stop(self):
        self._stop.set()
        try:
            user32 = ctypes.windll.user32
            for h in self._hooks:
                if h:
                    user32.UnhookWindowsHookEx(h)
            self._hooks = []
            t = self._thread
            self._thread = None
            if t is not None:
                # The pump thread sets _thread_id when it starts; if stop()
                # races the startup, wait briefly for the id instead of
                # posting WM_QUIT to thread 0 (which would quit the wrong
                # thread or silently do nothing, leaving the hook pumping).
                tid = self._thread_id
                deadline = time.monotonic() + 1.0
                while tid == 0 and time.monotonic() < deadline:
                    time.sleep(0.01)
                    tid = self._thread_id
                if tid:
                    user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
                t.join(timeout=2.0)
        except Exception:  # noqa: BLE001
            pass

    @property
    def ok(self) -> bool:
        return self._ok


# --- Window activation -----------------------------------------------------
# Windows foreground lock: a background process cannot raise its window with
# SetForegroundWindow alone — the call is silently ignored. The classic
# workaround is AttachThreadInput: temporarily share the input queue between
# the calling thread and the thread that owns the foreground window, which
# makes SetForegroundWindow succeed. Without this, an agent running headless
# opens apps BEHIND whatever the user is looking at, and every click lands on
# the wrong window.

_w_user32 = ctypes.windll.user32
_w_kernel32 = ctypes.windll.kernel32


def force_foreground(hwnd) -> bool:
    """Raise `hwnd` to the foreground, even from a background process.
    Best-effort: returns False instead of raising on any failure."""
    try:
        hwnd = int(hwnd)
        if not hwnd or not _w_user32.IsWindow(hwnd):
            return False
        fg = _w_user32.GetForegroundWindow()
        fg_tid = _w_user32.GetWindowThreadProcessId(fg, None)
        my_tid = _w_kernel32.GetCurrentThreadId()
        tgt_tid = _w_user32.GetWindowThreadProcessId(hwnd, None)
        _w_user32.AttachThreadInput(my_tid, fg_tid, True)
        _w_user32.AttachThreadInput(my_tid, tgt_tid, True)
        try:
            if _w_user32.IsIconic(hwnd):          # minimized -> restore
                _w_user32.ShowWindow(hwnd, 9)    # SW_RESTORE
            _w_user32.BringWindowToTop(hwnd)
            _w_user32.SetForegroundWindow(hwnd)
            _w_user32.SetActiveWindow(hwnd)
        finally:
            if fg_tid:
                _w_user32.AttachThreadInput(my_tid, fg_tid, False)
            if tgt_tid and tgt_tid != fg_tid:
                _w_user32.AttachThreadInput(my_tid, tgt_tid, False)
        return True
    except Exception:  # noqa: BLE001
        return False


def list_visible_windows():
    """Return [(hwnd, pid, title), ...] for visible, titled top-level windows."""
    results = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lParam):
        try:
            if _w_user32.IsWindowVisible(hwnd):
                length = _w_user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    _w_user32.GetWindowTextW(hwnd, buf, length + 1)
                    pid = wintypes.DWORD()
                    _w_user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    results.append((int(hwnd), pid.value, buf.value))
        except Exception:  # noqa: BLE001
            pass
        return True

    try:
        _w_user32.EnumWindows(proc(_cb), 0)
    except Exception:  # noqa: BLE001
        pass
    return results


def activate_app_window(target: str, before, timeout: float = 3.0) -> bool:
    """Bring the window of a just-opened app to the foreground.

    `target` is the resolved open target (exe name/path, URL, or shell item).
    `before` is a set of hwnds that existed before the open (used to spot the
    new window). Strategy, in order:
      1. A NEW visible titled window appeared  -> activate it.
      2. Otherwise a window whose process name matches the target -> activate.
    Returns True if a window was activated. Best-effort everywhere."""
    deadline = time.monotonic() + timeout
    target_base = ""
    try:
        target_base = os.path.basename(target).lower().rsplit(".", 1)[0]
    except Exception:  # noqa: BLE001
        target_base = ""

    while time.monotonic() < deadline:
        wins = list_visible_windows()
        new = [w for w in wins if w[0] not in before]
        if new:
            # Prefer a window whose title looks like the target, else the first.
            pick = new[0]
            if target_base:
                for w in new:
                    if target_base in w[2].lower():
                        pick = w
                        break
            return force_foreground(pick[0])
        # No new window yet (e.g. URL into an already-running browser):
        # try matching by process name.
        if target_base:
            for hwnd, pid, title in wins:
                if _process_name(pid) == target_base + ".exe" or \
                        _process_name(pid).lower() == target_base:
                    return force_foreground(hwnd)
        time.sleep(0.15)
    return False


def _process_name(pid) -> str:
    """Process name for a pid via the Windows toolhelp snapshot (no psutil)."""
    try:
        kernel32 = _w_kernel32
        snapshot = kernel32.CreateToolhelp32Snapshot(0x4, 0)  # TH32CS_SNAPPROCESS
        if snapshot == -1 or snapshot is None:
            return ""
        class PROCESSENTRY32(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD),
                        ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD),
                        ("th32DefaultHeapID", ctypes.c_void_p),
                        ("th32ModuleID", wintypes.DWORD),
                        ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD),
                        ("pcPriClassBase", wintypes.LONG),
                        ("dwFlags", wintypes.DWORD),
                        ("szExeFile", wintypes.WCHAR * 260)]
        entry = PROCESSENTRY32()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32)
        name = ""
        if kernel32.Process32First(snapshot, ctypes.byref(entry)):
            while True:
                if entry.th32ProcessID == int(pid):
                    name = ctypes.wstring_at(entry.szExeFile).lower()
                    break
                if not kernel32.Process32Next(snapshot, ctypes.byref(entry)):
                    break
        kernel32.CloseHandle(snapshot)
        return name
    except Exception:  # noqa: BLE001
        return ""