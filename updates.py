"""Accept only a signed stable release for this application and platform."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading

import requests
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

VERSION = "0.2.0"
REPO = "Esk7lled/skydive-mini"
RELEASES = "https://github.com/" + REPO + "/releases"
INSTALLER = "Skydive-Mini-setup.exe"
TARGET = "windows-x64"
KEY = Path(__file__).parent / "assets" / "release.pub"


def version(v):
    if not re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", v):
        raise ValueError("Expected a stable semantic version")
    return tuple(map(int, v.split(".")))


def verify(raw, signature):
    key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(KEY.read_text().strip()))
    key.verify(signature, raw)
    data = json.loads(raw)
    version(data["version"])
    if (data["app"] != REPO or data["target"] != TARGET or data["installer"] != INSTALLER
            or type(data["size"]) is not int or not 0 < data["size"] < 2**31
            or not re.fullmatch("[a-f0-9]{64}", data["sha256"])):
        raise ValueError("Incompatible update manifest")
    return data


def _get(name, limit):
    with requests.get(RELEASES + "/latest/download/" + name, stream=True,
                      timeout=(5, 15)) as r:
        r.raise_for_status()
        data = r.raw.read(limit + 1, decode_content=True)
        if len(data) > limit:
            raise ValueError("Oversized manifest")
        return data


def check():
    data = verify(_get("latest.json", 8192), _get("latest.json.sig", 64))
    if version(data["version"]) > version(VERSION):
        return data
    return None


def fetch(data, report):
    from catalog import download_file, digest
    if version(data["version"]) <= version(VERSION):
        raise ValueError("Downgrade refused")
    path = Path(tempfile.mkdtemp(prefix="skydive-update-")) / INSTALLER
    url = RELEASES + "/download/v" + data["version"] + "/" + INSTALLER
    stop = threading.Event()
    # Resume a truncated transfer in the same private staging directory.
    for attempt in range(3):
        try:
            download_file(url, path, data["size"], data["sha256"], stop, report)
            break
        except (requests.Timeout, requests.ConnectionError,
                requests.exceptions.ChunkedEncodingError, requests.HTTPError) as exc:
            response = getattr(exc, "response", None)
            if attempt == 2 or (response is not None and response.status_code < 500):
                raise
        except ValueError as exc:
            if attempt == 2 or not str(exc).startswith("Incomplete download"):
                raise
        stop.wait(.5 * 2**attempt)
    if digest(path, stop) != data["sha256"]:
        raise ValueError("Installer checksum mismatch")
    return path


class UpdateUI:
    def __init__(self, app):
        self.app = app
        self.busy = False

    def start(self, manual=False):
        if self.busy:
            return
        from tkinter import messagebox
        import queue
        events = queue.SimpleQueue()
        self.busy = True
        app = self.app

        def worker(data=None):
            try:
                if data is None:
                    events.put(("offer", check()))
                else:
                    last_percent = -1

                    def progress(done):
                        nonlocal last_percent
                        percent = int(done * 100 / data["size"])
                        if percent == last_percent:
                            return
                        last_percent = percent
                        app.post_status(f"Downloading update   {done / data['size']:.0%}")
                    events.put(("install", fetch(data, progress)))
            except requests.RequestException:
                events.put(("error", "offline" if data is None else "transfer"))
            except Exception:
                events.put(("error", "verification"))

        def poll():
            if events.empty():
                app._root.after(120, poll)
                return
            kind, data = events.get()
            self.busy = False
            if kind == "error":
                if not manual and data == 'offline':
                    return
                app.post_status("Update unavailable or verification failed. Nothing installed.", "error")
            elif kind == "install":
                if app._is_active():
                    app.post_status("Stop the current task and check for updates again.")
                    return
                try:
                    subprocess.Popen([str(data)], cwd=str(data.parent))
                except OSError:
                    app.post_status("Unable to start the verified installer.", "error")
                else:
                    app._close()
            elif data is None:
                if manual:
                    app.post_status(f"Skydive Mini {VERSION} is up to date.", "success")
            elif app._is_active():
                app.post_status(f"Update {data['version']} available in Settings.")
            elif messagebox.askyesno("Skydive Mini update",
                    f"Version {data['version']} is available ({data['size']/1e6:.0f} MB).\n"
                    "Download, verify, close Skydive Mini and open setup?", parent=app._root):
                self.busy = True
                threading.Thread(target=worker, args=(data,), daemon=True).start()
                app._root.after(120, poll)
        if manual:
            app.post_status("Checking GitHub for an update…")
        threading.Thread(target=worker, daemon=True).start()
        app._root.after(120, poll)
