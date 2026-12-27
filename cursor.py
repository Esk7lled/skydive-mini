"""Non-activating Windows pointer for the agent. The system cursor stays intact."""

import ctypes
import json
import queue
import sys
import threading
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from theme import ACCENT, GREEN_TEXT, ON_COLOR

IDLE_HIDE_S = 1.6
RIPPLE_S = .42
SIZE = 88


def _pointer(size):
    """Antialias once per display scale. The tip is the center of the sprite."""
    n = size * 3
    image = Image.new("RGBA", (n, n))
    draw = ImageDraw.Draw(image)
    scale = n / SIZE

    def points(*pairs):
        return [(round(n/2 + x*scale), round(n/2 + y*scale)) for x, y in pairs]

    edge = points((0, 0), (30, 12), (19, 16), (28, 26), (22, 32),
                  (13, 21), (8, 31), (0, 0))
    draw.line(edge, fill=(0, 139, 255, 145), width=round(9*scale), joint="curve")
    draw.polygon([(x, y + 3*scale) for x, y in edge], fill=(0, 6, 24, 155))
    image = image.filter(ImageFilter.GaussianBlur(2*scale))
    draw = ImageDraw.Draw(image)
    draw.line(edge, fill="#061326", width=round(5*scale), joint="curve")
    draw.polygon(edge, fill=ON_COLOR)
    draw.polygon(points((2, 2), (26, 12), (16, 15), (22, 29),
                        (13, 18), (9, 26)), fill=ACCENT)
    draw.polygon(points((2, 2), (16, 15), (26, 26), (22, 30)), fill="#0966ee")
    draw.polygon(points((2, 2), (13, 18), (9, 26)), fill="#0099f5")
    draw.polygon(points((2, 2), (16, 15), (13, 18)), fill="#43edff")
    draw.polygon(points((2, 2), (26, 12), (16, 15)), fill="#cbfbff")
    return image.resize((size, size), Image.Resampling.LANCZOS)


def _feedback(pointer, progress, button):
    if progress >= 1:
        return pointer
    size = pointer.width
    radius = (5 + 32 * (1 - (1 - progress)**2)) * size / SIZE
    center = size / 2
    box = (center-radius, center-radius, center+radius, center+radius)
    color = GREEN_TEXT if button == "left" else ACCENT
    halo = Image.new("RGBA", (size*2, size*2))
    box = tuple(2*x for x in box)
    draw = ImageDraw.Draw(halo)
    draw.ellipse(box, fill=(70, 180, 255, int(45*(1-progress))), outline=color,
                 width=max(1, round(5*(1-progress)*size/SIZE)))
    inset = radius*.52
    draw.ellipse((box[0]+inset, box[1]+inset, box[2]-inset, box[3]-inset),
                 outline=(210, 249, 255, 185), width=max(1, round(2*size/SIZE)))
    halo = halo.resize(pointer.size, Image.Resampling.LANCZOS)
    halo.putalpha(halo.getchannel("A").point(lambda a: int(a*(1-progress))))
    halo.alpha_composite(pointer)
    return halo


class AgentCursor:
    def __init__(self):
        self._q = queue.Queue()
        self._thread = None
        self._failed = False

    def start(self):
        if self._failed or (self._thread and self._thread.is_alive()):
            return
        import preferences
        folder = preferences.directory()
        try:
            if not json.loads((folder / "config.json").read_text(encoding="utf-8")).get(
                    "agent_cursor", True):
                return
        except (OSError, ValueError):
            pass
        self._thread = threading.Thread(target=self._run, daemon=True, name="AgentCursor")
        self._thread.start()

    def moved(self, x, y):
        if self._thread and not self._failed:
            self._q.put(("move", (int(x), int(y))))

    def clicked(self, button="left"):
        if self._thread and not self._failed:
            self._q.put(("click", button))

    def _run(self):
        try:
            import win32con as c
            import win32gui as g
            style = (c.WS_EX_LAYERED | c.WS_EX_TRANSPARENT | c.WS_EX_NOACTIVATE |
                     c.WS_EX_TOOLWINDOW | c.WS_EX_TOPMOST)
            size = SIZE
            try:
                size = 2 * round(SIZE * ctypes.windll.user32.GetDpiForSystem() / 192)
            except AttributeError:
                pass
            pointer = _pointer(size)
            hwnd = g.CreateWindowEx(style, "STATIC", "", c.WS_POPUP, 0, 0,
                                    size, size, 0, 0, 0, None)
            dc = g.CreateCompatibleDC(0)
            bitmap = g.CreateBitmap(size, size, 1, 32, None)
            old = g.SelectObject(dc, bitmap)
            try:
                self._animate(g, c, hwnd, dc, bitmap, pointer)
            finally:
                g.SelectObject(dc, old)
                g.DeleteObject(bitmap)
                g.DeleteDC(dc)
                g.DestroyWindow(hwnd)
        except Exception:
            self._failed = True

    def _animate(self, g, c, hwnd, dc, bitmap, pointer):
        position = None
        button = "left"
        last = click = 0
        delay = .25
        while True:
            if g.PumpWaitingMessages():
                return
            try:
                event, value = self._q.get(timeout=delay)
            except queue.Empty:
                event = None
            now = time.monotonic()
            if event == "move":
                position = value
                last = now
                click = 0
            elif event == "click":
                button = value
                click = last = now
            elif event == "quit":
                return
            if position is None:
                continue
            age = now - last
            if age >= IDLE_HIDE_S:
                g.ShowWindow(hwnd, c.SW_HIDE)
                position = None
                delay = .25
                continue
            alpha = min(255, round(255 * (IDLE_HIDE_S - age) / .24))
            progress = (now - click) / RIPPLE_S
            frame = _feedback(pointer, progress, button)
            pixels = frame.convert("RGBa").tobytes("raw", "BGRa")
            ctypes.windll.gdi32.SetBitmapBits(ctypes.c_void_p(int(bitmap)), len(pixels), pixels)
            pos = tuple(v - pointer.width // 2 for v in position)
            g.UpdateLayeredWindow(hwnd, 0, pos, pointer.size, dc, (0, 0), 0,
                                  (0, 0, alpha, 1), c.ULW_ALPHA)
            if event == "move":
                g.ShowWindow(hwnd, c.SW_SHOWNOACTIVATE)
            delay = .016 if progress < 1 or alpha < 255 else .1


CURSOR = AgentCursor()
