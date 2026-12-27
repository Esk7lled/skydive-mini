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
        return _speaking_count > 0 or time.monotonic() < _speaking_until


def _speaking_start() -> None:
    global _speaking_count
    with _speaking_lock:
        _speaking_count += 1


def _speaking_end(tail: float = 0.75) -> None:
    global _speaking_count, _speaking_until
    with _speaking_lock:
        _speaking_count = max(0, _speaking_count - 1)
        _speaking_until = max(_speaking_until, time.monotonic() + tail)


# ---------------- barge-in (user talks over the TTS) ----------------
# Each speak() call captures the current generation. When the barge-in
# watchdog hears the user talk over the agent, it bumps the generation,
# which stops playback at the next word or sentence boundary.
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
        _last_spoken_time = time.monotonic()


def is_echo_of_last_spoken(text: str, window: float = 3.0) -> bool:
    """True if `text` looks like a fragment of what the agent just said."""
    t = (text or "").lower().strip()
    if not t:
        return False
    with _spoken_lock:
        last, when = _last_spoken_text, _last_spoken_time
    if not last or time.monotonic() - when > window:
        return False
    # either side containing the other means it's an echo fragment
    return t in last or last in t


def _bargein_enabled() -> bool:
    return bool(_config().get("barge_in", True))


def input_devices():
    import sounddevice as sd
    return {f"{d['name']}  ·  {sd.query_hostapis(d['hostapi'])['name']}  [#{i}]": i
            for i, d in enumerate(sd.query_devices()) if d["max_input_channels"]}


def input_device():
    name = _config().get("microphone")
    if not name:
        return None
    devices = input_devices()
    if name in devices:
        return devices[name]
    # Device indexes can change after an unplug or reboot.
    for label, i in devices.items():
        if label.rsplit("  [#", 1)[0] == name.rsplit("  [#", 1)[0]:
            return i
    raise VoiceError("Selected microphone is unavailable. Choose another in Setup.")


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
        now = time.monotonic()
        if current_generation() != gen:
            return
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
        with sd.InputStream(device=input_device(), samplerate=16000, channels=1,
                            dtype="int16", callback=cb):
            # exit as soon as the TTS ends (normally or via barge-in)
            while current_generation() == gen and is_speaking() and not state["fired"]:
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


_speech_lock = threading.Lock()


def sapi_voices():
    import pythoncom
    import pyttsx3
    pythoncom.CoInitialize()
    try:
        with _speech_lock:
            engine = pyttsx3.init()
            return [(v.id, v.name) for v in engine.getProperty("voices")]
    finally:
        pythoncom.CoUninitialize()


def play_voice(text, cfg, gen=None):
    """Synchronous playback. Let setup report device and engine errors."""
    import pythoncom
    import pyttsx3
    pythoncom.CoInitialize()
    _speaking_start()
    try:
        with _speech_lock:
            engine = pyttsx3.init()
            errors = []
            token = engine.connect("error", lambda name, exception: errors.append(exception))
            # SAPI word events run on the playback thread. Stop mid-sentence
            # without touching the COM engine from the audio callback.
            def interrupt(name, location, length):
                if gen is not None and current_generation() != gen:
                    engine.stop()

            words = engine.connect("started-word", interrupt)
            try:
                if cfg.get("voice_id"):
                    engine.setProperty("voice", cfg["voice_id"])
                engine.setProperty("rate", int(cfg.get("voice_speed", 190)))
                engine.setProperty("volume", int(cfg.get("voice_volume", 100)) / 100)
                if gen is not None:
                    threading.Thread(target=_watch_bargein, args=(gen,), daemon=True).start()
                for sentence in _split_sentences(text):
                    if gen is not None and current_generation() != gen:
                        break
                    engine.say(sentence)
                    engine.runAndWait()
                    if errors:
                        raise VoiceError("Voice playback failed.") from errors[0]
            finally:
                engine.disconnect(words)
                engine.disconnect(token)
                engine.stop()
    finally:
        interrupted = gen is not None and current_generation() != gen
        _speaking_end(tail=.18 if interrupted else .75)
        pythoncom.CoUninitialize()


def _speak_blocking(text: str, rate: int, gen: int) -> None:
    try:
        play_voice(text, {"voice_speed": rate, **_config()}, gen)
    except Exception:
        pass  # Outcome audio is optional during a task.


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
        from preferences import config_path
        path = config_path()
        mtime = path.stat().st_mtime if path.exists() else -1.0
        if mtime != _cfg_mtime:
            _cfg_cache = (json.loads(path.read_text(encoding="utf-8"))
                          if path.exists() else {})
            _cfg_mtime = mtime
        return _cfg_cache
    except Exception:  # noqa: BLE001 - config is best-effort
        return _cfg_cache


def warm_cached_speech():
    """Warm only previously downloaded weights. Never open the microphone."""
    cfg = _config()
    if (cfg.get("stt") or "whisper").lower() != "whisper":
        return
    try:
        _get_whisper_model(cfg.get("whisper_model", DEFAULT_WHISPER_MODEL), offline=True)
    except VoiceError:
        pass  # Normal first use handles missing weights.


def _get_whisper_model(name: str, *, offline=False):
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
                                                    compute_type="int8", local_files_only=offline)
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
        now = time.monotonic()
        if rms >= rms_threshold:
            last_voice[0] = now
        elif last_voice[0] is not None and now - last_voice[0] >= silence_after:
            done.set()

    try:
        with sd.InputStream(device=input_device(), samplerate=samplerate, channels=1,
                            dtype="int16", callback=callback):
            start = time.monotonic()
            while not done.is_set() and time.monotonic() - start < max_seconds:
                time.sleep(0.05)
    except Exception as e:  # noqa: BLE001
        raise VoiceError(f"microphone error: {e}") from e

    if last_voice[0] is None:
        raise VoiceError("no speech detected (check your default mic)")

    import numpy as np
    return np.concatenate(chunks)


def _transcribe_whisper(audio, samplerate: int, language: str | None,
                        *, preview=False) -> str:
    import numpy as np
    model = _get_whisper_model(
        _config().get("whisper_model", DEFAULT_WHISPER_MODEL))
    try:
        segments, _info = model.transcribe(
            np.asarray(audio, dtype=np.float32) / 32768.0,
            language=language,  # None = auto-detect
            vad_filter=True, beam_size=1 if preview or (
                _config().get("fast_speech") and len(audio) < samplerate * 3) else 5)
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


class _SpeechGate:
    """20 ms energy VAD with pre-roll, noise tracking and silence hangover."""

    def __init__(self):
        from collections import deque
        self.pre = deque(maxlen=12)
        self.noise = 80.0
        self.reset()

    def reset(self):
        self.pre.clear()
        self.active = []
        self.level = 0.0
        self.loud = self.quiet = 0
        self.next_preview = 35

    def push(self, frame, allow_preview):
        import numpy as np
        rms = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))
        self.level = min(1, max(0, (rms - self.noise) / 2400))
        voiced = rms >= max(360, self.noise * 2.5)
        if not self.active:
            self.pre.append(frame)
            self.loud = self.loud + 1 if voiced else 0
            if not voiced:
                self.noise = min(400, self.noise * .96 + rms * .04)
            if self.loud >= 3:
                self.active = list(self.pre)
            return None
        self.active.append(frame)
        self.quiet = 0 if voiced else self.quiet + 1
        # Short instructions finish sooner. Keep a longer pause budget for dictation.
        silence_frames = 15 if len(self.active) - self.quiet < 65 else 21
        if self.quiet >= silence_frames or len(self.active) >= 600:
            audio = np.concatenate(self.active)
            self.reset()
            return audio, True
        if allow_preview and voiced and len(self.active) >= self.next_preview:
            self.next_preview = len(self.active) + 32
            return np.concatenate(self.active), False
        return None


class ContinuousListener:
    """Keeps transcribing the mic in a loop and calls `callback(text)` for
    every distinct utterance. Skips anything heard while TTS is speaking
    (so the agent doesn't transcribe its own voice) and ignores immediate
    repeats. Best-effort: mic errors just back off and retry."""

    def __init__(self, callback, partial=None, on_error=None):
        self._partial = partial
        self._callback = callback
        self._on_error = on_error
        self.level = 0.0
        self._error_time = float("-inf")
        self._last_time = float("-inf")
        self._thread: threading.Thread | None = None
        self._stop_evt = threading.Event()
        self._last = ""

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop_evt = threading.Event()
        self._last = ""
        self._thread = threading.Thread(target=self._loop, args=(self._stop_evt,), daemon=True)
        self._thread.start()

    def stop(self, join_timeout: float = 0.2) -> None:
        self._stop_evt.set()
        t = self._thread
        self._thread = None
        # Wait for the microphone stream to close before restarting.
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=join_timeout)
        self.level = 0

    def _report_error(self, message):
        if self._on_error and time.monotonic() - self._error_time >= 10:
            self._error_time = time.monotonic()
            self._on_error(message)

    def _loop(self, stop):
        while not stop.is_set():
            try:
                self._capture(stop)
            except Exception as exc:
                self._report_error(f"Microphone unavailable: {exc}")
                stop.wait(1)
            finally:
                if self._partial and stop is self._stop_evt:
                    self._partial("")

    def _capture(self, stop):
        import queue
        import sounddevice as sd
        frames = queue.Queue(maxsize=300)
        gate = _SpeechGate()
        fast = bool(_config().get("fast_speech"))
        overflow = threading.Event()

        def record(indata, count, timing, status):
            if getattr(status, "input_overflow", False):
                overflow.set()
                return
            # Capture continues during decoding. Never block the audio callback.
            try:
                frames.put_nowait(None if is_speaking() else indata[:, 0].copy())
            except queue.Full:
                overflow.set()

        with sd.InputStream(device=input_device(), samplerate=16000, channels=1, dtype="int16",
                            blocksize=320, callback=record) as stream:
            while not stop.is_set() and not overflow.is_set():
                try:
                    frame = frames.get(timeout=.05)
                except queue.Empty:
                    if not getattr(stream, "active", True):
                        raise VoiceError("the audio stream stopped")
                    continue
                if frame is None or is_speaking():
                    self.level = 0
                    if gate.active and self._partial:
                        self._partial("")
                    gate.reset()
                    continue
                # Skip stale previews when the decoder is catching up.
                # Avoid queuing an expensive preview ahead of a short final.
                preview = self._partial is not None and frames.qsize() < 5
                segment = gate.push(frame, preview and (not fast or len(gate.active) >= 65))
                self.level = gate.level
                if segment is None:
                    continue
                audio, final = segment
                try:
                    self._decode(audio, final, stop, overflow)
                except VoiceError as exc:
                    if final:
                        self._report_error(str(exc))
                finally:
                    if final and self._partial and stop is self._stop_evt:
                        self._partial("")

        if overflow.is_set() and not stop.is_set():
            raise VoiceError("audio dropped, please repeat your command")

    def _decode(self, audio, final, stop, overflow=None):
        cfg = _config()
        engine = (cfg.get("stt") or "whisper").lower()
        language = cfg.get("language") or None  # "" = auto-detect
        if engine == "google" and final:
            text = _transcribe_google(audio, 16000, language or "en-US")
        elif engine == "whisper":
            text = _transcribe_whisper(audio, 16000, language, preview=not final)
        else:
            return
        text = text.strip()
        if overflow is not None and overflow.is_set():
            return
        if stop.is_set() or len(text) < 2 or is_speaking() or is_echo_of_last_spoken(text):
            return
        if not final:
            if self._partial:
                self._partial(text)
        elif text.lower() != self._last or time.monotonic() - self._last_time > 1.5:
            self._last_time = time.monotonic()
            self._last = text.lower()
            self._callback(text)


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
                silence_after: float = 0.42, rms_threshold: int = 400,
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
