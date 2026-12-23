"""Runtime settings, all from environment variables with sane defaults."""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field
from pathlib import Path

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
MIN_PASSWORD_LENGTH = 12
WEAK_PASSWORDS = {
    "change-me", "changeme", "change_me", "change-me-please", "password", "passw0rd",
    "admin", "administrator", "starcreed", "demo", "secret", "123456", "1234567890",
    "example", "letmein", "test", "test-password", "qwerty",
}


def is_loopback(host: str) -> bool:
    """True only for an address that cannot be reached from another machine."""
    host = (host or "").strip().lower()
    if host in LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def password_problem(password: str | None) -> str | None:
    """Why this bootstrap password is not acceptable, or None when it is."""
    if not password:
        return "empty"
    if password.strip().lower() in WEAK_PASSWORDS:
        return "it is a well-known example password"
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"it is shorter than {MIN_PASSWORD_LENGTH} characters"
    return None


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("STARCREED_DATA", "data")))
    fixtures: Path | None = None
    sync_hours: float = 24.0
    first_password: str | None = None
    telegram_base: str = "https://api.telegram.org"
    session_hours: int = 12

    @property
    def db_path(self) -> Path:
        return self.data_dir / "starcreed.db"

    @property
    def key_path(self) -> Path:
        return self.data_dir / "secret.key"

    @property
    def session_key_path(self) -> Path:
        return self.data_dir / "session.key"

    def prepare(self) -> "Settings":
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if self.fixtures:
            self.fixtures = Path(self.fixtures)
            if not self.fixtures.is_dir():
                raise SystemExit(f"fixture folder not found: {self.fixtures}")
        return self


def settings_from_env(fixtures: str | None = None) -> Settings:
    hours = os.environ.get("STARCREED_SYNC_HOURS")
    settings = Settings(
        fixtures=Path(fixtures) if fixtures else (Path(os.environ["STARCREED_FIXTURES"]) if os.environ.get("STARCREED_FIXTURES") else None),
        sync_hours=float(hours) if hours else 24.0,
        first_password=os.environ.get("STARCREED_PASSWORD"),
        telegram_base=os.environ.get("STARCREED_TELEGRAM_BASE", "https://api.telegram.org"),
    )
    return settings.prepare()
