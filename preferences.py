"""Shared settings boundary. Credentials belong to an exact API base URL."""
import hashlib
import json
import os
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

LOCAL = "http://localhost:1234/v1"
_lock = threading.RLock()


def directory():
    folder = Path(sys.executable if getattr(sys, "frozen", False) else __file__).parent
    if getattr(sys, "frozen", False) and (folder / "installed.marker").is_file():
        folder = Path(os.environ["LOCALAPPDATA"]) / "Skydive Mini" / "Settings"
        folder.mkdir(parents=True, exist_ok=True)
    return folder


def config_path():
    return directory() / "config.json"


def endpoint(url):
    url = url.strip().rstrip("/")
    u = urlsplit(url)
    if (u.scheme not in ("https", "http") or not u.hostname or u.username is not None
            or u.password is not None or u.query or u.fragment or "\\" in url
            or any(c.isspace() for c in url)):
        raise ValueError("Enter a base URL without credentials, query or fragment.")
    if u.scheme != "https" and u.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("Use HTTPS for remote providers.")
    return url


def _target(url):
    return "SkydiveMini/API/" + hashlib.sha256(endpoint(url).encode()).hexdigest()


def key_for(url):
    if not url or sys.platform != "win32":
        return ""
    import win32cred, pywintypes
    try:
        data = win32cred.CredRead(_target(url), win32cred.CRED_TYPE_GENERIC)
        return data["CredentialBlob"].decode("utf-16-le")
    except pywintypes.error as e:
        if e.winerror == 1168:
            return ""
        raise RuntimeError("Cannot open Windows Credential Manager.") from None


def store_key(url, key):
    import win32cred, pywintypes
    name = _target(url)
    if key and key != "not-needed":
        win32cred.CredWrite(dict(Type=win32cred.CRED_TYPE_GENERIC, TargetName=name,
                                 UserName="Skydive Mini", CredentialBlob=key,
                                 Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE), 0)
    else:
        try:
            win32cred.CredDelete(name, win32cred.CRED_TYPE_GENERIC)
        except pywintypes.error as e:
            if e.winerror != 1168:
                raise


def read(path=None):
    from actions import atomic_write_json
    path = path or config_path()
    with _lock:
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if "api_key" in data:
            key = data.pop("api_key")
            if key and key != "not-needed":
                store_key(data.get("base_url", LOCAL), key)
            atomic_write_json(path, data)
        return data


def save(values, path=None):
    from actions import atomic_write_json
    path = path or config_path()
    with _lock:
        data = {**read(path), **values}
        if "base_url" in data:
            data["base_url"] = endpoint(data["base_url"])
        if "api_key" in data:
            store_key(data.get("base_url", LOCAL), data.pop("api_key").strip())
        atomic_write_json(path, data)
