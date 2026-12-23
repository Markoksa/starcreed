import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from starcreed import ingest  # noqa: E402
from starcreed.config import Settings  # noqa: E402
from starcreed.store import DB  # noqa: E402
from starcreed.web import create_app  # noqa: E402

FIXTURES = ROOT / "fixtures"
NOW = int(datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc).timestamp())


@pytest.fixture
def db(tmp_path):
    store = DB(tmp_path / "test.db")
    yield store
    store.close()


@pytest.fixture
def bot(db):
    return db.create_bot(name="Test Shop", token_enc="enc", username="testshop_bot")


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path / "data", fixtures=FIXTURES, sync_hours=24, first_password="correct-horse-battery-9").prepare()


@pytest.fixture
def app(settings):
    application = create_app(settings, start_scheduler=False)
    yield application
    application.state.service.db.close()


@pytest.fixture
def client(app):
    from fastapi.testclient import TestClient

    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


@pytest.fixture
def logged_in(client):
    response = client.post("/api/login", json={"username": "admin", "password": "correct-horse-battery-9"})
    assert response.status_code == 200, response.text
    return client


def tx(uid, amount, ts, payload="sub_monthly", period_days=30, username=None, name=None, txid=None, expiry=None):
    """Build a StarTransaction the way the Bot API returns it."""
    user = {"id": uid, "is_bot": False, "first_name": name or f"User{uid}", "username": username or f"user{uid}"}
    if amount > 0:
        partner = {
            "type": "user",
            "transaction_type": "invoice_payment",
            "user": user,
            "invoice_payload": payload,
            "subscription_period": period_days * 86400,
        }
        return {"id": txid or f"chg_{uid}_{ts}", "amount": amount, "date": ts, "source": partner}
    return {
        "id": txid or f"chg_{uid}_{ts}",
        "amount": amount,
        "date": ts,
        "receiver": {"type": "user", "transaction_type": "invoice_payment", "user": user, "invoice_payload": payload},
    }


def withdrawal(amount, ts, state="succeeded", txid=None):
    payload = {"type": "fragment"}
    if state == "succeeded":
        payload["withdrawal_state"] = {"type": "succeeded", "date": ts, "url": "https://fragment.com/x"}
    else:
        payload["withdrawal_state"] = {"type": state}
    return {"id": txid or f"wd_{ts}", "amount": -abs(amount), "date": ts, "receiver": payload}


def ingest_payments(db, bot_id, rows, now=NOW):
    return ingest.ingest_transactions(db, bot_id, rows, now=now)


def add_plans(db, bot_id):
    monthly = db.add_plan(bot_id, "Monthly", 120, 30, "sub_monthly")
    yearly = db.add_plan(bot_id, "Yearly", 1000, 365, "sub_yearly")
    return monthly, yearly
