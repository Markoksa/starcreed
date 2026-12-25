"""Pulling transactions: full paginated pull, nightly schedule, manual refresh."""

from __future__ import annotations

import json
import threading
import time

from . import ingest
from .telegram import TelegramError, TelegramThrottled

PAGE_LIMIT = 100
MAX_PAGES = 200


def throttle_note(pages: int, retry_after: int | None) -> str:
    """What to tell the user when Telegram asked us to slow down in the middle of a pull."""
    wait = f"try again in {retry_after} seconds" if retry_after else "try again in a minute"
    pulled = f"after {pages} page{'s' if pages != 1 else ''}" if pages else "before the first page"
    return f"Telegram rate-limited the pull {pulled}; {wait}. What came through is saved."


def sync_bot(db, client, bot_id: str, now: int | None = None) -> dict:
    """Walk every page of getStarTransactions and record what is new."""
    sync_id = db.start_sync(bot_id)
    added = pages = 0
    error = None
    offset = 0
    pulled: list[dict] = []
    try:
        while pages < MAX_PAGES:
            batch = client.get_star_transactions(offset=offset, limit=PAGE_LIMIT)
            pages += 1
            if not batch:
                break
            pulled.extend(batch)
            if len(batch) < PAGE_LIMIT:
                break
            offset += len(batch)
    except TelegramThrottled as exc:
        error = throttle_note(pages, exc.retry_after)
    except TelegramError as exc:
        error = str(exc)
    # One pass over the whole pull, so the pages cannot apply newer history before
    # older history. A page that already arrived is still recorded when a later one fails.
    if pulled:
        added = ingest.ingest_transactions(db, bot_id, pulled, now=now)["added"]
    balance = None
    try:
        balance = client.get_my_star_balance()
        db.set_setting(
            f"balance:{bot_id}",
            json.dumps({"amount": int(balance.get("amount") or 0), "checked_at": int(time.time())}),
        )
    except TelegramError:
        balance = None
    db.finish_sync(sync_id, added, pages, error)
    db.touch_sync(bot_id, error)
    return {"added": added, "pages": pages, "error": error, "balance": balance}


def sync_all(db, client_factory, now: int | None = None) -> list[dict]:
    results = []
    for bot in db.bots():
        results.append({"bot_id": bot["id"], "name": bot["name"], **sync_bot(db, client_factory(bot), bot["id"], now=now)})
    return results


class Scheduler(threading.Thread):
    """One thread, one timer: pull every N hours until stopped."""

    def __init__(self, db, client_factory, interval_hours: float = 24.0):
        super().__init__(name="starcreed-sync", daemon=True)
        self.db = db
        self.client_factory = client_factory
        self.interval = max(0.05, interval_hours) * 3600
        self._wake = threading.Event()
        self._stop = threading.Event()
        self.last_run: float | None = None
        self.last_results: list[dict] = []

    def run(self) -> None:
        self._run_once()
        while not self._stop.is_set():
            self._wake.wait(self.interval)
            if self._stop.is_set():
                break
            self._wake.clear()
            self._run_once()

    def _run_once(self) -> None:
        try:
            self.last_results = sync_all(self.db, self.client_factory)
        except Exception as exc:  # noqa: BLE001 - the loop must survive one bad pull
            self.last_results = [{"error": f"{type(exc).__name__}: {exc}"}]
        self.last_run = time.time()

    def refresh_now(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
