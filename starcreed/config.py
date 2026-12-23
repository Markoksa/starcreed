"""Runtime settings, all from environment variables with sane defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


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
