"""Skydive Mini six-step configuration. Shared by setup and Settings."""
from setup_text import ORDER, NAMES

LANGUAGES = [(NAMES[c][0], c) for c in ORDER] + [("Auto-detect", "")]

# (size, hint shown next to the radio button)
WHISPER_SIZES = [
    ("tiny", "fastest, least accurate (~39 MB)"),
    ("base", "balanced (~74 MB)"),
    ("small", "better accuracy — good default (~244 MB)"),
    ("medium", "more accurate, slower (~769 MB)"),
    ("large-v3-turbo", "best accuracy, slowest (~1.6 GB)"),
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
    import voice
    return len(voice.input_devices())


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

    # whisper size from RAM: bigger models need more memory. Default
    # to `small` (better accuracy than `base`) on anything with 8 GB+.
    whisper = "small" if ram >= 8 else "tiny"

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
        "load_model_on_startup": bool(cfg.get("load_model_on_startup", True)),
        "confirmations": bool(cfg.get("confirmations", True)),
        "learn_mode": bool(cfg.get("learn_mode", True)),
        "barge_in": bool(cfg.get("barge_in", True)),
        "adaptive_wait": bool(cfg.get("adaptive_wait", True)),
        "sounds": bool(cfg.get("sounds", True)),
    }
    return out


def run_wizard(parent, on_done=None):
    from setup_ui import SetupWizard
    return SetupWizard(parent, on_done)


def standalone():
    import tkinter as tk
    from gui import _set_dpi_aware
    from setup_ui import SetupWizard
    _set_dpi_aware()
    root = tk.Tk()
    root.withdraw()
    wizard = SetupWizard(root, installer=True)
    root.wait_window(wizard.win)
    root.destroy()
    return wizard.launch


def __getattr__(name):
    if name == "SetupWizard":
        from setup_ui import SetupWizard
        return SetupWizard
    raise AttributeError(name)
