"""GUI launcher mode: double-click friendly window for Skydive-mini.

The Launcher doubles as the 'overlay' object run_agent expects
(post_status / request_stop / stop_event), so no second Tk window is
needed — the launcher window shows live status and has Start/Stop.

Navigation and view rendering live here and in ui_controls.py.
"""

import queue
import tkinter as tk
import ui_controls as ui
from tkinter import ttk
import preferences
import updates
import re
import threading
import time

# ---- theme ----
# One shared palette (theme.py) so the launcher, blob and status bar
# stay visually consistent. No hardcoded hex strings in this file.
from theme import (BG, SURFACE, INPUT, FG, MUTED, DIM, ZINC, ACCENT,
                   GREEN, RED, BLUE, BORDER, HOVER, ON_COLOR, UI_FONT,
                   STATUS_COLORS, FONT, mix, RAIL, SELECTED, SKY, GLOW, STOP, GREEN_TEXT)


def _provider(url: str) -> str:
    from ipaddress import ip_address
    from urllib.parse import urlsplit
    try:
        host = urlsplit(url if "://" in url else "//" + url).hostname or ""
        if host == "localhost" or host.endswith((".local", ".localhost")):
            return "Local"
        if ip_address(host).is_private:
            return "Local"
    except ValueError:
        pass
    return "Cloud"


def _wrap_label(event):
    width = max(80, event.width - 8)
    if int(event.widget.cget("wraplength")) != width:
        event.widget.configure(wraplength=width)


def _style(root):
    from tkinter import ttk
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=BG, foreground=FG, font=(UI_FONT, 10),
                    bordercolor=BG, lightcolor=BG, darkcolor=BG)
    style.configure("TNotebook", borderwidth=0, tabmargins=0)
    style.configure("TNotebook.Tab", padding=(18, 7), foreground=MUTED,
                    font=(UI_FONT, 10, "bold"))
    style.map("TNotebook.Tab", background=[("selected", SURFACE), ("active", HOVER)],
              foreground=[("selected", ACCENT), ("active", FG)])
    style.configure("TCombobox", padding=4, arrowcolor=ACCENT,
                    background=HOVER, bordercolor=BORDER, insertcolor=FG)
    style.map("TCombobox", fieldbackground=[("!disabled", INPUT)],
              background=[("active", ZINC), ("!disabled", HOVER)],
              foreground=[("!disabled", FG)], bordercolor=[("focus", ACCENT)])
    style.configure("Vertical.TScrollbar", troughcolor=BG, background=ZINC,
                    arrowcolor=MUTED, gripcount=0)
    style.map("Vertical.TScrollbar", background=[("active", DIM)])
    for key, color in (("background", INPUT), ("foreground", FG),
                       ("selectBackground", ACCENT), ("selectForeground", BG)):
        root.option_add("*TCombobox*Listbox." + key, color)
    root.option_add("*Button.activeBackground", ZINC)
    root.option_add("*Button.activeForeground", ON_COLOR)
    root.option_add("*Button.borderWidth", 0)
    root.option_add("*Button.padX", 9)
    root.option_add("*Button.padY", 6)
    root.option_add("*Entry.selectBackground", SELECTED)
    root.option_add("*Entry.selectForeground", FG)


def _set_dpi_aware() -> None:
    """Make the process per-monitor DPI aware so the UI is crisp on
    high-resolution displays instead of being bitmap-scaled by Windows."""
    try:
        import ctypes
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        user32 = ctypes.windll.user32
        context = ctypes.c_void_p(-4)
        if user32.SetProcessDpiAwarenessContext(context):
            return
        # A library may have set process awareness before the launcher opened.
        if user32.SetThreadDpiAwarenessContext(context):
            return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        pass


_config_path = preferences.config_path


def _icon_path():
    """Location of the bundled app icon (for the window/taskbar icon)."""
    import sys
    from pathlib import Path
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", "")) / "skydive-swift.ico"
    return Path(__file__).parent / "skydive-swift.ico"


def _read_config() -> dict:
    try:
        return preferences.read()
    except (ValueError, OSError):
        return {}


def _save_config_key(key: str, value) -> None:
    preferences.save({key: value})


class Launcher:
    def __init__(self, build_args):
        self.stop_event = threading.Event()
        self._status_q: queue.Queue = queue.Queue()
        self._confirm_q: queue.Queue = queue.Queue()
        self._teach_q: queue.Queue = queue.Queue()
        self._build_args = build_args  # callable(task, ...) -> Namespace
        self._root = None
        self._utterances = queue.Queue()  # finalized idle speech for Tk
        self._voice_queue: queue.Queue = queue.Queue()  # mid-task voice notes
        self._agent_running = False
        self._listener = None  # voice.ContinuousListener, created on demand
        self._blob = None  # blob.BlobOverlay, created on first minimize
        self._blob_mode = False
        self._found_models = []  # model files found by the drive search
        self._geometry_job = None
        self._button_state = None
        self._pressed = self._hover = False
        self._release_job = None
        self._server_models = []
        self._model_request = 0
        self._model_results = queue.Queue()
        self._pulse_job = None  # after() job id for the START-button pulse
        self._hotkey_q: queue.Queue = queue.Queue()  # global hotkey events
        self._learn_var = None
        self._learned_inner = None

    # ---- overlay API used by run_agent ----
    def post_status(self, text: str, severity: str | None = None) -> None:
        """Use a theme severity or infer the status color from the text."""
        self._status_q.put((text, severity))

    def overlay_bounds(self):
        return self._blob.bounds if self._blob_mode and self._blob else None

    def request_stop(self) -> None:
        self.stop_event.set()
        try:
            while True:
                self._utterances.get_nowait()
        except queue.Empty:
            pass
        self.post_status("STOPPED by user")

    # ---- safety-gate confirmer (called from the agent thread) ----
    def confirm(self, prompt: str) -> bool:
        """Ask the user on the GUI thread; blocks until answered (60 s cap)."""
        result = {"ok": False}
        answered = threading.Event()
        self._confirm_q.put((prompt, result, answered))
        deadline = time.monotonic() + 60
        while not answered.wait(.1):
            if self.stop_event.is_set() or time.monotonic() >= deadline:
                answered.set()
                return False
        return result["ok"] and not self.stop_event.is_set()

    # ---- teach hook (called from the agent thread in learn mode) ----
    def _teach_hook(self, name: str):
        """Ask the user what an unknown spoken name should open; blocks
        until answered (60 s cap). Returns the target or None."""
        result = {"target": None}
        answered = threading.Event()
        self._teach_q.put((name, result, answered))
        deadline = time.monotonic() + 60
        while not answered.wait(.1):
            if self.stop_event.is_set() or time.monotonic() >= deadline:
                answered.set()
                return None
        return None if self.stop_event.is_set() else result["target"]

    # ---- UI ----
    def run(self) -> None:
        import tkinter as tk
        import tkinter.ttk as ttk
        import actions

        _set_dpi_aware()
        root = tk.Tk()
        self._root = root
        self.updater = updates.UpdateUI(self)
        root.title("Skydive Mini")
        _style(root)
        scale = root.winfo_fpixels("1i") / 96
        self.scale = scale
        root.minsize(round(680 * scale), round(530 * scale))
        self._geometry = _read_config().get("window_geometry")
        if isinstance(self._geometry, str) and re.fullmatch(
                r"[1-9]\d{1,4}x[1-9]\d{1,4}([+-]-?\d{1,6}){2}", self._geometry):
            root.geometry(self._geometry)
        else:
            root.geometry(f"{round(1010 * scale)}x{round(728 * scale)}")
        root.protocol("WM_DELETE_WINDOW", self._close)
        root.configure(bg=BG)
        root.bind("<Configure>", self._on_configure)
        try:
            root.iconbitmap(str(_icon_path()))
        except Exception:  # noqa: BLE001 - icon is best-effort
            pass

        self._activity = []
        self._current_task = ""
        names = ("Agent", "Activity", "Models", "Voice", "Memory",
                 "Diagnostics", "Settings", "About")
        self.rail = ui.Rail(root, names, self._navigate)
        self.rail.pack(side="left", fill="y")
        tk.Frame(root, bg=BORDER, width=1).pack(side="left", fill="y")
        self.workspace = tk.Frame(root, bg=BG)
        self.workspace.pack(side="left", fill="both", expand=True)
        self.pages = tabs = {name: tk.Frame(self.workspace, bg=BG) for name in names}
        self._build_footer()
        for i, name in enumerate(names, 1):
            root.bind(f"<Control-Key-{i}>", lambda _, n=name: self._navigate(n))
        root.bind("<Control-Tab>", lambda _: self._cycle(1))
        root.bind("<Control-Shift-Tab>", lambda _: self._cycle(-1))
        self.workspace.bind("<Configure>", self._resize_shell)
        self._build_agent_tab(tabs["Agent"])
        self._build_activity_tab(tabs["Activity"])
        self._build_models_tab(tabs["Models"])
        self._build_voice_tab(tabs["Voice"])
        self._build_memory_tab(tabs["Memory"])
        self._build_diagnostics_tab(tabs["Diagnostics"])
        self._build_settings_tab(tabs["Settings"])
        self._build_about_tab(tabs["About"])

        # minimize-to-blob: when the window is minimized, the app becomes
        # the floating blob overlay instead
        root.bind("<Unmap>", self._on_unmap)

        # global hotkeys (work even when the window is hidden/minimized)
        self._register_hotkeys()
        self._keyhint_text()

        self._navigate("Agent")
        root.after_idle(self._dark_title)
        # wire learn mode: config -> resolver + checkbox
        actions.set_teach_hook(self._teach_hook)
        self._learn_var.set(bool(_read_config().get("learn_mode", False)))
        actions.set_learn_mode(self._learn_var.get())

        # first run: offer the setup wizard once
        root.after(400, self._maybe_wizard)

        # Preload the model before the user speaks, so the first task
        # does not wait on a cold load. Background thread only.
        root.after(600, self._preload_model)
        if _read_config().get("fast_speech"):
            import voice
            threading.Thread(target=voice.warm_cached_speech, daemon=True).start()

        root.after(100, self._poll)
        root.mainloop()

    def _preload_model(self) -> None:
        """Warm the model in the background (setting: load_model_on_startup,
        default on). Direct mode loads the GGUF into the shared cache;
        HTTP mode just checks the server answers. Never blocks the GUI."""
        if not _read_config().get("load_model_on_startup", True):
            return
        def warm():
            try:
                import agent
                client = agent.make_client(self._build_args("warmup"))
                ensure = getattr(client, "_ensure_loaded", None)
                if callable(ensure):
                    loaded = ensure()
                    if hasattr(client, "source"):
                        if loaded is client.source:
                            self.post_status("CUDA unavailable. Using local CPU inference.", "info")
                        else:
                            self.post_status("Local CUDA model ready", "success")
                        return
                else:
                    client.list_models()
                self.post_status("Model ready", "success")
            except Exception as exc:  # noqa: BLE001
                self.post_status(f"Model preload failed: {exc}", "error")
        threading.Thread(target=warm, daemon=True).start()

    def _maybe_wizard(self) -> None:
        """Open the setup wizard on first launch (no `setup_done` key)."""
        try:
            import wizard
            if wizard.needs_setup(_read_config()):
                wizard.run_wizard(self._root, on_done=self._refresh_settings)
            elif _read_config().get("auto_update", True):
                self.updater.start()
        except Exception as exc:
            self.post_status(f"Setup failed ({type(exc).__name__}). Open Settings to retry.", "error")

    def _refresh_settings(self) -> None:
        """Re-read config.json after the wizard saved, and update the
        settings-tab widgets that mirror it."""
        try:
            cfg = _read_config()
            self._whisper_var.set(str(cfg.get("whisper_model", "base")))
            self._model_var.set(str(cfg.get("model", "")))
            self._base_url_var.set(str(cfg.get("base_url", "")))
            self._api_key_var.set(preferences.key_for(self._base_url_var.get()))
            self._update_var.set(cfg.get("auto_update", True))
            self._planner_var.set(str(cfg.get("planner_model") or ""))
            self._inference_var.set(str(cfg.get("inference", "http")).lower())
            self._preload_var.set(bool(cfg.get("load_model_on_startup", True)))
            self._bargein_var.set(bool(cfg.get("barge_in", True)))
            self._sounds_var.set(bool(cfg.get("sounds")))
            self._learn_var.set(bool(cfg.get("learn_mode")))
            self._speak.set(bool(cfg.get("speak_outcome", True)))
            self._mode.set(str(cfg.get("mode") or "background"))
            self._adaptive.set(bool(cfg.get("adaptive_wait", True)))
            import actions
            actions.set_learn_mode(self._learn_var.get())
            self._show_active_model()
        except Exception:  # noqa: BLE001 - refresh is best-effort
            pass

    def _register_hotkeys(self) -> None:
        """Register global hotkeys via the `keyboard` package (best-effort):
        Ctrl+Alt+S toggles listening, Ctrl+Alt+X stops the current task."""
        try:
            import keyboard

            def _on_toggle():
                self._hotkey_q.put("toggle")

            def _on_stop():
                self._hotkey_q.put("stop")

            keyboard.add_hotkey("ctrl+alt+s", _on_toggle)
            keyboard.add_hotkey("ctrl+alt+x", _on_stop)
            self._hotkeys_ok = True
        except Exception:  # noqa: BLE001 - hook unavailable; buttons still work
            self._hotkeys_ok = False

    def _drain_hotkeys(self) -> None:
        """Run any queued global-hotkey actions on the GUI thread."""
        try:
            while True:
                action = self._hotkey_q.get_nowait()
                if action == "toggle":
                    self._on_main_toggle()
                elif action == "stop":
                    if self._is_active():
                        self._on_main_toggle()
        except queue.Empty:
            pass

    def _on_configure(self, event) -> None:
        if event.widget is not self._root or self._root.state() != "normal":
            return
        geometry = self._root.geometry()
        if geometry == self._geometry:
            return
        self._geometry = geometry
        if self._geometry_job:
            self._root.after_cancel(self._geometry_job)
        self._geometry_job = self._root.after(350, self._save_geometry)

    def _save_geometry(self):
        self._geometry_job = None
        _save_config_key("window_geometry", self._geometry)

    def _close(self):
        self.stop_event.set()
        if self._listener and self._listener.running:
            self._listener.stop()
        if self._blob:
            self._blob.hide()
        if self._geometry_job:
            self._root.after_cancel(self._geometry_job)
            self._save_geometry()
        self._root.destroy()

    def _px(self, size):
        return round(size*self.scale)

    def _dark_title(self):
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(self._root.winfo_id())
            for attr, value in ((20, 1), (35, int(RAIL[5:7]+RAIL[3:5]+RAIL[1:3], 16))):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(ctypes.c_int(value)), 4)
        except (AttributeError, OSError):
            pass

    def _navigate(self, name):
        self.pages[self.rail.active].pack_forget()
        self.rail.active = name
        self.rail.redraw()
        self.pages[name].pack(fill="both", expand=True)
        if name == "Models":
            self._refresh_models_tab()
        elif name == "Diagnostics":
            self._refresh_diagnostics()
        self._root.focus_set()
        return "break"

    def _cycle(self, step):
        names = list(self.pages)
        return self._navigate(names[(names.index(self.rail.active)+step) % len(names)])

    def _resize_shell(self, event):
        if event.widget != self.workspace:
            return
        self.rail.fit(self._root.winfo_width() < self._px(860) or event.height < self._px(570))
        if not hasattr(self, "_hero"):
            return
        short = event.height < self._px(640)
        p = self._px
        self._hero.config(height=min(p(290),round(event.height*(.32 if short else .34))))
        self._agent_pad = p(22 if event.width < p(690) else 34)
        self._controls.pack_configure(padx=self._agent_pad, pady=(0,p(10 if short else 22)))
        self._modes.pack_configure(pady=(p(5 if short else 11),p(8 if short else 16)))
        self._mode_title.pack_configure(pady=(p(9 if short else 22),0))
        self._compose.pack_configure(padx=self._agent_pad, pady=(0, p(2)))
        self._hero.coords(self._hero_title,self._agent_pad,p(40 if short else 62))
        self._hero.itemconfigure(self._hero_title,font=ui.face(self._root,32 if short else 39,True))
        self._main_btn.place_configure(x=self._agent_pad,y=p(78 if short else 114))
        self._hero.coords(self._keyhint,self._agent_pad,p(144 if short else 182))
        for chip in self._mode_widgets.values():
            chip.config(height=p(56 if short else 80))

    def _build_footer(self):
        p = self._px
        footer = tk.Frame(self.workspace,bg=RAIL)
        footer.pack(fill="x",side="bottom")
        tk.Frame(footer,height=1,bg=BORDER).pack(fill="x")
        self._dot = tk.Label(footer,text="●",bg=RAIL,fg=GREEN_TEXT,font=ui.face(footer,13))
        self._dot.pack(side="left",padx=(p(22),p(6)))
        self._model_link = tk.Button(footer,bg=RAIL,fg=ACCENT,activebackground=HOVER,
                                     activeforeground=FG,relief="flat",font=ui.face(footer,13),
                                     command=lambda:self._navigate("Models"),cursor="hand2")
        self._model_link.pack(side="right",padx=p(13),pady=p(4))
        self._status = tk.Label(footer,text="Ready",bg=RAIL,fg=MUTED,
                                font=ui.face(footer,13),anchor="w",justify="left",height=1)
        self._status.pack(fill="x",expand=True,side="left")
        self._status.bind("<Button-1>", self._status_detail)
        self._status.configure(cursor="hand2")

    def _status_detail(self, _):
        from tkinter import messagebox
        messagebox.showinfo("Skydive Mini", self._status.cget("text"),parent=self._root)

    def _keyhint_text(self):
        text = "Press Esc twice to stop" if self._is_active() else (
            "Ctrl + Alt + S" if getattr(self, "_hotkeys_ok", False) else "Voice control")
        self._hero.itemconfigure(self._keyhint,text=text)

    def _paint_button(self):
        import math
        active, listening, _, _ = self._button_state
        glow = .16*(1+math.sin(time.monotonic()*3)) if listening else 0
        self._main_btn.color = mix(STOP,ACCENT,glow) if active else BLUE
        self._main_btn.paint()

    def _pulse_btn(self):
        self._paint_button()
        self._pulse_job = self._root.after(65,self._pulse_btn)

    def _build_agent_tab(self, parent):
        p = self._px
        self._agent_pad = p(30)
        self._hero = hero = ui.Banner(parent)
        hero.pack(fill="x")
        self._hero_title = hero.create_text(p(30),p(62),anchor="w",text="Voice control",
                                            font=ui.face(parent,39,True),fill=FG)
        self._main_btn = ui.Action(hero,"Start listening",self._on_main_toggle,"Voice",
                                   width=192,height=48)
        self._main_btn.place(x=p(30),y=p(114))
        self._keyhint = hero.create_text(p(30),p(182),anchor="w",text="",
                                         font=ui.face(parent,13),fill=MUTED)
        self._update_main_btn()

        cfg = _read_config()
        self._dry = tk.BooleanVar(value=False)
        self._demo = tk.BooleanVar(value=False)
        self._speak = tk.BooleanVar(value=bool(cfg.get("speak_outcome", True)))
        self._mode = tk.StringVar(value=cfg.get("mode") or "background")
        self._controls = controls = tk.Frame(parent,bg=BG)
        controls.pack(fill="x",side="bottom",padx=p(30),pady=(0,p(14)))
        self._mode_title = tk.Label(controls,bg=BG,fg=FG,text="Control mode",
                                    font=ui.face(parent,17,True),padx=0)
        self._mode_title.pack(anchor="w",pady=(p(15),0))
        self._modes = modes = tk.Frame(controls,bg=BG)
        modes.pack(fill="x",pady=(p(9),p(14)))
        self._mode_widgets = {}
        self._mode_images = {}
        for col, (key, detail) in enumerate((("background","Run alongside you"),
                                             ("drive","Stop on your input"),
                                             ("guide","Show steps only"))):
            modes.columnconfigure(col,weight=1,uniform="mode")
            c = tk.Canvas(modes,bg=BG,highlightthickness=0,width=1,height=p(78))
            c.grid(row=0,column=col,sticky="ew",padx=(0,p(10) if col<2 else 0))
            self._mode_widgets[key] = c
            self._mode_images[key] = [ui.icon(c,key,20,tint) for tint in (MUTED,ACCENT)]
            c.caption = detail
            c.over = False
            ui.activate(c,lambda k=key:self._mode.set(k))
            for seq in ("<Configure>","<FocusIn>","<FocusOut>","<Enter>","<Leave>"):
                c.bind(seq,lambda e,k=key:self._draw_mode(k,e))
        self._mode.trace_add("write",lambda *_: [self._draw_mode(k) for k in self._mode_widgets])
        row = tk.Frame(controls,bg=BG)
        row.pack(fill="x")
        for i,(key,label,var) in enumerate((("dry","Dry run",self._dry),
                                           ("demo","Demo",self._demo),
                                           ("speak","Speak results",self._speak))):
            row.columnconfigure(i,weight=1,uniform="toggle")
            toggle = ui.Switch(row,label,var,lambda k=key:self._options_changed(k))
            toggle.grid(row=0,column=i,sticky="w",padx=(p(2),0))

        self._compose = ui.Panel(parent,padding=16)
        self._compose.pack(fill="both",expand=True,padx=p(30))
        box = self._compose.inside
        bar = tk.Frame(box,bg=SURFACE)
        bar.pack(side="bottom",fill="x",pady=(p(6),0))
        self._run_task = ui.Action(bar,"Run task",self._on_start,"arrow",width=126,height=38)
        self._run_task.pack(side="right")
        self._task_hint = tk.Label(bar,bg=SURFACE,fg=DIM,font=ui.face(parent,13),padx=0)
        self._task_hint.pack(side="left")
        self._task = tk.Text(box,height=2,width=1,wrap="word",font=ui.face(parent,18),
                             fg=FG,bg=SURFACE,insertbackground=ACCENT,undo=True,bd=0,
                             relief="flat",highlightthickness=0,selectbackground=SELECTED,
                             selectforeground=FG,spacing3=p(3))
        self._task.pack(fill="both",expand=True)
        self._placeholder = tk.Label(self._task,text="What would you like me to do?",
                                     font=ui.face(parent,18),fg=DIM,bg=SURFACE,cursor="xterm",
                                     padx=0,pady=0)
        self._placeholder.bind("<Button-1>",lambda _:self._task.focus_set())
        self._task.bind("<FocusIn>",self._task_focus)
        self._task.bind("<FocusOut>",self._task_focus)
        self._task.bind("<<Modified>>",self._task_focus)
        self._task.bind("<Return>", lambda _: (self._on_start(),"break")[1])
        self._task.bind("<Shift-Return>",lambda _: (self._task.insert("insert","\n"),"break")[1])
        self._task.bind("<Tab>",lambda _: (self._run_task.focus_set(),"break")[1])
        self._task_focus()
        self._options_changed("")

    def _options_changed(self, name):
        if name == "speak":
            _save_config_key("speak_outcome",self._speak.get())
        if self._dry.get():
            hint = "Preview only · No input sent"
        elif self._demo.get():
            hint = "Demo runs a scripted task"
        else:
            hint = "Enter to run     ·     Shift + Enter for a new line"
        self._task_hint.config(text=hint,fg=ACCENT if self._dry.get() or self._demo.get() else MUTED)
        self._run_task.title = "Preview" if self._dry.get() else "Run demo" if self._demo.get() else "Run task"
        self._run_task.paint()

    def _task_focus(self,event=None):
        if self._task.edit_modified():
            self._task.edit_modified(False)
        focused = self._task.tk.call("focus")==str(self._task)
        if not focused and not self._task.get("1.0","end-1c"):
            self._placeholder.place(x=0,y=0)
        else:
            self._placeholder.place_forget()
        self._compose.border = GLOW if focused else BORDER
        self._compose.paint()

    def _draw_mode(self,key,event=None):
        c,p=self._mode_widgets[key],self._px
        w,h=c.winfo_width(),c.winfo_height()
        if w<10:
            return
        if event and event.type in (tk.EventType.Enter,tk.EventType.Leave):
            c.over=event.type==tk.EventType.Enter
        selected=self._mode.get()==key
        outline=ACCENT if c.tk.call("focus")==str(c) else GLOW if selected else BORDER
        ui.rounded(c,w,h,p(12),SELECTED if selected else HOVER if c.over else SURFACE,outline)
        c.delete("content")
        y=h//2-p(12)
        c.create_image(p(23),y,image=self._mode_images[key][selected],tags="content")
        c.create_text(p(42),y,text=key.capitalize(),font=ui.face(c,15,True),
                      anchor="w",fill=FG,tags="content")
        c.create_text(p(14),y+p(24),text=c.caption,font=ui.face(c,13),anchor="w",
                      fill=ACCENT if selected else MUTED,tags="content")
        x=w-p(19)
        c.create_oval(x-p(7),y-p(7),x+p(7),y+p(7),fill=BLUE if selected else "",
                      outline=SKY if selected else DIM,tags="content")
        if selected:
            c.create_line(x-p(3),y,x-p(1),y+p(2),x+p(4),y-p(3),fill=FG,width=p(1.5),tags="content")

    def _heading(self,parent,title,subtitle="",action=None):
        p = self._px
        strip = tk.Frame(parent,bg=BG)
        strip.pack(fill="x",padx=p(24),pady=(p(21),p(12)))
        if action:
            ui.Action(strip,*action,height=36).pack(side="right",padx=(p(8),0))
        tk.Label(strip,text=title,bg=BG,fg=FG,padx=0,font=ui.face(parent,28,True)).pack(anchor="w")
        if subtitle:
            label = tk.Label(strip,text=subtitle,fg=MUTED,bg=BG,font=ui.face(parent,14),
                             anchor="w",justify="left",padx=0)
            label.pack(fill="x",pady=(p(3),0))
            label.bind("<Configure>",_wrap_label)

    def _scroll(self,parent):
        p = self._px
        host = tk.Frame(parent,bg=BG)
        host.pack(fill="both",expand=True,pady=(0,p(12)))
        canvas = tk.Canvas(host,bg=BG,highlightthickness=0,yscrollincrement=p(21),width=1,height=1)
        gutter = tk.Frame(host, width=p(15), bg=BG)
        gutter.pack(side="right", fill="y")
        gutter.pack_propagate(False)
        bar = ttk.Scrollbar(gutter, command=canvas.yview)

        def update_scrollbar(first, last):
            bar.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                bar.pack_forget()
            elif not bar.winfo_manager():
                bar.pack(fill="both", expand=True)

        canvas.configure(yscrollcommand=update_scrollbar)
        canvas.pack(fill="both",expand=True)
        inner = tk.Frame(canvas,bg=BG)
        window = canvas.create_window(0,0,window=inner,anchor="nw")
        canvas.bind("<Configure>",lambda e:canvas.itemconfigure(window,width=e.width))
        inner.bind("<Configure>",lambda e:canvas.config(scrollregion=canvas.bbox("all")))

        def scroll(event):
            if (canvas.winfo_ismapped() and isinstance(event.widget,tk.Widget)
                    and str(event.widget).startswith(str(canvas))
                    and not isinstance(event.widget,(tk.Text,ttk.Combobox))
                    and inner.winfo_height()>canvas.winfo_height()):
                canvas.yview_scroll(-int(event.delta/120)*3,"units")

        self._root.bind("<MouseWheel>",scroll,add="+")
        return inner

    def _card(self,parent,title):
        p = self._px
        box = ui.Panel(parent,padding=17)
        box.pack(fill="x",padx=p(23),pady=(p(5),p(10)))
        tk.Label(box.inside,text=title,bg=SURFACE,fg=FG,padx=0,
                 font=ui.face(parent,17,True)).pack(anchor="w",pady=(0,p(9)))
        return box.inside

    def _copy(self, parent, text, color=MUTED, size=14):
        label = tk.Label(parent,text=text,bg=parent["bg"],fg=color,anchor="w",padx=0,
                         font=ui.face(parent,size),justify="left",wraplength=self._px(475))
        label.pack(fill="x",pady=self._px(4))
        label.bind("<Configure>",_wrap_label)
        return label

    def _pair(self,parent,label,value,tint=FG):
        row=tk.Frame(parent,bg=parent["bg"])
        row.pack(fill="x",pady=self._px(4))
        tk.Label(row,text=label,fg=MUTED,bg=row["bg"],width=16,anchor="w",
                 font=ui.face(row,14)).pack(side="left",anchor="n")
        text=tk.Label(row,text=value,fg=tint,bg=row["bg"],anchor="w",justify="left",
                      font=ui.face(row,14,True),wraplength=self._px(365))
        text.pack(side="left",fill="x",expand=True)
        text.bind("<Configure>",_wrap_label)
        return text

    @staticmethod
    def _ghost(entry, placeholder: str) -> None:
        """Real ghost text: grey placeholder that clears on focus and
        returns on blur — never submitted as a literal value."""
        entry.insert(0, placeholder)
        entry.configure(fg=DIM)

        def _on_focus_in(_e):
            if entry.get() == placeholder:
                entry.delete(0, "end")
                entry.configure(fg=FG)

        def _on_focus_out(_e):
            if not entry.get():
                entry.insert(0, placeholder)
                entry.configure(fg=DIM)

        entry.bind("<FocusIn>", _on_focus_in)
        entry.bind("<FocusOut>", _on_focus_out)

    def _build_activity_tab(self,parent):
        self._heading(parent,"Activity","Your last 50 tasks in this session.",
                      ("New task",lambda:self._navigate("Agent"),"arrow"))
        self._history = self._scroll(parent)
        self._refresh_activity()

    def _refresh_activity(self):
        if not hasattr(self,"_history"):
            return
        for child in self._history.winfo_children():
            child.destroy()
        if not self._activity:
            box = ui.Panel(self._history)
            box.pack(fill="x",padx=self._px(24),pady=self._px(10))
            face = box.inside
            self._history_icon = ui.icon(face,"Activity",36,ACCENT)
            tk.Label(face,bg=SURFACE,image=self._history_icon).pack(pady=(self._px(38),self._px(8)))
            tk.Label(face,bg=SURFACE,fg=FG,text="No tasks yet",font=ui.face(face,20,True)).pack()
            tk.Label(face,bg=SURFACE,fg=MUTED,text="Completed and stopped tasks will appear here.",
                     font=ui.face(face,15)).pack(pady=(self._px(5),self._px(40)))
        for when,task,outcome in reversed(self._activity):
            panel=ui.Panel(self._history,padding=14)
            panel.pack(fill="x",padx=self._px(23),pady=self._px(5))
            box=panel.inside
            self._pair(box,when,task)
            self._copy(box,outcome,_status_color(outcome))
        self._history.master.yview_moveto(0)

    def _build_models_tab(self,parent):
        self._heading(parent,"Models","Active inference and hardware.",
                      ("Model settings",lambda:self._navigate("Settings"),"Settings"))
        self._models_body = self._scroll(parent)
        self._refresh_models_tab()

    def _refresh_models_tab(self):
        if not hasattr(self,"_models_body"):
            return
        import catalog
        cfg = _read_config()
        model = cfg.get("model") or "Automatic selection"
        url = cfg.get("base_url") or preferences.LOCAL
        direct = str(cfg.get("inference", "http")).lower()=="direct"
        provider = "Local" if direct else _provider(url)
        caps = catalog.Model(model,provider,gguf=cfg.get("gguf") or "",
                             url="" if direct else url).capabilities()
        body = self._models_body
        for child in body.winfo_children():
            child.destroy()
        box = self._card(body,"Active model")
        self._pair(box,"Model",model,ACCENT)
        route = "CUDA preferred" if cfg.get("cuda_worker") else "Direct GGUF"
        self._pair(box,"Connection",provider + "  /  " + (route if direct else "HTTP server"))
        if cfg.get("planner_model"):
            self._pair(box,"Planner",cfg["planner_model"])
        if cfg.get("decision_model"):
            self._pair(box,"Verification",cfg["decision_model"])
        self._pair(box,"Capabilities", "   ·   ".join(k.replace("_"," ").capitalize()
                   for k,v in caps.items() if v) or "Unknown")
        self._copy(box,"Capabilities are estimated from the model name and metadata.",DIM,13)
        box=self._card(body,"This computer")
        try:
            hw=catalog.hardware()
            self._pair(box,"Processor",hw["cpu"])
            self._pair(box,"Graphics",hw["gpu"])
            self._pair(box,"Memory",f"{hw['ram']:.0f} GB RAM     ·     {hw['vram'] or '—'} GB VRAM")
            self._pair(box,"Storage",f"{hw['free']:.0f} GB available")
        except Exception:
            self._copy(box,"Hardware information is unavailable.")
        actions = tk.Frame(body,bg=BG)
        actions.pack(anchor="w",padx=self._px(24),pady=self._px(6))
        ui.Action(actions,"Scan in setup",self._open_wizard,"Models").pack(side="left")
        ui.Action(actions,"Refresh",self._refresh_models_tab,primary=False).pack(side="left",padx=self._px(10))

    def _build_voice_tab(self,parent):
        cfg=_read_config()
        self._heading(parent,"Voice","Speech recognition and playback.",
                      ("Test voice",self._test_voice,"Voice"))
        body=self._scroll(parent)
        box=self._card(body,"Speech recognition")
        self._whisper_var=tk.StringVar(value=cfg.get("whisper_model","small"))
        row=tk.Frame(box,bg=SURFACE)
        row.pack(fill="x",pady=self._px(4))
        tk.Label(row,text="Whisper model",fg=MUTED,bg=SURFACE,
                 font=ui.face(row,15)).pack(side="left")
        ttk.Combobox(row,textvariable=self._whisper_var,width=16,font=ui.face(row,15),
                     values=("tiny","base","small","medium","large-v3-turbo"),
                     state="readonly").pack(side="left",padx=self._px(16))
        ui.Action(row,"Save",self._on_save_voice,height=34).pack(side="right")
        self._copy(box,"Whisper runs locally after its first download. Google recognition uses an online service.")
        box=self._card(body,"Audio preferences")
        self._bargein_var=tk.BooleanVar(value=bool(cfg.get("barge_in",True)))
        self._sounds_var=tk.BooleanVar(value=bool(cfg.get("sounds",False)))
        for title,var,callback in (("Interrupt speech by talking",self._bargein_var,self._on_bargein_toggle),
                                   ("Play status sounds",self._sounds_var,self._on_sounds_toggle),
                                   ("Speak task results",self._speak,lambda:self._options_changed("speak"))):
            ui.Switch(box,title,var,callback).pack(anchor="w",pady=self._px(3))
        self._copy(box,"Choose a microphone, preview Windows voices and adjust speaking speed in setup.")
        ui.Action(box,"Open setup",self._open_wizard,primary=False).pack(anchor="w",pady=(self._px(8),0))

    def _build_memory_tab(self,parent):
        self._heading(parent,"Memory","Give apps, websites and folders a name you can say aloud.")
        body=self._scroll(parent)
        box=self._card(body,"Teach a name")
        row=tk.Frame(box,bg=SURFACE)
        row.pack(fill="x",pady=self._px(5))
        for attr,placeholder,width in (("_teach_name","Spoken name",12),
                                       ("_teach_target","App, website or path",20)):
            item=tk.Entry(row,width=width,bg=INPUT,fg=FG,insertbackground=FG,font=ui.face(row,15),
                          relief="flat",highlightthickness=1,highlightbackground=BORDER,highlightcolor=ACCENT)
            item.pack(side="left",fill="x",expand=True,padx=(0,self._px(10)),ipady=self._px(6))
            self._ghost(item,placeholder)
            setattr(self,attr,item)
        ui.Action(row,"Add",self._on_teach_add,height=36).pack(side="right")
        self._copy(box,"Keep passwords, private codes and credentials out of saved names.")
        box=self._card(body,"Saved names")
        controls=tk.Frame(box,bg=SURFACE)
        controls.pack(fill="x",pady=(0,self._px(12)))
        ui.Action(controls,"Export…",self._on_memory_export,primary=False,height=34).pack(side="left")
        clear=ui.Action(controls,"Clear all…",self._on_memory_clear,height=34)
        clear.color=RED
        clear.pack(side="right")
        self._learned_inner=tk.Frame(box,bg=INPUT)
        self._learned_inner.pack(fill="x")
        self._refresh_learned_list()
        import actions
        self._copy(box,f"Saved in {actions._learned_path()}",DIM,13)

    def _on_memory_export(self) -> None:
        import json
        import tkinter.filedialog as fd
        import actions
        path = fd.asksaveasfilename(parent=self._root, defaultextension=".json",
                                    filetypes=[("JSON", "*.json")],
                                    title="Export taught names")
        if not path:
            return
        try:
            actions.export_learned_aliases(path)
        except OSError as exc:
            self.post_status(f"Export failed: {exc}", "error")
            return
        self.post_status(f"Exported taught names to {path}", "success")

    def _on_memory_clear(self) -> None:
        import tkinter.messagebox as mb
        import actions
        if not mb.askyesno("Skydive-mini — memory",
                           "Forget every taught name? Settings are not affected.",
                           parent=self._root):
            return
        if not actions.clear_learned_aliases():
            self.post_status("Could not save memory. No names were removed.", "error")
            return
        self._refresh_learned_list()
        self.post_status("All taught names forgotten", "success")

    def _build_diagnostics_tab(self,parent):
        self._heading(parent,"Diagnostics","Timings from the most recent task.",
                      ("Export report…",self._on_diag_export))
        body=self._scroll(parent)
        box=self._card(body,"Performance")
        self._perf_labels={}
        for key,title in (("last_capture_ms","Screen capture"),("last_ttft_ms","First command"),
                          ("last_model_ms","Decision and action time"),("last_execute_ms","Execution"),
                          ("steps","Steps"),("model_calls","Model calls"),("screen_changes","Screen changes")):
            self._perf_labels[key]=self._pair(box,title,"—",ACCENT)
        self._diag_valid = self._pair(box,"Configuration","—")
        bar=tk.Frame(body,bg=BG)
        bar.pack(fill="x",padx=self._px(24),pady=self._px(6))
        ui.Action(bar,"Refresh",self._refresh_diagnostics).pack(side="left")
        ui.Action(bar,"Show / hide JSON",self._toggle_report,primary=False).pack(side="left",padx=self._px(9))
        self._diag_text=tk.Text(body,bg=SURFACE,fg=MUTED,font=(FONT,10),state="disabled",
                                wrap="word",height=17,width=20,padx=14,pady=12,bd=0)
        self._refresh_diagnostics()

    def _toggle_report(self):
        if self._diag_text.winfo_manager():
            self._diag_text.pack_forget()
        else:
            self._diag_text.pack(fill="x",padx=self._px(24),pady=self._px(10))
            self._diag_text.update_idletasks()
            self._diag_text.master.master.yview_moveto(1)

    def _diagnostics_data(self) -> dict:
        import agent
        import catalog
        data = {"version": updates.VERSION, "perf": agent.perf_snapshot()}
        try:
            data["hardware"] = catalog.hardware()
        except Exception as exc:  # noqa: BLE001
            data["hardware_error"] = type(exc).__name__
        cfg = _read_config()
        data["config_keys"] = sorted(cfg.keys())
        data["config_valid"] = True
        try:
            preferences.endpoint(cfg.get("base_url") or "http://localhost:1234/v1")
        except ValueError as exc:
            data["config_valid"] = False
            data["config_error"] = str(exc)
        return data

    def _refresh_diagnostics(self) -> None:
        if not hasattr(self, "_diag_text"):
            return
        import json
        data = self._diagnostics_data()
        for key, label in self._perf_labels.items():
            value = data["perf"].get(key)
            label.config(text="—" if value is None else
                         f"{value:,.1f} ms" if key.endswith("_ms") else str(value))
        self._diag_valid.config(text="Valid" if data["config_valid"] else "Check API base URL")
        box = self._diag_text
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("end", json.dumps(data, indent=2,
                                     default=str))
        box.configure(state="disabled")

    def _on_diag_export(self) -> None:
        import json
        import tkinter.filedialog as fd
        path = fd.asksaveasfilename(parent=self._root, defaultextension=".json",
                                    filetypes=[("JSON", "*.json")],
                                    title="Export diagnostic report")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._diagnostics_data(), f, indent=2, default=str)
        except OSError as exc:
            self.post_status(f"Export failed: {exc}", "error")
            return
        self.post_status(f"Diagnostic report written to {path}", "success")

    def _build_about_tab(self,parent):
        import webbrowser
        banner=ui.Banner(parent)
        banner.configure(height=self._px(185))
        banner.pack(fill="x")
        banner.create_text(self._px(30),self._px(61),text="Skydive Mini",font=ui.face(parent,34,True),
                           fill=FG,anchor="w")
        banner.create_text(self._px(32),self._px(102),text=f"Version {updates.VERSION}",
                           font=ui.face(parent,15),fill=ACCENT,anchor="w")
        box=self._card(self._scroll(parent),"About the project")
        self._copy(box,"Skydive Mini is an independent voice-controlled desktop assistant inspired by ChatGPT Skydive and Freefall. It is unaffiliated with OpenAI and the Freefall project.")
        self._copy(box,"MIT license. Parts of this project are derived from Freefall. See THIRD_PARTY_LICENSES.md for credits.")
        ui.Action(box,"View on GitHub",lambda:webbrowser.open("https://github.com/Esk7lled/skydive-mini"),
                  "arrow").pack(anchor="w",pady=self._px(8))

    def _build_settings_tab(self,parent):
        self._heading(parent,"Settings","Configure your models and desktop controls.",
                      ("Setup wizard",self._open_wizard,"arrow"))
        cfg = _read_config()
        body = self._scroll(parent)
        p = self._px
        box = self._card(body,"Model connection")

        def field(title):
            row = tk.Frame(box,bg=SURFACE)
            row.pack(fill="x",pady=p(5))
            tk.Label(row,text=title,fg=MUTED,bg=SURFACE,font=ui.face(row,14),
                     width=12,anchor="w").pack(side="left")
            return row

        def entry(row,var,hide=False):
            e = tk.Entry(row,textvariable=var,bg=INPUT,fg=FG,insertbackground=ACCENT,
                         font=ui.face(row,14),width=11,show="●" if hide else "",
                         relief="flat",bd=0,highlightthickness=1,
                         highlightbackground=BORDER,highlightcolor=ACCENT)
            e.pack(side="left",fill="x",expand=True,ipady=p(7),padx=(0,p(6)))
            return e

        self._model_summary = self._copy(box,"",ACCENT,15)
        self._show_active_model()
        self._inference_var=tk.StringVar(value=str(cfg.get("inference","http")).lower())
        row=field("Run via")
        for caption,value in (("Direct GGUF","direct"),("HTTP server","http")):
            tk.Radiobutton(row,text=caption,value=value,variable=self._inference_var,
                           command=self._on_inference_toggle,bg=SURFACE,fg=FG,selectcolor=INPUT,
                           activebackground=SURFACE,activeforeground=ACCENT,
                           font=ui.face(row,14)).pack(side="left",padx=(0,p(14)))
        row=field("Model ID")
        self._model_var=tk.StringVar(value=cfg.get("model") or "")
        self._model_box=entry(row,self._model_var)
        ui.Action(row,"Search drive",self._on_search_models,primary=False,height=34).pack(side="right")
        row=field("Planner")
        self._planner_var=tk.StringVar(value=cfg.get("planner_model") or "")
        self._planner_box=ttk.Combobox(row,textvariable=self._planner_var,font=ui.face(row,14),width=12)
        self._planner_box.pack(side="left",expand=True,fill="x",padx=(0,p(6)))
        ui.Action(row,"Clear",lambda:self._planner_var.set(""),primary=False,height=34).pack(side="right")
        self._copy(box,"Leave the planner blank to use a single vision model.",DIM,13)
        self._base_url_var=tk.StringVar(value=cfg.get("base_url") or preferences.LOCAL)
        entry(field("API base"),self._base_url_var)
        try:
            key=preferences.key_for(self._base_url_var.get())
        except (ValueError,RuntimeError):
            key=""
        self._api_key_var=tk.StringVar(value=key)
        self._base_url_var.trace_add("write",lambda *_:self._api_key_var.set(""))
        entry(field("API key"),self._api_key_var,True)
        row=tk.Frame(box,bg=SURFACE)
        row.pack(fill="x",pady=p(7))
        ui.Action(row,"Save model",self._on_save_model,height=36).pack(side="right")
        self._caret_btn=tk.Button(row,text="▶",command=self._on_caret,bg=ZINC,fg=ACCENT,
                                  font=ui.face(row,12,True),relief="flat",width=2,cursor="hand2")
        self._caret_btn.pack(side="left")
        tk.Label(row,text="Available models",bg=SURFACE,fg=MUTED,
                 font=ui.face(row,14)).pack(side="left",padx=p(8))
        self._model_list_frame=tk.Frame(box,bg=INPUT)
        self._model_list_inner=tk.Frame(self._model_list_frame,bg=INPUT)
        self._model_list_frame.pack(fill="x")
        self._preload_var=tk.BooleanVar(value=bool(cfg.get("load_model_on_startup",True)))
        self._cuda = tk.BooleanVar(value=cfg.get("cuda_worker", False))
        self._fast_speech = tk.BooleanVar(value=cfg.get("fast_speech", False))
        self._instant_apps = tk.BooleanVar(value=cfg.get("instant_known_apps", False))
        self._adaptive=tk.BooleanVar(value=cfg.get("adaptive_wait",True))
        self._learn_var=tk.BooleanVar(value=False)
        box=self._card(body,"Behavior")
        for text,var,command in (
            ("Load the model on startup",self._preload_var,
             lambda:_save_config_key("load_model_on_startup",self._preload_var.get())),
            ("Use local CUDA for the primary GGUF model",self._cuda,
             self._toggle_cuda),
            ("Warm speech recognition and speed up short commands",self._fast_speech,
             lambda:_save_config_key("fast_speech",self._fast_speech.get())),
            ("Open known app names directly",self._instant_apps,
             lambda:_save_config_key("instant_known_apps",self._instant_apps.get())),
            ("Wait for the screen to settle after actions",self._adaptive,
             lambda:_save_config_key("adaptive_wait",self._adaptive.get())),
            ("Ask to learn unfamiliar names",self._learn_var,self._on_learn_toggle)):
            ui.Switch(box,text,var,command).pack(anchor="w",pady=p(3))
        box=self._card(body,"Safety")
        self._copy(box,"Press Esc twice to stop a task.",ACCENT,15)
        self._copy(box,"Mouse and keyboard actions run without approval. Skydive asks about sensitive typed content such as card numbers, credentials, payments or sending an email.")
        box=self._card(body,"Updates   ·   "+updates.VERSION)
        self._update_var=tk.BooleanVar(value=cfg.get("auto_update",True))
        ui.Switch(box,"Check GitHub on startup",self._update_var,
                  lambda:_save_config_key("auto_update",self._update_var.get())).pack(side="left")
        ui.Action(box,"Check now",lambda:self.updater.start(True),height=36).pack(side="right")

    def _open_wizard(self) -> None:
        try:
            import wizard
            wizard.run_wizard(self._root, on_done=self._refresh_settings)
        except Exception as exc:  # noqa: BLE001
            self.post_status(f"Setup wizard failed: {exc}", "error")

    def _test_voice(self):
        try:
            import voice
            voice.speak("Hello, this is Skydive mini. This is a voice test.")
            self.post_status("Voice preview requested", "info")
        except Exception as exc:
            self.post_status(f"Voice preview failed: {exc}", "error")

    # ---- model settings actions ----
    def _on_caret(self) -> None:
        """Two-state toggle: ▶ collapsed, ▼ open."""
        is_open = self._model_list_inner.winfo_ismapped()
        if is_open:
            self._model_list_inner.pack_forget()
            self._caret_btn.config(text="▶")
        else:
            self._load_models()
            self._model_list_inner.pack(fill="x", pady=4)
            self._caret_btn.config(text="▼")

    def _on_search_models(self) -> None:
        self.post_status("🔍 searching the drive for model files...")
        threading.Thread(target=self._search_models_worker, daemon=True).start()

    def _search_models_worker(self) -> None:
        # Known model stores only (LM Studio, Ollama, Hugging Face,
        # GPT4All, llama.cpp) via catalog.scan — never a full-drive walk.
        import catalog
        import threading
        stop = threading.Event()
        self._scan_stop = stop
        try:
            found_models = catalog.scan(stop, lambda *_: None)
        except catalog.Cancelled:
            self.post_status("🔍 drive search cancelled")
            return
        except Exception as exc:  # noqa: BLE001
            self.post_status(f"🔍 drive search failed: {exc}", "error")
            return
        self._found_models = [m.gguf for m in found_models if m.gguf]
        self.post_status(f"🔍 found {len(self._found_models)} local model "
                         f"file(s) in known model stores")
        if self._root is not None:
            self._root.after(0, self._refresh_model_list_if_open)

    def _show_active_model(self):
        from pathlib import Path
        cfg = _read_config()
        self._active_model = cfg.get("model") or ""
        self._active_url = cfg.get("base_url") or "http://localhost:1234/v1"
        local_file = Path(self._active_model).is_absolute()
        direct = str(cfg.get("inference", "http")).lower() == "direct"
        provider = "Local · CUDA preferred" if direct and cfg.get("cuda_worker") else "Local" if local_file else (
            "Direct (in-process)" if direct else _provider(self._active_url))
        name = Path(self._active_model).name if local_file else self._active_model
        summary = f"✓  {provider}   ·   {name or 'Automatic selection'}"
        if cfg.get("planner_model"):
            summary += "   ·   Planner " + cfg["planner_model"]
        self._model_summary.configure(text=summary)
        if hasattr(self, "_model_link"):
            short = name or "Automatic"
            if len(short) > 25:
                short = short[:23] + "…"
            self._model_link.config(text=f"{'Local' if direct or local_file else provider}   /   {short}   ›")

    def _load_models(self):
        self._model_request += 1
        request = self._model_request
        self._server_models = []
        url = self._base_url_var.get().strip()
        key = self._api_key_var.get().strip()
        self._server_url = url
        self._loading_models = True
        self._populate_model_list()

        def fetch():
            try:
                if str(_read_config().get("inference", "http")).lower() == "direct":
                    from localmodel import LocalModelClient
                    models = LocalModelClient("").list_models()
                else:
                    from vision import VisionClient
                    models = VisionClient(url, "", key, api_format=_read_config().get(
                        "api_format", "openai")).list_models()
            except Exception:
                models = []
            self._model_results.put((request, models))

        threading.Thread(target=fetch, daemon=True).start()

    def _refresh_model_list_if_open(self) -> None:
        if self._model_list_inner.winfo_manager():
            self._populate_model_list()

    def _populate_model_list(self) -> None:
        import tkinter as tk
        from pathlib import Path
        inner = self._model_list_inner
        for child in inner.winfo_children():
            child.destroy()
        provider = _provider(self._server_url)
        same_server = self._server_url.rstrip("/") == self._active_url.rstrip("/")
        rows = [(f"{provider}  ·  {m}", m, same_server and m == self._active_model)
                for m in self._server_models]
        if self._loading_models:
            tk.Label(inner, text="Checking server…", bg=INPUT, fg=MUTED,
                     font=(UI_FONT, 9)).pack(anchor="w", padx=8)
        # model files found on the drive
        for path in self._found_models:
            name = Path(path).name
            try:
                mb = Path(path).stat().st_size / 1e6
                name += f"  ({mb:,.0f} MB)"
            except OSError:
                pass
            rows.append((f"Local  ·  Drive  ·  {name}", path, path == self._active_model))
        if not rows and not self._loading_models:
            tk.Label(inner, text="No models listed. Check the endpoint or search the drive.",
                     bg=INPUT, fg=MUTED, font=(UI_FONT, 9)).pack(anchor="w", padx=8, pady=4)
        for label, value, active in rows:
            row = tk.Frame(inner, bg=INPUT)
            row.pack(fill="x", padx=8, pady=2)
            if not active:
                tk.Button(row, text="Use", command=lambda v=value: self._use_model(v),
                          bg=BLUE, fg=ON_COLOR, font=(UI_FONT, 9),
                          relief="flat", cursor="hand2").pack(side="right")
            item = tk.Label(row, text=("✓  " if active else "") + label,
                            bg=INPUT, fg=ACCENT if active else FG,
                            font=(UI_FONT, 10), anchor="w", justify="left")
            item.pack(side="left", fill="x", expand=True)
            item.bind("<Configure>", _wrap_label)

    def _use_model(self, value: str) -> None:
        self._model_var.set(value)
        if (value in self._server_models and
                self._server_url.rstrip("/") != self._active_url.rstrip("/")):
            self.post_status("Click Save to apply the new server and model.", "info")
            return
        preferences.save({"model": value.strip(), "gguf": ""})
        self._show_active_model()
        self._refresh_model_list_if_open()
        self.post_status(f"✅ model set to: {value} (saved — used on next task)")

    def _on_save_model(self) -> None:
        try:
            model = self._model_var.get().strip()
            url = self._base_url_var.get().strip()
            cfg = _read_config()
            values = {"model": model, "planner_model": self._planner_var.get().strip(),
                      "base_url": url, "api_key": self._api_key_var.get().strip()}
            if model != cfg.get("model"):
                values["gguf"] = ""
            if url != cfg.get("base_url"):
                values["api_format"] = "anthropic" if url.startswith("https://api.anthropic.com/") else "openai"
            preferences.save(values)
        except Exception:
            self.post_status("Could not save. Check the URL and Windows Credential Manager.", "error")
            return
        self._show_active_model()
        if self._model_list_inner.winfo_manager():
            self._load_models()
        self.post_status(f"💾 model settings saved: "
                         f"{self._model_var.get().strip()}")

    def _on_save_voice(self) -> None:
        _save_config_key("whisper_model", self._whisper_var.get().strip())
        self.post_status(f"💾 voice settings saved: whisper="
                         f"{self._whisper_var.get().strip()} "
                         f"(takes effect on next task)")

    # ---- settings actions ----
    def _toggle_cuda(self):
        _save_config_key("cuda_worker", self._cuda.get())
        self._show_active_model()
        self.post_status("CUDA preference saved. Restart to release previously loaded models.")

    def _on_inference_toggle(self) -> None:
        mode = self._inference_var.get()
        _save_config_key("inference", mode)
        self._show_active_model()
        self.post_status(
            "🔌 model runs directly in-process — no LM Studio needed"
            if mode == "direct" else
            "🌐 model runs via HTTP server (LM Studio / other endpoint)")

    def _on_bargein_toggle(self) -> None:
        on = self._bargein_var.get()
        _save_config_key("barge_in", on)
        self.post_status("barge-in ON — speak over the voice to interrupt it"
                         if on else "barge-in off")

    def _on_sounds_toggle(self) -> None:
        on = self._sounds_var.get()
        _save_config_key("sounds", on)
        if on:
            import voice
            voice.play_sound("start")  # audible confirmation
        self.post_status("UI sounds ON" if on else "UI sounds off")

    def _on_learn_toggle(self) -> None:
        import actions
        on = self._learn_var.get()
        actions.set_learn_mode(on)
        _save_config_key("learn_mode", on)
        self.post_status("🧠 learn mode ON — unknown names will be taught "
                         "and remembered" if on else "learn mode off")

    def _on_teach_add(self) -> None:
        import actions
        name = self._teach_name.get().strip()
        target = self._teach_target.get().strip()
        # ghost-text placeholders count as empty
        if name == "spoken name":
            name = ""
        if target == "app name, website or path":
            target = ""
        if not name or not target:
            self.post_status("Fill in both a name and a target", "error")
            return
        if not actions.add_learned_alias(name, target):
            self.post_status("Could not save. Check for sensitive text or a read-only memory file.", "error")
            return
        self._teach_name.delete(0, "end")
        self._teach_target.delete(0, "end")
        self._refresh_learned_list()
        self.post_status(f"🧠 learned: {name} → {target}")

    def _on_learn_remove(self, name: str) -> None:
        import actions
        if not actions.remove_learned_alias(name):
            self.post_status("Unable to save memory changes.", "error")
            return
        self._refresh_learned_list()
        self.post_status(f"forgot: {name}")

    def _refresh_learned_list(self) -> None:
        import tkinter as tk
        import actions
        inner = self._learned_inner
        for child in inner.winfo_children():
            child.destroy()
        learned = actions.learned_aliases()
        if not learned:
            tk.Label(inner, text="(nothing taught yet — enable learn mode "
                                 "or add a name above)", bg=INPUT,
                     fg=DIM, font=(UI_FONT, 9)).pack(anchor="w",
                                                             padx=8, pady=4)
            return
        for name, target in sorted(learned.items()):
            row = tk.Frame(inner, bg=INPUT)
            row.pack(fill="x", padx=8, pady=1)
            tk.Button(row, text="Remove", command=lambda n=name: self._on_learn_remove(n),
                      bg=RED, fg=ON_COLOR, font=(UI_FONT, 9),
                      relief="flat", cursor="hand2").pack(side="right")
            label = tk.Label(row, text=f"{name} → {target}", bg=INPUT,
                             fg=FG, font=(UI_FONT, 9), justify="left", anchor="w")
            label.pack(side="left", fill="x", expand=True)
            label.bind("<Configure>", _wrap_label)

    # ---- big START/STOP toggle ----
    def _is_active(self) -> bool:
        return bool(self._listener is not None and self._listener.running) \
            or self._agent_running

    def _update_main_btn(self) -> None:
        listening = bool(self._listener and self._listener.running)
        state = (self._is_active(), listening, self._main_btn.winfo_ismapped(), self._agent_running)
        if self._button_state == state:
            return
        self._button_state = state
        self._main_btn.title = "Stop" if state[0] else "Start listening"
        self._main_btn.symbol = ui.icon(self._main_btn,"stop" if state[0] else "Voice",20)
        self._hero.itemconfigure(self._hero_title,text="Working…" if self._agent_running else
                                 "Listening…" if listening else "Voice control")
        self._keyhint_text()
        if self._pulse_job:
            self._root.after_cancel(self._pulse_job)
            self._pulse_job = None
        if listening and state[2]:
            self._pulse_btn()
        else:
            self._paint_button()

    def _on_main_toggle(self) -> None:
        """Big button: START begins continuous listening (speak to run tasks);
        STOP ends listening and halts any running agent."""
        import voice
        if self._is_active():
            self.request_stop()
            if self._listener is not None and self._listener.running:
                self._listener.stop()
                if self._blob is not None:
                    self._blob.set_state("idle")
            self._update_main_btn()
            self.post_status("stopped")
        else:
            if self._listener is None:
                self._listener = voice.ContinuousListener(
                    self._on_voice, self._on_partial,
                    on_error=lambda msg: self.post_status(msg, "error"))
            try:
                self._listener.start()
            except Exception as e:  # noqa: BLE001
                self.post_status(f"voice input failed: {e}")
                return
            self._update_main_btn()
            self.post_status("Listening for voice commands", "listening")
            self._enter_blob_mode()

    # ---- minimize-to-blob ----
    def _on_unmap(self, event) -> None:
        if event.widget is self._root and self._root.state() == "iconic":
            self._enter_blob_mode()

    def _enter_blob_mode(self) -> None:
        if getattr(self, "_blob_mode", False):
            return
        self._blob_mode = True
        import blob
        if self._blob is None:
            self._blob = blob.BlobOverlay(self._root, self._exit_blob_mode,
                                          launcher=self)
        self._blob.set_state("listening" if self._listener and self._listener.running else "idle")
        self._blob.show()
        self._root.withdraw()

    def _exit_blob_mode(self) -> None:
        self._blob_mode = False
        if self._blob is not None:
            self._blob.hide()
        self._root.deiconify()
        self._root.lift()
        self._root.focus_force()

    # ---- agent actions ----
    def _on_start(self) -> None:
        task = self._task.get("1.0", "end").strip()
        if not task and self._demo.get():
            task = "Scripted demo"
        if not task:
            self.post_status("Enter a task first", "error")
            return
        self._current_task = task
        # Conversational fast-path: greetings and small talk are answered
        # locally instead of being sent to the vision model as a task.
        import converse
        reply = converse.reply_for(task)
        if reply:
            self.post_status(reply, "info")
            if self._speak.get():
                import voice
                voice.speak(reply)
            return
        if self._agent_running:
            self.post_status("Stop the current task before starting another.", "info")
            return
        self._voice_queue = queue.Queue()
        self.stop_event.clear()
        args = self._build_args(task, self._dry.get(),
                                mode=self._mode.get())
        args.mock = self._demo.get()  # scripted demo: no model needed
        args.adaptive_wait = self._adaptive.get()
        args.speak = False  # GUI speaks outcomes via its own poller
        args.confirmer = self.confirm
        args.voice_queue = self._voice_queue  # mid-task voice instructions
        if not args.dry_run and args.mode != "guide" and not self._blob_mode:
            self._enter_blob_mode()
        self._agent_running = True
        self.post_status("Starting…")
        threading.Thread(target=self._agent_main, args=(args,),
                         daemon=True).start()

    def _on_partial(self, text: str):
        if self._blob is not None:
            self._blob.set_partial(text)

    def _on_voice(self, text: str) -> None:
        """No Tk calls from the audio thread. Only finals reach the agent."""
        if re.fullmatch(r"(?:please[ ,]+)?(?:stop|cancel|abort)(?: (?:the |this )?task)?(?:[ ,]+(?:now|please))?[.!?]*",
                        text.strip(), re.I):
            if self._agent_running:
                self.request_stop()
            else:
                self.post_status("No task is running", "info")
            return
        # The blob shows only the assistant's reply (via _poll status),
        # never the user's own words. But give visible feedback that the
        # utterance was heard, so mid-task corrections don't look ignored.
        if self._agent_running:
            self._voice_queue.put(text)
            self.post_status(f'Heard: "{text[:60]}"', "info")
        else:
            self._utterances.put(text)

    def _agent_main(self, args) -> None:
        import agent
        voice_queue = getattr(args, "voice_queue", None)
        try:
            agent.run_agent(args, self)
        except Exception as e:  # noqa: BLE001
            agent.log_crash(e, context="agent loop")
            self.post_status(f"agent crashed: {e} "
                             "(details in %APPDATA%/skydive-mini/crash.log)")
        finally:
            self._agent_running = False
            # Utterances heard during the final step never got drained by
            # the loop; hand them to the idle path so they start a new
            # task instead of being lost. Drain the queue this task used,
            # not self._voice_queue (a new task may have replaced it).
            if voice_queue is not None and not self.stop_event.is_set():
                try:
                    while True:
                        self._utterances.put(voice_queue.get_nowait())
                except queue.Empty:
                    pass

    def _poll(self) -> None:
        try:
            while True:
                request, models = self._model_results.get_nowait()
                if request == self._model_request:
                    self._loading_models = False
                    self._server_models = models
                    self._planner_box.configure(values=models)
                    self._refresh_model_list_if_open()
        except queue.Empty:
            pass
        try:
            while True:
                utterance = self._utterances.get_nowait()
                if not self._listener or not self._listener.running:
                    continue
                if self._agent_running:
                    self._voice_queue.put(utterance)
                    self.post_status(f'Heard: "{utterance[:60]}"', "info")
                else:
                    self._task.delete("1.0", "end")
                    self._task.insert("1.0", utterance)
                    self._on_start()
        except queue.Empty:
            pass
        try:
            while True:
                text, severity = self._status_q.get_nowait()
                if text.startswith(("DONE:", "FAIL:")):
                    import time as _time
                    self._activity.append((_time.strftime("%H:%M:%S"),
                                           self._current_task, text[:90]))
                    self._activity = self._activity[-50:]
                    self._refresh_activity()
                color = _status_color(text, severity)
                self._status.config(text=text[:200], fg=color)
                self._dot.config(fg=color)
                if self._blob is not None:
                    self._blob.set_text(text, severity)
                    self._blob.set_state(_blob_state(text, severity,
                                                     self._agent_running,
                                                     bool(self._listener and self._listener.running)))
                if severity == "done":
                    import voice
                    voice.play_sound("done")
                elif severity == "error":
                    import voice
                    voice.play_sound("fail")
                if self._speak.get() and _is_speakable(text):
                    import voice
                    voice.speak(text)
        except queue.Empty:
            pass
        self._drain_hotkeys()
        self._poll_confirm()
        self._poll_teach()
        self._update_main_btn()
        # belt-and-braces: catch minimize even if <Unmap> doesn't fire
        if (not self._blob_mode and self._root is not None
                and self._root.state() == "iconic"):
            self._enter_blob_mode()
        if self._root is not None:
            self._root.after(35 if self._is_active() else 100, self._poll)

    def _poll_confirm(self) -> None:
        """Show safety-gate confirmation dialogs on the GUI thread."""
        try:
            while True:
                prompt, result, answered = self._confirm_q.get_nowait()
                if answered.is_set() or self.stop_event.is_set():
                    answered.set()
                    continue
                if self._blob is not None:
                    self._blob.set_state("waiting")
                try:
                    import tkinter.messagebox as mb
                    result["ok"] = bool(mb.askyesno(
                        "Skydive-mini — safety gate", prompt,
                        parent=self._root))
                except Exception:  # noqa: BLE001 - no dialog, no action
                    result["ok"] = False
                answered.set()
        except queue.Empty:
            pass

    def _poll_teach(self) -> None:
        """Show 'teach a name' dialogs on the GUI thread (learn mode)."""
        try:
            while True:
                name, result, answered = self._teach_q.get_nowait()
                if answered.is_set() or self.stop_event.is_set():
                    answered.set()
                    continue
                target = None
                try:
                    import tkinter.simpledialog as sd
                    target = sd.askstring(
                        "Skydive-mini — teach a name",
                        f"I don't know {name!r}.\n\n"
                        f"What should \"open {name}\" do?\n"
                        "(type an app name, a website, or a file path)",
                        parent=self._root)
                except Exception:  # noqa: BLE001 - no dialog, no action
                    target = None
                if target and target.strip() and not answered.is_set() and not self.stop_event.is_set():
                    import actions
                    if not actions.add_learned_alias(name, target.strip()):
                        self.post_status("Name rejected or memory unavailable.", "error")
                        answered.set()
                        continue
                    result["target"] = target.strip()
                    self._refresh_learned_list()
                    self.post_status(f"🧠 learned: {name} → {target.strip()}")
                answered.set()
        except queue.Empty:
            pass


_SPEAKABLE = ("DONE:", "FAIL:", "STOPPED", "model error",
              "agent crashed", "voice input failed")


def _is_speakable(text: str) -> bool:
    return text.startswith(_SPEAKABLE)


def _blob_state(text: str, severity: str | None, agent_running: bool,
                listening: bool) -> str:
    """Map a status update to a blob state. Explicit states (error,
    offline, waiting, paused, observing, acting) override the blob's
    live-flag fallback; anything else returns "idle" so the fallback
    (Listening/Working/Ready) applies."""
    if severity == "error":
        low = text.lower()
        return "offline" if ("model error" in low or "unreachable" in low
                             or "model unreachable" in low) else "error"
    if severity == "done":
        return "idle"
    if text.startswith("step "):
        return "observing"
    if text.startswith("Paused"):
        return "paused"
    if agent_running:
        return "acting"
    return "idle"


def _status_color(text: str, severity: str | None = None) -> str:
    if severity in STATUS_COLORS:
        return STATUS_COLORS[severity]
    t = text.lower()
    if re.search(r"\b(fail|failed|error|crashed|stopped)\b", t):
        return STATUS_COLORS["error"]
    if t.startswith(("done", "success")) or re.search(r"\b(saved|learned|found)\b", t):
        return STATUS_COLORS["success"]
    if "listening" in t or t.startswith("you said"):
        return ACCENT
    return MUTED
