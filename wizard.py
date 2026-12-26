"""First-run setup wizard for Skydive-mini.

A short, dark-themed walkthrough that writes the same config.json keys the
Settings tab uses: spoken language, Whisper size, STT engine, voice output,
model / inference mode, safety and behaviour toggles. Shown automatically
on first launch (no `setup_done` key in config.json) and re-runnable from
Settings.

The config merge lives in `apply_selections` — a pure function — so the
headless self-test can verify it without tkinter or a microphone.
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


class SetupWizard:
    """Modal dark-themed setup wizard. All tkinter imports are local so the
    module stays importable headless (the self-test imports it)."""

    def __init__(self, parent, on_done=None):
        import tkinter as tk
        from gui import _read_config
        self._tk = tk
        self._on_done = on_done
        self._cfg = _read_config()
        self._step = 0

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
        w, h = 560, 470
        try:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            x, y = px + (pw - w) // 2, py + (ph - h) // 2
        except Exception:  # noqa: BLE001
            x = y = None
        root.geometry(f"{w}x{h}+{max(0, x) if x else 200}+"
                      f"{max(0, y) if y else 150}")

        header = tk.Frame(root, bg=BG)
        header.pack(fill="x", padx=18, pady=(14, 0))
        tk.Label(header, text="Skydive-mini setup", bg=BG, fg=FG,
                 font=(UI_FONT, 15, "bold")).pack(side="left")
        self._step_label = tk.Label(header, bg=BG, fg=MUTED,
                                     font=(UI_FONT, 10))
        self._step_label.pack(side="right")

        self._body = tk.Frame(root, bg=BG)
        self._body.pack(fill="both", expand=True, padx=18, pady=(10, 0))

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
            ("Language", self._build_language),
            ("Speech input", self._build_speech_input),
            ("Voice output", self._build_voice_output),
            ("Model", self._build_model),
            ("Safety & behaviour", self._build_safety),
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

    # ---------------- step builders ----------------

    def _build_language(self, frame):
        tk = self._tk
        tk.Label(frame, text="What language will you speak?", bg=BG, fg=FG,
                 font=(UI_FONT, 12, "bold")).pack(anchor="w", pady=(6, 2))
        tk.Label(frame, text="Used for speech recognition. Auto-detect works\n"
                 "well but pinning a language is usually more accurate.",
                 bg=BG, fg=MUTED, font=(UI_FONT, 10),
                 justify="left").pack(anchor="w")
        import tkinter.ttk as ttk
        box = ttk.Combobox(frame, width=28,
                           values=[name for name, _ in LANGUAGES],
                           state="readonly", font=(UI_FONT, 11))
        box.pack(anchor="w", pady=(12, 0))
        # the combobox shows display names; self._lang holds the config code
        box.current(self._language_index())
        box.bind("<<ComboboxSelected>>", self._on_language_pick)

    def _build_speech_input(self, frame):
        tk = self._tk
        tk.Label(frame, text="Speech recognition", bg=BG, fg=FG,
                 font=(UI_FONT, 12, "bold")).pack(anchor="w", pady=(6, 2))
        tk.Label(frame, text="Whisper runs locally — fully offline. Bigger is\n"
                 "more accurate but slower; the first use downloads the model.",
                 bg=BG, fg=MUTED, font=(UI_FONT, 10),
                 justify="left").pack(anchor="w")
        for size, hint in WHISPER_SIZES:
            tk.Radiobutton(frame, text=f"{size}  —  {hint}", value=size,
                           variable=self._whisper, bg=BG, fg=FG,
                           selectcolor=INPUT, activebackground=BG,
                           activeforeground=FG, font=(UI_FONT, 10)
                           ).pack(anchor="w", padx=(8, 0), pady=1)
        row = tk.Frame(frame, bg=BG)
        row.pack(anchor="w", pady=(10, 0))
        tk.Label(row, text="Engine:", bg=BG, fg=MUTED,
                 font=(UI_FONT, 10)).pack(side="left")
        for text, val in (("Whisper (offline)", "whisper"),
                          ("Google (needs internet)", "google")):
            tk.Radiobutton(row, text=text, value=val, variable=self._stt,
                           bg=BG, fg=FG, selectcolor=INPUT,
                           activebackground=BG, activeforeground=FG,
                           font=(UI_FONT, 10)).pack(side="left", padx=(10, 0))
        tk.Button(frame, text="🎤 Test microphone", command=self._mic_test,
                  bg=BLUE, fg=ON_COLOR, font=(UI_FONT, 10, "bold"),
                  relief="flat", cursor="hand2").pack(anchor="w",
                                                     pady=(12, 0))
        self._mic_status = tk.Label(frame, text="", bg=BG, fg=MUTED,
                                     font=(UI_FONT, 10), justify="left")
        self._mic_status.pack(anchor="w", pady=(4, 0))

    def _build_voice_output(self, frame):
        tk = self._tk
        tk.Label(frame, text="Voice output", bg=BG, fg=FG,
                 font=(UI_FONT, 12, "bold")).pack(anchor="w", pady=(6, 2))
        tk.Label(frame, text="Skydive can speak its answers and task results\n"
                 "aloud using installed Windows voices (offline).",
                 bg=BG, fg=MUTED, font=(UI_FONT, 10),
                 justify="left").pack(anchor="w")
        tk.Checkbutton(frame, text="Speak outcomes aloud",
                       variable=self._speak_outcome, bg=BG, fg=FG,
                       selectcolor=INPUT, activebackground=BG,
                       activeforeground=FG, font=(UI_FONT, 11)
                       ).pack(anchor="w", padx=(8, 0), pady=(12, 0))
        tk.Button(frame, text="🔊 Test voice", command=self._tts_test,
                  bg=BLUE, fg=ON_COLOR, font=(UI_FONT, 10, "bold"),
                  relief="flat", cursor="hand2").pack(anchor="w",
                                                     pady=(12, 0))

    def _build_model(self, frame):
        tk = self._tk
        tk.Label(frame, text="Which model drives the agent?", bg=BG, fg=FG,
                 font=(UI_FONT, 12, "bold")).pack(anchor="w", pady=(6, 2))
        tk.Label(frame, text="Direct loads a GGUF model in-process — no LM\n"
                 "Studio, works offline. HTTP talks to any OpenAI-compatible\n"
                 "server (LM Studio, ollama, OpenAI, OpenRouter, ...).",
                 bg=BG, fg=MUTED, font=(UI_FONT, 10),
                 justify="left").pack(anchor="w")
        row = tk.Frame(frame, bg=BG)
        row.pack(anchor="w", pady=(10, 0))
        for text, val in (("Directly (in-process)", "direct"),
                          ("Via server (HTTP)", "http")):
            tk.Radiobutton(row, text=text, value=val, variable=self._inference,
                           bg=BG, fg=FG, selectcolor=INPUT,
                           activebackground=BG, activeforeground=FG,
                           font=(UI_FONT, 10)).pack(side="left", padx=(8, 0))

        def entry_row(label, var, width=34):
            row = tk.Frame(frame, bg=BG)
            row.pack(anchor="w", fill="x", pady=(8, 0))
            tk.Label(row, text=label, bg=BG, fg=MUTED,
                     font=(UI_FONT, 10)).pack(side="left")
            ent = tk.Entry(row, textvariable=var, width=width, bg=INPUT,
                           fg=FG, insertbackground=FG, relief="flat",
                           highlightthickness=1, highlightbackground=BORDER,
                           highlightcolor=ACCENT, font=(UI_FONT, 10))
            ent.pack(side="left", fill="x", expand=True, padx=(8, 0))
            return ent

        entry_row("Model id:", self._model)
        self._base_entry = entry_row("API base (HTTP):", self._base_url)
        tk.Label(frame, text="Model ids you can load directly: Qwen3-VL, "
                 "Qwen3, Qwen3.8 GGUF files.\nLeave the model id empty to "
                 "auto-pick.", bg=BG, fg=DIM, font=(UI_FONT, 9),
                 justify="left").pack(anchor="w", pady=(8, 0))

    def _build_safety(self, frame):
        tk = self._tk
        tk.Label(frame, text="Safety & behaviour", bg=BG, fg=FG,
                 font=(UI_FONT, 12, "bold")).pack(anchor="w", pady=(6, 2))
        options = [
            ("Ask before risky actions (sending, deleting, paying, closing)",
             self._confirm, "Credentials and payments always ask, even when off."),
            ("Learn mode — ask what unknown spoken names mean, then remember",
             self._learn, "Teaches new websites and app actions permanently."),
            ("Barge-in — talk over the agent's voice to interrupt it",
             self._bargein, ""),
            ("Wait for the screen to settle after actions (more reliable)",
             self._adaptive, ""),
            ("Play status sounds (chime on done, tone on failure)",
             self._sounds, ""),
        ]
        for text, var, hint in options:
            tk.Checkbutton(frame, text=text, variable=var, bg=BG, fg=FG,
                           selectcolor=INPUT, activebackground=BG,
                           activeforeground=FG, font=(UI_FONT, 10)
                           ).pack(anchor="w", padx=(8, 0), pady=2)
            if hint:
                tk.Label(frame, text=hint, bg=BG, fg=DIM, font=(UI_FONT, 8),
                         justify="left").pack(anchor="w", padx=(30, 0))

    def _build_ready(self, frame):
        tk = self._tk
        tk.Label(frame, text="You're all set 🎉", bg=BG, fg=FG,
                 font=(UI_FONT, 13, "bold")).pack(anchor="w", pady=(6, 2))
        self._summary = tk.Label(frame, text="", bg=SURFACE, fg=FG,
                                  font=(UI_FONT, 10), justify="left",
                                  anchor="w", padx=12, pady=10)
        self._summary.pack(fill="x", pady=(10, 0))
        tk.Label(frame, text="Press Finish to save. You can re-run this wizard\n"
                 "any time from Settings → Setup wizard.",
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
        self._back_btn.config(state="normal" if self._step else "disabled")
        last = self._step == len(self._frames) - 1
        self._next_btn.config(text="Finish ✓" if last else "Next →",
                              bg=GREEN if last else BLUE)
        if last:
            self._summary.config(text=self._summary_text())

    def _next(self):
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

    def _mic_test(self):
        self._mic_status.config(text="🎤 listening… speak for a few seconds",
                                fg=AMBER_TEXT)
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
                msg = f"🎤 microphone works — peak {peak:.0f}, RMS {rms:.0f}"
                color = GREEN_TEXT
            else:
                msg = "🎤 only silence heard — check your default mic"
                color = RED_TEXT
        except Exception as exc:  # noqa: BLE001
            msg = f"🎤 mic test failed: {exc}"
            color = RED_TEXT
        try:
            self._root.after(0, lambda: self._mic_status.config(
                text=msg, fg=color))
        except Exception:  # noqa: BLE001 - window closed mid-test
            pass

    def _tts_test(self):
        def say():
            try:
                import voice
                voice.speak("Hello, this is Skydive mini. Voice output works.")
            except Exception:  # noqa: BLE001 - TTS is best-effort
                pass
        threading.Thread(target=say, daemon=True).start()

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