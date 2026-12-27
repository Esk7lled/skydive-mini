"""GUI launcher mode: double-click friendly window for Skydive-mini.

The Launcher doubles as the 'overlay' object run_agent expects
(post_status / request_stop / stop_event), so no second Tk window is
needed — the launcher window shows live status and has Start/Stop.

Two tabs:
  Agent    — task box, voice buttons, START/STOP, live status
  Settings — voice, model, behavior, learned names and safety
"""

import queue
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
                   STATUS_COLORS, FONT, mix)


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
    root.option_add("*Button.padY", 4)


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
        answered.wait(timeout=60.0)
        return result["target"]

    # ---- UI ----
    def run(self) -> None:
        import tkinter as tk
        import tkinter.ttk as ttk
        import actions

        _set_dpi_aware()
        root = tk.Tk()
        self._root = root
        self.updater = updates.UpdateUI(self)
        root.title("Skydive-mini")
        _style(root)
        scale = root.winfo_fpixels("1i") / 96
        root.minsize(round(530 * scale), round(480 * scale))
        self._geometry = _read_config().get("window_geometry")
        if isinstance(self._geometry, str) and re.fullmatch(
                r"[1-9]\d{1,4}x[1-9]\d{1,4}([+-]-?\d{1,6}){2}", self._geometry):
            root.geometry(self._geometry)
        else:
            root.geometry(f"{round(680 * scale)}x{round(540 * scale)}")
        root.protocol("WM_DELETE_WINDOW", self._close)
        root.configure(bg=BG)
        root.bind("<Configure>", self._on_configure)
        try:
            root.iconbitmap(str(_icon_path()))
        except Exception:  # noqa: BLE001 - icon is best-effort
            pass

        nb = ttk.Notebook(root)
        self._nb = nb
        self._activity = []  # (time, task, outcome) — no typed text, no screenshots
        self._current_task = ""
        tabs = {}
        for name in ("Agent", "Activity", "Models", "Voice", "Memory",
                     "Diagnostics", "Settings", "About"):
            frame = tk.Frame(nb, bg=BG)
            tabs[name] = frame
            nb.add(frame, text=f"  {name}  ")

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

        # status bar — visible on both tabs
        self._status = tk.Label(
            root, text="Ready  •  Press Esc twice to stop a task",
            bg=SURFACE, fg=MUTED, font=(UI_FONT, 10), padx=18, pady=9,
            anchor="w", justify="left")
        self._status.pack(side="bottom", fill="x")
        self._status.bind("<Configure>", lambda e: self._status.configure(
            wraplength=max(100, e.width - 40)))
        nb.pack(fill="both", expand=True, padx=12, pady=(10, 8))

        # wire learn mode: config -> resolver + checkbox
        actions.set_teach_hook(self._teach_hook)
        self._learn_var.set(bool(_read_config().get("learn_mode", False)))
        actions.set_learn_mode(self._learn_var.get())

        # first run: offer the setup wizard once
        root.after(400, self._maybe_wizard)

        # Preload the model before the user speaks, so the first task
        # does not wait on a cold load. Background thread only.
        root.after(600, self._preload_model)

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
                    ensure()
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

            def _on_toggle(_e):
                self._hotkey_q.put("toggle")

            def _on_stop(_e):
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

    def _press(self, event):
        if self._release_job:
            self._root.after_cancel(self._release_job)
            self._release_job = None
        self._pressed = True
        self._paint_button()

    def _release(self, event):
        if self._pressed and not self._release_job:
            self._release_job = self._root.after(85, self._finish_press)

    def _finish_press(self):
        self._release_job = None
        self._pressed = False
        self._paint_button()

    def _button_hover(self, inside):
        self._hover = inside
        self._paint_button()

    def _paint_button(self):
        import math
        import time
        active, listening, _ = self._button_state
        base = RED if active else GREEN
        glow = 0.28 + 0.16 * math.sin(time.monotonic() * 2.5) if listening else 0
        color = mix(base, BG, .3) if self._pressed else mix(
            base, ON_COLOR, (.09 if self._hover else 0) + glow * .12)
        self._ring.configure(bg=mix(BG, ACCENT, glow))
        self._main_btn.configure(bg=color, activebackground=color,
                                 relief="sunken" if self._pressed else "flat")

    def _pulse_btn(self):
        self._paint_button()
        self._pulse_job = self._root.after(50, self._pulse_btn)

    def _build_agent_tab(self, parent) -> None:
        import tkinter as tk
        import tkinter.ttk as ttk

        header = tk.Frame(parent, bg=BG)
        header.pack(fill="x", padx=16, pady=(12, 8))
        tk.Label(header, text="Skydive-mini", bg=BG, fg=FG,
                 font=(UI_FONT, 17, "bold")).pack(side="left")
        tk.Label(header, text="Enter to run a typed task", bg=BG, fg=MUTED,
                 font=(UI_FONT, 10)).pack(side="right")

        self._ring = tk.Frame(parent, bg=BG)
        self._ring.pack(side="bottom", pady=(12, 16))
        self._main_btn = tk.Button(
            self._ring, command=self._on_main_toggle, fg=ON_COLOR,
            font=(UI_FONT, 16, "bold"), width=19, pady=10,
            borderwidth=2, cursor="hand2", highlightcolor=ACCENT)
        self._main_btn.pack(padx=3, pady=3)
        self._main_btn.bind("<Enter>", lambda e: self._button_hover(True))
        self._main_btn.bind("<Leave>", lambda e: self._button_hover(False))
        self._main_btn.bind("<ButtonPress-1>", self._press)
        self._main_btn.bind("<ButtonRelease-1>", self._release)
        self._main_btn.bind("<KeyPress-space>", self._press)
        self._main_btn.bind("<KeyRelease-space>", self._release)
        self._button_hint = tk.Label(parent, bg=BG, fg=MUTED, font=(UI_FONT, 10))
        self._button_hint.pack(side="bottom")
        self._update_main_btn()

        opts = tk.Frame(parent, bg=BG)
        opts.pack(side="bottom", fill="x", padx=16, pady=(8, 12))
        opts.columnconfigure(0, weight=1)
        self._dry = tk.BooleanVar(value=False)
        self._demo = tk.BooleanVar(value=False)
        self._speak = tk.BooleanVar(
            value=bool(_read_config().get("speak_outcome", True)))
        # No "ask before risky actions" toggle: mouse/keyboard actions
        # never prompt; only sensitive typed content (card numbers,
        # credentials, payments, sending email) asks, always.
        for row, col, label, var, key in (
                (0, 0, "Dry run (preview only)", self._dry, None),
                (0, 1, "Speak outcomes aloud", self._speak, "speak_outcome"),
                (1, 0, "Demo (scripted, no model)", self._demo, None)):
            tk.Checkbutton(opts, text=label, variable=var, bg=BG, fg=FG,
                           selectcolor=INPUT, activebackground=BG,
                           activeforeground=ACCENT, font=(UI_FONT, 10),
                           command=(lambda k=key, v=var: _save_config_key(k, v.get()))
                           if key else None).grid(row=row, column=col,
                                                  sticky="w", pady=2)
        modes = tk.Frame(opts, bg=BG)
        modes.grid(row=1, column=1, sticky="w")
        tk.Label(modes, text="Mode", bg=BG, fg=MUTED,
                 font=(UI_FONT, 10)).pack(side="left")
        self._mode = tk.StringVar(value=_read_config().get("mode") or "background")
        ttk.Combobox(modes, textvariable=self._mode, width=12,
                     values=("background", "drive", "guide"),
                     state="readonly", font=(UI_FONT, 10)).pack(side="left", padx=6)

        self._task = tk.Text(parent, height=3, bg=SURFACE, fg=FG, wrap="word",
                             insertbackground=ACCENT, padx=12, pady=10,
                             highlightthickness=1, highlightbackground=BORDER,
                             highlightcolor=ACCENT, font=(FONT, 11), relief="flat")
        self._task.pack(fill="both", expand=True, padx=16)
        self._task.insert("1.0", "Open Notepad and type hello world")

        # typing a task and pressing Enter runs it too
        self._task.bind("<Return>",
                       lambda e: (self._on_start(), "break")[1])

    def _card(self, parent, title: str):
        """A visually distinct settings card: SURFACE background, small
        accent title, padded inner frame. Cards give the settings tab
        structure instead of one undifferentiated column."""
        import tkinter as tk
        card = tk.Frame(parent, bg=SURFACE)
        card.pack(fill="x", padx=14, pady=(8, 0))
        tk.Label(card, text=title, bg=SURFACE, fg=ACCENT,
                 font=(UI_FONT, 11, "bold")).pack(anchor="w", padx=10, pady=(8, 0))
        inner = tk.Frame(card, bg=SURFACE)
        inner.pack(fill="x", padx=10, pady=(4, 10))
        return inner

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

    def _build_activity_tab(self, parent) -> None:
        import tkinter as tk
        tk.Label(parent, text="Recent tasks", bg=BG, fg=ACCENT,
                 font=(UI_FONT, 12, "bold")).pack(anchor="w", padx=16, pady=(14, 6))
        tk.Label(parent, text="Task, outcome and time only — never typed text "
                 "or screenshots. Kept in memory for this session.",
                 bg=BG, fg=MUTED, font=(UI_FONT, 9), wraplength=560,
                 justify="left").pack(anchor="w", padx=16, pady=(0, 8))
        self._activity_text = tk.Text(parent, bg=SURFACE, fg=FG, wrap="word",
                                      insertbackground=ACCENT, padx=12, pady=10,
                                      highlightthickness=1, highlightbackground=BORDER,
                                      highlightcolor=ACCENT, font=(UI_FONT, 10),
                                      relief="flat", state="disabled")
        self._activity_text.pack(fill="both", expand=True, padx=16, pady=(0, 14))
        self._refresh_activity()

    def _refresh_activity(self) -> None:
        if not hasattr(self, "_activity_text"):
            return
        box = self._activity_text
        box.configure(state="normal")
        box.delete("1.0", "end")
        if not self._activity:
            box.insert("end", "(no tasks yet — run one from the Agent tab)")
        for when, task, outcome in reversed(self._activity):
            box.insert("end", f"{when}  {task}\n        {outcome}\n")
        box.configure(state="disabled")

    def _build_models_tab(self, parent) -> None:
        import tkinter as tk
        tk.Label(parent, text="Models", bg=BG, fg=ACCENT,
                 font=(UI_FONT, 12, "bold")).pack(anchor="w", padx=16, pady=(14, 6))
        self._models_text = tk.Text(parent, bg=SURFACE, fg=FG, wrap="word",
                                    insertbackground=ACCENT, padx=12, pady=10,
                                    highlightthickness=1, highlightbackground=BORDER,
                                    highlightcolor=ACCENT, font=(UI_FONT, 10),
                                    relief="flat", state="disabled")
        self._models_text.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        tk.Button(parent, text="Refresh", command=self._refresh_models_tab,
                  bg=BLUE, fg=ON_COLOR, font=(UI_FONT, 9, "bold"),
                  relief="flat", cursor="hand2").pack(anchor="w", padx=16, pady=(0, 14))
        self._refresh_models_tab()

    def _refresh_models_tab(self) -> None:
        if not hasattr(self, "_models_text"):
            return
        import catalog
        cfg = _read_config()
        model = cfg.get("model") or "(automatic selection)"
        url = cfg.get("base_url") or "http://localhost:1234/v1"
        direct = str(cfg.get("inference", "http")).lower() == "direct"
        probe = catalog.Model(model, _provider(url), gguf=cfg.get("gguf") or "",
                              url="" if direct else url)
        caps = probe.capabilities()
        lines = [f"Active model: {model}",
                 f"Provider: {_provider(url)}  ·  "
                 f"{'direct (in-process)' if direct else 'HTTP server'}"]
        if cfg.get("planner_model"):
            lines.append(f"Planner: {cfg['planner_model']} (optional, off by default)")
        lines.append("Capabilities (from name/metadata only): "
                     + ", ".join(f"{k}={'yes' if v else 'no'}"
                                  for k, v in caps.items()))
        try:
            hw = catalog.hardware()
            lines.append(f"Hardware: {hw['cpu']}  ·  {hw['ram']:.0f} GB RAM  ·  "
                         f"{hw['gpu']}  ·  {hw['vram'] or '—'} GB VRAM  ·  "
                         f"{hw['free']:.0f} GB free")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"Hardware detection failed: {exc}")
        lines.append("Change the model in Settings, or run the setup wizard "
                     "to search the computer for models.")
        box = self._models_text
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("end", "\n".join(lines))
        box.configure(state="disabled")

    def _build_voice_tab(self, parent) -> None:
        import tkinter as tk
        import tkinter.ttk as ttk
        tk.Label(parent, text="Voice", bg=BG, fg=ACCENT,
                 font=(UI_FONT, 12, "bold")).pack(anchor="w", padx=16, pady=(14, 6))
        vrow = tk.Frame(parent, bg=BG)
        vrow.pack(fill="x", padx=16, pady=6)
        tk.Label(vrow, text="Whisper model", bg=BG, fg=MUTED,
                 font=(UI_FONT, 10)).pack(side="left")
        self._whisper_var = tk.StringVar(value=_read_config().get("whisper_model", "small"))
        ttk.Combobox(vrow, textvariable=self._whisper_var, width=12,
                     values=("tiny", "base", "small", "medium", "large-v3-turbo"),
                     state="readonly", font=(UI_FONT, 10)).pack(side="left", padx=8)
        tk.Button(vrow, text="Save", command=self._on_save_voice, bg=GREEN,
                  fg=ON_COLOR, font=(UI_FONT, 9, "bold"), relief="flat",
                  cursor="hand2").pack(side="left")
        tk.Button(vrow, text="Test voice", command=self._test_voice, bg=BLUE,
                  fg=ON_COLOR, font=(UI_FONT, 9, "bold"), relief="flat",
                  cursor="hand2").pack(side="right")
        crow = tk.Frame(parent, bg=BG)
        crow.pack(anchor="w", padx=16, pady=8)
        self._bargein_var = tk.BooleanVar(
            value=bool(_read_config().get("barge_in", True)))
        tk.Checkbutton(crow, text="Interrupt speech by talking",
                       variable=self._bargein_var, command=self._on_bargein_toggle,
                       bg=BG, fg=FG, selectcolor=INPUT, activebackground=BG,
                       activeforeground=ACCENT, font=(UI_FONT, 10)).pack(side="left", padx=(0, 16))
        self._sounds_var = tk.BooleanVar(
            value=bool(_read_config().get("sounds", False)))
        tk.Checkbutton(crow, text="Play status sounds",
                       variable=self._sounds_var, command=self._on_sounds_toggle,
                       bg=BG, fg=FG, selectcolor=INPUT, activebackground=BG,
                       activeforeground=ACCENT, font=(UI_FONT, 10)).pack(side="left")
        tk.Label(parent, text="Speech recognition is local Whisper (offline "
                 "after the first model download). Speech output uses "
                 "Windows SAPI voices. Raw microphone recordings are "
                 "never stored.", bg=BG, fg=MUTED, font=(UI_FONT, 9),
                 wraplength=560, justify="left").pack(anchor="w", padx=16, pady=(8, 0))

    def _build_memory_tab(self, parent) -> None:
        import tkinter as tk
        tk.Label(parent, text="Memory — taught names", bg=BG, fg=ACCENT,
                 font=(UI_FONT, 12, "bold")).pack(anchor="w", padx=16, pady=(14, 6))
        tk.Label(parent, text="Teach Skydive what a spoken name means. "
                 "Only names you teach are remembered — never passwords, "
                 "codes or screen content.", bg=BG, fg=MUTED,
                 font=(UI_FONT, 9), wraplength=560, justify="left").pack(
                     anchor="w", padx=16, pady=(0, 8))
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", padx=16, pady=4)
        tk.Label(row, text="Teach a name:", bg=BG, fg=MUTED,
                 font=(UI_FONT, 10)).pack(side="left")
        self._teach_name = tk.Entry(row, width=12, bg=INPUT, fg=FG,
                                    insertbackground=FG, font=(UI_FONT, 10),
                                    relief="flat", highlightthickness=1,
                                    highlightbackground=BORDER, highlightcolor=ACCENT)
        self._teach_name.pack(side="left", fill="x", expand=True, padx=(8, 4))
        self._ghost(self._teach_name, "spoken name")
        tk.Label(row, text="→", bg=BG, fg=MUTED, font=(UI_FONT, 10)).pack(side="left")
        self._teach_target = tk.Entry(row, width=16, bg=INPUT, fg=FG,
                                      insertbackground=FG, font=(UI_FONT, 10),
                                      relief="flat", highlightthickness=1,
                                      highlightbackground=BORDER, highlightcolor=ACCENT)
        self._teach_target.pack(side="left", fill="x", expand=True, padx=(4, 8))
        self._ghost(self._teach_target, "app name, website or path")
        tk.Button(row, text="Add", command=self._on_teach_add, bg=BLUE,
                  fg=ON_COLOR, font=(UI_FONT, 9, "bold"), relief="flat",
                  cursor="hand2").pack(side="left")
        self._learned_inner = tk.Frame(parent, bg=INPUT)
        self._learned_inner.pack(fill="x", padx=16, pady=(10, 0))
        self._refresh_learned_list()
        actions_row = tk.Frame(parent, bg=BG)
        actions_row.pack(anchor="w", padx=16, pady=(10, 0))
        tk.Button(actions_row, text="Export…", command=self._on_memory_export,
                  bg=BLUE, fg=ON_COLOR, font=(UI_FONT, 9, "bold"),
                  relief="flat", cursor="hand2").pack(side="left", padx=(0, 8))
        tk.Button(actions_row, text="Clear all…", command=self._on_memory_clear,
                  bg=RED, fg=ON_COLOR, font=(UI_FONT, 9, "bold"),
                  relief="flat", cursor="hand2").pack(side="left")
        import actions
        tk.Label(parent, text=f"Saved in {actions._learned_path()}", bg=BG,
                 fg=MUTED, font=(UI_FONT, 9)).pack(anchor="w", padx=16, pady=(8, 0))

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
        actions.clear_learned_aliases()
        self._refresh_learned_list()
        self.post_status("All taught names forgotten", "success")

    def _build_diagnostics_tab(self, parent) -> None:
        import tkinter as tk
        tk.Label(parent, text="Diagnostics", bg=BG, fg=ACCENT,
                 font=(UI_FONT, 12, "bold")).pack(anchor="w", padx=16, pady=(14, 6))
        self._diag_text = tk.Text(parent, bg=SURFACE, fg=FG, wrap="word",
                                  insertbackground=ACCENT, padx=12, pady=10,
                                  highlightthickness=1, highlightbackground=BORDER,
                                  highlightcolor=ACCENT, font=(UI_FONT, 10),
                                  relief="flat", state="disabled")
        self._diag_text.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        row = tk.Frame(parent, bg=BG)
        row.pack(anchor="w", padx=16, pady=(0, 14))
        tk.Button(row, text="Refresh", command=self._refresh_diagnostics,
                  bg=BLUE, fg=ON_COLOR, font=(UI_FONT, 9, "bold"),
                  relief="flat", cursor="hand2").pack(side="left", padx=(0, 8))
        tk.Button(row, text="Export report…", command=self._on_diag_export,
                  bg=BLUE, fg=ON_COLOR, font=(UI_FONT, 9, "bold"),
                  relief="flat", cursor="hand2").pack(side="left")
        self._refresh_diagnostics()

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
        box = self._diag_text
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("end", json.dumps(self._diagnostics_data(), indent=2,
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

    def _build_about_tab(self, parent) -> None:
        import tkinter as tk
        tk.Label(parent, text="About", bg=BG, fg=ACCENT,
                 font=(UI_FONT, 12, "bold")).pack(anchor="w", padx=16, pady=(14, 6))
        tk.Label(parent, text=f"Skydive Mini {updates.VERSION}\n\n"
                 "An unofficial, independent voice-controlled desktop "
                 "assistant. Inspired by ChatGPT Skydive and Freefall. "
                 "Not affiliated with, endorsed by, or connected to "
                 "OpenAI or the Freefall project.\n\n"
                 "License: MIT. Parts of this project are derivatives of "
                 "Freefall (MIT); see THIRD_PARTY_LICENSES.md.\n\n"
                 "https://github.com/Esk7lled/skydive-mini",
                 bg=BG, fg=FG, font=(UI_FONT, 10), justify="left",
                 wraplength=560).pack(anchor="w", padx=16, pady=6)

    def _build_settings_tab(self, parent) -> None:
        import tkinter as tk
        import tkinter.ttk as ttk
        import actions

        canvas = tk.Canvas(parent, bg=BG, highlightthickness=0, yscrollincrement=20)
        bar = ttk.Scrollbar(parent, command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        parent = tk.Frame(canvas, bg=BG)
        content = canvas.create_window(0, 0, window=parent, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(content, width=e.width))
        parent.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        def scroll(event):
            if canvas.winfo_ismapped() and str(event.widget).startswith(str(canvas)):
                canvas.yview_scroll(-int(event.delta / 120) * 3, "units")

        self._root.bind("<MouseWheel>", scroll, add="+")

        # Voice controls live in the Voice tab (single source of truth).

        # --- MODEL card ---
        mcard = self._card(parent, "Model")
        mrow = tk.Frame(mcard, bg=SURFACE)
        mrow.pack(anchor="w", fill="x")
        tk.Label(mrow, text="Model:", bg=SURFACE, fg=MUTED,
                 font=(UI_FONT, 9)).pack(side="left")
        self._model_var = tk.StringVar(value=_read_config().get("model", ""))
        self._model_box = tk.Entry(mrow, textvariable=self._model_var, width=15,
                                   bg=INPUT, fg=FG, insertbackground=FG, relief="flat",
                                   highlightthickness=1, highlightbackground=BORDER,
                                   highlightcolor=ACCENT, font=(UI_FONT, 10))
        self._model_box.pack(side="left", fill="x", expand=True, padx=(6, 8))
        tk.Button(mrow, text="Search drive", command=self._on_search_models,
                  bg=BLUE, fg=ON_COLOR, font=(UI_FONT, 9, "bold"),
                  relief="flat", cursor="hand2").pack(side="left", padx=(0, 6))
        tk.Button(mrow, text="Save", command=self._on_save_model,
                  bg=GREEN, fg=ON_COLOR, font=(UI_FONT, 9, "bold"),
                  relief="flat", cursor="hand2").pack(side="left")

        planrow = tk.Frame(mcard, bg=SURFACE)
        planrow.pack(fill="x", pady=(6, 0))
        tk.Label(planrow, text="Planner (optional)", fg=MUTED, bg=SURFACE,
                 font=(UI_FONT, 9)).pack(side="left")
        self._planner_var = tk.StringVar(value=_read_config().get("planner_model") or "")
        self._planner_box = ttk.Combobox(planrow, textvariable=self._planner_var,
                                         font=(UI_FONT, 9), width=16)
        self._planner_box.pack(side="left", expand=True, fill="x", padx=(8, 4))
        tk.Button(planrow, text="Clear", bg=ZINC, fg=ON_COLOR, relief="flat",
                  command=lambda: self._planner_var.set(""), cursor="hand2",
                  font=(UI_FONT, 9)).pack(side="right")
        tk.Label(mcard, text="Leave blank for one model. A second vision model plans each step.",
                 bg=SURFACE, fg=MUTED, font=(UI_FONT, 9)).pack(anchor="w")
        erow = tk.Frame(mcard, bg=SURFACE)
        erow.pack(anchor="w", pady=(6, 0), fill="x")
        tk.Label(erow, text="API base:", bg=SURFACE, fg=MUTED,
                 font=(UI_FONT, 9)).pack(side="left")
        self._base_url_var = tk.StringVar(
            value=_read_config().get("base_url", "http://localhost:1234/v1"))
        tk.Entry(erow, textvariable=self._base_url_var, width=18, bg=INPUT,
                 fg=FG, insertbackground=FG,
                 font=(UI_FONT, 9), relief="flat",
                 highlightthickness=1, highlightbackground=BORDER,
                 highlightcolor=ACCENT).pack(side="left", fill="x", expand=True, padx=(6, 8))
        tk.Label(erow, text="API key:", bg=SURFACE, fg=MUTED,
                 font=(UI_FONT, 9)).pack(side="left")
        try:
            key = preferences.key_for(self._base_url_var.get())
        except (ValueError, RuntimeError):
            key = ""
        self._api_key_var = tk.StringVar(value=key)
        self._base_url_var.trace_add("write", lambda *_: self._api_key_var.set(""))
        tk.Entry(erow, textvariable=self._api_key_var, width=12, bg=INPUT,
                 fg=FG, insertbackground=FG, show="*",
                 font=(UI_FONT, 9), relief="flat",
                 highlightthickness=1, highlightbackground=BORDER,
                 highlightcolor=ACCENT).pack(side="left", fill="x", expand=True, padx=(6, 0))
        # inference mode: HTTP server vs direct in-process GGUF loading
        irow = tk.Frame(mcard, bg=SURFACE)
        irow.pack(anchor="w", pady=(6, 0))
        tk.Label(irow, text="Run model:", bg=SURFACE, fg=MUTED,
                 font=(UI_FONT, 9)).pack(side="left")
        self._inference_var = tk.StringVar(
            value=str(_read_config().get("inference", "http")).lower())
        for text, val in (("via server (HTTP)", "http"),
                          ("directly (in-process)", "direct")):
            tk.Radiobutton(irow, text=text, value=val,
                           variable=self._inference_var,
                           command=self._on_inference_toggle,
                           bg=SURFACE, fg=FG, selectcolor=INPUT,
                           activebackground=SURFACE, activeforeground=FG,
                           font=(UI_FONT, 9)).pack(side="left", padx=(8, 0))
        tk.Label(irow, text="direct = no LM Studio needed",
                 bg=SURFACE, fg=MUTED, font=(UI_FONT, 8)).pack(side="left", padx=(10, 0))
        self._model_summary = tk.Label(mcard, bg=SURFACE, fg=ACCENT, anchor="w",
                                       font=(UI_FONT, 10, "bold"))
        self._model_summary.pack(fill="x", pady=(6, 0))
        self._model_summary.bind("<Configure>", _wrap_label)
        self._show_active_model()
        self._preload_var = tk.BooleanVar(
            value=bool(_read_config().get("load_model_on_startup", True)))
        tk.Checkbutton(mcard, text="Load model on startup (faster first task)",
                       variable=self._preload_var,
                       command=lambda: _save_config_key(
                           "load_model_on_startup", self._preload_var.get()),
                       bg=SURFACE, fg=FG, selectcolor=INPUT,
                       activebackground=SURFACE, activeforeground=ACCENT,
                       font=(UI_FONT, 9)).pack(anchor="w", pady=(6, 0))

        # two-state caret: ▶ collapsed / ▼ open
        crow = tk.Frame(mcard, bg=SURFACE)
        crow.pack(anchor="w", fill="x", pady=(6, 0))
        self._caret_btn = tk.Button(crow, text="▶", command=self._on_caret,
                                    bg=ZINC, fg=ON_COLOR,
                                    font=(FONT, 10, "bold"), relief="flat",
                                    width=3, cursor="hand2")
        self._caret_btn.pack(side="left")
        tk.Label(crow, text="available models (server + drive search)",
                 bg=SURFACE, fg=MUTED,
                 font=(UI_FONT, 9)).pack(side="left", padx=(8, 0))
        self._model_list_frame = tk.Frame(mcard, bg=INPUT)
        self._model_list_inner = tk.Frame(self._model_list_frame, bg=INPUT)
        # pack the outer frame NOW so it sits in the right place in the pack
        # stack; visibility is toggled by packing/unpacking the inner frame
        self._model_list_frame.pack(fill="x", pady=(4, 0))

        safety = self._card(parent, "Safety")
        tk.Label(safety, text="Mouse and keyboard actions never ask for "
                 "permission. Only sensitive typed content — card numbers, "
                 "credentials, payments, or sending an email — asks first.",
                 bg=SURFACE, fg=MUTED, font=(UI_FONT, 9), justify="left",
                 wraplength=520).pack(anchor="w", padx=4)
        tk.Label(safety, text="Press Esc twice during a task to stop it.",
                 bg=SURFACE, fg=MUTED, font=(UI_FONT, 9)).pack(anchor="w", padx=4)

        lcard = self._card(parent, "Behavior")
        self._adaptive = tk.BooleanVar(value=_read_config().get("adaptive_wait", True))
        tk.Checkbutton(
            lcard, text="Wait for the screen to settle after actions",
            variable=self._adaptive, bg=SURFACE, fg=FG, selectcolor=INPUT,
            command=lambda: _save_config_key("adaptive_wait", self._adaptive.get()),
            activebackground=SURFACE, activeforeground=ACCENT,
            font=(UI_FONT, 9)).pack(anchor="w")
        self._learn_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            lcard,
            text="Learn mode — ask what unknown names mean and remember them",
            variable=self._learn_var, command=self._on_learn_toggle,
            bg=SURFACE, fg=MUTED, selectcolor=INPUT,
            activebackground=SURFACE, activeforeground=FG,
            font=(UI_FONT, 9), justify="left").pack(anchor="w")

        # Teach / learned-name management lives in the Memory tab.
        wrow = tk.Frame(lcard, bg=SURFACE)
        wrow.pack(anchor="w", pady=(8, 0))
        tk.Button(wrow, text="🧙 Setup wizard…", command=self._open_wizard,
                  bg=BLUE, fg=ON_COLOR, font=(UI_FONT, 9, "bold"),
                  relief="flat", cursor="hand2").pack(side="left")
        tk.Label(wrow, text="Re-run first-time setup (language, voice, model, safety)",
                 bg=SURFACE, fg=MUTED, font=(UI_FONT, 9)).pack(side="left",
                                                               padx=(8, 0))

        update_card = self._card(parent, "Updates   ·   " + updates.VERSION)
        self._update_var = tk.BooleanVar(value=_read_config().get("auto_update", True))
        tk.Checkbutton(update_card, text="Check GitHub on startup", bg=SURFACE, fg=FG,
                       selectcolor=INPUT, variable=self._update_var,
                       command=lambda: _save_config_key("auto_update", self._update_var.get())
                       ).pack(side="left")
        tk.Button(update_card, text="Check now", command=lambda: self.updater.start(True),
                  bg=BLUE, fg=ON_COLOR, relief="flat", cursor="hand2").pack(side="right")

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
        provider = "Local" if local_file else (
            "Direct (in-process)" if direct else _provider(self._active_url))
        name = Path(self._active_model).name if local_file else self._active_model
        summary = f"✓  {provider}   ·   {name or 'Automatic selection'}"
        if cfg.get("planner_model"):
            summary += "   ·   Planner " + cfg["planner_model"]
        self._model_summary.configure(text=summary)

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
            self.post_status("Refused: that looks like a secret or code — "
                             "memory never stores credentials.", "error")
            return
        self._teach_name.delete(0, "end")
        self._teach_target.delete(0, "end")
        self._refresh_learned_list()
        self.post_status(f"🧠 learned: {name} → {target}")

    def _on_learn_remove(self, name: str) -> None:
        import actions
        actions.remove_learned_alias(name)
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
        state = (self._is_active(), listening, self._main_btn.winfo_ismapped())
        if self._button_state == state:
            return
        self._button_state = state
        hint = "Task in progress" if state[0] else "Start listening for voice commands"
        self._button_hint.configure(text="Listening for voice commands" if listening else hint,
                                    fg=ACCENT if listening else MUTED)
        self._main_btn.configure(text="■  STOP" if state[0] else "▶  START")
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
        if re.fullmatch(r"(?:please )?(?:stop|cancel|abort)(?: (?:the )?task)?[.!?]*",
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
            if voice_queue is not None:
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
                self._status.config(text=text[:200],
                                    fg=_status_color(text, severity))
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
            self._root.after(100, self._poll)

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
                if target and target.strip():
                    import actions
                    actions.add_learned_alias(name, target.strip())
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
