import json

import pytest

from conftest import NOW, add_plans, tx
from starcreed import sync
from starcreed.ingest import DAY
from starcreed.telegram import FixtureClient, TelegramError, TelegramThrottled


class ChunkedClient:
    def __init__(self, rows, chunk=3, fail_at=None):
        self.rows = rows
        self.chunk = chunk
        self.fail_at = fail_at
        self.calls = 0

    def get_star_transactions(self, offset=0, limit=100):
        self.calls += 1
        if self.fail_at is not None and self.calls >= self.fail_at:
            raise TelegramError("Unauthorized")
        return self.rows[offset : offset + min(self.chunk, limit)]

    def get_my_star_balance(self):
        return {"amount": 100}


def test_sync_bot_records_everything(db, bot):
    result = sync.sync_bot(db, FixtureClient("fixtures"), bot["id"])
    assert result["added"] == 8
    assert result["error"] is None
    assert db.count_transactions(bot["id"]) == 8
    assert db.last_sync(bot["id"])["added"] == 8


def test_sync_bot_is_idempotent(db, bot):
    sync.sync_bot(db, FixtureClient("fixtures"), bot["id"])
    second = sync.sync_bot(db, FixtureClient("fixtures"), bot["id"])
    assert second["added"] == 0
    assert db.count_transactions(bot["id"]) == 8


def test_sync_stores_balance(db, bot):
    sync.sync_bot(db, FixtureClient("fixtures"), bot["id"])
    stored = json.loads(db.get_setting(f"balance:{bot['id']}"))
    assert stored["amount"] == 2450
    assert stored["checked_at"] > 0


def test_sync_pages_through_results(db, bot, monkeypatch):
    monkeypatch.setattr(sync, "PAGE_LIMIT", 3)
    rows = [{"id": f"c{i}", "amount": 10, "date": NOW - i, "source": {"type": "user", "user": {"id": i}, "invoice_payload": "p"}} for i in range(7)]
    client = ChunkedClient(rows, chunk=3)
    result = sync.sync_bot(db, client, bot["id"])
    assert result["added"] == 7
    assert result["pages"] == 3
    assert client.calls == 3


def test_sync_records_api_error(db, bot):
    client = ChunkedClient([], fail_at=1)
    result = sync.sync_bot(db, client, bot["id"])
    assert result["error"] == "Unauthorized"
    assert db.get_bot(bot["id"])["last_error"] == "Unauthorized"
    assert db.last_sync(bot["id"])["error"] == "Unauthorized"


class EndlessClient:
    """Always answers with a full page, the way a busy shop would."""

    def __init__(self):
        self.calls = 0

    def get_star_transactions(self, offset=0, limit=100):
        self.calls += 1
        return [
            {"id": f"e{offset + i}", "amount": 1, "date": NOW, "source": {"type": "user", "user": {"id": offset + i}}}
            for i in range(limit)
        ]

    def get_my_star_balance(self):
        return {"amount": 0}


def test_sync_stops_at_page_limit(db, bot, monkeypatch):
    monkeypatch.setattr(sync, "MAX_PAGES", 3)
    client = EndlessClient()
    result = sync.sync_bot(db, client, bot["id"])
    assert result["pages"] == 3
    assert result["added"] == 300
    assert client.calls == 3


def test_sync_all_covers_each_bot(db, bot):
    second = db.create_bot(name="Second", token_enc="enc", username="second_bot")
    results = sync.sync_all(db, lambda b: FixtureClient("fixtures"))
    assert {row["bot_id"] for row in results} == {bot["id"], second["id"]}
    assert all(row["added"] == 8 for row in results)


def test_scheduler_runs_once_and_stops(db, bot):
    scheduler = sync.Scheduler(db, lambda b: FixtureClient("fixtures"), interval_hours=1)
    scheduler._run_once()
    assert scheduler.last_results[0]["added"] == 8
    assert scheduler.last_run is not None
    scheduler.stop()
    assert scheduler._stop.is_set()


def test_scheduler_survives_a_crashing_client(db, bot):
    def broken(_bot):
        raise RuntimeError("boom")

    scheduler = sync.Scheduler(db, broken, interval_hours=1)
    scheduler._run_once()
    assert "boom" in scheduler.last_results[0]["error"]


def test_sync_applies_newest_first_pages_in_history_order(db, bot, monkeypatch):
    """The Bot API pages newest first; the pull must still land in history order."""
    add_plans(db, bot["id"])
    monkeypatch.setattr(sync, "PAGE_LIMIT", 2)
    rows = [
        tx(705, -120, NOW - 2 * DAY, payload="sub_monthly:705", txid="chg_705a"),
        tx(705, 120, NOW - 20 * DAY, payload="sub_monthly:705", txid="chg_705a"),
        tx(706, 120, NOW - 5 * DAY, payload="sub_monthly:706", txid="chg_706b"),
        tx(706, 120, NOW - 15 * DAY, payload="sub_monthly:706", txid="chg_706a"),
    ]
    result = sync.sync_bot(db, ChunkedClient(rows, chunk=2), bot["id"])
    assert result["added"] == 4
    assert db.get_subscriber(bot["id"], 705)["status"] == "refunded"
    assert db.get_subscriber(bot["id"], 706)["expires_at"] == NOW + 45 * DAY


class ThrottledClient:
    """Serves the first page, then reports the rate limit Telegram would send."""

    def __init__(self, rows, retry_after=30):
        self.rows = rows
        self.retry_after = retry_after
        self.calls = 0

    def get_star_transactions(self, offset=0, limit=100):
        self.calls += 1
        if self.calls > 1:
            raise TelegramThrottled("Too Many Requests: retry after 30", self.retry_after)
        return self.rows[offset : offset + limit]

    def get_my_star_balance(self):
        return {"amount": 40}


def test_sync_keeps_what_it_pulled_before_a_throttle(db, bot, monkeypatch):
    monkeypatch.setattr(sync, "PAGE_LIMIT", 2)
    rows = [
        tx(710, 120, NOW - DAY, payload="sub_monthly:710", txid="chg_710a"),
        tx(711, 120, NOW - 2 * DAY, payload="sub_monthly:711", txid="chg_711a"),
        tx(712, 120, NOW - 3 * DAY, payload="sub_monthly:712", txid="chg_712a"),
    ]
    result = sync.sync_bot(db, ThrottledClient(rows), bot["id"])
    assert result["added"] == 2
    assert db.count_transactions(bot["id"]) == 2
    assert "rate-limited the pull after 1 page" in result["error"]
    assert "try again in 30 seconds" in result["error"]
    assert db.last_sync(bot["id"])["error"] == result["error"]
    assert db.get_bot(bot["id"])["last_error"] == result["error"]
