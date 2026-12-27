"""Direct in-process model execution via llama-cpp-python.

Drops the HTTP layer entirely: the GGUF model is loaded inside the Skydive
process, so no LM Studio server (or any other server) needs to be running.
This is the "inference": "direct" mode selected in config.json / Settings.

The client mirrors the VisionClient interface (list_models, chat_vision,
stream_vision, base_url, model, max_image_width) so agent.py can swap it in
without any other changes.
"""

import os
import atexit
import threading
from pathlib import Path

from PIL import Image


def _lm_studio_models_dir() -> Path:
    """Where LM Studio keeps downloaded GGUF models (if it has ever run)."""
    home = Path(os.environ.get("USERPROFILE") or str(Path.home()))
    return home / ".lmstudio" / "models"


def find_gguf(name_or_path: str) -> Path | None:
    """Resolve a model name (e.g. "qwen3-vl-2b") or a path to a GGUF file.

    Searches the LM Studio model directory for a case-insensitive match on
    the normalized name (dashes/underscores ignored). Prefers the main
    weights file over mmproj/projector shards.
    """
    p = Path(name_or_path)
    if p.is_file() and p.suffix.lower() == ".gguf":
        return p
    root = _lm_studio_models_dir()
    if not root.exists():
        return None

    def _norm(s: str) -> str:
        return "".join(c for c in s.lower() if c.isalnum())

    # HuggingFace-style "owner/repo" references (e.g. "qwen/qwen3-vl-8b")
    # normalize to "qwenqwen3vl8b", which never matches a file path — also
    # try the repo part alone as a fallback needle.
    needles = [_norm(name_or_path)]
    if "/" in name_or_path:
        tail = _norm(name_or_path.rsplit("/", 1)[-1])
        if tail and tail not in needles:
            needles.append(tail)
    needles = [n for n in needles if n]
    if not needles:
        return None
    best: Path | None = None
    best_score = -1
    for f in root.rglob("*.gguf"):
        hay = "".join(c for c in str(f).lower() if c.isalnum())
        if not any(n in hay for n in needles):
            continue
        score = 0
        low = f.name.lower()
        if low.startswith("mmproj"):
            score -= 10          # projector file, not the main weights
        if "-00001-of-" in low or "-00002-of-" in low:
            score -= 1           # split shard; llama.cpp follows the chain
        if score > best_score:
            best, best_score = f, score
    return best


def find_mmproj(gguf_path: Path) -> Path | None:
    """The vision projector file sitting next to the model, if any."""
    for f in sorted(gguf_path.parent.glob("mmproj*.gguf")):
        return f
    return None


class LocalModelClient:
    """Drop-in replacement for VisionClient that runs the model in-process.

    The model is loaded lazily on first use and kept for the life of the
    process. All generation is serialized with a lock (llama.cpp contexts
    are not thread-safe for concurrent completion calls).
    """

    def __init__(self, model: str, gguf: str | None = None,
                 n_gpu_layers: int = -1, n_ctx: int = 8192,
                 max_image_width: int = 1280, main_gpu: int | None = None,
                 verbose: bool = False):
        self.base_url = "direct"          # attribute compatibility
        self.model = model
        self.max_image_width = max_image_width
        self.n_gpu_layers = n_gpu_layers
        self.n_ctx = n_ctx
        self.main_gpu = main_gpu
        self.verbose = verbose
        self._gguf_override = gguf
        self._llm = None
        self._handler = None
        self._lock = threading.Lock()
        self._gguf_path: Path | None = None

    # ---- model discovery ------------------------------------------------

    def list_models(self) -> list[str]:
        """Names of GGUF models found in the LM Studio model directory."""
        root = _lm_studio_models_dir()
        names: list[str] = []
        if root.exists():
            for f in sorted(root.rglob("*.gguf")):
                if f.name.lower().startswith("mmproj"):
                    continue
                # Use the repository folder name as the model id
                names.append(f.parent.name)
        return list(dict.fromkeys(names))

    # ---- loading ----------------------------------------------------------

    def _ensure_loaded(self):
        if self._llm is not None:
            return self._llm
        with self._lock:
            if self._llm is not None:
                return self._llm
            from llama_cpp import Llama
            path = None
            if self._gguf_override:
                path = find_gguf(self._gguf_override)
            if path is None:
                path = find_gguf(self.model)
            if path is None:
                raise FileNotFoundError(
                    f"No GGUF model matching {self.model!r} found under "
                    f"{_lm_studio_models_dir()}. Set \"gguf\" in config.json "
                    "to an explicit .gguf path, or download the model first.")
            kwargs = dict(
                model_path=str(path),
                n_gpu_layers=self.n_gpu_layers,
                n_ctx=self.n_ctx,
                verbose=self.verbose,
                use_mmap=True,
            )
            if self.main_gpu is not None:
                kwargs["main_gpu"] = self.main_gpu
            mmproj = find_mmproj(path)
            if mmproj is not None:
                # Vision model: route chat through the mtmd handler so image
                # content parts are encoded and injected properly.
                from llama_cpp.llama_chat_format import MTMDChatHandler
                self._handler = MTMDChatHandler(
                    clip_model_path=str(mmproj), verbose=self.verbose)
                kwargs["chat_handler"] = self._handler
            self._gguf_path = path
            try:
                self._llm = Llama(**kwargs)
            except Exception as e:  # noqa: BLE001
                raise RuntimeError(
                    f"Could not load {path.name} in-process: {e}. "
                    "This model's architecture may not be supported by the "
                    "bundled llama.cpp runtime. Try a Qwen3-VL model in "
                    "direct mode, or switch 'Run model' to 'via server "
                    "(HTTP)' in Settings to use LM Studio instead."
                ) from e
            return self._llm

    @property
    def gguf_path(self) -> Path | None:
        return self._gguf_path

    def unload(self) -> None:
        """Release the loaded model so a second large model can be loaded
        without exhausting RAM/VRAM. Safe to call when nothing is loaded.
        Note: unloading costs a full reload (~a minute for an 8B model),
        so the agent keeps the client cached across tasks instead."""
        with self._lock:
            self._llm = None
            self._handler = None
            self._gguf_path = None

    # ---- generation ---------------------------------------------------------

    def _messages(self, system: str, user_text: str, img: Image.Image):
        import base64
        import io
        image = img
        if self.max_image_width and image.width > self.max_image_width:
            s = image.width / self.max_image_width
            image = image.resize((self.max_image_width,
                                  round(image.height / s)), Image.LANCZOS)
        # scale maps model-reported coordinates back to ORIGINAL screen pixels
        scale = img.width / image.width if image.width else 1.0
        buf = io.BytesIO()
        image.save(buf, format="PNG", compress_level=1)
        data_url = "data:image/png;base64," + base64.b64encode(
            buf.getvalue()).decode()
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": [
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": data_url}},
            ]},
        ]
        return messages, scale

    def chat_vision(self, system: str, user_text: str,
                     img: Image.Image) -> tuple[str, float]:
        messages, scale = self._messages(system, user_text, img)
        llm = self._ensure_loaded()
        with self._lock:
            reply = llm.create_chat_completion(
                messages=messages, temperature=0.2, max_tokens=256,
                stream=False)
        text = ""
        try:
            text = reply["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            text = str(reply)
        return text.strip(), scale

    def stream_vision(self, system, user_text, img):
        """Yield (text delta, scale). Mirrors VisionClient.stream_vision."""
        messages, scale = self._messages(system, user_text, img)
        llm = self._ensure_loaded()
        with self._lock:
            stream = llm.create_chat_completion(
                messages=messages, temperature=0.2, max_tokens=256,
                stream=True)
            for chunk in stream:
                try:
                    delta = chunk["choices"][0].get("delta", {})
                    piece = delta.get("content") or ""
                except (KeyError, IndexError, TypeError):
                    piece = ""
                if piece:
                    yield piece, scale


# Process-wide cache of direct clients, keyed by their settings. Loading
# an 8B GGUF takes ~a minute, so tasks must reuse the loaded model
# instead of reloading it every time.
_CACHE: dict = {}
_CACHE_LOCK = threading.Lock()


@atexit.register
def _close_idle_clients():
    """Release projectors while Python still has valid output streams."""
    for client in tuple(_CACHE.values()):
        # A cancelled native generation may still be unwinding on a daemon.
        if not client._lock.acquire(blocking=False):
            continue
        try:
            if client._llm is not None:
                client._llm.close()
                client._llm = client._handler = None
        finally:
            client._lock.release()


def get_client(model: str, gguf: str | None = None, n_gpu_layers: int = -1,
               n_ctx: int = 8192, max_image_width: int = 1280,
               main_gpu: int | None = None, verbose: bool = False) -> LocalModelClient:
    """Return the shared LocalModelClient for these settings, creating
    (and loading lazily) it on first use."""
    key = (model, gguf, n_gpu_layers, n_ctx, max_image_width, main_gpu, verbose)
    with _CACHE_LOCK:
        client = _CACHE.get(key)
        if client is None:
            client = LocalModelClient(model, gguf=gguf, n_gpu_layers=n_gpu_layers,
                                      n_ctx=n_ctx, max_image_width=max_image_width,
                                      main_gpu=main_gpu, verbose=verbose)
            _CACHE[key] = client
        return client