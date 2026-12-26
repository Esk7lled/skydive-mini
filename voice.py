"""Voice I/O for Skydive-mini.

STT: default microphone (sounddevice) -> local Whisper (faster-whisper,
     fully offline; the model downloads once from Hugging Face on first
     use and is cached afterwards) or Google Web Speech (needs internet).
     Engine choice: `--stt whisper|google` flag or "stt" key in config.json.
TTS: Windows SAPI voices via pyttsx3 (fully offline).

Everything is best-effort: if a voice library is missing or the mic
fails, we raise VoiceError / silently skip rather than crashing the agent.
"""

import json
import sys
import threading
import time
from pathlib import Path


class VoiceError(Exception):
    pass


# ---------------- Text-to-speech ----------------

# A counter (not a single Event) so concurrent speak() calls cannot race:
# one finishing must not clear the flag while another is still talking.
_speaking_count = 0
_speaking_lock = threading.Lock()
_speaking_until = 0.0  # monotonic deadline for the post-TTS echo tail


def is_speaking() -> bool:
    with _speaking_lock:
        return _speaking_count > 0 or time.time() < _speaking_until


def _speaking_start() -> None:
    global _speaking_count
    with _speaking_lock:
        _speaking_count += 1


def _speaking_end(tail: float = 0.75) -> None:
    global _speaking_count, _speaking_until
    with _speaking_lock:
        _speaking_count = max(0, _speaking_count - 1)
        _speaking_until = max(_speaking_until, time.time() + tail)


# ---------------- barge-in (user talks over the TTS) ----------------
# Each speak() call captures the current generation. When the barge-in
# watchdog hears the user talk over the agent, it bumps the generation,
# which makes every in-flight _speak_blocking stop after its current
# sentence. Sentence-granular interruption keeps this dependency-free.
_tts_generation = 0
_gen_lock = threading.Lock()


def current_generation() -> int:
    with _gen_lock:
        return _tts_generation


def _bump_generation() -> int:
    global _tts_generation
    with _gen_lock:
        _tts_generation += 1
        return _tts_generation


# Echo guard: transcripts of the agent's own voice leaking through the
# speakers must not be treated as new user input (matters most once
# barge-in opens the mic while TTS audio is still in the air).
_last_spoken_text = ""
_last_spoken_time = 0.0
_spoken_lock = threading.Lock()


def note_spoken(text: str) -> None:
    global _last_spoken_text, _last_spoken_time
    with _spoken_lock:
        _last_spoken_text = (text or "").lower().strip()
        _last_spoken_time = time.time()


def is_echo_of_last_spoken(text: str, window: float = 3.0) -> bool:
    """True if `text` looks like a fragment of what the agent just said."""
    t = (text or "").lower().strip()
    if not t:
        return False
    with _spoken_lock:
        last, when = _last_spoken_text, _last_spoken_time
    if not last or time.time() - when > window:
        return False
    # either side containing the other means it's an echo fragment
    return t in last or last in t


def _bargein_enabled() -> bool:
    return bool(_config().get("barge_in", True))


def _watch_bargein(gen: int) -> None:
    """Watch the mic WHILE the agent talks. If the user speaks over it
    (sustained energy above the barge-in threshold), bump the TTS
    generation so the speech stops and the listener picks up the new
    instruction. Runs on its own thread; never raises."""
    if not _bargein_enabled():
        return
    try:
        import numpy as np
        import sounddevice as sd
    except Exception:  # noqa: BLE001 - barge-in is best-effort
        return
    threshold = int(_config().get("bargein_rms", 1500))
    sustained = 0.45  # seconds of continuous speech before we react
    state = {"voice_since": None, "fired": False}

    def cb(indata, frames, t, status):  # noqa: ANN001
        block = np.frombuffer(indata, dtype=np.int16)
        rms = (float(np.sqrt(np.mean(block.astype(np.float32) ** 2)))
               if len(block) else 0.0)
        now = time.time()
        if rms >= threshold:
            if state["voice_since"] is None:
                state["voice_since"] = now
            elif (now - state["voice_since"] >= sustained
                  and not state["fired"]):
                state["fired"] = True
                _bump_generation()
        else:
            state["voice_since"] = None

    try:
        with sd.InputStream(samplerate=16000, channels=1,
                            dtype="int16", callback=cb):
            # exit as soon as the TTS ends (normally or via barge-in)
            while is_speaking() and not state["fired"]:
                time.sleep(0.05)
    except Exception:  # noqa: BLE001 - barge-in is best-effort
        pass


def speak(text: str, rate: int = 190) -> None:
    """Fire-and-forget TTS in a background daemon thread."""
    text = (text or "").strip()
    if not text:
        return
    gen = current_generation()
    note_spoken(text)
    threading.Thread(target=_speak_blocking, args=(text, rate, gen),
                     daemon=True).start()


def _split_sentences(text: str) -> list:
    """Split into speakable chunks so barge-in can interrupt between
    sentences instead of only after the whole utterance."""
    import re
    parts = [p.strip() for p in re.split(r"(?<=[.!?\u2026])\s+", text)
             if p.strip()]
    return parts or [text]


def _speak_blocking(text: str, rate: int, gen: int) -> None:
    _speaking_start()
    try:
        import ctypes
        import pyttsx3
        ctypes.windll.ole32.CoInitialize(None)  # COM for this thread
        try:
            engine = pyttsx3.init()
            engine.setProperty("rate", rate)
            # start the barge-in watchdog for as long as we talk
            threading.Thread(target=_watch_bargein, args=(gen,),
                             daemon=True).start()
            for sentence in _split_sentences(text):
                if current_generation() != gen:
                    break  # user barged in — stop talking
                engine.say(sentence)
                engine.runAndWait()
            engine.stop()
        finally:
            ctypes.windll.ole32.CoUninitialize()
    except Exception:  # noqa: BLE001 - voice is best-effort
        pass
    finally:
        # keep the "speaking" flag up briefly after TTS ends so the
        # continuous listener ignores the echo of what we just said
        _speaking_end()


# ---------------- optional UI sounds ----------------
# Setting: "sounds" (default off). Uses the built-in PC-speaker beep —
# no audio dependencies, no bundled files.
_SOUND_TONES = {
    "tick": [(880, 30)],
    "start": [(659, 50), (988, 70)],
    "done": [(988, 70), (1318, 110)],
    "fail": [(330, 120), (220, 220)],
}


def play_sound(kind: str = "tick") -> None:
    """Play a tiny UI sound if the 'sounds' setting is on. Never raises."""
    try:
        if not _config().get("sounds", False):
            return
        tones = _SOUND_TONES.get(kind, [(660, 60)])

        def _beep():
            try:
                import winsound
                for freq, dur in tones:
                    winsound.Beep(freq, dur)
            except Exception:  # noqa: BLE001 - sounds are best-effort
                pass

        threading.Thread(target=_beep, daemon=True).start()
    except Exception:  # noqa: BLE001
        pass


# ---------------- Speech-to-text ----------------

DEFAULT_WHISPER_MODEL = "base"  # ~145 MB, good accuracy, runs fine on CPU

_whisper_cache: dict = {}
_whisper_lock = threading.Lock()


# Config is read once per process and cached; the cache refreshes only
# when the file's mtime changes (the old code hit the disk on every
# utterance).
_cfg_cache: dict = {}
_cfg_mtime: float = -1.0


def _config() -> dict:
    global _cfg_cache, _cfg_mtime
    try:
        if getattr(sys, "frozen", False):
            path = Path(sys.executable).parent / "config.json"
        else:
            path = Path(__file__).parent / "config.json"
        mtime = path.stat().st_mtime if path.exists() else -1.0
        if mtime != _cfg_mtime:
            _cfg_cache = (json.loads(path.read_text(encoding="utf-8"))
                          if path.exists() else {})
            _cfg_mtime = mtime
        return _cfg_cache
    except Exception:  # noqa: BLE001 - config is best-effort
        return _cfg_cache


def _get_whisper_model(name: str):
    """Load (and cache) a faster-whisper model. First use downloads it
    from Hugging Face; afterwards it is served fully offline from the
    local cache."""
    with _whisper_lock:
        if name not in _whisper_cache:
            try:
                from faster_whisper import WhisperModel
            except ImportError as e:
                raise VoiceError(
                    "faster-whisper is not installed - run "
                    "`pip install faster-whisper` or use --stt google") from e
            try:
                _whisper_cache[name] = WhisperModel(name, device="cpu",
                                                    compute_type="int8")
            except Exception as e:  # noqa: BLE001
                raise VoiceError(
                    f"could not load whisper model '{name}' "
                    f"(first use needs internet to download it): {e}") from e
        return _whisper_cache[name]


def _record(max_seconds: float, silence_after: float, rms_threshold: int,
            samplerate: int):
    """Record from the default mic until `silence_after` seconds of quiet
    follow speech (or max_seconds elapses). Returns a 1-D int16 numpy array."""
    try:
        import numpy as np
        import sounddevice as sd
    except ImportError as e:
        raise VoiceError(f"voice dependencies missing: {e}") from e

    chunks: list = []
    last_voice: list = [None]
    done = threading.Event()

    def callback(indata, frames, t, status):  # noqa: ANN001
        block = np.frombuffer(indata, dtype=np.int16)
        chunks.append(block.copy())
        rms = (float(np.sqrt(np.mean(block.astype(np.float32) ** 2)))
               if len(block) else 0.0)
        now = time.time()
        if rms >= rms_threshold:
            last_voice[0] = now
        elif last_voice[0] is not None and now - last_voice[0] >= silence_after:
            done.set()

    try:
        with sd.InputStream(samplerate=samplerate, channels=1,
                            dtype="int16", callback=callback):
            start = time.time()
            while not done.is_set() and time.time() - start < max_seconds:
                time.sleep(0.05)
    except Exception as e:  # noqa: BLE001
        raise VoiceError(f"microphone error: {e}") from e

    if last_voice[0] is None:
        raise VoiceError("no speech detected (check your default mic)")

    import numpy as np
    return np.concatenate(chunks)


def _transcribe_whisper(audio, samplerate: int, language: str | None) -> str:
    import numpy as np
    model = _get_whisper_model(
        _config().get("whisper_model", DEFAULT_WHISPER_MODEL))
    try:
        segments, _info = model.transcribe(
            np.asarray(audio, dtype=np.float32) / 32768.0,
            language=language,  # None = auto-detect
            vad_filter=True)
        return " ".join(seg.text.strip() for seg in segments).strip()
    except Exception as e:  # noqa: BLE001
        raise VoiceError(f"whisper transcription failed: {e}") from e


def _transcribe_google(audio, samplerate: int, language: str) -> str:
    try:
        import speech_recognition as sr
    except ImportError as e:
        raise VoiceError(f"voice dependencies missing: {e}") from e
    recognizer = sr.Recognizer()
    try:
        return recognizer.recognize_google(
            sr.AudioData(audio.tobytes(), samplerate, 2), language=language)
    except Exception as e:  # noqa: BLE001
        raise VoiceError(f"speech service error (internet needed): {e}") from e


class ContinuousListener:
    """Keeps transcribing the mic in a loop and calls `callback(text)` for
    every distinct utterance. Skips anything heard while TTS is speaking
    (so the agent doesn't transcribe its own voice) and ignores immediate
    repeats. Best-effort: mic errors just back off and retry."""

    def __init__(self, callback):
        self._callback = callback
        self._thread: threading.Thread | None = None
        self._stop_evt = threading.Event()
        self._last = ""

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self, join_timeout: float = 15.0) -> None:
        self._stop_evt.set()
        t = self._thread
        self._thread = None
        # JOIN the old thread: without this, start() could spawn a second
        # InputStream on the same mic while the old one was still inside a
        # <=12 s listen_once.
        if t is not None and t.is_alive():
            t.join(timeout=join_timeout)

    def _loop(self) -> None:
        while not self._stop_evt.is_set():
            # Gate the mic WHILE TTS is talking: this avoids paying the full
            # Whisper transcription cost just to throw the echo away, and
            # avoids recording our own voice through the speakers.
            wait_deadline = time.time() + 60.0
            while is_speaking() and not self._stop_evt.is_set():
                if time.time() > wait_deadline:
                    break  # never hang forever on a stuck TTS flag
                time.sleep(0.1)
            if self._stop_evt.is_set():
                break
            try:
                text = listen_once()
            except VoiceError:
                time.sleep(0.3)  # no speech / mic hiccup — keep listening
                continue
            if self._stop_evt.is_set():
                break
            text = (text or "").strip()
            if len(text) < 2:
                continue
            if is_speaking():
                continue  # that was probably us talking
            if is_echo_of_last_spoken(text):
                continue  # our own voice leaking through the speakers
            if text.lower() == self._last:
                continue
            self._last = text.lower()
            try:
                self._callback(text)
            except Exception:  # noqa: BLE001 - callback is best-effort
                pass


def selftest(model_name: str | None = None) -> str:
    """Load the configured Whisper model and run it on 1 s of silence.
    Returns a short status string; raises VoiceError on failure."""
    model = _get_whisper_model(
        model_name or _config().get("whisper_model", DEFAULT_WHISPER_MODEL))
    import numpy as np
    audio = np.zeros(16000, dtype=np.float32)
    segments, info = model.transcribe(audio, vad_filter=True)
    text = " ".join(s.text.strip() for s in segments)
    return text or "(model loaded and ran OK)"


def listen_once(language: str | None = None, max_seconds: float = 12.0,
                silence_after: float = 1.2, rms_threshold: int = 400,
                samplerate: int = 16000, engine: str | None = None) -> str:
    """Record from the default mic until `silence_after` seconds of quiet
    follow speech (or max_seconds elapses); return the transcript.

    `engine` is "whisper" (local, offline) or "google" (needs internet);
    defaults to the "stt" key in config.json, else "whisper".
    `language` is a BCP-47 code ("en", "no", ...); None = auto-detect
    (whisper only).

    Raises VoiceError if no speech is detected or transcription fails.
    """
    cfg = _config()
    engine = (engine or cfg.get("stt") or "whisper").lower()
    if language is None:
        language = cfg.get("language")  # pin the language in config.json
    audio = _record(max_seconds, silence_after, rms_threshold, samplerate)
    if engine == "google":
        return _transcribe_google(audio, samplerate,
                                  language or "en-US")
    if engine != "whisper":
        raise VoiceError(f"unknown STT engine '{engine}' (use whisper|google)")
    text = _transcribe_whisper(audio, samplerate, language)
    if not text:
        raise VoiceError("could not understand the audio")
    return text