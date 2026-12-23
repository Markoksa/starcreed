import json

from conftest import NOW, add_plans, tx
from starcreed import ingest
from starcreed.demo import LiveShop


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
