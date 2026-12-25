"""Thin Bot API client plus a fixture client used by tests and the demo."""

from __future__ import annotations

import json
from pathlib import Path

import httpx


class TelegramError(RuntimeError):
    """The Bot API answered with ok=false, or could not be reached."""


class TelegramThrottled(TelegramError):
    """The Bot API asked us to slow down; retry_after is its own countdown in seconds."""

    def __init__(self, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class TelegramClient:
    def __init__(self, token: str, base: str = "https://api.telegram.org", timeout: float = 20.0, transport=None):
        self.token = token
        self.base = base.rstrip("/")
        self.timeout = timeout
        self._transport = transport

    def call(self, method: str, **params) -> dict:
        url = f"{self.base}/bot{self.token}/{method}"
        try:
            with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                response = client.post(url, json=params)
        except httpx.HTTPError as exc:
            raise TelegramError(f"cannot reach Telegram: {type(exc).__name__}") from exc
        try:
            body = response.json()
        except ValueError as exc:
            if response.status_code == 429:
                raise TelegramThrottled("Telegram asked us to slow down") from exc
            raise TelegramError(f"Telegram returned HTTP {response.status_code}") from exc
        if not body.get("ok"):
            description = body.get("description") or f"HTTP {response.status_code}"
            if response.status_code == 429 or body.get("error_code") == 429:
                wait = (body.get("parameters") or {}).get("retry_after")
                raise TelegramThrottled(str(description), int(wait) if wait else None)
            raise TelegramError(str(description))
        return body.get("result")

    def get_me(self) -> dict:
        return self.call("getMe")

    def get_star_transactions(self, offset: int = 0, limit: int = 100) -> list[dict]:
        result = self.call("getStarTransactions", offset=offset, limit=limit)
        return (result or {}).get("transactions") or []

    def get_my_star_balance(self) -> dict:
        return self.call("getMyStarBalance") or {}


class FixtureClient:
    """Replays recorded Bot API responses so the app runs with no live bot."""

    def __init__(self, folder: str | Path):
        self.folder = Path(folder)

    def _read(self, name: str):
        path = self.folder / name
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def get_me(self) -> dict:
        payload = self._read("getme.json") or {}
        return payload.get("result", payload)

    def get_my_star_balance(self) -> dict:
        payload = self._read("balance.json") or {}
        return payload.get("result", payload)

    def get_star_transactions(self, offset: int = 0, limit: int = 100) -> list[dict]:
        pages = sorted(self.folder.glob("transactions_page*.json"))
        rows: list[dict] = []
        for page in pages:
            payload = json.loads(page.read_text(encoding="utf-8"))
            rows.extend((payload.get("result") or {}).get("transactions") or [])
        return rows[offset : offset + limit]


def make_client(token: str, fixtures: str | Path | None = None, base: str = "https://api.telegram.org", transport=None):
    if fixtures:
        return FixtureClient(fixtures)
    return TelegramClient(token, base=base, transport=transport)
