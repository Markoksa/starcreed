import json
import time
from pathlib import Path

from conftest import NOW, add_plans, tx
from starcreed import ingest, metrics
from starcreed.demo import LiveShop

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "fixtures" / "demo"


def test_live_shop_adds_a_payment_per_step(db, bot):
    add_plans(db, bot["id"])
    ingest.ingest_transactions(db, bot["id"], [tx(1, 120, NOW - 5 * 86400)], now=NOW)
    db.set_setting(f"balance:{bot['id']}", json.dumps({"amount": 1000, "checked_at": NOW}))
    shop = LiveShop(db, bot["id"], interval=60, seed=3)
    before = db.count_transactions(bot["id"], "payment")
    shop.step()
    shop.step()
    assert db.count_transactions(bot["id"], "payment") == before + 2
    stored = json.loads(db.get_setting(f"balance:{bot['id']}"))
    assert stored["amount"] > 1000
    shop.stop()
    assert shop._stop.is_set()


def _load_demo(db, bot):
    for name, stars, days, prefix in (
        ("Monthly", 120, 30, "sub_monthly"),
        ("Quarterly", 300, 90, "sub_quarterly"),
        ("Yearly", 1000, 365, "sub_yearly"),
    ):
        db.add_plan(bot["id"], name, stars, days, prefix)
    payload = json.loads((DEMO / "transactions_page1.json").read_text())
    ingest.ingest_transactions(db, bot["id"], payload["result"]["transactions"])
    return payload["result"]["transactions"]


def test_demo_refunds_name_the_original_charge(db, bot):
    """Telegram reuses the charge id on a refund; the fixture has to do the same."""
    _load_demo(db, bot)
    payments = {t["tg_id"] for t in db.transactions(bot["id"], kind="payment", limit=10000)}
    refunds = db.transactions(bot["id"], kind="refund", limit=10000)
    assert len(refunds) == 3
    assert {r["tg_id"] for r in refunds} <= payments


def test_demo_mrr_matches_the_terms_it_shows(db, bot):
    _load_demo(db, bot)
    now = int(time.time())
    kpis = metrics.kpis(db, bot["id"], now=now)
    active = [t for t in metrics.terms(db, bot["id"]) if t["refunded"] == 0 and t["start"] <= now < t["end"]]
    assert kpis["mrr_stars"] == round(sum(t["monthly"] for t in active), 2)
    assert kpis["active_subscribers"] == len(active)


def test_demo_shows_a_refund_of_an_older_payment_keeping_the_later_term(db, bot):
    _load_demo(db, bot)
    paid_again = db.get_subscriber(bot["id"], 1003)
    assert paid_again["status"] == "active" and paid_again["monthly_stars"] > 0
    gone = db.get_subscriber(bot["id"], 1012)
    assert gone["status"] == "refunded" and gone["monthly_stars"] == 0
