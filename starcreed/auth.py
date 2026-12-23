"""Single-user login: PBKDF2 password, signed session cookie."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from pathlib import Path

ITERATIONS = 240_000


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return "pbkdf2${}${}${}".format(ITERATIONS, salt.hex(), digest.hex())


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations, salt_hex, digest_hex = stored.split("$")
        if scheme != "pbkdf2":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_hex), int(iterations)
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def load_or_create_key(path: Path) -> bytes:
    if path.exists():
        return path.read_bytes()
    key = secrets.token_bytes(32)
    path.write_bytes(key)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return key


class Sessions:
    def __init__(self, key: bytes, ttl_hours: int = 12):
        self.key = key
        self.ttl = ttl_hours * 3600

    def issue(self, username: str) -> str:
        payload = f"{username}|{int(time.time()) + self.ttl}|{secrets.token_hex(4)}"
        blob = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
        return f"{blob}.{self._sig(blob)}"

    def check(self, token: str | None) -> str | None:
        if not token or "." not in token:
            return None
        blob, sig = token.rsplit(".", 1)
        if not hmac.compare_digest(self._sig(blob), sig):
            return None
        try:
            padded = blob + "=" * (-len(blob) % 4)
            username, expires, _nonce = base64.urlsafe_b64decode(padded).decode().split("|")
        except (ValueError, UnicodeDecodeError):
            return None
        if int(expires) < int(time.time()):
            return None
        return username

    def _sig(self, blob: str) -> str:
        return hmac.new(self.key, blob.encode(), hashlib.sha256).hexdigest()[:40]
