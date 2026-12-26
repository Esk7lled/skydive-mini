"""Windows only. Exercises a fresh install and reinstall in an isolated profile."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import time
import winreg

from updates import INSTALLER


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").digest()


def main():
    uninstall = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{F322F05D-22ED-4807-B20A-A62A5D9986FE}_is1"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, uninstall):
            raise SystemExit("Test requires a profile with no existing Skydive Mini installation")
    except FileNotFoundError:
        pass
    setup = (Path("dist") / INSTALLER).resolve()
    with tempfile.TemporaryDirectory(prefix="Skydive-install-") as scratch:
        folder = Path(scratch) / "Program Files" / "Skydive Mini"
        settings = Path(scratch) / "Skydive Mini" / "Settings"
        exe = folder / "skydive-mini.exe"
        uninstaller = folder / "unins000.exe"
        env = dict(os.environ, LOCALAPPDATA=scratch)
        silent = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"]
        install = [setup, *silent, "/NOICONS", "/TASKS=", "/DIR=" + str(folder)]
        try:
            subprocess.run(install, check=True, timeout=120, env=env)
            assert (folder / "installed.marker").exists() and uninstaller.exists()
            assert digest(exe) == digest(Path("dist/skydive-mini.exe"))
            print("Per-user installation and app hash passed", flush=True)
            settings.mkdir(parents=True, exist_ok=True)
            config = settings / "config.json"
            original = '{"setup_done":true,"auto_update":false,"language":"no","test_keep":42}'
            config.write_text(original)
            subprocess.run([exe, "--selftest"], check=True, env=env, timeout=120)
            print("Installed executable --selftest passed", flush=True)
            subprocess.run(install, check=True, timeout=120, env=env)
            assert config.read_text() == original
            assert digest(exe) == digest(Path("dist/skydive-mini.exe"))
            print("In-place reinstall preserved settings", flush=True)
        finally:
            if uninstaller.exists():
                subprocess.run([uninstaller, *silent], check=True, timeout=120, env=env)
                for _ in range(40):
                    if not uninstaller.exists():
                        break
                    time.sleep(.25)
        assert not exe.exists() and not uninstaller.exists() and config.read_text() == original
        print("Uninstall and retention passed", flush=True)


if __name__ == "__main__":
    main()
