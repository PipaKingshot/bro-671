#!/usr/bin/env python3
"""Encrypt or decrypt the published roster bundle.

The site publishes only roster.enc.json: data.json and progress.json, encrypted together
with the data password (AES-GCM, key from PBKDF2-SHA256). The browser asks for the same
password on every fresh load. The password comes from the BRO_DATA_PASSWORD environment
variable (a repository secret in the refresh workflow) and is never written to disk.

    python3 scripts/roster_vault.py decrypt   # roster.enc.json -> data.json + progress.json
    python3 scripts/roster_vault.py encrypt   # data.json + progress.json -> roster.enc.json
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


ROOT = Path(__file__).resolve().parents[1]
VAULT_PATH = ROOT / "roster.enc.json"
DATA_PATH = ROOT / "data.json"
PROGRESS_PATH = ROOT / "progress.json"
EVENTS_PATH = ROOT / "events.json"
ITERATIONS = 210000
FORMAT = "bro671-roster-vault"


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def password() -> str:
    value = os.environ.get("BRO_DATA_PASSWORD", "").strip()
    if len(value) < 8:
        raise RuntimeError("BRO_DATA_PASSWORD is not configured (8 characters or more)")
    return value


def derive(secret: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, iterations, 32)


def encrypt() -> None:
    bundle = {
        "data": json.loads(DATA_PATH.read_text(encoding="utf-8")),
        "progress": json.loads(PROGRESS_PATH.read_text(encoding="utf-8"))
        if PROGRESS_PATH.exists()
        else {"metrics": [], "snapshots": []},
    }
    if EVENTS_PATH.exists():
        bundle["events"] = json.loads(EVENTS_PATH.read_text(encoding="utf-8"))
    salt, iv = os.urandom(16), os.urandom(12)
    plain = json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    cipher = AESGCM(derive(password(), salt, ITERATIONS)).encrypt(iv, plain, None)
    vault = {
        "format": FORMAT,
        "version": 1,
        "kdf": "PBKDF2-SHA256",
        "iterations": ITERATIONS,
        "salt": b64(salt),
        "iv": b64(iv),
        "ciphertext": b64(cipher),
    }
    VAULT_PATH.write_text(json.dumps(vault) + "\n", encoding="utf-8")
    print(f"Encrypted {len(bundle['data'].get('players') or [])} players and "
          f"{len(bundle['progress'].get('snapshots') or [])} progress snapshots into {VAULT_PATH.name}.")


def decrypt() -> None:
    if not VAULT_PATH.exists():
        if DATA_PATH.exists():
            print(f"No {VAULT_PATH.name} yet: using the existing readable data.json (first encryption).")
            return
        raise RuntimeError(f"Neither {VAULT_PATH.name} nor data.json exists")
    vault = json.loads(VAULT_PATH.read_text(encoding="utf-8"))
    if vault.get("format") != FORMAT:
        raise RuntimeError(f"{VAULT_PATH.name} is not a roster vault")
    salt = base64.b64decode(vault["salt"])
    key = derive(password(), salt, int(vault["iterations"]))
    try:
        plain = AESGCM(key).decrypt(base64.b64decode(vault["iv"]), base64.b64decode(vault["ciphertext"]), None)
    except InvalidTag:
        raise RuntimeError("BRO_DATA_PASSWORD does not open roster.enc.json (wrong password?)") from None
    bundle = json.loads(plain)
    DATA_PATH.write_text(json.dumps(bundle["data"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    PROGRESS_PATH.write_text(
        json.dumps(bundle["progress"], ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8"
    )
    if bundle.get("events"):
        EVENTS_PATH.write_text(json.dumps(bundle["events"], ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"Decrypted {VAULT_PATH.name} into data.json and progress.json" + (" and events.json." if bundle.get("events") else "."))


def main() -> int:
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action == "encrypt":
        encrypt()
    elif action == "decrypt":
        decrypt()
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # noqa: BLE001 - print a clear message in the workflow log
        print(f"Roster vault failed: {error}", file=sys.stderr)
        sys.exit(1)
