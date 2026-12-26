import pytest

from conftest import NOW, add_plans, ingest_payments, tx, withdrawal
from starcreed import metrics
from starcreed.ingest import DAY


@pytest.fixture
def scenario(db, bot):
    """U1 lapsed 10 days ago, U2 active monthly, U3 active yearly, U4 expires in 5 days."""
    add_plans(db, bot["id"])
    ingest_payments(
        db,
        bot["id"],
        [
            tx(1, 120, NOW - 40 * DAY, payload="sub_monthly:1"),
            tx(2, 120, NOW - 5 * DAY, payload="sub_monthly:2"),
            tx(3, 1000, NOW - 3 * DAY, payload="sub_yearly:3", period_days=365),
            tx(4, 120, NOW - 25 * DAY, payload="sub_monthly:4"),
        ],
    )
    return db, bot["id"]


def test_kpis(scenario):
    db, bot_id = scenario
    k = metrics.kpis(db, bot_id, now=NOW, days=30)
    assert k["active_subscribers"] == 3
    assert k["mrr_stars"] == pytest.approx(120 + 82.19 + 120, abs=0.01)
    assert k["expiring_7d"] == 1
    assert k["expiring_7d_stars"] == pytest.approx(120)
    assert k["revenue_stars"] == 120 + 1000 + 120
    assert k["payments_count"] == 3
    assert k["refunds_count"] == 0
    assert k["arpu_stars"] == pytest.approx((120 + 82.19 + 120) / 3, abs=0.01)
    assert k["total_subscribers"] == 4


def test_churn_uses_actives_at_window_start(scenario):
    db, bot_id = scenario
    churn = metrics.churn_window(db, bot_id, NOW, 30)
    assert churn["base"] == 1          # only U1 was active when the window opened
    assert churn["count"] == 1         # and it lapsed without renewing
    assert churn["rate"] == 100.0
    assert churn["stars"] == pytest.approx(120)


def test_renewed_subscriber_is_not_churn(db, bot):
    add_plans(db, bot["id"])
    ingest_payments(db, bot["id"], [tx(9, 120, NOW - 35 * DAY, payload="sub_monthly:9")])
    ingest_payments(db, bot["id"], [tx(9, 120, NOW - 6 * DAY, payload="sub_monthly:9")])
    churn = metrics.churn_window(db, bot["id"], NOW, 30)
    assert churn["count"] == 0
    assert churn["base"] == 1


def test_terms_extend_on_early_renewal(db, bot):
    add_plans(db, bot["id"])
    ingest_payments(db, bot["id"], [tx(5, 120, NOW - 20 * DAY, payload="sub_monthly:5")])
    ingest_payments(db, bot["id"], [tx(5, 120, NOW - 5 * DAY, payload="sub_monthly:5")])
    rows = metrics.terms(db, bot["id"])
    assert len(rows) == 2
    assert rows[0]["end"] == NOW - 20 * DAY + 30 * DAY
    assert rows[1]["start"] == rows[0]["end"]
    assert rows[1]["end"] == rows[0]["end"] + 30 * DAY


def test_revenue_series_buckets(scenario):
    db, bot_id = scenario
    series = metrics.revenue_series(db, bot_id, now=NOW, days=30)
    assert len(series) == 30
    assert sum(row["stars"] for row in series) == 120 + 1000 + 120
    assert sum(row["payments"] for row in series) == 3


def test_revenue_series_includes_refunds(scenario):
    db, bot_id = scenario
    ingest_payments(db, bot_id, [tx(2, -120, NOW - DAY, payload="sub_monthly:2", txid="chg_2_refund")])
    series = metrics.revenue_series(db, bot_id, now=NOW, days=30)
    assert sum(row["refunds"] for row in series) == 120


def test_by_plan_groups_and_sorts(scenario):
    db, bot_id = scenario
    rows = metrics.by_plan(db, bot_id, now=NOW, days=30)
    assert [row["name"] for row in rows] == ["Yearly", "Monthly"]
    assert rows[0]["stars"] == 1000
    assert rows[1]["stars"] == 240
    assert rows[1]["payments"] == 2


def test_by_plan_flags_unmapped_payments(db, bot):
    ingest_payments(db, bot["id"], [tx(7, 300, NOW - 2 * DAY, payload="mystery:7")])
    rows = metrics.by_plan(db, bot["id"], now=NOW, days=30)
    assert rows[0]["name"] == "Unmapped payload"
    assert rows[0]["plan_id"] is None


def test_subscriber_rows_states(scenario):
    db, bot_id = scenario
    ingest_payments(db, bot_id, [tx(6, 120, NOW - 3 * DAY, payload="sub_monthly:6", txid="chg_6a")])
    ingest_payments(db, bot_id, [tx(6, -120, NOW - DAY, payload="sub_monthly:6", txid="chg_6a")])
    rows = metrics.subscriber_rows(db, bot_id, now=NOW)
    by_user = {row["user_id"]: row for row in rows}
    assert by_user[1]["state"] == "expired"
    assert by_user[2]["state"] == "active"
    assert by_user[6]["state"] == "refunded"
    assert by_user[2]["days_left"] == 25
    assert by_user[3]["plan_name"] == "Yearly"


def test_subscriber_filter_and_search(scenario):
    db, bot_id = scenario
    assert len(metrics.subscriber_rows(db, bot_id, now=NOW, status="active")) == 3
    assert len(metrics.subscriber_rows(db, bot_id, now=NOW, status="expired")) == 1
    found = metrics.subscriber_rows(db, bot_id, now=NOW, query="user3")
    assert len(found) == 1 and found[0]["user_id"] == 3
    assert metrics.subscriber_rows(db, bot_id, now=NOW, query="nobody") == []


def test_mrr_movement(scenario):
    db, bot_id = scenario
    movement = metrics.mrr_movement(db, bot_id, NOW, 30)
    assert movement["new_count"] == 3
    assert movement["new_stars"] == pytest.approx(120 + 82.19 + 120, abs=0.01)
    assert movement["churned_count"] == 1
    assert movement["churned_stars"] == pytest.approx(120)
    assert movement["net_stars"] == pytest.approx(202.19, abs=0.01)


def test_telegram_side_reports_balance_and_withdrawals(scenario):
    db, bot_id = scenario
    db.set_setting(f"balance:{bot_id}", '{"amount": 18420, "checked_at": 1766000000}')
    ingest_payments(db, bot_id, [withdrawal(9000, NOW - 35 * DAY, "succeeded"), withdrawal(4500, NOW - 2 * DAY, "pending")])
    side = metrics.telegram_side(db, bot_id)
    assert side["balance_stars"] == 18420
    assert side["withdrawn_stars"] == 9000
    assert side["pending_stars"] == 4500
    assert side["withdrawals"][0]["state"] == "pending"


def test_overview_shape(scenario):
    db, bot_id = scenario
    data = metrics.overview(db, bot_id, now=NOW, days=30)
    assert set(["kpis", "series", "by_plan", "expiring", "recent", "telegram"]).issubset(data)
    assert len(data["expiring"]) == 1
    assert data["expiring"][0]["user_id"] == 4


def test_churn_ignores_a_term_that_was_refunded_by_charge_id(db, bot):
    add_plans(db, bot["id"])
    ingest_payments(db, bot["id"], [tx(11, 120, NOW - 40 * DAY, payload="sub_monthly:11", txid="chg_11a")])
    ingest_payments(db, bot["id"], [tx(11, 120, NOW - 5 * DAY, payload="sub_monthly:11", txid="chg_11b")])
    ingest_payments(db, bot["id"], [tx(11, -120, NOW - 3 * DAY, payload="sub_monthly:11", txid="chg_11a")])
    rows = metrics.terms(db, bot["id"])
    assert [r["refunded"] for r in rows] == [1, 0]
    assert metrics.churn_window(db, bot["id"], NOW, 30)["count"] == 0


def test_mrr_follows_the_term_that_survives_a_refunded_renewal(db, bot):
    """Refunding a renewal must not zero a subscriber who still has paid days left."""
    add_plans(db, bot["id"])
    ingest_payments(db, bot["id"], [tx(12, 120, NOW - 20 * DAY, payload="sub_monthly:12", txid="chg_12a")])
    ingest_payments(db, bot["id"], [tx(12, 120, NOW - 5 * DAY, payload="sub_monthly:12", txid="chg_12b")])
    assert metrics.kpis(db, bot["id"], NOW)["mrr_stars"] == 120
    ingest_payments(db, bot["id"], [tx(12, -120, NOW - 2 * DAY, payload="sub_monthly:12", txid="chg_12b")])
    kpis = metrics.kpis(db, bot["id"], NOW)
    assert kpis["mrr_stars"] == 120
    assert kpis["active_subscribers"] == 1
    assert kpis["refunds_count"] == 1
    assert [r["state"] for r in metrics.subscriber_rows(db, bot["id"], now=NOW)] == ["active"]


def test_by_plan_counts_a_refund_against_the_plan_it_reversed(db, bot):
    monthly, yearly = add_plans(db, bot["id"])
    ingest_payments(db, bot["id"], [tx(13, 1000, NOW - 60 * DAY, payload="sub_yearly:13", period_days=365, txid="chg_13a")])
    ingest_payments(db, bot["id"], [tx(13, -1000, NOW - 2 * DAY, payload="sub_yearly:13", txid="chg_13a")])
    rows = metrics.by_plan(db, bot["id"], NOW)
    assert [(r["name"], r["stars"], r["payments"], r["refunds"], r["net"]) for r in rows] == [
        ("Yearly", 0, 0, 1000, -1000)
    ]
