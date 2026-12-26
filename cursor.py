"""Agent cursor: the Windows equivalent of Freefall's on-screen "buddy".

A tiny click-through, always-on-top marker that shows where the agent is
moving and clicking, so you can always see what the agent is doing with
the mouse. It runs its own tkinter thread; every public call is a
best-effort no-op if the overlay can't start (headless, no display, ...).

Enable/disable with the "agent_cursor" key in config.json (default: on).
"""

import json
import queue
import sys
import threading
import time
from pathlib import Path

COLOR = "#7dd3fc"        # arrow fill (matches the HUD accent)
OUTLINE = "#082f49"      # arrow outline
CLICK_COLOR = "#4ade80"  # ripple on click
BG = "#ff00ff"           # color-keyed transparent background
SIZE = 72                # marker window size in px
IDLE_HIDE_S = 4.0        # hide after this long without agent mouse activity
RIPPLE_S = 0.45          # click ripple duration
TIP = 3                  # px offset of the arrow tip inside the window

# Classic arrow-pointer outline (tip at 0,0), like the Windows cursor.
ARROW = [(0, 0), (0, 20), (5, 15.5), (8.5, 23), (12, 21.5),
         (8.5, 14), (15, 14)]


def _blend(c1: str, c2: str, f: float) -> str:
    """Linear blend between two #rrggbb colors (f=0 -> c1, f=1 -> c2)."""
    a = tuple(int(c1[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(c2[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * f)
                                    for x, y in zip(a, b))


class AgentCursor:
    def __init__(self):
        self._q: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._failed = False

    # ---- public API (safe from any thread, any time) ----

    def start(self) -> None:
        """Start the marker thread (no-op if disabled in config, already
        running, or tkinter is unavailable)."""
        if self._failed:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        if not self._enabled():
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    @staticmethod
    def _enabled() -> bool:
        try:
            if getattr(sys, "frozen", False):
                path = Path(sys.executable).parent / "config.json"
            else:
                path = Path(__file__).parent / "config.json"
            cfg = (json.loads(path.read_text(encoding="utf-8"))
                   if path.exists() else {})
            return bool(cfg.get("agent_cursor", True))
        except Exception:  # noqa: BLE001
            return True

    def moved(self, x: int, y: int) -> None:
        if self._alive():
            self._q.put(("move", int(x), int(y)))

    def clicked(self, button: str = "left") -> None:
        if self._alive():
            self._q.put(("click", button))

    def _alive(self) -> bool:
        return (not self._failed and self._thread is not None
                and self._thread.is_alive())

    # ---- tkinter thread ----

    def _run(self) -> None:
        try:
            import tkinter as tk
            root = tk.Tk()
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            root.wm_attributes("-transparentcolor", BG)
            root.configure(bg=BG)
            root.geometry(f"{SIZE}x{SIZE}+-2000+-2000")
            root.withdraw()  # hidden until the agent moves the mouse
            canvas = tk.Canvas(root, width=SIZE, height=SIZE, bg=BG,
                               highlightthickness=0, bd=0)
            canvas.pack()
            self._make_click_through(root)

            state = {"last": 0.0, "visible": False, "ripples": []}

            def draw_marker():
                canvas.delete("marker")
                pts: list = []
                for ax, ay in ARROW:
                    pts.extend((ax + TIP, ay + TIP))
                canvas.create_polygon(pts, fill=COLOR, outline=OUTLINE,
                                     width=1, tags="marker")

            def poll():
                now = time.time()
                try:
                    while True:
                        kind, *payload = self._q.get_nowait()
                        if kind == "move":
                            x, y = payload
                            # put the arrow's TIP exactly on the agent point
                            root.geometry(f"+{x - TIP}+{y - TIP}")
                            if not state["visible"]:
                                state["visible"] = True
                                draw_marker()
                                root.deiconify()
                            state["last"] = now
                        elif kind == "click":
                            state["ripples"].append(time.time())
                except queue.Empty:
                    pass

                # animate click ripples: expanding, fading rings
                for ripple in list(state["ripples"]):
                    age = now - ripple
                    if age >= RIPPLE_S:
                        state["ripples"].remove(ripple)
                        continue
                    f = age / RIPPLE_S
                    r = 4 + 26 * f
                    color = _blend(CLICK_COLOR, BG, f)
                    canvas.create_oval(TIP - r, TIP - r, TIP + r, TIP + r,
                                       outline=color, width=2, tags="ripple")
                if state["ripples"]:
                    canvas.tag_raise("marker")

                # hide when the agent goes quiet
                if (state["visible"] and state["last"]
                        and now - state["last"] > IDLE_HIDE_S):
                    state["visible"] = False
                    root.withdraw()

                root.after(30, poll)

            root.after(30, poll)
            root.mainloop()
        except Exception:  # noqa: BLE001 - cursor is best-effort
            self._failed = True

    @staticmethod
    def _make_click_through(root) -> None:
        """Make the marker window ignore the mouse (WS_EX_TRANSPARENT) so
        it never blocks clicks on whatever is underneath."""
        try:
            import ctypes
            user32 = ctypes.windll.user32
            GWL_EXSTYLE = -20
            WS_EX_TRANSPARENT = 0x00000020
            user32.GetParent.restype = ctypes.c_void_p
            user32.GetParent.argtypes = [ctypes.c_void_p]
            user32.GetWindowLongW.restype = ctypes.c_long
            user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
            user32.SetWindowLongW.restype = ctypes.c_long
            user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                              ctypes.c_long]
            hwnd = user32.GetParent(root.winfo_id())
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE,
                                  style | WS_EX_TRANSPARENT)
        except Exception:  # noqa: BLE001
            pass


CURSOR = AgentCursor()