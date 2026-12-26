import pytest

from conftest import NOW, add_plans, ingest_payments, tx, withdrawal
from starcreed import ingest
from starcreed.ingest import DAY

UPD = {
    "update_id": 1,
    "message": {
        "message_id": 5,
        "date": NOW - 3 * DAY,
        "from": {"id": 900, "is_bot": False, "first_name": "Mira", "username": "mira"},
        "successful_payment": {
            "currency": "XTR",
            "total_amount": 120,
            "invoice_payload": "sub_monthly:900",
            "subscription_expiration_date": NOW + 40 * DAY,
            "is_recurring": True,
            "is_first_recurring": True,
            "telegram_payment_charge_id": "chg_900a",
            "provider_payment_charge_id": "prov_900a",
        },
    },
}


def test_classify():
    assert ingest.classify(120, "user", False) == "payment"
    assert ingest.classify(-120, "user", True) == "refund"
    assert ingest.classify(-9000, "fragment", True) == "withdrawal"
    assert ingest.classify(-1, "telegram_ads", True) == "other"
    assert ingest.classify(5, "chat", False) == "other"


def test_normalize_transaction_reads_partner_fields():
    row = ingest.normalize_transaction("bot", tx(501, 300, NOW, payload="sub_quarterly:501", period_days=90, username="ali", name="Ali"))
    assert row["tg_id"].startswith("chg_501")
    assert row["amount"] == 300
    assert row["user_id"] == 501
    assert row["username"] == "ali"
    assert row["display_name"] == "Ali"
    assert row["payload"] == "sub_quarterly:501"
    assert row["period_days"] == 90
    assert row["kind"] == "payment"


def test_normalize_refund_uses_receiver():
    row = ingest.normalize_transaction("bot", tx(501, -120, NOW))
    assert row["kind"] == "refund" and row["amount"] == -120 and row["user_id"] == 501


def test_normalize_skips_transaction_without_id():
    assert ingest.normalize_transaction("bot", {"amount": 5, "date": NOW}) is None


def test_normalize_update_payment_and_refund():
    payment = ingest.normalize_update("bot", UPD)
    assert payment["kind"] == "payment"
    assert payment["tg_id"] == "chg_900a"
    assert payment["subscription_expiration"] == NOW + 40 * DAY
    assert payment["source"] == "update"
    refund_update = {
        "message": {
            "date": NOW,
            "from": {"id": 900},
            "refunded_payment": {"currency": "XTR", "total_amount": 120, "telegram_payment_charge_id": "chg_900a"},
        }
    }
    refund = ingest.normalize_update("bot", refund_update)
    assert refund["kind"] == "refund" and refund["amount"] == -120


def test_normalize_update_ignores_other_updates():
    assert ingest.normalize_update("bot", {"message": {"date": NOW, "text": "hi"}}) is None


def test_payment_creates_active_subscriber(db, bot):
    ingest_payments(db, bot["id"], [tx(501, 120, NOW - 10 * DAY)])
    sub = db.get_subscriber(bot["id"], 501)
    assert sub["status"] == "active"
    assert sub["expires_at"] == NOW - 10 * DAY + 30 * DAY
    assert sub["monthly_stars"] == 120
    assert sub["payments"] == 1 and sub["stars_paid"] == 120


def test_renewal_extends_from_previous_expiry(db, bot):
    ingest_payments(db, bot["id"], [tx(501, 120, NOW - 10 * DAY)])
    ingest_payments(db, bot["id"], [tx(501, 120, NOW - 5 * DAY)])
    sub = db.get_subscriber(bot["id"], 501)
    assert sub["expires_at"] == NOW - 10 * DAY + 60 * DAY
    assert sub["payments"] == 2 and sub["stars_paid"] == 240


def test_duplicate_transaction_is_not_counted_twice(db, bot):
    row = tx(501, 120, NOW - 10 * DAY)
    assert ingest_payments(db, bot["id"], [row])["added"] == 1
    second = ingest_payments(db, bot["id"], [row])
    assert second["added"] == 0 and second["skipped"] == 1
    assert db.get_subscriber(bot["id"], 501)["payments"] == 1


def test_yearly_plan_normalises_monthly_value(db, bot):
    add_plans(db, bot["id"])
    ingest_payments(db, bot["id"], [tx(502, 1000, NOW - 3 * DAY, payload="sub_yearly:502", period_days=365)])
    sub = db.get_subscriber(bot["id"], 502)
    assert sub["monthly_stars"] == 82.19
    assert sub["expires_at"] == NOW - 3 * DAY + 365 * DAY


def test_update_sets_exact_expiry(db, bot):
    add_plans(db, bot["id"])
    ingest.ingest_update(db, bot["id"], UPD, now=NOW)
    sub = db.get_subscriber(bot["id"], 900)
    assert sub["expires_at"] == NOW + 40 * DAY
    assert sub["plan_id"] is not None


def test_update_after_api_transaction_upgrades_expiry(db, bot):
    add_plans(db, bot["id"])
    api_row = tx(900, 120, NOW - 3 * DAY, payload="sub_monthly:900", txid="chg_900a")
    ingest_payments(db, bot["id"], [api_row])
    assert db.get_subscriber(bot["id"], 900)["expires_at"] == NOW - 3 * DAY + 30 * DAY
    result = ingest.ingest_update(db, bot["id"], UPD, now=NOW)
    assert result["added"] is False
    assert db.get_subscriber(bot["id"], 900)["expires_at"] == NOW + 40 * DAY
    stored = db.find_transaction(bot["id"], "chg_900a")
    assert stored["subscription_expiration"] == NOW + 40 * DAY


def test_refund_reverses_payment_and_moves_subscriber_out_of_mrr(db, bot):
    ingest_payments(db, bot["id"], [tx(503, 120, NOW - 10 * DAY, txid="chg_503a")])
    ingest_payments(db, bot["id"], [tx(503, -120, NOW - 2 * DAY, txid="chg_503a")])
    sub = db.get_subscriber(bot["id"], 503)
    assert sub["status"] == "refunded"
    assert sub["monthly_stars"] == 0
    assert sub["stars_refunded"] == 120
    assert db.find_transaction(bot["id"], "chg_503a")["refunded"] == 1


def test_refund_for_unknown_user_is_stored_without_subscriber(db, bot):
    ingest_payments(db, bot["id"], [tx(777, -120, NOW)])
    assert db.get_subscriber(bot["id"], 777) is None
    assert db.count_transactions(bot["id"], "refund") == 1


def test_withdrawal_is_recorded_but_not_revenue(db, bot):
    ingest_payments(db, bot["id"], [withdrawal(9000, NOW - DAY)])
    assert db.count_transactions(bot["id"], "withdrawal") == 1
    assert db.count_transactions(bot["id"], "payment") == 0


def test_unmapped_payload_then_remap_after_plan_created(db, bot):
    ingest_payments(db, bot["id"], [tx(504, 120, NOW - 4 * DAY, payload="sub_monthly:504")])
    assert db.get_subscriber(bot["id"], 504)["plan_id"] is None
    plan = db.add_plan(bot["id"], "Monthly", 120, 30, "sub_monthly")
    changed = ingest.remap_transactions(db, bot["id"])
    assert changed >= 1
    assert db.get_subscriber(bot["id"], 504)["plan_id"] == plan["id"]


def test_ingest_transactions_counts(db, bot):
    rows = [
        tx(501, 120, NOW - 9 * DAY),
        tx(502, 120, NOW - 8 * DAY),
        tx(501, -120, NOW - 7 * DAY),
        {"id": "odd", "amount": 0, "date": NOW, "source": {"type": "other"}},
    ]
    result = ingest_payments(db, bot["id"], rows)
    assert result["added"] == 3
    assert result["payments"] == 2
    assert result["refunds"] == 1
    assert result["skipped"] == 1


def test_refunding_an_older_payment_keeps_the_later_term(db, bot):
    add_plans(db, bot["id"])
    ingest_payments(db, bot["id"], [tx(700, 120, NOW - 20 * DAY, payload="sub_monthly:700", txid="chg_700a")])
    ingest_payments(db, bot["id"], [tx(700, 120, NOW - 5 * DAY, payload="sub_monthly:700", txid="chg_700b")])
    ingest_payments(db, bot["id"], [tx(700, -120, NOW - 2 * DAY, payload="sub_monthly:700", txid="chg_700a")])
    sub = db.get_subscriber(bot["id"], 700)
    assert sub["status"] == "active"
    assert sub["monthly_stars"] == 120
    assert sub["stars_refunded"] == 120
    assert db.find_transaction(bot["id"], "chg_700a")["refunded"] == 1
    assert db.find_transaction(bot["id"], "chg_700b")["refunded"] == 0


def test_refunding_a_renewal_keeps_the_term_that_is_still_running(db, bot):
    """The refund takes back the renewal, not the days they already paid for."""
    add_plans(db, bot["id"])
    ingest_payments(db, bot["id"], [tx(701, 120, NOW - 20 * DAY, payload="sub_monthly:701", txid="chg_701a")])
    ingest_payments(db, bot["id"], [tx(701, 120, NOW - 5 * DAY, payload="sub_monthly:701", txid="chg_701b")])
    ingest_payments(db, bot["id"], [tx(701, -120, NOW - 2 * DAY, payload="sub_monthly:701", txid="chg_701b")])
    sub = db.get_subscriber(bot["id"], 701)
    assert sub["status"] == "active"
    assert sub["monthly_stars"] == 120
    assert sub["expires_at"] == NOW + 10 * DAY
    assert sub["stars_refunded"] == 120


def test_newest_first_batch_leaves_refunded_charge_out_of_mrr(db, bot):
    """getStarTransactions lists the newest transaction first, so a refund arrives
    before the payment it reverses. The batch must be applied in history order."""
    add_plans(db, bot["id"])
    ingest_payments(
        db,
        bot["id"],
        [
            tx(702, -120, NOW - 2 * DAY, payload="sub_monthly:702", txid="chg_702a"),
            tx(702, 120, NOW - 20 * DAY, payload="sub_monthly:702", txid="chg_702a"),
        ],
    )
    sub = db.get_subscriber(bot["id"], 702)
    assert sub["status"] == "refunded"
    assert sub["monthly_stars"] == 0
    assert sub["stars_refunded"] == 120
    assert db.find_transaction(bot["id"], "chg_702a", "payment")["refunded"] == 1


def test_newest_first_batch_extends_the_term_the_renewal_follows(db, bot):
    add_plans(db, bot["id"])
    ingest_payments(
        db,
        bot["id"],
        [
            tx(703, 120, NOW - 5 * DAY, payload="sub_monthly:703", txid="chg_703b"),
            tx(703, 120, NOW - 20 * DAY, payload="sub_monthly:703", txid="chg_703a"),
        ],
    )
    sub = db.get_subscriber(bot["id"], 703)
    assert sub["expires_at"] == NOW + 40 * DAY
    assert sub["payments"] == 2
    assert sub["monthly_stars"] == 120


def test_payment_arriving_after_its_refund_stays_out_of_mrr(db, bot):
    """A refunded_payment webhook can land before the pull that fetches the payment."""
    add_plans(db, bot["id"])
    ingest_payments(db, bot["id"], [tx(704, -120, NOW - 2 * DAY, payload="sub_monthly:704", txid="chg_704a")])
    ingest_payments(db, bot["id"], [tx(704, 120, NOW - 20 * DAY, payload="sub_monthly:704", txid="chg_704a")])
    assert db.get_subscriber(bot["id"], 704) is None
    assert db.find_transaction(bot["id"], "chg_704a", "payment")["refunded"] == 1
    assert db.count_transactions(bot["id"], "refund") == 1


def test_refund_keeps_the_plan_it_reverses(db, bot):
    monthly, yearly = add_plans(db, bot["id"])
    ingest_payments(db, bot["id"], [tx(720, 1000, NOW - 60 * DAY, payload="sub_yearly:720", period_days=365, txid="chg_720a")])
    ingest_payments(db, bot["id"], [tx(720, -1000, NOW - 2 * DAY, payload="sub_yearly:720", txid="chg_720a")])
    refund = db.one("SELECT * FROM transactions WHERE bot_id = ? AND kind = 'refund'", (bot["id"],))
    assert refund["plan_id"] == yearly["id"]
    assert db.find_transaction(bot["id"], "chg_720a", "payment")["plan_id"] == yearly["id"]


def test_remap_attributes_a_refund_to_a_plan_added_later(db, bot):
    ingest_payments(db, bot["id"], [tx(721, -300, NOW - 2 * DAY, payload="sub_quarterly:721", txid="chg_721a")])
    refund = db.one("SELECT * FROM transactions WHERE bot_id = ? AND kind = 'refund'", (bot["id"],))
    assert refund["plan_id"] is None
    plan = db.add_plan(bot["id"], "Quarterly", 300, 90, "sub_quarterly")
    ingest.remap_transactions(db, bot["id"])
    refund = db.one("SELECT * FROM transactions WHERE bot_id = ? AND kind = 'refund'", (bot["id"],))
    assert refund["plan_id"] == plan["id"]
