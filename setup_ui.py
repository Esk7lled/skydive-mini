"""Setup views. All Tk work runs on the UI thread. Jobs belong to a page."""
import math
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk, ImageDraw

import catalog
import preferences
from setup_text import NAMES, ORDER, TEXT

ASSETS = Path(__file__).parent / "assets"
BG, CARD, SELECTED = "#020d20", "#061832", "#062c5c"
TEXT_FG, MUTED, LINE = "#f6f9ff", "#afc6e6", "#355783"
BLUE, CYAN, GREEN, RED = "#0068f8", "#22ddff", "#52ecac", "#ff9b99"
PAGES = ("welcome", "language", "mic", "voice", "model", "safety")


class SetupWizard:
    def __init__(self, parent, on_done=None, installer=False):
        from wizard import recommend, total_ram_gb
        self.win = w = tk.Toplevel(parent, bg=BG)
        self.on_done, self.installer, self.launch = on_done, installer, False
        w.withdraw()
        w.title("Skydive Mini Setup")
        w.resizable(False, False)
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.bind("<Escape>", lambda _: self.close())
        if not installer and parent.winfo_viewable():
            w.transient(parent)
        self.scale = min(w.winfo_fpixels("1i") / 96, (w.winfo_screenwidth() - 30) / 920,
                         (w.winfo_screenheight() - 92) / 710)
        self.width = self.px(920)
        self.busy = None
        self.art = Image.open(ASSETS / "alpine.png").convert("RGB")
        self.logo = ImageTk.PhotoImage(self.art.crop((1070, 56, 1566, 552)).resize(
            (48, 48), Image.Resampling.LANCZOS), master=w)
        w.iconphoto(False, self.logo)
        self.cfg = cfg = preferences.read()
        self.language = cfg.get("ui_language") or cfg.get("language") or "en"
        if self.language not in TEXT:
            self.language = "en"
        self.events = queue.SimpleQueue()
        self.stop = threading.Event()
        self.finished = False
        self.tick = 0
        self.mics, self.voices, self.models = {}, [], []
        self.v = {k: self.var(v) for k, v in recommend(cfg, {"ram_gb": total_ram_gb()}).items()}
        for key, value in dict(voice_speed=190, voice_volume=100, voice_id="", microphone="",
                               ask_commands=True, ask_files=True, auto_update=True, gguf="",
                               api_format="openai").items():
            self.v[key] = self.var(cfg.get(key) if cfg.get(key) is not None else value)
        self.v["detect"] = self.var(cfg.get("language", "en") == "")
        self.v["launch"] = self.var(True)
        self.online = self.v["inference"].get() != "direct"
        self.url = self.var(self.v["base_url"].get())
        try:
            self.key = self.var(preferences.key_for(self.url.get()))
        except (ValueError, RuntimeError):
            self.key = self.var("")
        self.url.trace_add("write", lambda *_: self.key.set(""))
        self.model = self.var(self.v["model"].get() if self.online else "")
        self.format = self.var(self.v["api_format"].get())
        self.device = self.var("")
        self.hw = None
        self.seen_scan = False
        self.rows = []
        self.show(0)
        w.deiconify()
        w.grab_set()
        w.focus_set()
        self.dark_title()
        self.poll()

    def var(self, value):
        kind = tk.BooleanVar if type(value) is bool else tk.IntVar if type(value) is int else tk.StringVar
        return kind(self.win, value=value)

    def dark_title(self):
        import ctypes
        try:
            hwnd = ctypes.windll.user32.GetParent(self.win.winfo_id())
            for prop, value in [(20, 1), (35, 0x241103)]:
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, prop, ctypes.byref(ctypes.c_int(value)), 4)
        except (OSError, AttributeError):
            pass

    def px(self, value):
        return round(value * self.scale)

    def font(self, n=16, bold=False):
        return ("Segoe UI", -self.px(n), "bold" if bold else "normal")

    def frame(self, parent, bg=None, **pack):
        f = tk.Frame(parent, bg=bg or parent["bg"])
        f.pack(**(pack or dict(fill="x")))
        return f

    def label(self, parent, text, n=16, color=TEXT_FG, bold=False, wrap=0, **pack):
        label = tk.Label(parent, text=text, fg=color, bg=parent["bg"], anchor="w",
                         justify="left", font=self.font(n, bold), wraplength=self.px(wrap),
                         borderwidth=0, padx=0, pady=0)
        label.pack(**(pack or dict(anchor="w")))
        return label

    def button(self, parent, text, command, primary=False, large=False, **pack):
        from tkinter import font
        face = self.font(19 if large else 14, True)
        w = font.Font(self.win, font=face).measure(text) + self.px(46 if large else 25)
        h = self.px(48 if large else 33)
        canvas = tk.Canvas(parent, width=w, height=h, bg=parent["bg"], highlightthickness=0,
                           cursor="hand2", takefocus=True)
        r = self.px(10 if large else 7)
        def draw(over=False):
            canvas.delete("all")
            fill = ("#227eff" if over else BLUE) if primary else (SELECTED if over else BG)
            canvas.create_polygon(1, r, 1, 1, r, 1, w-r, 1, w-1, 1, w-1, r, w-1, h-r,
                                  w-1, h-1, w-r, h-1, r, h-1, 1, h-1, 1, h-r, smooth=True,
                                  fill=fill, outline=CYAN if over else (BLUE if primary else "#769cc9"))
            canvas.create_text(w/2, h/2-1, text=text, fill=TEXT_FG, font=face)
        draw()
        for seq in ("<Enter>", "<FocusIn>"):
            canvas.bind(seq, lambda _: draw(True))
        for seq in ("<Leave>", "<FocusOut>"):
            canvas.bind(seq, lambda _: draw())
        canvas.bind("<Button-1>", lambda _: canvas.move("all", 0, 1))
        def click(e):
            draw()
            if 0 <= e.x < w and 0 <= e.y < h:
                command()
        canvas.bind("<ButtonRelease-1>", click)
        for seq in ("<Return>", "<space>"):
            canvas.bind(seq, lambda _: command())
        canvas.pack(**(pack or dict(anchor="w")))
        return canvas

    def toggle(self, parent, text, key, changed=None):
        row = self.frame(parent, fill="x", pady=self.px(4))
        switch = tk.Canvas(row, width=self.px(56), height=self.px(30), bg=row["bg"],
                           highlightthickness=0, takefocus=True, cursor="hand2")
        switch.pack(side="right", padx=3)
        label = self.label(row, text, 16, side="left")
        label.config(cursor="hand2")
        def draw():
            switch.delete("all")
            state = self.v[key].get()
            switch.create_line(self.px(15), self.px(15), self.px(41), self.px(15),
                               width=self.px(28), fill=BLUE if state else LINE, capstyle="round")
            x = self.px(41 if state else 15)
            switch.create_oval(x-self.px(11), self.px(4), x+self.px(11), self.px(26),
                               fill=TEXT_FG, outline="")
        def flip(_):
            self.v[key].set(not self.v[key].get())
            draw()
            if changed:
                changed()
        for widget in (label, switch):
            widget.bind("<Button-1>", flip)
        switch.bind("<space>", flip)
        switch.bind("<FocusIn>", lambda _: label.config(fg=CYAN))
        switch.bind("<FocusOut>", lambda _: label.config(fg=TEXT_FG))
        draw()

    def combo(self, parent, var, values, editable=False, **pack):
        combo = ttk.Combobox(parent, values=values, state="normal" if editable else "readonly",
                             font=self.font(15), textvariable=var, width=8, style="Setup.TCombobox")
        combo.pack(**(pack or dict(fill="x", pady=self.px(5))))
        return combo

    def scroll(self, parent, height):
        outer = self.frame(parent, fill="both", expand=True)
        bar = ttk.Scrollbar(outer, style="Setup.Vertical.TScrollbar")
        canvas = tk.Canvas(outer, height=self.px(height), width=1, bg=parent["bg"],
                           yscrollcommand=bar.set, highlightthickness=0, yscrollincrement=self.px(18))
        bar.config(command=canvas.yview)
        bar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        frame = tk.Frame(canvas, bg=parent["bg"])
        wid = canvas.create_window(0, 0, window=frame, anchor="nw")
        frame.bind("<Configure>", lambda _: canvas.config(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(wid, width=e.width))
        self.win.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-int(e.delta/120)*3, "units"))
        self.scroller = canvas
        return frame

    def card(self, parent, active=False, **pack):
        outer = self.frame(parent, SELECTED if active else CARD, **(pack or dict(fill="x", pady=self.px(4))))
        outer.config(highlightthickness=self.px(2 if active else 1),
                     highlightbackground=CYAN if active else LINE)
        return self.frame(outer, fill="both", expand=True, padx=self.px(14), pady=self.px(9))

    def clickable(self, parent, callback):
        parent.configure(cursor="hand2", takefocus=True)
        parent.bind("<Button-1>", lambda _: callback())
        parent.bind("<Return>", lambda _: callback())
        parent.bind("<space>", lambda _: callback())
        parent.bind("<FocusIn>", lambda _: parent.master.config(highlightbackground=CYAN))
        parent.bind("<FocusOut>", lambda _: parent.master.config(
            highlightbackground=CYAN if parent["bg"] == SELECTED else LINE))
        for child in parent.winfo_children():
            if isinstance(child, tk.Label):
                child.bind("<Button-1>", lambda _: callback())

    def async_job(self, fn, callback, error=None):
        owner = self.stop
        def run():
            try:
                result = fn()
            except Exception as exc:
                self.events.put((owner, error or self.error, exc))
            else:
                self.events.put((owner, callback, result))
        threading.Thread(target=run, daemon=True).start()

    def error(self, exc):
        if isinstance(exc, catalog.Cancelled):
            return self.status("Cancelled. Start again to resume.")
        import requests
        if isinstance(exc, requests.HTTPError) and exc.response is not None:
            msg = f"HTTP {exc.response.status_code}  ·  Check the endpoint, key and model."
        elif type(exc) is ValueError and not isinstance(exc, requests.RequestException):
            msg = str(exc)
        else:
            msg = f"{type(exc).__name__}  ·  Check the device or connection, then try again."
        self.status(msg, RED)

    def status(self, text, color=MUTED):
        self.note.config(text=text, fg=color)

    def poll(self):
        if self.finished:
            return
        for _ in range(24):
            if self.events.empty():
                break
            owner, fn, result = self.events.get_nowait()
            if not owner.is_set():
                fn(result)
        self.tick += 1
        if self.index == 2 and hasattr(self, "meter"):
            self.paint_meter()
        if self.index == 3 and self.playing:
            self.wave(self.playing, True)
        self.timer = self.win.after(40, self.poll)

    def stop_jobs(self):
        self.stop.set()
        for name in ("mic_stop", "transfer"):
            if hasattr(self, name):
                getattr(self, name).set()

    def close(self):
        self.finished = True
        self.win.after_cancel(self.timer)
        self.stop_jobs()
        self.win.destroy()

    def banner(self, height):
        w, h = self.width, self.px(height)
        c = tk.Canvas(self.win, width=w, height=h, bg=BG, highlightthickness=0)
        c.pack()
        cover = self.index == 0
        width = w if cover else self.px(330)
        image = self.art.resize((width, h), Image.Resampling.LANCZOS)
        if not cover:
            # Extend just the mountain ridge to the right, clear of the step badge.
            tail = self.art.crop((1540, 0, self.art.width, self.art.height)).resize(
                (self.px(130), h), Image.Resampling.LANCZOS)
            whole = Image.new("RGB", (width + tail.width, h), BG)
            whole.paste(image)
            whole.paste(tail.transpose(Image.Transpose.FLIP_LEFT_RIGHT), (width, 0))
            image, width = whole, whole.width
            mask = Image.new("L", (width, 1))
            mask.putdata([min(255, round(x*590/width)) for x in range(width)])
            image = Image.composite(image, Image.new("RGB", image.size, BG), mask.resize(image.size))
        self.banner_img = ImageTk.PhotoImage(image, master=self.win)
        c.create_image(w, 0, anchor="ne", image=self.banner_img)
        p = self.px
        if cover:
            c.create_text(p(45), p(93), text=self.t["welcome"], anchor="nw", fill=TEXT_FG,
                          font=self.font(50 if len(self.t["welcome"]) < 15 else 34, True))
            c.create_text(p(43), p(154), text="Skydive Mini", anchor="nw",
                          fill=TEXT_FG, font=self.font(66, True))
            c.create_text(p(47), p(252), text=self.t["pitch"], width=p(445),
                          anchor="nw", fill=TEXT_FG, font=self.font(23))
        else:
            title = self.t[PAGES[self.index]]
            c.create_text(p(34), h*.52, text=title, anchor="w", fill=TEXT_FG,
                          font=self.font(39 if len(title) <= 26 else 32, True))
        c.create_line(w-p(140), p(30), w-p(38), p(30), capstyle="round", width=p(36), fill=LINE)
        c.create_line(w-p(140), p(30), w-p(38), p(30), capstyle="round", width=p(34), fill=BG)
        c.create_text(w-p(89), p(29), text=f"{self.t['step']} {self.index+1} / 6",
                      fill=TEXT_FG, font=self.font(16, True))

    def show(self, index, animate=True):
        self.stop_jobs()
        self.stop = threading.Event()
        self.index = index
        self.t = t = TEXT[self.language]
        self.win.unbind("<MouseWheel>")
        for child in self.win.winfo_children():
            child.destroy()
        style = ttk.Style(self.win)
        if style.theme_use() != "clam" and self.installer:
            style.theme_use("clam")
        style.configure("Setup.Vertical.TScrollbar", background=LINE, troughcolor=BG,
                        bordercolor=BG, darkcolor=BG, lightcolor=CARD, arrowcolor=MUTED)
        style.configure("Setup.Horizontal.TProgressbar", background=CYAN, troughcolor=LINE,
                        bordercolor=CARD, darkcolor=CYAN, lightcolor=CYAN, thickness=self.px(4))
        style.configure("Setup.TCombobox", padding=self.px(6), fieldbackground=BG,
                        foreground=TEXT_FG, background=CARD, arrowcolor=TEXT_FG, bordercolor=LINE)
        style.map("Setup.TCombobox", fieldbackground=[("readonly", BG)],
                  foreground=[("readonly", TEXT_FG)], selectbackground=[("readonly", BG)])
        height = 710 if index == 4 else 601
        x = (self.win.winfo_screenwidth() - self.width)//2
        y = max(0, (self.win.winfo_screenheight()-self.px(height)-45)//2)
        self.win.geometry(f"{self.width}x{self.px(height)}+{x}+{y}")
        self.images = []
        self.banner(500 if not index else 131)
        footer = self.frame(self.win, side="bottom", fill="x", padx=self.px(26), pady=self.px(17))
        self.frame(self.win, LINE, side="bottom", fill="x", padx=self.px(24)).config(height=1)
        if index:
            self.button(footer, "←   " + t["back"], lambda: self.show(index-1), large=True, side="left")
        self.button(footer, t["start" if not index else "next" if index < 5 else
                              "launch" if self.v["launch"].get() else "save"] + "   →",
                    self.next, True, True, side="right")
        if not index:
            self.button(footer, "Skip setup", self.skip, side="left")
        self.note = self.label(self.win, "", 14, MUTED, wrap=855,
                               side="bottom", fill="x", padx=self.px(35), pady=self.px(3))
        self.body = self.frame(self.win, fill="both", expand=True, padx=self.px(34))
        if index:
            getattr(self, "page_" + PAGES[index])()
        if animate:
            owner = self.stop
            def fade(i):
                if not owner.is_set():
                    self.win.attributes("-alpha", 1 - (5-i)**2/100)
                    if i < 5:
                        self.win.after(17, fade, i+1)
            fade(0)
        else:
            self.win.attributes("-alpha", 1.0)

    def page_language(self):
        offset = getattr(self, "language_offset", 0)
        def pick(code):
            self.language_offset = self.scroller.yview()[0]
            self.language = code
            self.v["detect"].set(False)
            self.show(1, False)
        def option(parent, code):
            name, country = NAMES[code]
            active = self.language == code
            f = self.card(parent, active)
            flag = Image.open(ASSETS / "flags" / (country + ".png")).convert("RGBA")
            flag = flag.resize((self.px(48), self.px(30)), Image.Resampling.LANCZOS)
            mask = Image.new("L", flag.size)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, flag.width-1, flag.height-1), self.px(5), 255)
            flag.putalpha(mask)
            self.images.append(ImageTk.PhotoImage(flag, master=self.win))
            self.label(f, "", side="left", padx=self.px(10)).config(image=self.images[-1])
            self.label(f, name, 22, bold=True, side="left", padx=self.px(16))
            self.label(f, "✓" if active else "○", 24, CYAN if active else MUTED,
                       True, side="right", padx=self.px(9))
            self.clickable(f, lambda: pick(code))
        option(self.body, "en")
        frame = self.scroll(self.body, 280)
        for code in ORDER[1:]:
            option(frame, code)
        self.win.update_idletasks()
        self.scroller.yview_moveto(offset)

    def page_mic(self):
        import voice
        p = self.px
        c = tk.Canvas(self.body, width=p(145), height=p(200), bg=BG, highlightthickness=0)
        c.pack(side="left", padx=p(12))
        def line(*coords, color=TEXT_FG, width=5):
            c.create_line(*map(p, coords), width=p(width), fill=color, capstyle="round")
        line(70, 39, 70, 91, width=46)
        line(70, 39, 70, 91, width=36, color=BG)
        c.create_arc(p(32), p(47), p(108), p(139), start=180, extent=180,
                     style="arc", outline=TEXT_FG, width=p(5))
        line(70, 139, 70, 162)
        line(52, 162, 88, 162)
        box = self.frame(self.body, fill="x", expand=True, side="left", padx=p(18))
        self.label(box, self.t["mic"], bold=True)
        self.device.set(self.v["microphone"].get() or self.t["default"])
        self.mic_menu = self.combo(box, self.device, ())
        self.mic_menu.bind("<<ComboboxSelected>>", self.start_mic)
        self.label(box, self.t["level"], 16, pady=p(5), anchor="w")
        self.meter = tk.Canvas(box, bg=BG, height=p(52), width=p(350), highlightthickness=0)
        self.meter.pack(fill="x")
        self.level = 0
        self.record_event = threading.Event()
        self.button(box, "▶   " + self.t["test"] + "   ·   3 s", self.record, pady=p(8), anchor="w")
        opts = self.frame(box, fill="x", pady=p(6))
        for key, values in [("stt", ("whisper", "google")), ("whisper_model", ("tiny", "base", "small", "medium"))]:
            self.combo(opts, self.v[key], values, side="left", padx=p(4))
        self.label(opts, "Google  ·  online", 14, MUTED, side="left", padx=p(7))
        self.toggle(box, self.t["auto"], "detect")
        self.status("Detecting microphones…")
        def ready(devices):
            self.mics = devices
            self.mic_menu.config(values=[self.t["default"], *devices])
            if devices:
                self.start_mic()
            else:
                self.status("No microphone detected. Connect one and return to this page.", RED)
        self.async_job(voice.input_devices, ready)

    def paint_meter(self):
        c = self.meter
        c.delete("all")
        width = c.winfo_width()/34
        for i in range(34):
            active = i < self.level * 34
            h = self.px(6 + min(i, 28) * .55)
            c.create_line((i+.5)*width, self.px(28)-h, (i+.5)*width, self.px(28)+h,
                          capstyle="round", width=max(1, width*.56), fill=CYAN if active else "#182d4b")

    def record(self):
        if not self.mics or self.record_event.is_set():
            return
        self.status("Recording for 3 seconds, then playing back on your default output…")
        self.record_event.set()

    def start_mic(self, event=None):
        if hasattr(self, "mic_stop"):
            self.mic_stop.set()
        label = self.device.get()
        if label != self.t["default"] and label not in self.mics:
            self.status("Saved microphone unavailable. Select another device.", RED)
            return
        self.v["microphone"].set(label if label in self.mics else "")
        device = self.mics.get(label)
        owner = self.mic_stop = threading.Event()
        record = self.record_event = threading.Event()
        self.level = 0
        self.status("Opening microphone…")
        def listen():
            import numpy as np
            import sounddevice as sd
            def say(text):
                self.events.put((owner, self.status, text))
            try:
                with sd.InputStream(device=device, samplerate=16000, dtype="float32",
                                    channels=1, blocksize=640) as stream:
                    say("Microphone ready   ·   16 kHz   ·   Audio stays in memory during the test.")
                    pieces = []
                    while not owner.is_set():
                        block, overflow = stream.read(640)
                        if owner.is_set():
                            break
                        self.level = min(1., float(np.sqrt(np.mean(block**2)))**.5 * 2.3)
                        if record.is_set():
                            pieces.append(block.copy())
                            if len(pieces) >= 75:
                                say("Playing back…")
                                audio = np.concatenate(pieces)
                                with sd.OutputStream(samplerate=16000, channels=1, dtype="float32") as out:
                                    for chunk in pieces:
                                        if owner.is_set():
                                            return
                                        out.write(chunk)
                                say("Playback complete." if np.max(np.abs(audio)) > .0005
                                    else "Very low input. Check the microphone and privacy settings.")
                                record.clear()
                                pieces.clear()
            except Exception as exc:
                self.events.put((owner, self.status_mic_error, type(exc).__name__))
        threading.Thread(target=listen, daemon=True).start()

    def status_mic_error(self, name):
        self.level = 0
        self.record_event.clear()
        self.status(f"{name}  ·  Check microphone access and playback device. Select a device to retry.", RED)

    def page_voice(self):
        import voice
        self.playing = None
        self.voice_list = self.scroll(self.body, 191)
        row = self.frame(self.body, fill="x", pady=self.px(9))
        for key, title, lo, hi in (("voice_speed", "speed", 100, 300), ("voice_volume", "volume", 0, 100)):
            self.label(row, self.t[title], 16, bold=True, side="left", padx=self.px(9))
            tk.Scale(row, variable=self.v[key], from_=lo, to=hi, orient="horizontal",
                     bg=BG, fg=TEXT_FG, activebackground=CYAN, troughcolor=LINE, font=self.font(14),
                     highlightthickness=0, bd=0, sliderlength=self.px(16), length=self.px(165)
                     ).pack(side="left", expand=True, fill="x", padx=self.px(8))
        self.toggle(self.body, self.t["speak"], "speak_outcome")
        self.toggle(self.body, "Barge-in   ·   Interrupt speech with your voice", "barge_in")
        self.status("Windows SAPI   ·   Offline")
        self.async_job(voice.sapi_voices, self.voice_rows)

    def voice_rows(self, voices):
        self.voices = voices
        if not voices:
            self.status("No SAPI voices. Add a Windows speech language to enable playback.", RED)
            return
        if self.v["voice_id"].get() not in dict(voices):
            self.v["voice_id"].set(voices[0][0])
        for child in self.voice_list.winfo_children():
            child.destroy()
        for key, name in voices:
            active = key == self.v["voice_id"].get()
            f = self.card(self.voice_list, active)
            self.button(f, "▶", lambda k=key: self.preview(k), side="left", padx=self.px(5))
            self.label(f, name, 18, bold=True, side="left", padx=self.px(9))
            self.label(f, "✓" if active else "○", 23, CYAN if active else MUTED,
                       True, side="right", padx=self.px(12))
            c = tk.Canvas(f, width=self.px(192), height=self.px(43), bg=f["bg"], highlightthickness=0)
            c.pack(side="right", padx=self.px(10))
            c.bind("<Button-1>", lambda _, k=key: self.select_voice(k))
            self.wave(c, False)
            self.clickable(f, lambda k=key: self.select_voice(k))
            if active:
                self.active_wave = c

    def wave(self, c, live):
        c.delete("all")
        for i in range(22):
            phase = self.tick*.55 if live else 0
            h = self.px(2 + (6 if live else 3) * (1+math.sin(i*1.87 + phase)) * math.sin(i/7))
            x = self.px(i*8 + 9)
            c.create_line(x, self.px(21)-h, x, self.px(21)+h, width=self.px(4),
                          capstyle="round", fill=CYAN if live or c["bg"] == SELECTED else "#5087b3")

    def select_voice(self, key):
        if not self.playing:
            self.v["voice_id"].set(key)
            self.voice_rows(self.voices)

    def preview(self, key):
        if self.playing:
            return
        import voice
        self.select_voice(key)
        self.playing = self.active_wave
        cfg = {k: self.v[k].get() for k in ("voice_id", "voice_speed", "voice_volume")}
        sample = self.t["welcome"] + " Skydive Mini. " + self.t["pitch"]
        self.status("Playing voice preview…")
        def done(result):
            self.wave(self.playing, False)
            self.playing = None
            if result:
                self.error(result)
            else:
                self.status("Windows SAPI   ·   Offline")
        self.async_job(lambda: voice.play_voice(sample, cfg), done, done)

    def page_model(self):
        p = self.px
        self.rows = []
        row = self.frame(self.body, fill="both", expand=True)
        left = self.card(row, side="left", fill="both", expand=True, padx=(0, p(6)))
        right = self.card(row, side="right", fill="both", expand=True)
        for box in (left, right):
            box.master.config(width=p(418), height=p(448))
            box.master.pack_propagate(False)
        title = self.frame(left)
        self.label(title, self.t["pc"], 18, bold=True, side="left")
        self.button(title, self.t["scan"], self.scan, True, side="right")
        self.machine = self.label(left, "", 13, MUTED, wrap=380, anchor="w", pady=p(6))
        self.discovery = self.frame(left, side="bottom", fill="x")
        self.progress = ttk.Progressbar(self.discovery, maximum=100, style="Setup.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=p(4))
        buttons = self.frame(self.discovery, fill="x", pady=p(4))
        self.button(buttons, "▶  " + self.t["test"], lambda: self.test(False), side="left")
        self.cancel_button = self.button(buttons, self.t["cancel"], self.cancel, side="right")
        self.rec = self.frame(self.discovery)
        self.list = self.scroll(left, 148)

        self.label(right, self.t["cloud"], 20, bold=True, anchor="w", pady=p(3))
        for name, url, fmt in [("OpenAI   ·   ChatGPT API", "https://api.openai.com/v1", "openai"),
                               ("Claude   ·   Anthropic", "https://api.anthropic.com/v1", "anthropic"),
                               (self.t["custom"], "", "openai")]:
            line = self.frame(right, fill="x", pady=p(2))
            self.label(line, name, 15, bold=True, side="left")
            self.button(line, self.t["connect"], lambda u=url, f=fmt: self.preset(u, f), side="right")
        for title, var in (("API format", self.format), ("Base URL", self.url),
                           ("API key", self.key), ("Model ID", self.model)):
            line = self.frame(right, fill="x", pady=p(3))
            self.label(line, title, 14, MUTED, side="left").config(width=11)
            if var is self.format:
                self.combo(line, var, ["openai", "anthropic"]).bind("<<ComboboxSelected>>", self.use_online)
            elif var is self.model:
                self.button(line, "↻", self.list_api, side="right", padx=(p(4), 0))
                self.model_box = self.combo(line, var, (), True, fill="x", expand=True, side="left")
                self.model_box.bind("<<ComboboxSelected>>", self.use_online)
                self.model_box.bind("<KeyRelease>", self.use_online)
            else:
                entry = tk.Entry(line, textvariable=var, bg=BG, fg=TEXT_FG, insertbackground=TEXT_FG,
                                 show="●" if var is self.key else "", font=self.font(15),
                                 highlightthickness=1, highlightbackground=LINE,
                                 highlightcolor=CYAN, bd=0)
                entry.pack(fill="x", expand=True, side="left", ipady=p(5))
                entry.bind("<KeyRelease>", self.use_online)
        line = self.frame(right, fill="x", pady=p(5))
        self.button(line, self.t["test"] + " API", lambda: self.test(True), side="left")
        self.button(line, "✓  " + self.t["connect"], self.list_api, True, side="right")
        self.label(right, "Use a provider API key. The test sends a blue tile. During tasks, the selected API receives screen images and task text.",
                   13, MUTED, wrap=378, anchor="w", pady=p(4))
        self.chosen = self.label(self.body, "", 15, CYAN, True, anchor="w", pady=p(4))
        self.mark()
        if self.seen_scan:
            self.cancel_button.pack_forget()
            self.render_models()
        else:
            self.scan()

    def mark(self):
        name = self.model.get() if self.online else self.v["model"].get()
        try:
            mode = preferences.endpoint(self.url.get()) if self.online else "GGUF"
        except ValueError:
            mode = self.t["custom"]
        self.chosen.config(text=f"✓   {name or 'Auto'}   ·   {mode}"[:100])

    def cancel(self):
        if hasattr(self, "transfer") and self.busy:
            self.transfer.set()
            self.status("Cancelling…")

    def scan(self):
        if getattr(self, "busy", False) and self.busy is self.stop:
            return
        self.cancel_button.pack(side="right")
        self.busy = owner = self.stop
        self.transfer = stop = threading.Event()
        self.status("Scanning local model stores…")
        def notify(i, total, name):
            self.events.put((owner, self.scanning, (i / total * 100, name)))
        def ready(result):
            self.busy = None
            self.cancel_button.pack_forget()
            if isinstance(result, Exception):
                self.error(result)
                return
            self.hw, self.models = result
            self.seen_scan = True
            self.progress.config(value=100)
            if not self.cfg.get("model") and not self.model.get() and not self.v["model"].get():
                from localmodel import find_mmproj
                candidate = next((m for m in self.models if m.gguf and "vl" in m.name.lower()
                                  and m.size < self.hw["ram"] * catalog.GIB * .6
                                  and find_mmproj(Path(m.gguf))), None)
                if candidate:
                    self.pick(candidate)
            self.render_models()
            self.status(f"{len(self.models)} models   ·   Select a row, then test it.")
        self.async_job(lambda: (catalog.hardware(), catalog.scan(stop, notify)), ready, ready)

    def scanning(self, info):
        self.progress.config(value=info[0])
        self.status(info[1])

    def render_models(self):
        if not self.hw:
            return
        hw = self.hw
        self.machine.config(text=f"{hw['cpu']}  ·  {hw['ram']:.0f} GB RAM\n"
                            f"{hw['gpu']}  ·  {hw['vram'] or '—'} GB VRAM  ·  {hw['free']:.0f} GB free")
        for container in (self.list, self.rec):
            for child in container.winfo_children():
                child.destroy()
        self.rows = []
        for model in self.models:
            row = self.frame(self.list, BG, fill="x", pady=self.px(2))
            title = model.name if len(model.name) < 39 else model.name[:34] + "…"
            self.label(row, title, 15, bold=True, padx=6, anchor="w")
            size = f"{model.size/1e9:.2f} GB   ·   " if model.size else ""
            self.label(row, f"{size}{model.format}   ·   {model.provider}", 13, MUTED, padx=6, anchor="w")
            self.rows.append((row, model))
            self.clickable(row, lambda m=model: self.pick(m))
            row.bind("<FocusIn>", lambda e: e.widget.config(highlightbackground=CYAN))
            row.bind("<FocusOut>", lambda _: self.highlight())
        self.highlight()
        self.label(self.rec, self.t["recommended"], 15, bold=True)
        choices = catalog.recommended(hw)
        for n in choices:
            line = self.frame(self.rec, fill="x", pady=self.px(2))
            self.label(line, f"Qwen3-VL {n}B   ·   {catalog.total_bytes(n)/1e9:.2f} GB", 14, side="left")
            self.button(line, "↓ " + self.t["download"], lambda k=n: self.download(k), side="right")
        if not choices:
            self.label(self.rec, "Insufficient RAM or disk space for the catalog.", 13, MUTED)

    def highlight(self):
        for row, item in getattr(self, "rows", []):
            active = (item.name == (self.model.get() if self.online else self.v["model"].get())
                      and (item.url == self.url.get() if self.online else item.gguf == self.v["gguf"].get()))
            bg = SELECTED if active else BG
            row.config(bg=bg, highlightbackground=CYAN if active else LINE, highlightthickness=1)
            for widget in row.winfo_children():
                widget.config(bg=bg)

    def pick(self, model):
        if model.note:
            self.status(model.note, RED)
            return
        self.online = bool(model.url)
        if self.online:
            self.preset(model.url, "openai")
            self.model.set(model.name)
        else:
            for k, v in model.selection().items():
                self.v[k].set(v)
        self.mark()
        self.highlight()
        self.status(model.name)

    def download(self, n):
        if self.busy is self.stop:
            return
        self.cancel_button.pack(side="right")
        self.busy = owner = self.stop
        self.transfer = stop = threading.Event()
        self.scanning((0, "Connecting to Hugging Face…"))
        def notify(done, total, speed):
            eta = f"{(total-done)/speed:.0f} s" if speed > 0 else "…"
            text = f"{done/1e9:.2f} / {total/1e9:.2f} GB   ·   {speed/1e6:.1f} MB/s   ·   {eta}"
            self.events.put((owner, self.scanning, (done*100/total, text)))
        def ready(result):
            self.busy = None
            self.cancel_button.pack_forget()
            if isinstance(result, Exception):
                self.error(result)
                return
            self.pick(result)
            self.scan()
        self.async_job(lambda: catalog.download(n, stop, notify), ready, ready)

    def use_online(self, _=None):
        self.online = True
        self.mark()
        self.highlight()

    def preset(self, url, fmt):
        self.format.set(fmt)
        self.model.set("")
        self.model_box.config(values=())
        self.url.set(url)
        self.key.set(preferences.key_for(url))
        self.use_online()
        self.status("Enter your API key, then use ↻ to list available model IDs.")

    def list_api(self):
        from vision import VisionClient
        self.use_online()
        try:
            client = VisionClient(self.url.get(), "", self.key.get(), api_format=self.format.get())
        except ValueError as e:
            return self.error(e)
        self.status("Retrieving model IDs…")
        def done(values):
            if client.base_url != self.url.get().rstrip("/"):
                return
            self.model_box.config(values=values)
            if values and not self.model.get():
                self.model.set(values[0])
            self.mark()
            self.status(f"{len(values)} model IDs. Choose a vision model.")
        self.async_job(client.list_models, done)

    def selection(self):
        if self.online:
            return dict(base_url=preferences.endpoint(self.url.get()), api_format=self.format.get(),
                        model=self.model.get().strip(), inference="http", gguf="")
        return {key: self.v[key].get() for key in ("model", "gguf", "base_url", "api_format", "inference")}

    def test(self, online):
        if online:
            self.use_online()
        elif self.online and not self.url.get().startswith(("http://localhost:", "http://127.0.0.1:")):
            return self.status("Select a local model first.", RED)
        try:
            selection = self.selection()
        except ValueError as e:
            return self.error(e)
        if not selection["model"]:
            return self.status("Select a model ID to test.", RED)
        if getattr(self, "testing", False) is self.stop:
            return
        self.testing = self.stop
        key = self.key.get().strip() if self.online else ""
        self.status("Testing the vision model with a blue image…")
        def done(value):
            self.testing = None
            if isinstance(value, Exception):
                self.error(value)
            elif self.online == (selection["inference"] == "http") and (not self.online or
                    (self.url.get().rstrip("/") == selection["base_url"] and self.model.get() == selection["model"] and
                     self.key.get().strip() == key)) and (self.online or self.selection() == selection):
                self.status("✓  Vision response verified   ·   " + selection["model"], GREEN)
        self.async_job(lambda: catalog.test_model(selection, key), done, done)


    def page_safety(self):
        p = self.px
        group = self.frame(self.body, fill="x", pady=p(6))
        c = tk.Canvas(group, width=p(196), height=p(210), bg=BG, highlightthickness=0)
        c.pack(side="left", padx=p(12))
        for i in range(12, -1, -1):
            color = f"#{3+i:02x}{max(18,70-4*i):02x}{max(45,185-12*i):02x}"
            c.create_polygon(*map(p, [95, 32-i, 156+i, 57-i, 151+i, 120, 131+i, 157,
                                      95, 180+i, 59-i, 157, 39-i, 120, 34-i, 57-i]),
                             fill=color if i else "#0057f0", outline="" if i else TEXT_FG, width=p(5))
        c.create_line(*map(p, [66, 104, 87, 125, 125, 82]), width=p(8), fill=TEXT_FG,
                      joinstyle="round", capstyle="round")
        box = self.frame(group, side="left", fill="x", expand=True, padx=p(14))
        for name, key in (("commands", "ask_commands"), ("files", "ask_files"), ("updates", "auto_update")):
            self.toggle(box, self.t[name], key)
            self.frame(box, LINE).config(height=1)
        self.label(box, "File protection asks about clicks, drags, paths and paste. It cannot identify every upload in other apps.",
                   14, MUTED, wrap=570, anchor="w", pady=p(6))
        line = self.frame(box, fill="x", pady=p(2))
        for name, key in [("Risk alerts", "confirmations"), ("Learn names", "learn_mode"),
                          ("Sounds", "sounds"), ("Adaptive waits", "adaptive_wait")]:
            tk.Checkbutton(line, text=name, variable=self.v[key], bg=BG, fg=MUTED,
                           activebackground=BG, activeforeground=CYAN, selectcolor=CARD,
                           font=self.font(13)).pack(side="left", padx=p(2))
        card = self.card(self.body)
        self.label(card, self.t["summary"], 19, bold=True)
        voice = dict(self.voices).get(self.v["voice_id"].get(), "Windows SAPI")
        model = self.selection()
        service = model["base_url"] if self.online else "GGUF"
        summary = f"{NAMES[self.language][0]}   ·   {voice}   ·   {model['model'] or 'Auto'}\n"
        summary += f"{self.v['stt'].get()}   ·   {self.v['microphone'].get() or self.t['default']}   ·   {service}"
        self.label(card, summary, 15, MUTED, wrap=806, anchor="w", pady=p(3))
        if self.installer:
            self.toggle(self.body, self.t["launch"], "launch", lambda: self.show(5, False))

    def skip(self):
        preferences.save({"setup_done": True})
        self.launch = True
        self.close()

    def next(self):
        if self.index == 4:
            if self.busy is self.stop:
                return self.status("Wait for the scan or download, or cancel it first.", RED)
            try:
                self.selection()
            except ValueError as e:
                return self.error(e)
        if self.index < 5:
            self.show(self.index + 1)
            return
        values = {k: v.get() for k, v in self.v.items() if k not in ("launch", "detect")}
        values.update(self.selection(), ui_language=self.language, setup_done=True,
                      language="" if self.v["detect"].get() else self.language)
        if self.online:
            values["api_key"] = self.key.get()
        elif not self.cfg.get("base_url"):
            values["base_url"] = preferences.LOCAL
        elif self.cfg.get("base_url"):
            values["base_url"] = self.cfg["base_url"]
            values["api_format"] = self.cfg.get("api_format", "openai")
        try:
            preferences.save(values)
        except Exception:
            return self.status("Could not save. Check Windows Credential Manager and the settings folder.", RED)
        self.launch = self.v["launch"].get()
        self.close()
        if self.on_done:
            self.on_done()
