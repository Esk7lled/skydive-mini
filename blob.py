"""Floating blob overlay — the app's minimized form.

A borderless, always-on-top window whose background is color-keyed to
transparent, so the blob appears to float over everything (like the
Skydive assistant chip). The blob is a custom animated flower:

  idle      — slow breathing pulse, gentle rotation
  listening — cyan petals + expanding sonar rings
  speaking  — fast bounce, light-blue glow

A little textbox under the blob shows the agent's response text (this is
the only feedback when the voice setting is off). Click the blob to
restore the main window.
"""

import math
import queue
import time
import tkinter as tk

from theme import ACCENT, BLUE, INPUT, FG, FONT, BG, LISTEN_RAMP, SPEAK_RAMP, IDLE_RAMP

_KEY = "#ff00ff"  # color-key colour: made transparent via WS_EX_LAYERED
BG_FALLBACK = BG  # solid background if color-key transparency fails


class BlobOverlay:
    def __init__(self, root, on_restore, launcher=None):
        self._on_restore = on_restore
        self._launcher = launcher  # explicit back-reference (no __self__ hacks)
        self._state = "idle"
        self._text_q: queue.Queue = queue.Queue()
        self._lines: list = []
        self._t0 = time.time()
        self._drag = None  # (start_x, start_y, win_x, win_y) while dragging
        self._items_ready = False  # canvas items are created once, then mutated

        self._top = tk.Toplevel(root)
        self._top.overrideredirect(True)
        self._top.attributes("-topmost", True)
        self._top.configure(bg=_KEY)

        self._canvas = tk.Canvas(self._top, bg=_KEY, highlightthickness=0,
                                 width=150, height=125)
        self._canvas.pack(padx=6, pady=(6, 2))
        # left-click = restore (unless it turns into a drag); drag = move;
        # right-click = context menu
        self._canvas.bind("<Button-1>", self._on_press)
        self._canvas.bind("<B1-Motion>", self._on_drag)
        self._canvas.bind("<ButtonRelease-1>", self._on_release)
        self._canvas.bind("<Button-3>", self._on_right_click)
        self._canvas.bind("<Motion>", self._on_hover)
        self._canvas.bind("<Leave>", lambda e: self._canvas.configure(
            cursor=""))

        self._box = tk.Text(self._top, bg=INPUT, fg=FG,
                            insertbackground=FG, font=(FONT, 9),
                            relief="flat", height=3, width=34, wrap="word",
                            state="disabled")
        self._box.pack(padx=6, pady=(0, 6))

        self._make_transparent()
        self._top.withdraw()  # hidden until first minimize
        self._animate()
        self._poll_text()

    # ---- drag-to-move + position memory ----
    def _on_press(self, event) -> None:
        # remember where the press happened; _drag stays None until the
        # pointer actually moves past the threshold (that's how we tell a
        # click from a drag)
        self._press_x = event.x_root
        self._press_y = event.y_root
        self._win_x0 = self._top.winfo_x()
        self._win_y0 = self._top.winfo_y()
        self._drag = None

    def _on_drag(self, event) -> None:
        dx = event.x_root - self._press_x
        dy = event.y_root - self._press_y
        # require a small threshold before treating it as a move, so a plain
        # click still restores the window. Use the MAX distance so a purely
        # horizontal (or vertical) drag registers as soon as it passes 6px.
        if max(abs(dx), abs(dy)) < 6:
            return
        self._drag = True
        # move relative to the *original* press point each motion event
        wx = self._win_x0 + dx
        wy = self._win_y0 + dy
        self._top.geometry(f"+{wx}+{wy}")
        self._save_pos(wx, wy)

    def _on_release(self, event) -> None:
        was_drag = self._drag
        self._drag = None
        if not was_drag:
            # a release without meaningful movement counts as a click
            self._on_restore()

    def _on_hover(self, event) -> None:
        self._canvas.configure(cursor="hand2")

    def _save_pos(self, x: int, y: int) -> None:
        try:
            import json
            from pathlib import Path
            import sys
            if getattr(sys, "frozen", False):
                path = Path(sys.executable).parent / "config.json"
            else:
                path = Path(__file__).parent / "config.json"
            cfg = json.loads(path.read_text(encoding="utf-8")) \
                if path.exists() else {}
            cfg["blob_pos"] = [x, y]
            path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        except Exception:  # noqa: BLE001 - best-effort
            pass

    def _load_pos(self):
        try:
            import json
            from pathlib import Path
            import sys
            if getattr(sys, "frozen", False):
                path = Path(sys.executable).parent / "config.json"
            else:
                path = Path(__file__).parent / "config.json"
            cfg = json.loads(path.read_text(encoding="utf-8"))
            pos = cfg.get("blob_pos")
            if isinstance(pos, (list, tuple)) and len(pos) == 2:
                return int(pos[0]), int(pos[1])
        except Exception:  # noqa: BLE001
            pass
        return None

    def _on_right_click(self, event) -> None:
        menu = tk.Menu(self._top, tearoff=0)
        menu.add_command(label="Restore window", command=self._on_restore)
        menu.add_command(label="Stop task", command=self._stop_task)
        menu.add_command(label="Toggle voice", command=self._toggle_voice)
        menu.add_separator()
        menu.add_command(label="Reset position", command=self._reset_pos)
        menu.add_command(label="Quit", command=self._quit)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _stop_task(self) -> None:
        try:
            if self._launcher is not None:
                self._launcher.request_stop()
        except Exception:  # noqa: BLE001
            pass

    def _toggle_voice(self) -> None:
        try:
            if self._launcher is not None:
                self._launcher._speak.set(not self._launcher._speak.get())
        except Exception:  # noqa: BLE001
            pass

    def _reset_pos(self) -> None:
        self._place()

    def _quit(self) -> None:
        try:
            self._top.destroy()
        except Exception:  # noqa: BLE001
            pass

    # ---- window chrome ----
    def _make_transparent(self) -> None:
        """Color-key the magenta background away (Windows layered window)."""
        try:
            import ctypes
            hwnd = self._top.winfo_id()
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x80000
            LWA_COLORKEY = 0x1
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(
                hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED)
            ctypes.windll.user32.SetLayeredWindowAttributes(
                hwnd, 0x00FF00FF, 0, LWA_COLORKEY)
        except Exception:  # noqa: BLE001 - fall back to solid dark bg
            self._top.configure(bg=BG_FALLBACK)
            self._canvas.configure(bg=BG_FALLBACK)

    def _place(self) -> None:
        self._top.update_idletasks()
        saved = self._load_pos()
        if saved is not None:
            self._top.geometry(f"+{saved[0]}+{saved[1]}")
            return
        sw = self._top.winfo_screenwidth()
        sh = self._top.winfo_screenheight()
        w = self._top.winfo_reqwidth()
        h = self._top.winfo_reqheight()
        self._top.geometry(f"+{max(0, (sw - w) // 2)}+{max(0, sh - h - 30)}")

    def show(self) -> None:
        self._place()
        self._top.deiconify()
        self._top.lift()

    def hide(self) -> None:
        self._top.withdraw()

    # ---- public API ----
    def set_state(self, state: str) -> None:
        """idle | listening — 'speaking' is detected via voice.is_speaking()."""
        self._state = state

    def set_text(self, text: str) -> None:
        self._text_q.put(text)

    # ---- text box ----
    def _poll_text(self) -> None:
        drained = []
        while True:
            try:
                drained.append(self._text_q.get_nowait())
            except queue.Empty:
                break
        if drained:
            self._lines.extend(drained)
            self._lines = self._lines[-4:]
            self._box.configure(state="normal")
            self._box.delete("1.0", "end")
            self._box.insert("1.0", "\n".join(self._lines))
            self._box.configure(state="disabled")
        self._top.after(150, self._poll_text)

    # ---- animation ----
    def _animate(self) -> None:
        try:
            self._draw()
        except tk.TclError:
            return
        self._top.after(50, self._animate)

    def _ensure_items(self) -> None:
        """Create the canvas items ONCE; _draw then mutates their
        coordinates/colours instead of deleting and recreating everything
        every frame (which caused flicker on slower machines)."""
        if self._items_ready:
            return
        c = self._canvas
        self._ring_ids = [c.create_oval(0, 0, 0, 0, outline="", width=1)
                          for _ in range(3)]
        self._petal_ids = [c.create_oval(0, 0, 0, 0, fill="#000000",
                                         outline="") for _ in range(8)]
        self._core_id = c.create_polygon(0, 0, 0, 0, 0, 0, smooth=True,
                                         fill="#2b6cd4", outline="")
        self._items_ready = True

    def _draw(self) -> None:
        self._ensure_items()
        c = self._canvas
        t = time.time() - self._t0
        state = self._state
        if state != "listening":
            try:
                import voice
                if voice.is_speaking():
                    state = "speaking"
            except Exception:  # noqa: BLE001
                pass

        cx, cy = 75, 60
        if state == "listening":
            scale = 1 + 0.10 * math.sin(2 * math.pi * t * 1.6)
            rot = t * 0.9
            ring = ACCENT
            ramp = LISTEN_RAMP
        elif state == "speaking":
            scale = 1 + 0.16 * abs(math.sin(2 * math.pi * t * 2.4))
            rot = 0.0
            ring = BLUE
            ramp = SPEAK_RAMP
        else:
            scale = 1 + 0.05 * math.sin(2 * math.pi * t / 3.2)
            rot = t * 0.15
            ring = BLUE
            ramp = IDLE_RAMP

        # sonar rings while listening (hidden otherwise)
        for k, rid in enumerate(self._ring_ids):
            if state == "listening":
                rr = ((t * 55) + k * 26) % 78
                width = max(1, int(3 - rr / 30))
                c.coords(rid, cx - rr, cy - rr, cx + rr, cy + rr)
                c.itemconfigure(rid, outline=ring, width=width)
            else:
                c.itemconfigure(rid, outline="")

        # petal ring with a soft gradient (light top -> deep bottom)
        n = 8
        R = 25 * scale
        pr = 15 * scale
        for i, pid in enumerate(self._petal_ids):
            a = i * 2 * math.pi / n + rot - math.pi / 2
            x = cx + R * math.cos(a)
            y = cy + R * math.sin(a)
            c.coords(pid, x - pr, y - pr, x + pr, y + pr)
            c.itemconfigure(pid, fill=ramp[i % len(ramp)])

        # darker rounded-triangle core (the Skydive gem)
        cr = 12 * scale
        c.coords(self._core_id, cx - cr, cy - cr * 0.8, cx + cr,
                 cy - cr * 0.8, cx, cy + cr)