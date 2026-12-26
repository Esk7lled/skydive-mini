"""Package locally on Windows, verify locally or in Actions. Never export the key."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile

import updates

DIST = Path("dist")
PORTABLE = f"Skydive-Mini-{updates.VERSION}.zip"
MANIFEST = "latest.json"
SUMS = "SHA256SUMS.txt"
ASSETS = [updates.INSTALLER, PORTABLE, MANIFEST, MANIFEST + ".sig", SUMS]


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def package():
    if not (DIST / updates.INSTALLER).is_file():
        raise SystemExit("Compile installer.iss first")
    with zipfile.ZipFile(DIST / PORTABLE, "w", zipfile.ZIP_STORED) as z:
        for path in (DIST / "skydive-mini.exe", Path("LICENSE"), Path("PRIVACY.txt"),
                     Path("THIRD_PARTY_LICENSES.md"), Path("README.md")):
            z.write(path, path.name)


def sums():
    return "".join(f"{digest(DIST / name)}  {name}\n" for name in ASSETS[:-1])


def sign():
    from release_key import load
    installer = DIST / updates.INSTALLER
    data = dict(app=updates.REPO, target=updates.TARGET, version=updates.VERSION,
                commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                installer=installer.name, size=installer.stat().st_size, sha256=digest(installer),
                portable=PORTABLE, portable_sha256=digest(DIST / PORTABLE))
    raw = (json.dumps(data, indent=2) + "\n").encode()
    signature = load().sign(raw)
    updates.verify(raw, signature)
    (DIST / MANIFEST).write_bytes(raw)
    (DIST / (MANIFEST + ".sig")).write_bytes(signature)
    (DIST / SUMS).write_bytes(sums().encode())


def verify(commit=None):
    data = updates.verify((DIST / MANIFEST).read_bytes(), (DIST / (MANIFEST + ".sig")).read_bytes())
    if commit and data["commit"] != commit:
        raise SystemExit("Signed build and Git commit differ")
    if (data["version"] != updates.VERSION or data["portable"] != PORTABLE
            or data["size"] != (DIST / updates.INSTALLER).stat().st_size
            or data["sha256"] != digest(DIST / updates.INSTALLER)
            or data["portable_sha256"] != digest(DIST / PORTABLE)
            or (DIST / SUMS).read_bytes() != sums().encode()):
        raise SystemExit("Release integrity check failed")
    print("Verified signed manifest and all assets for", data["version"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["package", "sign", "verify"])
    parser.add_argument("--commit")
    parser.add_argument("--dist", type=Path, default=DIST)
    options = parser.parse_args()
    DIST = options.dist
    if options.mode == "package":
        package()
    else:
        if options.mode == "sign":
            sign()
        verify(options.commit)
