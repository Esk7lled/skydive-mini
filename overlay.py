"""Skydive-style HUD overlay: a small always-on-top window showing the
agent's current action, with a Stop button. Runs tkinter on the main
thread; the agent thread posts status updates through a queue."""

import queue
import threading
import time

from theme import (BG, ACCENT, FG, RED, FONT, GREEN_TEXT, RED_TEXT,
                   AMBER_TEXT)

# Status-bar colours per severity (the GUI blob has its own palette).
_SEV_COLORS = {"done": GREEN_TEXT, "error": RED_TEXT, "info": AMBER_TEXT}


class Overlay:
    def __init__(self):
        self.stop_event = threading.Event()
        self._status_q: queue.Queue = queue.Queue()
        self._root = None
        self._close_at: float | None = None

    # ---- called from the agent thread ----
    def post_status(self, text: str, severity: str | None = None) -> None:
        self._status_q.put((text, severity))

    def request_stop(self) -> None:
        self.stop_event.set()
        self.post_status("STOPPED by user")

    def shutdown(self, delay_s: float = 1.5) -> None:
        """Ask the HUD to close itself shortly after the agent finishes
        (so the final status is visible for a moment)."""
        self._close_at = time.monotonic() + delay_s

    # ---- runs on the main thread ----
    def run(self) -> None:
        import tkinter as tk

        root = tk.Tk()
        self._root = root
        root.title("Skydive-mini")
        root.attributes("-topmost", True)
        root.overrideredirect(True)
        root.configure(bg=BG)

        # Position: bottom-right corner of the primary screen
        w, h = 340, 110
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"{w}x{h}+{sw - w - 24}+{sh - h - 60}")

        title = tk.Label(root, text="SKYDIVE-MINI", bg=BG, fg=ACCENT,
                         font=(FONT, 10, "bold"))
        title.pack(anchor="w", padx=10, pady=(8, 0))

        self._status = tk.Label(root, text="waiting for task...", bg=BG,
                                fg=FG, font=(FONT, 9),
                                wraplength=w - 20, justify="left")
        self._status.pack(anchor="w", padx=10)

        btn = tk.Button(root, text="STOP  (or press ESC twice)",
                        command=self.request_stop, bg=RED, fg="white",
                        activebackground="#991b1b", activeforeground="white",
                        font=(FONT, 9, "bold"), relief="flat",
                        cursor="hand2")
        btn.pack(pady=6)

        root.after(100, self._poll)
        root.mainloop()

    def _poll(self) -> None:
        try:
            while True:
                text, severity = self._status_q.get_nowait()
                self._status.config(text=text[:160],
                                    fg=_SEV_COLORS.get(severity, FG))
        except queue.Empty:
            pass
        if self._close_at is not None and time.monotonic() >= self._close_at:
            if self._root is not None:
                self._root.destroy()  # ends mainloop -> process exits
            return
        if self._root is not None:
            self._root.after(100, self._poll)