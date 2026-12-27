"""Floating, draggable status panel with live voice feedback."""

import math
import queue
import time
import tkinter as tk

from theme import (BG, SURFACE, FG, MUTED, BORDER, HOVER, UI_FONT, ACCENT,
                   GREEN_TEXT, RED_TEXT, STOP, BLUE, mix)

_KEY = "#010203"
_COLORS = {"Listening": ACCENT, "Working": "#a5b4fc", "Speaking": "#67e8f9",
           "Ready": MUTED, "Done": GREEN_TEXT, "Stopped": RED_TEXT,
           "Observing": "#38bdf8", "Acting": "#c084fc", "Waiting": "#fcd34d",
           "Paused": MUTED, "Error": RED_TEXT, "Offline": "#f87171"}
# States the GUI sets explicitly via set_state(); _draw falls back to the
# live-flag logic (listening/running/speaking) for everything else.
_EXPLICIT_STATES = {"observing", "acting", "waiting", "paused", "error", "offline"}


class BlobOverlay:
    def __init__(self, root, on_restore, launcher=None):
        self._on_restore = on_restore
        self._launcher = launcher
        self._state = "idle"
        self._text_q = queue.Queue()
        self._lines = []
        self._preview = ""
        self._step = ""
        self._outcome = ""
        self._outcome_until = 0
        self._drag = False
        self._hover = ""
        self._job = None
        self._compact = False
        self._level = 0
        self.bounds = None
        self._top = top = tk.Toplevel(root)
        top.withdraw()
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        try:
            top.attributes("-transparentcolor", _KEY)
            key = _KEY
        except tk.TclError:
            key = BG
        top.configure(bg=key)
        top.bind("<Configure>", self._remember_bounds)
        self._scale = top.winfo_fpixels("1i") / 96
        p = self._px
        self._canvas = c = tk.Canvas(top, bg=key, width=p(324), height=p(121),
                                     highlightthickness=0, cursor="hand2")
        c.pack()
        c.bind("<ButtonPress-1>", self._on_press)
        c.bind("<B1-Motion>", self._on_drag)
        c.bind("<ButtonRelease-1>", self._on_release)
        c.bind("<Button-3>", self._on_right_click)
        c.bind("<Motion>", lambda e: self._highlight(self._hit(e)))
        c.bind("<Leave>", lambda e: self._highlight(""))
        self._box = tk.Text(c, bg=SURFACE, fg=FG, insertbackground=FG, bd=0,
                            padx=p(8), pady=p(4), font=(UI_FONT, 10), relief="flat",
                            highlightthickness=0, wrap="word", state="disabled")
        self._box.bind("<Button-3>", self._on_right_click)
        self._box.tag_configure("preview", foreground=ACCENT)
        self._box.tag_configure("older", foreground=MUTED)
        self._layout()

    def _px(self, v):
        return round(v * self._scale)

    def _layout(self):
        p, c = self._px, self._canvas
        h = 56 if self._compact else 121
        c.configure(height=p(h))
        c.delete("all")
        r = 22
        edge = [r, 1, 324-r, 1, 323, 1, 323, r, 323, h-r, 323, h-1,
                324-r, h-1, r, h-1, 1, h-1, 1, h-r, 1, r, 1, 1]
        self._frame = c.create_polygon(*map(p, edge), smooth=True, splinesteps=24, fill=SURFACE,
                         outline=BORDER, width=p(1))
        if not self._compact:
            c.create_line(p(14), p(54), p(310), p(54), fill=BORDER)
            c.create_window(p(162), p(85), width=p(306), height=p(57), window=self._box)
        self._rings = [c.create_oval(0, 0, 1, 1, outline="") for _ in range(4)]
        self._bars = [c.create_line(0, 0, 1, 1, width=p(2.6), capstyle="round")
                      for _ in range(5)]
        self._title = c.create_text(p(60), p(26), anchor="w", fill=FG,
                                     font=(UI_FONT, 11, "bold"))
        self._detail = c.create_text(p(230), p(27), anchor="e", fill=MUTED,
                                      font=(UI_FONT, 9))
        self._wave = [c.create_line(0, 0, 1, 1, width=p(2.5), capstyle="round")
                      for _ in range(15)]
        self._fold = c.create_oval(p(238), p(12), p(268), p(42), outline="")
        d = 3 if self._compact else -3
        c.create_line(p(248), p(27-d), p(253), p(27+d), p(258), p(27-d),
                      width=p(2), capstyle="round", joinstyle="round", fill=MUTED)
        self._button = c.create_oval(p(274), p(10), p(308), p(44), outline="")
        self._symbol = c.create_text(p(291), p(26), fill=FG,
                                      font=("Segoe UI Symbol", 12, "bold"))
        self._last_style = None
        self._draw()

    def _hit(self, event):
        x, y = event.x / self._scale, event.y / self._scale
        if (x - 291)**2 + (y - 27)**2 <= 18**2:
            return "button"
        if (x - 253)**2 + (y - 27)**2 <= 16**2:
            return "fold"
        return "panel"

    def _highlight(self, name):
        self._hover = name

    def _on_press(self, event):
        self._press_x, self._press_y = event.x_root, event.y_root
        self._win_x0, self._win_y0 = self._top.winfo_x(), self._top.winfo_y()
        self._pressed = self._hit(event)
        self._drag = False

    def _on_drag(self, event):
        dx, dy = event.x_root - self._press_x, event.y_root - self._press_y
        if self._pressed != "panel" or (not self._drag and max(abs(dx), abs(dy)) < 6):
            return
        self._drag = True
        self._top.geometry(f"+{self._win_x0 + dx}+{self._win_y0 + dy}")

    def _on_release(self, event):
        if self._drag:
            from gui import _save_config_key
            _save_config_key("blob_pos", [self._top.winfo_x(), self._top.winfo_y()])
            self._drag = False
        elif self._pressed == self._hit(event):
            if self._pressed == "fold":
                self._compact = not self._compact
                self._layout()
            elif self._pressed == "button" and self._launcher:
                if self._launcher._agent_running:
                    self._launcher.request_stop()
                else:
                    self._launcher._on_main_toggle()
            else:
                self._on_restore()

    def _on_right_click(self, event):
        menu = tk.Menu(self._top, tearoff=0, bg=SURFACE, fg=FG,
                       activebackground=HOVER, activeforeground=ACCENT)
        menu.add_command(label="Restore window", command=self._on_restore)
        if self._launcher:
            menu.add_command(label="Stop task", command=self._launcher.request_stop)
            menu.add_checkbutton(label="Speak outcomes", variable=self._launcher._speak)
        menu.add_separator()
        menu.add_command(label="Reset position", command=self._reset_pos)
        menu.add_command(label="Quit", command=self._launcher._close if self._launcher
                         else self._top.master.destroy)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
            menu.destroy()

    def _reset_pos(self):
        from gui import _save_config_key
        _save_config_key("blob_pos", None)
        self._place()

    def _place(self):
        from gui import _read_config
        saved = _read_config().get("blob_pos")
        if isinstance(saved, list) and len(saved) == 2 and all(type(n) is int for n in saved):
            from wininput import _virtual_bounds
            left, top, width, height = _virtual_bounds()
            x, y = saved
            if left <= x < left + width - 40 and top <= y < top + height - 40:
                self._top.geometry(f"+{x}+{y}")
                return
        sw, sh = self._top.winfo_screenwidth(), self._top.winfo_screenheight()
        self._top.geometry(f"+{max(0, (sw-self._px(324))//2)}+{max(0, sh-self._px(195))}")

    def _remember_bounds(self, event):
        if event.widget is self._top and self._top.winfo_ismapped():
            self.bounds = (event.x, event.y, event.width, event.height)

    def show(self):
        self._place()
        self._top.deiconify()
        self._top.lift()
        if self._job is None:
            self._tick()

    def hide(self):
        if self._job is not None:
            self._top.after_cancel(self._job)
            self._job = None
        self._top.withdraw()
        self.bounds = None

    def set_state(self, state):
        self._state = state

    def set_text(self, text, severity=None):
        self._text_q.put(("line", text, severity))

    def set_partial(self, text):
        self._text_q.put(("preview", text, None))

    def _poll_text(self):
        changed = False
        while True:
            try:
                kind, text, severity = self._text_q.get_nowait()
            except queue.Empty:
                break
            if kind == "preview":
                self._preview = text
            elif text.startswith("step "):
                self._step = text[5:]
                self._outcome = ""
                continue
            else:
                if severity in ("done", "error"):
                    self._outcome = "Done" if severity == "done" else "Stopped"
                    self._outcome_until = time.monotonic() + 2
                if not self._lines or self._lines[-1] != text:
                    self._lines = (self._lines + [text])[-4:]
            changed = True
        if changed:
            box = self._box
            box.configure(state="normal")
            box.delete("1.0", "end")
            # A partial is transient and never enters reply history.
            lines = self._lines
            for index, line in enumerate(lines):
                tag = "older" if index < len(lines)-1 else ""
                box.insert("end", ("\n" if index else "") + line, tag)
            if self._preview and not self._compact:
                box.insert("end", ("\n" if lines else "") + self._preview, "preview")
            box.see("end")
            box.configure(state="disabled")

    def _draw(self):
        import voice
        t = time.monotonic()
        running = bool(self._launcher and self._launcher._agent_running)
        listener = self._launcher._listener if self._launcher else None
        listening = listener.running if listener else self._state == "listening"
        state = "Listening" if listening else "Ready"
        if running:
            state = "Working"
        elif self._outcome and t < self._outcome_until:
            state = self._outcome
        if self._state in _EXPLICIT_STATES:
            state = self._state.capitalize()
        if voice.is_speaking():
            state = "Speaking"
        color = _COLORS[state]
        stopped = not (running or listening)
        detail = self._step if running else ""
        if self._hover == "button":
            detail = "Start" if stopped else "Stop"
        c, p = self._canvas, self._px
        style = (state, detail, stopped, self._hover)
        if self._last_style != style:
            self._last_style = style
            c.itemconfigure(self._title, text=state, fill=color)
            c.itemconfigure(self._detail, text=detail)
            c.itemconfigure(self._fold, fill=HOVER if self._hover == "fold" else SURFACE)
            c.itemconfigure(self._frame, outline=mix(BORDER, color, .48))
            for i, bar in enumerate(self._wave):
                c.itemconfigure(bar, state="hidden" if detail else "normal",
                                fill=mix(SURFACE, color, .93 - abs(7-i)*.08))
            fill = BLUE if stopped else STOP
            if self._hover == "button":
                fill = mix(fill, FG, .16)
            c.itemconfigure(self._button, fill=fill)
            c.itemconfigure(self._symbol, text="▶" if stopped else "■")
            for bar in self._bars:
                c.itemconfigure(bar, fill=color)
        level = getattr(listener, "level", 0) if listening else 0
        if state == "Speaking":
            level = .56 + .28 * math.sin(12*t)
        self._level += (level-self._level)*.45
        if not detail:
            for k, bar in enumerate(self._wave):
                x = p(156 + 4.8*k)
                amplitude = .5 + .5*math.sin(12*t - k*1.4)
                h = p(1 + (1 - abs(7-k)/9) * (2 + min(1, self._level)*11) * amplitude)
                c.coords(bar, x, p(27)-h, x, p(27)+h)
        for k, ring in enumerate(self._rings):
            r = 21 - 2*k + 1.2*self._level + .6*math.sin(3*t+k*.4)
            c.coords(ring, p(30-r), p(27-r), p(30+r), p(27+r))
            c.itemconfigure(ring, fill=mix(BG, color, (.12, .21, .46, .19)[k]))
        for k, bar in enumerate(self._bars):
            x = p(30 + (k-2)*4.2)
            base = (2, 4, 6, 4, 2)[k]
            lift = self._level * (4+3*math.sin(18*t+k*1.2))
            if running:
                lift = 2*math.sin(t*7-k*1.1)
            h = p(max(1, base + lift))
            c.coords(bar, x, p(27)-h, x, p(27)+h)

    def _tick(self):
        self._poll_text()
        self._draw()
        active = self._level > .02 or self._hover in ("button", "fold")
        self._job = self._top.after(33 if active else 80, self._tick)
