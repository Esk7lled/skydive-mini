"""Offline model inventory and resumable, checksum-pinned vision model pairs."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import threading
import time

import requests

GIB = 1024**3


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Model:
    name: str
    provider: str
    size: int = 0
    format: str = "API"
    gguf: str = ""
    url: str = ""
    note: str = ""

    def selection(self):
        if self.note:
            raise ValueError(self.note)
        return dict(model=self.name, inference="direct" if self.gguf else "http",
                    gguf=self.gguf, base_url=self.url or "http://localhost:1234/v1",
                    api_format="openai")

    def capabilities(self):
        """Honest capability flags from verified metadata only.

        Vision is inferred from the model name (same heuristic as
        `agent.resolve_model`); anything not positively identified is
        reported as unknown/False rather than assumed. Streaming is
        supported by both clients (VisionClient and LocalModelClient).
        Local means a GGUF file is present; remote means an API URL."""
        low = self.name.lower()
        vision = any(token in low for token in
                     ("vl", "vision", "4v", "internvl", "ovis", "llava"))
        return {"text": True, "vision": vision, "streaming": True,
                "local": bool(self.gguf), "remote": bool(self.url),
                "structured_output": False}  # not verified for any model


def model_dir():
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Skydive Mini" / "Models"


def roots():
    home = Path.home()
    hf = Path(os.getenv("HF_HOME", home / ".cache/huggingface"))
    return {
        "Skydive": model_dir(),
        "LM Studio": home / ".lmstudio/models",
        "LM Studio (legacy)": home / ".cache/lm-studio/models",
        "Ollama": Path(os.getenv("OLLAMA_MODELS", home / ".ollama/models")),
        "Hugging Face": Path(os.getenv("HF_HUB_CACHE", hf / "hub")),
        "GPT4All": Path(os.getenv("LOCALAPPDATA", home)) / "nomic.ai/GPT4All",
        "llama.cpp": Path(os.getenv("LLAMA_CACHE", home / ".cache/llama.cpp")),
    }


def hardware():
    from wizard import total_ram_gb
    data = dict(cpu=platform.processor() or platform.machine(), gpu="—", vram=None,
                ram=total_ram_gb(), free=shutil.disk_usage(model_dir().anchor or ".").free / GIB)
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                data["cpu"] = winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
            path = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as group:
                for i in range(winreg.QueryInfoKey(group)[0]):
                    try:
                        name = winreg.EnumKey(group, i)
                        if not name.isnumeric():
                            continue
                        with winreg.OpenKey(group, name) as k:
                            desc = winreg.QueryValueEx(k, "DriverDesc")[0]
                            if data["gpu"] == "—":
                                data["gpu"] = desc
                            amount = winreg.QueryValueEx(k, "HardwareInformation.qwMemorySize")[0]
                            if isinstance(amount, bytes):
                                amount = int.from_bytes(amount, "little")
                            if 0 < amount / GIB < 2048 and amount / GIB > (data["vram"] or 0):
                                data.update(gpu=desc, vram=amount / GIB)
                    except OSError:
                        continue
        except OSError:
            pass
    return data


def _ollama(path, root):
    parts = path.relative_to(root / "manifests").parts
    name = "/".join(parts[1:-1]).removeprefix("library/") + ":" + parts[-1]
    layers = json.loads(path.read_text(encoding="utf-8"))["layers"]
    size = sum(int(item["size"]) for item in layers)
    return Model(name, "Ollama", size, "GGUF", url="http://localhost:11434/v1")


def scan(stop, notify, locations=None, servers=True):
    """Only walk known model stores. Never launch a server or load weights."""
    locations = roots() if locations is None else locations
    models = []
    for index, (provider, root) in enumerate(locations.items()):
        notify(index, len(locations), provider)
        if stop.is_set():
            raise Cancelled
        if provider == "Ollama":
            folder = root / "manifests"
        else:
            folder = root
        for dirname, dirs, names in os.walk(folder):
            if stop.is_set():
                raise Cancelled
            dirs[:] = [d for d in dirs if d not in {"blobs", ".git", ".locks"}
                       and not (Path(dirname) / d).is_junction()]
            base = Path(dirname)
            for name in sorted(names):
                if stop.is_set():
                    raise Cancelled
                path = base / name
                try:
                    if provider == "Ollama":
                        models.append(_ollama(path, root))
                        continue
                    if name.lower().startswith("mmproj") or not name.lower().endswith((".gguf", ".safetensors")):
                        continue
                    shards = [path]
                    shard = re.search(r"-(\d+)-of-\d+\.", name)
                    if shard:
                        if int(shard[1]) != 1:
                            continue
                        shards = list(base.glob(name[:shard.start()] + "-*-of-*" + path.suffix))
                    size = sum(f.stat().st_size for f in shards)
                    if path.suffix.lower() == ".gguf":
                        models.append(Model(path.stem, provider, size, "GGUF", str(path.absolute())))
                    else:
                        repo = next((p.name[8:] for p in path.parents if p.name.startswith("models--")), base.name)
                        models.append(Model(repo.replace("--", "/"), provider, size, "SafeTensors",
                                            note="Load in a vision API server first, then enter its model ID."))
                except (OSError, ValueError, KeyError, IndexError, TypeError):
                    continue
    if servers:
        for provider, port in [("LM Studio", 1234), ("Ollama", 11434)]:
            if stop.is_set():
                raise Cancelled
            url = f"http://localhost:{port}/v1"
            notify(len(locations), len(locations) + 1, provider)
            try:
                with requests.get(url + "/models", timeout=(.35, 1), allow_redirects=False) as r:
                    r.raise_for_status()
                    for m in r.json()["data"]:
                        if not any(x.name == m["id"] and x.url == url for x in models):
                            models.append(Model(m["id"], provider, url=url))
            except (requests.RequestException, ValueError, KeyError, TypeError):
                pass
    return sorted(models, key=lambda m: (bool(m.note), "vl" not in m.name.lower(),
                                        m.size or 1, m.name.lower()))


# Hugging Face revisions and LFS SHA-256s. The vision projector is mandatory.
PAIRS = {
    2: ("638b17f2fb5077ba9bf55aec35261b6371c0587d",
        (1107409856, "c58d0e9dabbd77b4e78f3b5e8bf761ed2e2dd5a491bd68558c426ea57a306c33"),
        (819394752, "2a57153fe566cca74616c71494b8e950549cc0a93fb6114ff8864dc20ed36d87")),
    8: ("2e40238691f776f0d2ac8c01fbf2942942f763d8",
        (5027784800, "43e5606b05c5df8dfad9894cf631045b395f605c8181fbdd074dc4e7c59d09a0"),
        (1159029824, "30cc93c7375b529b2abe165d1597e12f6717bf87565655a546727c4bd2bb5ada")),
}


def total_bytes(n):
    return sum(pair[0] for pair in PAIRS[n][1:])


def recommended(hw):
    return [n for n in (8, 2) if hw["ram"] >= (15 if n == 8 else 7)
            and hw["free"] >= total_bytes(n) / GIB + 1
            and (n == 2 or (hw.get("vram") or 0) >= 8 or hw["ram"] >= 23)]


def digest(path, stop):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            if stop.is_set():
                raise Cancelled
            h.update(block)
    return h.hexdigest()


def download_file(url, target, size, sha, stop, report):
    target.parent.mkdir(exist_ok=True, parents=True)
    if target.exists():
        if target.stat().st_size != size or digest(target, stop) != sha:
            raise ValueError("Existing file differs from the expected version.")
        report(size)
        return
    temp = target.with_suffix(target.suffix + ".part")
    done = temp.stat().st_size if temp.exists() else 0
    if stop.is_set():
        raise Cancelled
    if done > size:
        done = 0
    if done < size:
        headers = {"Range": f"bytes={done}-"} if done else {}
        with requests.get(url, stream=True, headers=headers, timeout=(6, 20)) as r:
            r.raise_for_status()
            if r.status_code == 200:
                done = 0
            elif r.status_code != 206 or not r.headers.get("Content-Range", "").startswith(f"bytes {done}-"):
                raise ValueError("Invalid range response.")
            with temp.open("ab" if done else "wb") as f:
                for chunk in r.iter_content(256 * 1024):
                    if stop.is_set():
                        raise Cancelled
                    done += len(chunk)
                    if done > size:
                        raise ValueError("Unexpected download size.")
                    f.write(chunk)
                    report(done)
    if done != size:
        raise ValueError("Incomplete download. Retry to resume.")
    if digest(temp, stop) != sha:
        temp.unlink()
        raise ValueError("Download did not match SHA-256.")
    temp.replace(target)


_download_lock = threading.Lock()


def download(n, stop, notify):
    if not _download_lock.acquire(blocking=False):
        raise ValueError("A download is already running.")
    try:
        rev, main, proj = PAIRS[n]
        repo = f"Qwen3-VL-{n}B-Instruct"
        url = f"https://huggingface.co/lmstudio-community/{repo}-GGUF/resolve/{rev}/"
        dest = model_dir() / repo
        first = dest / (repo + "-Q4_K_M.gguf")
        projector = dest / ("mmproj-" + repo + "-F16.gguf")
        total = total_bytes(n)
        offset = 0
        start = time.monotonic()
        baseline = None
        last = 0

        def report(done):
            nonlocal last, baseline
            now = time.monotonic()
            if baseline is None:
                baseline = offset + done
            if now - last > .15 or offset + done == total:
                last = now
                notify(offset + done, total, (offset + done - baseline) / max(.01, now - start))

        for path, (size, sha) in ((projector, proj), (first, main)):
            download_file(url + path.name, path, size, sha, stop, report)
            offset += size
        return Model(first.stem, "Skydive", total, "GGUF", str(first))
    finally:
        _download_lock.release()


def test_model(selection, key):
    from PIL import Image
    from vision import VisionClient
    from localmodel import LocalModelClient, find_gguf, find_mmproj
    model = selection["model"]
    if selection["inference"] == "direct":
        path = find_gguf(selection.get("gguf") or model)
        if not path or not find_mmproj(path):
            raise ValueError("Vision weights or the matching mmproj file are missing.")
        client = LocalModelClient(model, gguf=str(path))
    else:
        client = VisionClient(selection["base_url"], model, key, timeout=45,
                              api_format=selection["api_format"])
    # No desktop capture during a connection test.
    reply, _ = client.chat_vision("Name the solid color in the image in English.",
                                 "Answer with one word.", Image.new("RGB", (160, 160), "blue"))
    if not re.search(r"\bblue\b", reply, re.I):
        raise ValueError("The model did not identify the blue test image.")
