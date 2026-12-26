"""First-run setup wizard for Skydive-mini.

A real wizard, not a settings form:

  1. Welcome        — branding + what the wizard will do
  2. Detect          — live background scan of the machine: microphone
                       devices, TTS voices, GGUF models on disk, LM Studio
                       server reachability, internet, RAM
  3. Your choices    — pre-filled from the scan, each row badged
                       "★ recommended" where detection had an opinion
  4. Validate        — mic test, voice test, model ping in one place
  5. Done            — summary + "Launch Skydive"

Shown automatically on first launch (no `setup_done` key in config.json)
and re-runnable from Settings.

The pure logic — `needs_setup`, `apply_selections`, `detect_environment`,
`recommend`, `best_gguf_model` — is importable headless so the self-test
can verify it without tkinter or a microphone.
"""

import threading

from theme import (BG, SURFACE, INPUT, FG, MUTED, DIM, ZINC, ACCENT,
                   GREEN, RED, BLUE, BORDER, HOVER, ON_COLOR, UI_FONT,
                   GREEN_TEXT, RED_TEXT, AMBER_TEXT)

# (display name, whisper language code; "" = auto-detect)
LANGUAGES = [
    ("Auto-detect", ""), ("English", "en"), ("Norsk", "no"),
    ("Svenska", "sv"), ("Dansk", "da"), ("Suomi", "fi"),
    ("Deutsch", "de"), ("Nederlands", "nl"), ("Français", "fr"),
    ("Español", "es"), ("Português", "pt"), ("Italiano", "it"),
    ("Polski", "pl"), ("Čeština", "cs"), ("Русский", "ru"),
    ("Türkçe", "tr"), ("العربية", "ar"), ("עברית", "he"),
    ("हिन्दी", "hi"), ("中文", "zh"), ("日本語", "ja"),
    ("한국어", "ko"), ("Indonesia", "id"),
]

# (size, hint shown next to the radio button)
WHISPER_SIZES = [
    ("tiny", "fastest, least accurate (~39 MB)"),
    ("base", "balanced — good default (~74 MB)"),
    ("small", "more accurate, slower (~244 MB)"),
    ("medium", "most accurate, slowest (~769 MB)"),
]


def needs_setup(cfg: dict) -> bool:
    """True while the user has never completed (or skipped) the wizard."""
    return not bool(cfg.get("setup_done"))


def apply_selections(cfg: dict, sel: dict) -> dict:
    """Merge wizard selections into a config dict (pure — returns a new
    dict, leaves `cfg` untouched). `None` values are skipped so an
    untouched step never clobbers an existing setting."""
    out = dict(cfg)
    for key, value in sel.items():
        if value is not None:
            out[key] = value
    out["setup_done"] = True
    return out


# ---------------------------------------------------------------------------
# environment detection (pure-ish: each probe is guarded, results are data)
# ---------------------------------------------------------------------------

def total_ram_gb() -> float:
    """Total physical RAM in GB via the Win32 API; 0.0 if unavailable."""
    try:
        import ctypes

        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return stat.ullTotalPhys / (1024 ** 3)
    except Exception:  # noqa: BLE001 - non-Windows or blocked
        pass
    return 0.0


def _probe_mic() -> int:
    """Number of audio input devices."""
    import sounddevice as sd
    return len(sd.query_devices(kind="input"))


def _probe_tts() -> int:
    """Number of installed Windows SAPI voices."""
    import pyttsx3
    engine = pyttsx3.init()
    try:
        return len(engine.getProperty("voices") or [])
    finally:
        try:
            engine.stop()
        except Exception:  # noqa: BLE001
            pass


def _probe_gguf() -> list:
    """Model ids of GGUF files found under the LM Studio models dir."""
    import localmodel
    client = localmodel.LocalModelClient(model="")
    return client.list_models()


def _probe_server(base_url: str) -> bool:
    """True if an OpenAI-compatible server answers at base_url."""
    import json
    import urllib.request
    url = base_url.rstrip("/") + "/models"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=2.5) as resp:
        json.loads(resp.read(65536).decode("utf-8", "replace"))
    return True


def _probe_internet() -> bool:
    import urllib.request
    req = urllib.request.Request("https://github.com", method="HEAD")
    with urllib.request.urlopen(req, timeout=3) as resp:
        return resp.status < 500


def detect_environment(probes: dict | None = None) -> dict:
    """Run every detection probe, each guarded. Returns a plain dict:

        {"mic": int|None, "tts_voices": int|None, "gguf_models": list|None,
         "lmstudio": bool|None, "internet": bool|None, "ram_gb": float}

    `None` means "probe failed / not applicable". Pass `probes` (a dict of
    callables keyed by probe name) to override any probe — used by the
    self-test and by future headless runs.
    """
    defaults = {
        "mic": _probe_mic,
        "tts": _probe_tts,
        "gguf": _probe_gguf,
        "lmstudio": lambda: _probe_server("http://localhost:1234/v1"),
        "internet": _probe_internet,
    }
    if probes:
        defaults.update(probes)
    out = {"mic": None, "tts_voices": None, "gguf_models": None,
           "lmstudio": None, "internet": None, "ram_gb": 0.0}
    try:
        out["ram_gb"] = total_ram_gb()
    except Exception:  # noqa: BLE001
        pass
    key_map = {"mic": "mic", "tts": "tts_voices", "gguf": "gguf_models",
               "lmstudio": "lmstudio", "internet": "internet"}
    for name, fn in defaults.items():
        try:
            out[key_map[name]] = fn()
        except Exception:  # noqa: BLE001 - probe failure is data, not fatal
            pass
    return out


def best_gguf_model(names: list) -> str:
    """Pick the best model id to run directly: vision-capable models first
    (Skydive is a screen agent), then the longest name (bigger models tend
    to have longer, more specific ids). Empty list -> ""."""
    if not names:
        return ""
    def score(name: str):
        low = name.lower()
        return (0 if "vl" in low else 1, -len(low))
    return sorted(names, key=score)[0]


def recommend(cfg: dict, detected: dict) -> dict:
    """Map detection results onto recommended settings (pure).

    Returns a dict of config keys the wizard should pre-select. Keys the
    user already configured explicitly are preserved; everything else gets
    the detected recommendation.
    """
    detected = detected or {}
    cfg = cfg or {}
    gguf = detected.get("gguf_models") or []
    ram = float(detected.get("ram_gb") or 0.0)

    # whisper size from RAM: bigger models need more memory
    if ram >= 16:
        whisper = "small"
    elif ram >= 8:
        whisper = "base"
    else:
        whisper = "tiny"

    # inference: direct if we found loadable GGUF files, else HTTP
    if gguf:
        inference, model = "direct", best_gguf_model(gguf)
    else:
        inference, model = "http", ""

    out = {
        "language": str(cfg.get("language") or ""),
        "whisper_model": str(cfg.get("whisper_model") or whisper),
        "stt": str(cfg.get("stt") or "whisper"),
        "inference": str(cfg.get("inference") or inference),
        "model": str(cfg.get("model") or model),
        "base_url": str(cfg.get("base_url") or "http://localhost:1234/v1"),
        "speak_outcome": bool(cfg.get("speak_outcome", True)),
        "confirmations": bool(cfg.get("confirmations", True)),
        "learn_mode": bool(cfg.get("learn_mode", True)),
        "barge_in": bool(cfg.get("barge_in", True)),
        "adaptive_wait": bool(cfg.get("adaptive_wait", True)),
        "sounds": bool(cfg.get("sounds", True)),
    }
    return out


class SetupWizard:
    """Modal dark-themed setup wizard. All tkinter imports are local so the
    module stays importable headless (the self-test imports it)."""

    def __init__(self, parent, on_done=None):
        import tkinter as tk
        from gui import _read_config
        self._tk = tk
        self._on_done = on_done
        self._cfg = _read_config()
        self._detected: dict = {}
        self._scan_done = threading.Event()

        self._root = tk.Toplevel(parent)
        root = self._root
        root.title("Skydive-mini — Setup")
        root.configure(bg=BG)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self._skip)
        try:
            from gui import _icon_path
            root.iconbitmap(str(_icon_path()))
        except Exception:  # noqa: BLE001 - icon is best-effort
            pass

        # centre on the parent window
        root.update_idletasks()
        w, h = 600, 540
        try:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            x, y = px + (pw - w) // 2, py + (ph - h) // 2
        except Exception:  # noqa: BLE001
            x = y = None
        root.geometry(f"{w}x{h}+{max(0, x) if x else 200}+"
                      f"{max(0, y) if y else 150}")

        self._step_label = tk.Label(root, bg=BG, fg=MUTED,
                                    font=(UI_FONT, 9), anchor="e")
        self._step_label.pack(fill="x", padx=18, pady=(12, 0))

        self._body = tk.Frame(root, bg=BG)
        self._body.pack(fill="both", expand=True, padx=18, pady=(6, 0))

        footer = tk.Frame(root, bg=BG)
        footer.pack(fill="x", padx=18, pady=14)
        tk.Button(footer, text="Skip", command=self._skip, bg=ZINC,
                  fg=ON_COLOR, font=(UI_FONT, 10), relief="flat",
                  cursor="hand2").pack(side="left")
        self._back_btn = tk.Button(footer, text="← Back", command=self._back,
                                   bg=ZINC, fg=ON_COLOR, font=(UI_FONT, 10),
                                   relief="flat", cursor="hand2")
        self._back_btn.pack(side="right", padx=(8, 0))
        self._next_btn = tk.Button(footer, text="Next →", command=self._next,
                                   bg=BLUE, fg=ON_COLOR,
                                   font=(UI_FONT, 10, "bold"), relief="flat",
                                   cursor="hand2")
        self._next_btn.pack(side="right")

        # variables (seeded from the current config so re-running the wizard
        # shows what is already set)
        self._lang = tk.StringVar(value=str(self._cfg.get("language") or ""))
        self._whisper = tk.StringVar(
            value=str(self._cfg.get("whisper_model") or "base"))
        self._stt = tk.StringVar(value=str(self._cfg.get("stt") or "whisper"))
        self._speak_outcome = tk.BooleanVar(
            value=bool(self._cfg.get("speak_outcome", True)))
        self._inference = tk.StringVar(
            value=str(self._cfg.get("inference") or "http").lower())
        self._model = tk.StringVar(value=str(self._cfg.get("model") or ""))
        self._base_url = tk.StringVar(
            value=str(self._cfg.get("base_url")
                    or "http://localhost:1234/v1"))
        self._confirm = tk.BooleanVar(
            value=bool(self._cfg.get("confirmations", True)))
        self._learn = tk.BooleanVar(value=bool(self._cfg.get("learn_mode")))
        self._bargein = tk.BooleanVar(value=bool(self._cfg.get("barge_in", True)))
        self._adaptive = tk.BooleanVar(
            value=bool(self._cfg.get("adaptive_wait", True)))
        self._sounds = tk.BooleanVar(value=bool(self._cfg.get("sounds")))

        self._steps = [
            ("Welcome", self._build_welcome),
            ("Detecting your system", self._build_detect),
            ("Your choices", self._build_choices),
            ("Validate", self._build_validate),
            ("Ready", self._build_ready),
        ]
        self._frames = []
        for _title, builder in self._steps:
            frame = tk.Frame(self._body, bg=BG)
            builder(frame)
            self._frames.append(frame)
        self._show_step(0)
        try:
            root.grab_set()
        except Exception:  # noqa: BLE001 - grab is best-effort
            pass
        root.bind("<Return>", lambda e: self._next())
        root.bind("<Escape>", lambda e: self._skip())

    # ---------------- step 1: welcome ----------------

    @staticmethod
    def _feather_path():
        """Locate the feather PNG in source or frozen (PyInstaller) mode."""
        import sys
        from pathlib import Path
        candidates = []
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "assets" / "skydive-swift.png")
        candidates.append(Path(__file__).parent / "assets" /
                          "skydive-swift.png")
        for p in candidates:
            if p.exists():
                return p
        raise FileNotFoundError("assets/skydive-swift.png")

    def _build_welcome(self, frame):
        tk = self._tk
        holder = tk.Frame(frame, bg=BG)
        holder.pack(fill="both", expand=True)
        try:
            from PIL import Image, ImageTk
            img = Image.open(self._feather_path()).convert("RGBA")
            img.thumbnail((110, 110))
            self._feather_img = ImageTk.PhotoImage(img)
            tk.Label(holder, image=self._feather_img, bg=BG).pack(pady=(18, 6))
        except Exception:  # noqa: BLE001 - branding is best-effort
            tk.Label(holder, text="🪂", bg=BG, fg=ACCENT,
                     font=(UI_FONT, 40)).pack(pady=(18, 6))
        tk.Label(holder, text="Welcome to Skydive-mini", bg=BG, fg=FG,
                 font=(UI_FONT, 17, "bold")).pack()
        tk.Label(holder,
                 text="A voice-controlled desktop assistant that runs fully\n"
                      "on your own machine — no cloud required.\n\n"
                      "This wizard will scan your system, suggest the best\n"
                      "settings for your hardware, and check that everything\n"
                      "works before you dive in.",
                 bg=BG, fg=MUTED, font=(UI_FONT, 11),
                 justify="center").pack(pady=(10, 0))

    # ---------------- step 2: detection ----------------

    def _build_detect(self, frame):
        tk = self._tk
        tk.Label(frame, text="Scanning your system…", bg=BG, fg=FG,
                 font=(UI_FONT, 13, "bold")).pack(anchor="w", pady=(6, 2))
        tk.Label(frame, text="This decides what Skydive can do offline and\n"
                 "which settings to recommend. Nothing is uploaded.",
                 bg=BG, fg=MUTED, font=(UI_FONT, 10),
                 justify="left").pack(anchor="w")
        rows = tk.Frame(frame, bg=SURFACE, padx=14, pady=10)
        rows.pack(fill="x", pady=(14, 0))
        self._detect_rows: dict = {}
        for key, label in (("mic", "🎤  Microphones"),
                           ("tts_voices", "🔊  Voice output (TTS)"),
                           ("gguf_models", "🧠  Local GGUF models on disk"),
                           ("lmstudio", "🖥️  LM Studio server"),
                           ("internet", "🌐  Internet")):
            row = tk.Frame(rows, bg=SURFACE)
            row.pack(fill="x", pady=2)
            glyph = tk.Label(row, text="⏳", bg=SURFACE, fg=MUTED,
                             font=(UI_FONT, 11), width=3, anchor="w")
            glyph.pack(side="left")
            name = tk.Label(row, text=label, bg=SURFACE, fg=FG,
                            font=(UI_FONT, 11), width=28, anchor="w")
            name.pack(side="left")
            detail = tk.Label(row, text="", bg=SURFACE, fg=DIM,
                              font=(UI_FONT, 10), anchor="w")
            detail.pack(side="left", fill="x", expand=True)
            self._detect_rows[key] = (glyph, detail)
        self._detect_note = tk.Label(frame, text="", bg=BG, fg=MUTED,
                                      font=(UI_FONT, 10), justify="left")
        self._detect_note.pack(anchor="w", pady=(12, 0))
        threading.Thread(target=self._scan_worker, daemon=True).start()

    def _scan_worker(self):
        # wrap each default probe so its result streams into the UI as it
        # finishes, instead of everything landing at once
        import wizard
        wrapped = {}
        for name in ("mic", "tts", "gguf"):
            fn = wizard.__dict__[f"_probe_{name}"]
            wrapped[name] = self._stream(name, fn)
        wrapped["lmstudio"] = self._stream(
            "lmstudio", lambda: wizard._probe_server("http://localhost:1234/v1"))
        wrapped["internet"] = self._stream("internet", wizard._probe_internet)
        try:
            result = wizard.detect_environment(probes=wrapped)
        except Exception as exc:  # noqa: BLE001
            result = {"mic": None, "tts_voices": None, "gguf_models": None,
                      "lmstudio": None, "internet": None, "ram_gb": 0.0}
            self._detect_note_after(f"Scan error: {exc}", RED_TEXT)
        self._detected = result
        self._scan_done.set()
        try:
            self._root.after(0, self._on_scan_done)
        except Exception:  # noqa: BLE001 - window closed mid-scan
            pass

    def _stream(self, key, fn):
        """Wrap a probe so its result updates the checklist row live."""
        def wrapped():
            try:
                value = fn()
            except Exception:  # noqa: BLE001
                value = None
            try:
                self._root.after(0, lambda: self._update_row(key, value))
            except Exception:  # noqa: BLE001 - window closed mid-scan
                pass
            return value
        return wrapped

    def _detect_note_after(self, text, color):
        try:
            self._root.after(0, lambda: self._detect_note.config(
                text=text, fg=color))
        except Exception:  # noqa: BLE001
            pass

    def _update_row(self, key, value):
        """Render one detection result into its checklist row."""
        rows = self._detect_rows
        if key not in rows:
            return
        glyph, det = rows[key]
        if key == "mic":
            ok = bool(value)
            detail = (f"{value} input device{'s' if value != 1 else ''}"
                      if ok else "none found — speech input won't work")
        elif key == "tts_voices":
            ok = bool(value)
            detail = (f"{value} voice{'s' if value != 1 else ''} installed"
                      if ok else "none found — Skydive will be silent")
        elif key == "gguf_models":
            ok = bool(value)
            detail = (", ".join(value[:4]) + ("…" if len(value) > 4 else "")
                      if ok else "none on disk — direct mode unavailable")
        elif key == "lmstudio":
            ok = value is True
            detail = ("reachable at localhost:1234" if ok else "not running")
        else:  # internet
            ok = value is True
            detail = "online" if ok else "offline — everything stays local"
        glyph.config(text="✓" if ok else "✗",
                     fg=GREEN_TEXT if ok else RED_TEXT)
        det.config(text=detail, fg=MUTED if ok else RED_TEXT)

    def _on_scan_done(self):
        d = self._detected
        ram = float(d.get("ram_gb") or 0.0)
        gguf = d.get("gguf_models") or []
        lm = d.get("lmstudio")
        note = (f"RAM: {ram:.0f} GB" if ram else "")
        if gguf:
            note += ("  ·  GGUF models found — recommending direct mode "
                     "(no server needed)")
        elif lm:
            note += "  ·  server found — recommending HTTP mode"
        else:
            note += "  ·  no local model found — you may want to download one"
        self._detect_note.config(text=note, fg=MUTED)
        # pre-fill the choices step from the scan
        self._apply_recommendations()
        self._next_btn.config(state="normal")

    # ---------------- step 3: guided choices ----------------

    def _build_choices(self, frame):
        tk = self._tk
        self._badges: dict = {}

        def badge(key):
            lbl = tk.Label(frame, text="★ recommended", bg=BG, fg=AMBER_TEXT,
                           font=(UI_FONT, 8, "bold"))
            self._badges[key] = lbl
            return lbl

        # language
        head = tk.Frame(frame, bg=BG)
        head.pack(anchor="w", fill="x", pady=(4, 0))
        tk.Label(head, text="Spoken language", bg=BG, fg=FG,
                 font=(UI_FONT, 12, "bold")).pack(side="left")
        badge("language").pack(side="left", padx=(8, 0))
        tk.Label(frame, text="Auto-detect works well; pinning a language is "
                 "usually more accurate.", bg=BG, fg=MUTED,
                 font=(UI_FONT, 9)).pack(anchor="w")
        import tkinter.ttk as ttk
        box = ttk.Combobox(frame, width=28,
                           values=[name for name, _ in LANGUAGES],
                           state="readonly", font=(UI_FONT, 11))
        box.pack(anchor="w", pady=(4, 0))
        box.current(self._language_index())
        box.bind("<<ComboboxSelected>>", self._on_language_pick)
        self._lang_box = box

        # whisper size
        head = tk.Frame(frame, bg=BG)
        head.pack(anchor="w", fill="x", pady=(10, 0))
        tk.Label(head, text="Whisper model (speech recognition)", bg=BG,
                 fg=FG, font=(UI_FONT, 12, "bold")).pack(side="left")
        badge("whisper").pack(side="left", padx=(8, 0))
        for size, hint in WHISPER_SIZES:
            tk.Radiobutton(frame, text=f"{size}  —  {hint}", value=size,
                           variable=self._whisper, bg=BG, fg=FG,
                           selectcolor=INPUT, activebackground=BG,
                           activeforeground=FG, font=(UI_FONT, 10)
                           ).pack(anchor="w", padx=(8, 0))

        # model / inference
        head = tk.Frame(frame, bg=BG)
        head.pack(anchor="w", fill="x", pady=(10, 0))
        tk.Label(head, text="Which model drives the agent?", bg=BG, fg=FG,
                 font=(UI_FONT, 12, "bold")).pack(side="left")
        badge("model").pack(side="left", padx=(8, 0))
        row = tk.Frame(frame, bg=BG)
        row.pack(anchor="w", pady=(4, 0))
        for text, val in (("Directly (in-process, offline)", "direct"),
                          ("Via server (HTTP)", "http")):
            tk.Radiobutton(row, text=text, value=val, variable=self._inference,
                           bg=BG, fg=FG, selectcolor=INPUT,
                           activebackground=BG, activeforeground=FG,
                           font=(UI_FONT, 10)).pack(side="left", padx=(8, 0))

        def entry_row(label, var, width=34):
            row = tk.Frame(frame, bg=BG)
            row.pack(anchor="w", fill="x", pady=(6, 0))
            tk.Label(row, text=label, bg=BG, fg=MUTED,
                     font=(UI_FONT, 10)).pack(side="left")
            ent = tk.Entry(row, textvariable=var, width=width, bg=INPUT,
                           fg=FG, insertbackground=FG, relief="flat",
                           highlightthickness=1, highlightbackground=BORDER,
                           highlightcolor=ACCENT, font=(UI_FONT, 10))
            ent.pack(side="left", fill="x", expand=True, padx=(8, 0))
            return ent

        entry_row("Model id:", self._model)
        entry_row("API base (HTTP):", self._base_url)

        # safety toggles
        head = tk.Frame(frame, bg=BG)
        head.pack(anchor="w", fill="x", pady=(10, 0))
        tk.Label(head, text="Safety & behaviour", bg=BG, fg=FG,
                 font=(UI_FONT, 12, "bold")).pack(side="left")
        options = [
            ("Ask before risky actions", self._confirm),
            ("Learn mode — teach new names & websites", self._learn),
            ("Barge-in (talk over the agent)", self._bargein),
            ("Wait for screen to settle (more reliable)", self._adaptive),
            ("Status sounds", self._sounds),
            ("Speak outcomes aloud", self._speak_outcome),
        ]
        grid = tk.Frame(frame, bg=BG)
        grid.pack(anchor="w", pady=(4, 0))
        for i, (text, var) in enumerate(options):
            tk.Checkbutton(grid, text=text, variable=var, bg=BG, fg=FG,
                           selectcolor=INPUT, activebackground=BG,
                           activeforeground=FG, font=(UI_FONT, 10)
                           ).grid(row=i // 2, column=i % 2, sticky="w",
                                  padx=(8, 24))

    def _apply_recommendations(self):
        """Pre-fill the choices step from the detection results."""
        rec = recommend(self._cfg, self._detected)
        self._lang.set(rec["language"])
        self._whisper.set(rec["whisper_model"])
        self._stt.set(rec["stt"])
        self._inference.set(rec["inference"])
        self._model.set(rec["model"])
        self._base_url.set(rec["base_url"])
        self._confirm.set(rec["confirmations"])
        self._learn.set(rec["learn_mode"])
        self._bargein.set(rec["barge_in"])
        self._adaptive.set(rec["adaptive_wait"])
        self._sounds.set(rec["sounds"])
        self._speak_outcome.set(rec["speak_outcome"])
        try:
            self._lang_box.current(self._language_index())
        except Exception:  # noqa: BLE001
            pass
        # badge the rows detection had an opinion on
        gguf = self._detected.get("gguf_models") or []
        ram = float(self._detected.get("ram_gb") or 0.0)
        shown = {"language": False,
                 "whisper": ram > 0,
                 "model": bool(gguf) or self._detected.get("lmstudio")}
        for key, lbl in self._badges.items():
            lbl.config(text="★ recommended" if shown.get(key) else "")

    # ---------------- step 4: validation ----------------

    def _build_validate(self, frame):
        tk = self._tk
        tk.Label(frame, text="Check it works", bg=BG, fg=FG,
                 font=(UI_FONT, 13, "bold")).pack(anchor="w", pady=(6, 2))
        tk.Label(frame, text="Run each test below. All optional — you can\n"
                 "fix things later in Settings.", bg=BG, fg=MUTED,
                 font=(UI_FONT, 10), justify="left").pack(anchor="w")
        grid = tk.Frame(frame, bg=SURFACE, padx=14, pady=12)
        grid.pack(fill="x", pady=(14, 0))
        self._val_status: dict = {}
        for key, label, cmd in (
                ("mic", "🎤  Microphone — record 5 seconds", self._mic_test),
                ("tts", "🔊  Voice output — say a test phrase", self._tts_test),
                ("model", "🧠  Model — load & ask it one question",
                 self._model_test)):
            row = tk.Frame(grid, bg=SURFACE)
            row.pack(fill="x", pady=3)
            tk.Button(row, text=label, command=cmd, bg=BLUE, fg=ON_COLOR,
                      font=(UI_FONT, 10, "bold"), relief="flat",
                      cursor="hand2").pack(side="left")
            status = tk.Label(row, text="not run", bg=SURFACE, fg=DIM,
                              font=(UI_FONT, 10), anchor="w")
            status.pack(side="left", padx=(12, 0), fill="x", expand=True)
            self._val_status[key] = status
        self._val_note = tk.Label(frame, text="", bg=BG, fg=MUTED,
                                   font=(UI_FONT, 9), justify="left")
        self._val_note.pack(anchor="w", pady=(10, 0))

    def _set_val(self, key, text, color):
        try:
            self._root.after(0, lambda: self._val_status[key].config(
                text=text, fg=color))
        except Exception:  # noqa: BLE001 - window closed mid-test
            pass

    def _mic_test(self):
        self._set_val("mic", "🎤 listening… speak for a few seconds",
                      AMBER_TEXT)
        threading.Thread(target=self._mic_test_worker, daemon=True).start()

    def _mic_test_worker(self):
        try:
            import numpy as np
            import voice
            audio = voice._record(5.0, 1.0, 300, 16000)
            peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
            rms = (float(np.sqrt(np.mean(audio.astype(np.float32) ** 2)))
                   if len(audio) else 0.0)
            if peak >= 500:
                self._set_val("mic",
                              f"✓ works — peak {peak:.0f}, RMS {rms:.0f}",
                              GREEN_TEXT)
            else:
                self._set_val("mic", "✗ only silence — check your default mic",
                              RED_TEXT)
        except Exception as exc:  # noqa: BLE001
            self._set_val("mic", f"✗ failed: {exc}", RED_TEXT)

    def _tts_test(self):
        self._set_val("tts", "speaking…", AMBER_TEXT)
        def say():
            try:
                import voice
                voice.speak("Hello, this is Skydive mini. Voice output works.")
                self._set_val("tts", "✓ spoke the test phrase", GREEN_TEXT)
            except Exception as exc:  # noqa: BLE001
                self._set_val("tts", f"✗ failed: {exc}", RED_TEXT)
        threading.Thread(target=say, daemon=True).start()

    def _model_test(self):
        self._set_val("model", "loading model… (first time can take a while)",
                      AMBER_TEXT)
        threading.Thread(target=self._model_test_worker, daemon=True).start()

    def _model_test_worker(self):
        try:
            from types import SimpleNamespace
            from PIL import Image
            import agent
            args = SimpleNamespace(
                model=self._model.get().strip() or None,
                inference=self._inference.get(),
                base_url=self._base_url.get().strip(),
                api_key="", max_image_width=640, gguf=None,
                n_gpu_layers=None, n_ctx=None, main_gpu=None)
            client = agent.make_client(args)
            img = Image.new("RGB", (64, 64), "black")
            reply = client.chat_vision(
                "You are a test probe.", "Reply with the single word: OK",
                img)
            text = (reply or "").strip()
            if text:
                self._set_val("model", f"✓ responded: {text[:60]}", GREEN_TEXT)
            else:
                self._set_val("model", "✗ empty response", RED_TEXT)
        except Exception as exc:  # noqa: BLE001
            self._set_val("model", f"✗ failed: {str(exc)[:80]}", RED_TEXT)

    # ---------------- step 5: ready ----------------

    def _build_ready(self, frame):
        tk = self._tk
        tk.Label(frame, text="You're all set 🎉", bg=BG, fg=FG,
                 font=(UI_FONT, 13, "bold")).pack(anchor="w", pady=(6, 2))
        self._summary = tk.Label(frame, text="", bg=SURFACE, fg=FG,
                                  font=(UI_FONT, 10), justify="left",
                                  anchor="w", padx=12, pady=10)
        self._summary.pack(fill="x", pady=(10, 0))
        tk.Label(frame, text="Press Launch Skydive to save and start.\n"
                 "You can re-run this wizard any time from Settings.",
                 bg=BG, fg=MUTED, font=(UI_FONT, 10),
                 justify="left").pack(anchor="w", pady=(12, 0))

    # ---------------- navigation ----------------

    def _language_index(self) -> int:
        code = self._lang.get()
        for i, (_name, c) in enumerate(LANGUAGES):
            if c == code:
                return i
        return 0

    def _display_language(self) -> str:
        return LANGUAGES[self._language_index()][0]

    def _on_language_pick(self, event=None):
        try:
            name = event.widget.get()
        except Exception:  # noqa: BLE001
            return
        for display, code in LANGUAGES:
            if display == name:
                self._lang.set(code)
                break

    def _show_step(self, index):
        self._step = max(0, min(index, len(self._frames) - 1))
        for i, frame in enumerate(self._frames):
            frame.pack_forget()
        self._frames[self._step].pack(fill="both", expand=True)
        title = self._steps[self._step][0]
        self._step_label.config(text=f"{self._step + 1} / "
                                     f"{len(self._frames)}  ·  {title}")
        # welcome hides Back entirely; detection disables Next until scan ends
        if self._step == 0:
            self._back_btn.pack_forget()
        else:
            self._back_btn.pack(side="right", padx=(8, 0),
                                before=self._next_btn)
        if self._step == 1:
            self._next_btn.config(
                state="normal" if self._scan_done.is_set() else "disabled")
        last = self._step == len(self._frames) - 1
        self._next_btn.config(text="Launch Skydive ✓" if last
                              else ("Let's get started →" if self._step == 0
                                    else "Next →"),
                              bg=GREEN if last else BLUE)
        if last:
            self._summary.config(text=self._summary_text())

    def _next(self):
        if self._step == 1 and not self._scan_done.is_set():
            return  # wait for the scan before leaving the detection step
        if self._step == len(self._frames) - 1:
            self._finish()
        else:
            self._show_step(self._step + 1)

    def _back(self):
        self._show_step(self._step - 1)

    def _summary_text(self) -> str:
        lang = self._display_language()
        return (f"Language:        {lang}\n"
                f"Whisper model:   {self._whisper.get()}\n"
                f"STT engine:      {self._stt.get()}\n"
                f"Speak outcomes:  {'yes' if self._speak_outcome.get() else 'no'}\n"
                f"Model:           {self._model.get() or '(auto)'}  "
                f"[{self._inference.get()}]\n"
                f"API base:        {self._base_url.get()}\n"
                f"Safety gate:     {'on' if self._confirm.get() else 'off'}\n"
                f"Learn mode:      {'on' if self._learn.get() else 'off'}\n"
                f"Barge-in:        {'on' if self._bargein.get() else 'off'}")

    def _selections(self) -> dict:
        return {
            # "" (not None) for Auto-detect: None means "leave untouched"
            # in apply_selections, "" is the falsy value voice.py treats as
            # auto-detect.
            "language": self._lang.get(),
            "whisper_model": self._whisper.get(),
            "stt": self._stt.get(),
            "speak_outcome": bool(self._speak_outcome.get()),
            "inference": self._inference.get(),
            "model": self._model.get().strip(),
            "base_url": self._base_url.get().strip(),
            "confirmations": bool(self._confirm.get()),
            "learn_mode": bool(self._learn.get()),
            "barge_in": bool(self._bargein.get()),
            "adaptive_wait": bool(self._adaptive.get()),
            "sounds": bool(self._sounds.get()),
        }

    # ---------------- actions ----------------

    def _finish(self):
        self._save(self._selections())
        self._root.destroy()
        if self._on_done:
            try:
                self._on_done()
            except Exception:  # noqa: BLE001 - callback is best-effort
                pass

    def _skip(self):
        # closing or skipping still counts as "seen" so the wizard does not
        # nag on every launch; Settings → Setup wizard re-runs it.
        self._save({"setup_done": True})
        self._root.destroy()

    def _save(self, sel: dict) -> None:
        import actions
        from gui import _config_path, _read_config
        merged = apply_selections(_read_config(), sel)
        try:
            actions.atomic_write_json(_config_path(), merged)
        except Exception:  # noqa: BLE001 - persistence is best-effort
            pass


def run_wizard(parent, on_done=None) -> None:
    """Open the setup wizard as a modal dialog on `parent`."""
    SetupWizard(parent, on_done=on_done)