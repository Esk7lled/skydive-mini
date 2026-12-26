"""Maintainer-only utility. The private key never enters a build directory."""
import base64
import os
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

NAME = "SkydiveMini/Release/Ed25519"
PUBLIC = Path(__file__).parent / "assets" / "release.pub"


def load(create=False):
    raw = os.environ.get("SKYDIVE_SIGNING_KEY")
    if raw:
        return Ed25519PrivateKey.from_private_bytes(base64.b64decode(raw, validate=True))
    import win32cred, pywintypes
    try:
        blob = win32cred.CredRead(NAME, win32cred.CRED_TYPE_GENERIC)["CredentialBlob"]
        return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(blob.decode("utf-16-le")))
    except pywintypes.error as exc:
        if exc.winerror != 1168 or not create or PUBLIC.exists():
            raise RuntimeError("Release signing credential unavailable.") from None
    private = Ed25519PrivateKey.generate()
    win32cred.CredWrite(dict(Type=win32cred.CRED_TYPE_GENERIC, TargetName=NAME,
                             UserName="Skydive Mini releases",
                             CredentialBlob=private.private_bytes_raw().hex(),
                             Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE), 0)
    return load()


if __name__ == "__main__":
    key = load(create=True)
    public = key.public_key().public_bytes_raw().hex()
    if PUBLIC.exists() and PUBLIC.read_text().strip() != public:
        raise SystemExit("Signing key does not match pinned key")
    PUBLIC.write_text(public + "\n", encoding="ascii")
    print("Verified public key", public)
