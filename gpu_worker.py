"""Optional private loopback CUDA worker using the installed LM Studio backend."""
import atexit
import os
from pathlib import Path
import secrets
import socket
import subprocess
import threading
import time
import tempfile

import requests

from localmodel import find_gguf, find_mmproj
from vision import VisionClient

_lock = threading.Lock()
_active = None
_retry_at = {}


def _runtime():
    root = Path.home() / ".lmstudio/extensions/backends"
    vendor = root / "vendor/win-llama-cuda12-vendor-v2"
    if not (vendor / "cublas64_12.dll").is_file():
        raise FileNotFoundError("CUDA 12 libraries not installed")
    candidates = root.glob("llama.cpp-win-x86_64-nvidia-cuda12-avx2-*/llama-server.exe")
    exe = max(candidates, key=lambda p: tuple(map(int, p.parent.name.split("-")[-1].split("."))), default=None)
    if not exe:
        raise FileNotFoundError("Local CUDA backend not installed")
    return exe, vendor


def _job(proc):
    import win32job
    job = win32job.CreateJobObject(None, "")
    kind = win32job.JobObjectExtendedLimitInformation
    limits = win32job.QueryInformationJobObject(job, kind)
    limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, kind, limits)
    win32job.AssignProcessToJobObject(job, int(proc._handle))
    return job


class Worker(VisionClient):
    def __init__(self, fallback):
        exe, vendor = _runtime()
        model = find_gguf(fallback._gguf_override or fallback.model)
        projector = find_mmproj(model) if model else None
        if not projector:
            raise FileNotFoundError("No local vision projector")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        super().__init__(f"http://127.0.0.1:{port}/v1", fallback.model,
                         secrets.token_hex(32), fallback.max_image_width, timeout=60)
        self.http = requests.Session()
        self.http.trust_env = False
        self.source = fallback
        env = {k: v for k, v in os.environ.items() if not k.startswith("LLAMA_ARG_")}
        env["PATH"] = os.pathsep.join((str(vendor), str(exe.parent), env["PATH"]))
        keys = tempfile.TemporaryDirectory(prefix="skydive-worker-")
        token = Path(keys.name) / "session"
        token.write_text(self.api_key + "\n", encoding="ascii")
        args = [exe, "--api-key-file", token, "--model", model, "--mmproj", projector, "--alias", self.model,
                "--host", "127.0.0.1", "--port", str(port), "--parallel", "1",
                "--ctx-size", str(fallback.n_ctx), "--no-webui", "--reasoning", "off",
                "--fit", "on", "--sleep-idle-seconds", "900"]
        if fallback.main_gpu is not None:
            args.extend(["--device", f"CUDA{int(fallback.main_gpu)}"])
        self.proc = subprocess.Popen(args, cwd=exe.parent, env=env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            self.job = _job(self.proc)
            deadline = time.monotonic() + 65
            while self.proc.poll() is None and time.monotonic() < deadline:
                try:
                    with self.http.post(self.url, json={}, timeout=1, allow_redirects=False) as check:
                        if check.status_code == 401 and self.model in self.list_models():
                            return
                        if check.status_code not in (401, 503):
                            raise RuntimeError(f"Worker authentication unavailable ({check.status_code})")
                except requests.RequestException:
                    pass
                time.sleep(.12)
            raise RuntimeError("Local accelerator failed to start")
        except BaseException:
            self.close()
            raise
        finally:
            keys.cleanup()

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        self.http.close()


@atexit.register
def shutdown():
    global _active
    if _active:
        _active.close()
        _active = None


class Accelerated:
    base_url = "direct"

    def __init__(self, fallback):
        self.source = fallback
        self.model = fallback.model
        self.max_image_width = fallback.max_image_width

    def _ensure_loaded(self):
        global _active
        with _lock:
            if _active and (_active.source is not self.source or _active.proc.poll() is not None):
                shutdown()
            if not _active:
                if time.monotonic() < _retry_at.get(self.source, 0):
                    self.source._ensure_loaded()
                    return self.source
                try:
                    _active = Worker(self.source)
                except Exception:
                    _retry_at[self.source] = time.monotonic() + 120
                    self.source._ensure_loaded()
                    return self.source
            return _active

    def list_models(self):
        return self.source.list_models()

    def stream_vision(self, *args):
        yield from self._ensure_loaded().stream_vision(*args)

    def chat_vision(self, *args):
        return self._ensure_loaded().chat_vision(*args)
