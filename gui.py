"""GUI launcher mode: double-click friendly window for Skydive-mini.

The Launcher doubles as the 'overlay' object run_agent expects
(post_status / request_stop / stop_event), so no second Tk window is
needed — the launcher window shows live status and has Start/Stop.

Two tabs:
  Agent    — task box, voice buttons, START/STOP, live status
  Settings — learn mode ("remember websites and actions"), taught-name
             manager (add/remove), learned_aliases.json location
"""

import queue
import re
import threading

# ---- theme ----
# One shared palette (theme.py) so the launcher, blob and status bar
# stay visually consistent. No hardcoded hex strings in this file.
from theme import (BG, SURFACE, INPUT, FG, MUTED, DIM, ZINC, ACCENT,
                   GREEN, RED, BLUE, GREEN_HI, RED_HI, BLUE_HI, ACCENT_HI,
                   RED_TEXT, GREEN_TEXT, AMBER_TEXT, FONT, lighten, mix)


def _set_dpi_aware() -> None:
    """Make the process per-monitor DPI aware so the UI is crisp on
    high-resolution displays instead of being bitmap-scaled by Windows."""
    try:
        import ctypes
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.shcore.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:  # noqa: BLE001 - older Windows / best-effort
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:  # noqa: BLE001
            pass


def _config_path():
    import sys
    from pathlib import Path
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "config.json"
    return Path(__file__).parent / "config.json"


def _icon_path():
    """Location of the bundled app icon (for the window/taskbar icon)."""
    import sys
    from pathlib import Path
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", "")) / "skydive-mini.ico"
    return Path(__file__).parent / "skydive-mini.ico"


def _read_config() -> dict:
    import json
    try:
        return json.loads(_config_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - best-effort
        return {}


def _save_config_key(key: str, value) -> None:
    import json
    try:
        path = _config_path()
        cfg = json.loads(path.read_text(encoding="utf-8")) \
            if path.exists() else {}
        cfg[key] = value
        path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001 - best-effort
        pass


class Launcher:
    def __init__(self, build_args):
        self.stop_event = threading.Event()
        self._status_q: queue.Queue = queue.Queue()
        self._confirm_q: queue.Queue = queue.Queue()
        self._teach_q: queue.Queue = queue.Queue()
        self._build_args = build_args  # callable(task, ...) -> Namespace
        self._root = None
        self._auto_start = False  # set by the voice worker; consumed by _poll
        self._voice_queue: queue.Queue = queue.Queue()  # mid-task voice notes
        self._agent_running = False
        self._listener = None  # voice.ContinuousListener, created on demand
        self._blob = None  # blob.BlobOverlay, created on first minimize
        self._blob_mode = False
        self._found_models = []  # model files found by the drive search
        self._caret_i = 0
        self._pulse_job = None  # after() job id for the START-button pulse
        self._hotkey_q: queue.Queue = queue.Queue()  # global hotkey events
        self._learn_var = None
        self._learned_inner = None

    # ---- overlay API used by run_agent ----
    def post_status(self, text: str, severity: str | None = None) -> None:
        """Queue a status line. `severity` is optional: 'error' | 'done' |
        'voice' | 'info'. When omitted the GUI infers it from the text."""
        self._status_q.put((text, severity))

    def request_stop(self) -> None:
        self.stop_event.set()
        self.post_status("STOPPED by user")

    # ---- safety-gate confirmer (called from the agent thread) ----
    def confirm(self, prompt: str) -> bool:
        """Ask the user on the GUI thread; blocks until answered (60 s cap)."""
        result = {"ok": False}
        answered = threading.Event()
        self._confirm_q.put((prompt, result, answered))
        answered.wait(timeout=60.0)
        return result["ok"]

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
        root.title("Skydive-mini")
        # remember the window position/size between runs
        geom = _read_config().get("window_geometry", "680x540+200+120")
        try:
            root.geometry(geom)
        except Exception:  # noqa: BLE001 - fall back to default size
            root.geometry("680x540")
        root.configure(bg=BG)
        root.bind("<Configure>", self._on_configure)
        try:
            root.iconbitmap(str(_icon_path()))
        except Exception:  # noqa: BLE001 - icon is best-effort
            pass

        nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True, padx=8, pady=(8, 0))
        agent_tab = tk.Frame(nb, bg=BG)
        settings_tab = tk.Frame(nb, bg=BG)
        nb.add(agent_tab, text="  Agent  ")
        nb.add(settings_tab, text="  ⚙ Settings  ")

        self._build_agent_tab(agent_tab)
        self._build_settings_tab(settings_tab)

        # minimize-to-blob: when the window is minimized, the app becomes
        # the floating blob overlay instead
        root.bind("<Unmap>", self._on_unmap)

        # global hotkeys (work even when the window is hidden/minimized)
        self._register_hotkeys()

        # status bar — visible on both tabs
        self._status = tk.Label(
            root, text="idle — press ESC twice during a task to stop it",
            bg=BG, fg=FG, font=("Consolas", 9),
            wraplength=640, justify="left")
        self._status.pack(fill="x", padx=14, pady=(4, 8))

        # wire learn mode: config -> resolver + checkbox
        actions.set_teach_hook(self._teach_hook)
        self._learn_var.set(bool(_read_config().get("learn_mode", False)))
        actions.set_learn_mode(self._learn_var.get())

        root.after(100, self._poll)
        root.mainloop()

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
        """Persist the window geometry when the user resizes/moves it."""
        if event.widget is self._root and event.widget.state() != "iconic":
            try:
                _save_config_key("window_geometry", event.widget.geometry())
            except Exception:  # noqa: BLE001 - best-effort
                pass

    @staticmethod
    def _bind_hover(btn, base=None, hover=None) -> None:
        """Lighten a flat button on hover, restore on leave. The hover
        colour is derived from the button's own base colour so a green
        START button hovers lighter-green, never zinc-grey."""
        if base is None:
            base = btn.cget("bg")
        if hover is None:
            try:
                hover = lighten(base, 0.22)
            except Exception:  # noqa: BLE001 - non-hex bg (e.g. system)
                hover = "#27272a"

        def _on_enter(_e):
            try:
                btn.configure(bg=hover)
            except Exception:  # noqa: BLE001
                pass

        def _on_leave(_e):
            try:
                btn.configure(bg=base)
            except Exception:  # noqa: BLE001
                pass

        btn.bind("<Enter>", _on_enter)
        btn.bind("<Leave>", _on_leave)

    def _pulse_btn(self) -> None:
        """Gently pulse the big button's background while a task/listening is
        active so the user can see at a glance that Skydive is live."""
        try:
            active = self._is_active()
        except Exception:  # noqa: BLE001
            active = False
        if not active or self._root is None:
            self._pulse_job = None
            return
        import math
        import time
        phase = (time.time() * 1.4) % 1.0
        t = 0.5 - 0.5 * math.cos(2 * math.pi * phase)  # 0..1..0
        base = RED if self._is_active() else GREEN
        # pulse toward a lightened version of the button's OWN colour so
        # the pulse stays on-hue instead of going muddy grey
        try:
            self._main_btn.configure(bg=mix(base, lighten(base, 0.5), t * 0.7))
        except Exception:  # noqa: BLE001
            pass
        self._pulse_job = self._root.after(110, self._pulse_btn)

    def _build_agent_tab(self, parent) -> None:
        import tkinter as tk
        import tkinter.ttk as ttk

        tk.Label(parent, text="SKYDIVE-MINI", bg=BG, fg=ACCENT,
                 font=("Consolas", 13, "bold")).pack(anchor="w", padx=14,
                                                    pady=(12, 0))
        tk.Label(parent, text="Tell the agent what to do on your computer:",
                 bg=BG, fg=MUTED,
                 font=("Consolas", 9)).pack(anchor="w", padx=14)

        self._task = tk.Text(parent, height=4, bg=INPUT, fg=FG,
                             insertbackground=FG,
                             font=("Consolas", 10), relief="flat")
        self._task.pack(fill="x", padx=14, pady=8)
        self._task.insert("1.0", "Open Notepad and type hello world")

        opts = tk.Frame(parent, bg=BG)
        opts.pack(anchor="w", padx=14)
        self._dry = tk.BooleanVar(value=False)
        tk.Checkbutton(opts, text="Dry run (show actions, don't execute)",
                       variable=self._dry, bg=BG, fg=MUTED,
                       selectcolor=INPUT, activebackground=BG,
                       activeforeground=FG,
                       font=("Consolas", 9)).pack(side="left", padx=(0, 16))
        self._speak = tk.BooleanVar(value=True)
        tk.Checkbutton(opts, text="Speak outcomes aloud (off = only the blob textbox)",
                       variable=self._speak, bg=BG, fg=MUTED,
                       selectcolor=INPUT, activebackground=BG,
                       activeforeground=FG,
                       font=("Consolas", 9)).pack(side="left")

        opts2 = tk.Frame(parent, bg=BG)
        opts2.pack(anchor="w", padx=14, pady=(6, 0))
        self._confirm = tk.BooleanVar(value=True)
        tk.Checkbutton(opts2, text="Safety gate (ask before risky actions)",
                       variable=self._confirm, bg=BG, fg=MUTED,
                       selectcolor=INPUT, activebackground=BG,
                       activeforeground=FG,
                       font=("Consolas", 9)).pack(side="left", padx=(0, 16))
        tk.Label(opts2, text="Mode:", bg=BG, fg=MUTED,
                 font=("Consolas", 9)).pack(side="left")
        self._mode = tk.StringVar(value="background")
        mode_box = ttk.Combobox(opts2, textvariable=self._mode, width=12,
                                values=("background", "drive", "guide"),
                                state="readonly", font=("Consolas", 9))
        mode_box.pack(side="left", padx=(6, 0))

        # one big toggle button: START <-> STOP
        btns = tk.Frame(parent, bg=BG)
        btns.pack(pady=12)
        self._main_btn = tk.Button(
            btns, text="▶  START", command=self._on_main_toggle,
            bg=GREEN, fg="white", font=("Consolas", 16, "bold"),
            relief="flat", width=20, cursor="hand2")
        self._main_btn.pack()
        self._bind_hover(self._main_btn)
        self._pulse_job = None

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
                 font=(FONT, 10, "bold")).pack(anchor="w", padx=10, pady=(8, 0))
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

    def _build_settings_tab(self, parent) -> None:
        import tkinter as tk
        import tkinter.ttk as ttk
        import actions

        tk.Label(parent, text="SETTINGS", bg=BG, fg=ACCENT,
                 font=(FONT, 13, "bold")).pack(anchor="w", padx=14,
                                               pady=(12, 0))

        # --- MODEL card ---
        mcard = self._card(parent, "MODEL")
        mrow = tk.Frame(mcard, bg=SURFACE)
        mrow.pack(anchor="w", fill="x")
        tk.Label(mrow, text="Model:", bg=SURFACE, fg=MUTED,
                 font=(FONT, 9)).pack(side="left")
        self._model_var = tk.StringVar(value=_read_config().get("model", ""))
        self._model_box = ttk.Combobox(mrow, textvariable=self._model_var,
                                        width=38, font=(FONT, 9))
        self._model_box.pack(side="left", padx=(6, 8))
        tk.Button(mrow, text="Search drive", command=self._on_search_models,
                  bg=BLUE, fg="white", font=(FONT, 9, "bold"),
                  relief="flat", cursor="hand2").pack(side="left", padx=(0, 6))
        tk.Button(mrow, text="Save", command=self._on_save_model,
                  bg=GREEN, fg="white", font=(FONT, 9, "bold"),
                  relief="flat", cursor="hand2").pack(side="left")

        erow = tk.Frame(mcard, bg=SURFACE)
        erow.pack(anchor="w", pady=(6, 0), fill="x")
        tk.Label(erow, text="API base:", bg=SURFACE, fg=MUTED,
                 font=(FONT, 9)).pack(side="left")
        self._base_url_var = tk.StringVar(
            value=_read_config().get("base_url", "http://localhost:1234/v1"))
        tk.Entry(erow, textvariable=self._base_url_var, width=34, bg=INPUT,
                 fg=FG, insertbackground=FG,
                 font=(FONT, 9), relief="flat",
                 highlightthickness=1, highlightbackground=SURFACE,
                 highlightcolor=ACCENT).pack(side="left", padx=(6, 8))
        tk.Label(erow, text="API key:", bg=SURFACE, fg=MUTED,
                 font=(FONT, 9)).pack(side="left")
        self._api_key_var = tk.StringVar(value=_read_config().get("api_key", ""))
        tk.Entry(erow, textvariable=self._api_key_var, width=20, bg=INPUT,
                 fg=FG, insertbackground=FG, show="*",
                 font=(FONT, 9), relief="flat",
                 highlightthickness=1, highlightbackground=SURFACE,
                 highlightcolor=ACCENT).pack(side="left", padx=(6, 0))
        tk.Label(mcard, text="local (LM Studio / ollama) or cloud (OpenAI, "
                             "OpenRouter, Anthropic…) — any OpenAI-compatible "
                             "endpoint",
                 bg=SURFACE, fg=DIM,
                 font=(FONT, 9)).pack(anchor="w", pady=(4, 0))

        # two-state caret: ▶ collapsed / ▼ open
        crow = tk.Frame(mcard, bg=SURFACE)
        crow.pack(anchor="w", pady=(6, 0))
        self._caret_btn = tk.Button(crow, text="▶", command=self._on_caret,
                                    bg=ZINC, fg="white",
                                    font=(FONT, 10, "bold"), relief="flat",
                                    width=3, cursor="hand2")
        self._caret_btn.pack(side="left")
        tk.Label(crow, text="available models (server + drive search)",
                 bg=SURFACE, fg=MUTED,
                 font=(FONT, 9)).pack(side="left", padx=(8, 0))
        self._model_list_frame = tk.Frame(mcard, bg=INPUT)
        self._model_list_inner = tk.Frame(self._model_list_frame, bg=INPUT)
        # pack the outer frame NOW so it sits in the right place in the pack
        # stack; visibility is toggled by packing/unpacking the inner frame
        self._model_list_frame.pack(anchor="w", pady=(4, 0))

        # --- VOICE card ---
        vcard = self._card(parent, "VOICE (speech-to-text)")
        vrow = tk.Frame(vcard, bg=SURFACE)
        vrow.pack(anchor="w", fill="x")
        tk.Label(vrow, text="Whisper model:", bg=SURFACE, fg=MUTED,
                 font=(FONT, 9)).pack(side="left")
        self._whisper_var = tk.StringVar(
            value=_read_config().get("whisper_model", "base"))
        ttk.Combobox(vrow, textvariable=self._whisper_var, width=12,
                     values=("tiny", "base", "small", "medium"),
                     state="readonly", font=(FONT, 9)).pack(side="left",
                                                            padx=(6, 8))
        tk.Label(vrow, text="tiny=fastest · small=most accurate",
                 bg=SURFACE, fg=DIM,
                 font=(FONT, 9)).pack(side="left")
        tk.Button(vrow, text="Save", command=self._on_save_voice,
                  bg=GREEN, fg="white", font=(FONT, 9, "bold"),
                  relief="flat", cursor="hand2").pack(side="left",
                                                      padx=(8, 0))

        # barge-in + UI sounds toggles (both persist to config.json)
        crow2 = tk.Frame(vcard, bg=SURFACE)
        crow2.pack(anchor="w", pady=(8, 0))
        self._bargein_var = tk.BooleanVar(
            value=bool(_read_config().get("barge_in", True)))
        tk.Checkbutton(
            crow2, text="Barge-in (talk over the voice — it stops and listens)",
            variable=self._bargein_var, command=self._on_bargein_toggle,
            bg=SURFACE, fg=MUTED, selectcolor=INPUT,
            activebackground=SURFACE, activeforeground=FG,
            font=(FONT, 9)).pack(side="left", padx=(0, 16))
        self._sounds_var = tk.BooleanVar(
            value=bool(_read_config().get("sounds", False)))
        tk.Checkbutton(
            crow2, text="UI sounds (chime on done, tone on error)",
            variable=self._sounds_var, command=self._on_sounds_toggle,
            bg=SURFACE, fg=MUTED, selectcolor=INPUT,
            activebackground=SURFACE, activeforeground=FG,
            font=(FONT, 9)).pack(side="left")

        # --- LEARN card ---
        lcard = self._card(parent, "LEARN (remember names)")
        self._learn_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            lcard,
            text="Remember new names (learn mode)\n"
                 "When you say an unknown name, ask what it means and\n"
                 "remember it — teaches websites AND app actions.",
            variable=self._learn_var, command=self._on_learn_toggle,
            bg=SURFACE, fg=MUTED, selectcolor=INPUT,
            activebackground=SURFACE, activeforeground=FG,
            font=(FONT, 9), justify="left").pack(anchor="w")

        row = tk.Frame(lcard, bg=SURFACE)
        row.pack(anchor="w", pady=(6, 0))
        tk.Label(row, text="Teach a name:", bg=SURFACE, fg=MUTED,
                 font=(FONT, 9)).pack(side="left")
        self._teach_name = tk.Entry(row, width=20, bg=INPUT, fg=FG,
                                    insertbackground=FG,
                                    font=(FONT, 9), relief="flat",
                                    highlightthickness=1,
                                    highlightbackground=SURFACE,
                                    highlightcolor=ACCENT)
        self._teach_name.pack(side="left", padx=(8, 4))
        self._ghost(self._teach_name, "spoken name")
        tk.Label(row, text="→", bg=SURFACE, fg=MUTED,
                 font=(FONT, 9)).pack(side="left")
        self._teach_target = tk.Entry(row, width=30, bg=INPUT,
                                      fg=FG,
                                      insertbackground=FG,
                                      font=(FONT, 9), relief="flat",
                                      highlightthickness=1,
                                      highlightbackground=SURFACE,
                                      highlightcolor=ACCENT)
        self._teach_target.pack(side="left", padx=(4, 8))
        self._ghost(self._teach_target, "app name, website or path")
        tk.Button(row, text="Add", command=self._on_teach_add, bg=BLUE,
                  fg="white", font=(FONT, 9, "bold"), relief="flat",
                  cursor="hand2").pack(side="left")

        # --- learned list (scrollable) ---
        tk.Label(lcard, text="Taught names:", bg=SURFACE, fg=MUTED,
                 font=(FONT, 9)).pack(anchor="w", pady=(8, 0))
        list_frame = tk.Frame(lcard, bg=INPUT)
        list_frame.pack(fill="both", expand=True, pady=(4, 0))
        canvas = tk.Canvas(list_frame, bg=INPUT, highlightthickness=0)
        scrollbar = tk.Scrollbar(list_frame, orient="vertical",
                                 command=canvas.yview)
        self._learned_inner = tk.Frame(canvas, bg=INPUT)
        self._learned_inner.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self._learned_inner, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        canvas.bind("<Enter>", lambda e: canvas.bind_all(
            "<MouseWheel>",
            lambda e: canvas.yview_scroll(int(-e.delta / 120), "units")))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))

        self._refresh_learned_list()

        tk.Label(parent, text=f"saved in: {actions._learned_path()}",
                 bg=BG, fg=DIM,
                 font=(FONT, 9)).pack(anchor="w", padx=14, pady=(4, 8))

    # ---- model settings actions ----
    def _on_caret(self) -> None:
        """Two-state toggle: ▶ collapsed, ▼ open."""
        is_open = self._model_list_inner.winfo_ismapped()
        if is_open:
            self._model_list_inner.pack_forget()
            self._caret_btn.config(text="▶")
        else:
            self._populate_model_list()
            self._model_list_inner.pack(anchor="w", pady=4)
            self._caret_btn.config(text="▼")

    def _on_search_models(self) -> None:
        self.post_status("🔍 searching the drive for model files...")
        threading.Thread(target=self._search_models_worker, daemon=True).start()

    def _search_models_worker(self) -> None:
        import os
        import time
        exts = (".gguf", ".ggml", ".safetensors")
        skip = {"windows", "$recycle.bin", "system volume information",
                "windowsapps", "node_modules"}
        found = []
        t0 = time.time()
        try:
            for root_dir, dirs, files in os.walk("C:\\", topdown=True):
                if time.time() - t0 > 60 or len(found) >= 300:
                    break
                dirs[:] = [d for d in dirs
                           if d.lower() not in skip and not d.startswith(".")]
                for f in files:
                    if f.lower().endswith(exts):
                        found.append(os.path.join(root_dir, f))
                        if len(found) >= 300:
                            break
        except Exception:  # noqa: BLE001
            pass
        self._found_models = found
        self.post_status(f"🔍 found {len(found)} model file(s) on the drive")
        if self._root is not None:
            self._root.after(0, self._refresh_model_list_if_open)

    def _refresh_model_list_if_open(self) -> None:
        if self._model_list_inner.winfo_ismapped():
            self._populate_model_list()

    def _populate_model_list(self) -> None:
        import tkinter as tk
        from pathlib import Path
        inner = self._model_list_inner
        for child in inner.winfo_children():
            child.destroy()
        rows = []
        # models the local server currently knows about
        try:
            from vision import VisionClient
            vc = VisionClient(self._base_url_var.get().strip(), "",
                              self._api_key_var.get().strip())
            for m in vc.list_models():
                rows.append((f"server  {m}", m))
        except Exception:  # noqa: BLE001
            pass
        # model files found on the drive
        for path in self._found_models:
            name = Path(path).name
            try:
                mb = Path(path).stat().st_size / 1e6
                rows.append((f"drive  {name}  ({mb:,.0f} MB)", path))
            except Exception:  # noqa: BLE001
                rows.append((f"drive  {name}", path))
        if not rows:
            tk.Label(inner, text="(no models yet — press 🔍 Search drive)",
                     bg=INPUT, fg=DIM,
                     font=("Consolas", 9)).pack(anchor="w", padx=8, pady=4)
            return
        for label, value in rows:
            row = tk.Frame(inner, bg=INPUT)
            row.pack(fill="x", padx=8, pady=1)
            tk.Label(row, text=label, bg=INPUT, fg=FG,
                     font=("Consolas", 9), anchor="w").pack(side="left",
                     fill="x", expand=True)
            tk.Button(row, text="use", command=lambda v=value: self._use_model(v),
                      bg=BLUE, fg="white", font=(FONT, 9),
                      relief="flat", cursor="hand2").pack(side="right")

    def _use_model(self, value: str) -> None:
        self._model_var.set(value)
        _save_config_key("model", value.strip())
        self.post_status(f"✅ model set to: {value} (saved — used on next task)")

    def _on_save_model(self) -> None:
        _save_config_key("model", self._model_var.get().strip())
        _save_config_key("base_url", self._base_url_var.get().strip())
        _save_config_key("api_key", self._api_key_var.get().strip())
        self.post_status(f"💾 model settings saved: "
                         f"{self._model_var.get().strip()}")

    def _on_save_voice(self) -> None:
        _save_config_key("whisper_model", self._whisper_var.get().strip())
        self.post_status(f"💾 voice settings saved: whisper="
                         f"{self._whisper_var.get().strip()} "
                         f"(takes effect on next task)")

    # ---- settings actions ----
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
            self.post_status("fill in both a name and a target")
            return
        actions.add_learned_alias(name, target)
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
                     fg=DIM, font=("Consolas", 9)).pack(anchor="w",
                                                             padx=8, pady=4)
            return
        for name, target in sorted(learned.items()):
            row = tk.Frame(inner, bg=INPUT)
            row.pack(fill="x", padx=8, pady=1)
            tk.Label(row, text=f"{name} → {target}", bg=INPUT,
                     fg=FG, font=("Consolas", 9),
                     anchor="w").pack(side="left", fill="x", expand=True)
            tk.Button(row, text="remove", command=lambda n=name: self._on_learn_remove(n),
                      bg=RED, fg="white", font=(FONT, 9),
                      relief="flat", cursor="hand2").pack(side="right")

    # ---- big START/STOP toggle ----
    def _is_active(self) -> bool:
        return bool(self._listener is not None and self._listener.running) \
            or self._agent_running

    def _update_main_btn(self) -> None:
        if self._main_btn is None:
            return
        if self._is_active():
            self._main_btn.config(text="■  STOP", bg=RED)
            if self._pulse_job is None:
                self._pulse_btn()  # start the gentle pulse while active
        else:
            self._main_btn.config(text="▶  START", bg=GREEN)
            if self._pulse_job is not None:
                try:
                    self._root.after_cancel(self._pulse_job)
                except Exception:  # noqa: BLE001
                    pass
                self._pulse_job = None

    def _on_main_toggle(self) -> None:
        """Big button: START begins continuous listening (speak to run tasks);
        STOP ends listening and halts any running agent."""
        import voice
        if self._is_active():
            self.request_stop()
            if self._listener is not None and self._listener.running:
                self._listener.stop()
            self._update_main_btn()
            self.post_status("stopped")
        else:
            if self._listener is None:
                self._listener = voice.ContinuousListener(self._on_voice)
            try:
                self._listener.start()
            except Exception as e:  # noqa: BLE001
                self.post_status(f"voice input failed: {e}")
                return
            self._update_main_btn()
            self.post_status("🎧 listening — speak anytime; click the blob to restore")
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
        self._blob.show()
        self._root.withdraw()
        self.post_status("🎧 listening — click the blob to restore the window")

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
            self.post_status("enter a task first")
            return
        self.stop_event.clear()
        self._agent_running = True
        args = self._build_args(task, self._dry.get(),
                                mode=self._mode.get(),
                                confirmations=self._confirm.get())
        args.speak = False  # GUI speaks outcomes via its own poller
        args.confirmer = self.confirm
        args.voice_queue = self._voice_queue  # mid-task voice instructions
        threading.Thread(target=self._agent_main, args=(args,),
                         daemon=True).start()
        self.post_status("starting...")

    def _on_voice(self, text: str) -> None:
        """Called from the continuous-listener thread with each utterance."""
        if self._agent_running:
            self._voice_queue.put(text)  # mid-task guidance for the model
        else:
            # idle: a new utterance starts a new task automatically
            self._task.delete("1.0", "end")
            self._task.insert("1.0", text)
            self._auto_start = True

    def _agent_main(self, args) -> None:
        import agent
        try:
            agent.run_agent(args, self)
        except Exception as e:  # noqa: BLE001
            agent.log_crash(e, context="agent loop")
            self.post_status(f"agent crashed: {e} "
                             "(details in %APPDATA%/skydive-mini/crash.log)")
        finally:
            self._agent_running = False
            self._update_main_btn()

    def _poll(self) -> None:
        if self._auto_start:
            self._auto_start = False
            self._on_start()  # voice input finished -> run the task
        try:
            while True:
                text, severity = self._status_q.get_nowait()
                self._status.config(text=text[:200],
                                    fg=_status_color(text, severity))
                if self._blob is not None:
                    self._blob.set_text(text)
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


def _status_color(text: str, severity: str | None = None) -> str:
    """Pick a status-bar text colour so the user can scan the log at a
    glance. An explicit `severity` always wins; otherwise infer it from
    the text (word-boundary match, not just prefix, so 'STOPPED by user'
    and 'model error: ...' are caught reliably)."""
    if severity == "error":
        return RED_TEXT
    if severity == "done":
        return GREEN_TEXT
    if severity == "voice":
        return ACCENT
    if severity == "info":
        return AMBER_TEXT
    t = text.lower()
    if re.search(r"\b(fail|error|crashed|stopped)\b", t):
        return RED_TEXT
    if t.startswith("done"):
        return GREEN_TEXT
    if "listening" in t or t.startswith("you said"):
        return ACCENT
    if t.startswith(("starting", "searching", "found", "learned",
                     "saved", "model set")):
        return AMBER_TEXT
    return FG