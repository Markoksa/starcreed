"""The numbers: MRR, active subscribers, expiring, refunds, churn, revenue by plan."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone

DAY = 86400


def _day(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def active_subscribers(db, bot_id: str, now: int) -> list[dict]:
    rows = db.subscribers(bot_id)
    return [r for r in rows if r.get("status") == "active" and int(r.get("expires_at") or 0) > now]


def kpis(db, bot_id: str, now: int | None = None, days: int = 30) -> dict:
    now = now or int(time.time())
    since = now - days * DAY
    subs = db.subscribers(bot_id)
    active = active_subscribers(db, bot_id, now)
    mrr = round(sum(float(r.get("monthly_stars") or 0) for r in active), 2)
    expiring = [r for r in active if int(r["expires_at"]) <= now + 7 * DAY]
    txs = db.transactions(bot_id, limit=100000)
    payments = [t for t in txs if t["kind"] == "payment" and t["ts"] >= since]
    refunds = [t for t in txs if t["kind"] == "refund" and t["ts"] >= since]
    revenue = sum(t["amount"] for t in payments)
    refunded = sum(abs(t["amount"]) for t in refunds)
    churn = churn_window(db, bot_id, now, days)
    currencies: dict[str, int] = {}
    for t in payments:
        code = t.get("currency") or "XTR"
        currencies[code] = currencies.get(code, 0) + t["amount"]
    return {
        "mrr_stars": mrr,
        "active_subscribers": len(active),
        "expiring_7d": len(expiring),
        "expiring_7d_stars": round(sum(float(r.get("monthly_stars") or 0) for r in expiring), 2),
        "refunds_count": len(refunds),
        "refunds_stars": refunded,
        "revenue_stars": revenue,
        "net_stars": revenue - refunded,
        "payments_count": len(payments),
        "churn_count": churn["count"],
        "churn_rate": churn["rate"],
        "churn_base": churn["base"],
        "arpu_stars": round(mrr / len(active), 2) if active else 0.0,
        "total_subscribers": len(subs),
        "currencies": currencies,
        "movement": mrr_movement(db, bot_id, now, days),
        "window_days": days,
    }


def terms(db, bot_id: str) -> list[dict]:
    """Rebuild each paid term from payment history: [start, end) per payment.

    A renewal that arrives early extends from the current end, not from the
    payment date, which is how Telegram bills subscriptions.
    """
    plans = {p["id"]: p for p in db.plans(bot_id)}
    payments = [t for t in db.transactions(bot_id, kind="payment", limit=100000) if t.get("user_id")]
    payments.sort(key=lambda t: t["ts"])
    refunds = [t for t in db.transactions(bot_id, kind="refund", limit=100000) if t.get("user_id")]
    ends: dict[int, int] = {}
    out: list[dict] = []
    for tx in payments:
        user_id = int(tx["user_id"])
        start = max(int(tx["ts"]), ends.get(user_id, 0))
        period_days = tx.get("period_days") or (plans.get(tx.get("plan_id") or "") or {}).get("period_days") or 30
        end = int(tx.get("subscription_expiration") or start + int(period_days) * DAY)
        ends[user_id] = end
        out.append(
            {
                "user_id": user_id,
                "start": start,
                "end": end,
                "stars": int(tx["amount"]),
                "tg_id": tx.get("tg_id"),
                "plan_id": tx.get("plan_id"),
                "monthly": round(int(tx["amount"]) * 30.0 / max(1.0, (end - start) / DAY), 2),
                "refunded": 0,
            }
        )
    for refund in refunds:
        for term in out:
            if term["user_id"] == int(refund["user_id"]) and term["tg_id"] == refund.get("tg_id"):
                term["refunded"] = 1
                break
    return out


def churn_window(db, bot_id: str, now: int, days: int = 30) -> dict:
    """Churn the way RevenueCat defines it: losses over actives at the start of the window."""
    window_start = now - days * DAY
    rows = terms(db, bot_id)
    last_term: dict[int, dict] = {}
    for term in rows:
        last_term[term["user_id"]] = term
    active_at_start = [t for t in rows if t["start"] <= window_start < t["end"]]
    ended = [
        t for t in rows
        if window_start < t["end"] <= now and last_term.get(t["user_id"]) is t
    ]
    churned = [t for t in ended if t["refunded"] == 0]
    base = len(active_at_start)
    return {
        "count": len(churned),
        "base": base,
        "rate": round(len(churned) / base * 100, 1) if base else 0.0,
        "stars": round(sum(t["monthly"] for t in churned), 2),
        "subscribers": [{"user_id": t["user_id"], "expires_at": t["end"]} for t in churned],
    }


def mrr_movement(db, bot_id: str, now: int, days: int = 30) -> dict:
    """Where MRR came from inside the window: new terms, churned terms, net."""
    window_start = now - days * DAY
    rows = terms(db, bot_id)
    new = [t for t in rows if window_start <= t["start"] <= now]
    churned = churn_window(db, bot_id, now, days)
    new_mrr = round(sum(t["monthly"] for t in new if t["refunded"] == 0), 2)
    return {
        "new_stars": new_mrr,
        "new_count": len([t for t in new if t["refunded"] == 0]),
        "churned_stars": churned["stars"],
        "churned_count": churned["count"],
        "net_stars": round(new_mrr - churned["stars"], 2),
    }


def revenue_series(db, bot_id: str, now: int | None = None, days: int = 30) -> list[dict]:
    now = now or int(time.time())
    start_day = _day(now - (days - 1) * DAY)
    buckets: dict[str, dict] = {}
    for offset in range(days):
        label = _day(now - (days - 1 - offset) * DAY)
        buckets[label] = {"date": label, "stars": 0, "refunds": 0, "payments": 0}
    for tx in db.transactions(bot_id, limit=100000):
        label = _day(tx["ts"])
        if label < start_day or label not in buckets:
            continue
        if tx["kind"] == "payment":
            buckets[label]["stars"] += tx["amount"]
            buckets[label]["payments"] += 1
        elif tx["kind"] == "refund":
            buckets[label]["refunds"] += abs(tx["amount"])
    return list(buckets.values())


def by_plan(db, bot_id: str, now: int | None = None, days: int = 30) -> list[dict]:
    now = now or int(time.time())
    since = now - days * DAY
    plans = {p["id"]: p for p in db.plans(bot_id)}
    totals: dict[str, dict] = {}

    def entry_for(tx: dict) -> dict:
        key = tx.get("plan_id") or "unmapped"
        return totals.setdefault(
            key,
            {
                "plan_id": tx.get("plan_id"),
                "name": plans.get(key, {}).get("name", "Unmapped payload"),
                "stars": 0,
                "payments": 0,
                "refunds": 0,
            },
        )

    for tx in db.transactions(bot_id, kind="payment", limit=100000):
        if tx["ts"] < since:
            continue
        entry = entry_for(tx)
        entry["stars"] += tx["amount"]
        entry["payments"] += 1
    # A refund is revenue too, in the other direction: a plan whose only movement in
    # the window is a refund still belongs in the table.
    for tx in db.transactions(bot_id, kind="refund", limit=100000):
        if tx["ts"] < since:
            continue
        entry_for(tx)["refunds"] += abs(tx["amount"])
    rows = list(totals.values())
    for row in rows:
        row["net"] = row["stars"] - row["refunds"]
    rows.sort(key=lambda r: r["stars"], reverse=True)
    return rows


def subscriber_rows(db, bot_id: str, now: int | None = None, status: str | None = None, query: str | None = None) -> list[dict]:
    now = now or int(time.time())
    plans = {p["id"]: p for p in db.plans(bot_id)}
    rows = []
    for sub in db.subscribers(bot_id):
        state = sub.get("status") or "active"
        if state == "active" and int(sub.get("expires_at") or 0) <= now:
            state = "expired"
        if status and status != "all" and state != status:
            continue
        if query:
            needle = query.lower().lstrip("@")
            haystack = f"{sub.get('username') or ''} {sub.get('display_name') or ''} {sub.get('user_id')}".lower()
            if needle not in haystack:
                continue
        plan = plans.get(sub.get("plan_id") or "")
        rows.append(
            {
                **sub,
                "state": state,
                "plan_name": plan["name"] if plan else "Unmapped payload",
                "days_left": max(0, int((int(sub.get("expires_at") or 0) - now) / DAY)),
            }
        )
    rows.sort(key=lambda r: (-int(r.get("expires_at") or 0), r.get("display_name") or ""))
    return rows


def withdrawals(db, bot_id: str, limit: int = 20) -> list[dict]:
    """Fragment withdrawals: pending, succeeded (with the Fragment URL) or failed."""
    out = []
    for tx in db.transactions(bot_id, kind="withdrawal", limit=limit):
        try:
            raw = json.loads(tx.get("raw") or "{}")
        except ValueError:
            raw = {}
        state = ((raw.get("receiver") or {}).get("withdrawal_state") or {})
        out.append(
            {
                "ts": tx["ts"],
                "stars": abs(int(tx["amount"])),
                "state": state.get("type") or "unknown",
                "url": state.get("url"),
                "date": state.get("date"),
            }
        )
    return out


def telegram_side(db, bot_id: str) -> dict:
    import json as _json

    stored = db.get_setting(f"balance:{bot_id}")
    balance = _json.loads(stored) if stored else {"amount": None, "checked_at": None}
    rows = withdrawals(db, bot_id)
    paid = sum(r["stars"] for r in rows if r["state"] == "succeeded")
    pending = sum(r["stars"] for r in rows if r["state"] == "pending")
    return {
        "balance_stars": balance.get("amount"),
        "balance_checked_at": balance.get("checked_at"),
        "withdrawals": rows,
        "withdrawn_stars": paid,
        "pending_stars": pending,
    }


def overview(db, bot_id: str, now: int | None = None, days: int = 30) -> dict:
    now = now or int(time.time())
    kpi = kpis(db, bot_id, now, days)
    return {
        "kpis": kpi,
        "series": revenue_series(db, bot_id, now, days),
        "by_plan": by_plan(db, bot_id, now, days),
        "expiring": [
            {
                "user_id": r["user_id"],
                "name": r.get("display_name") or r.get("username") or str(r["user_id"]),
                "username": r.get("username"),
                "expires_at": r.get("expires_at"),
                "days_left": max(0, int((int(r.get("expires_at") or 0) - now) / DAY)),
                "monthly_stars": r.get("monthly_stars"),
            }
            for r in sorted(active_subscribers(db, bot_id, now), key=lambda r: int(r.get("expires_at") or 0))
            if int(r.get("expires_at") or 0) <= now + 7 * DAY
        ],
        "recent": db.transactions(bot_id, limit=12),
        "telegram": telegram_side(db, bot_id),
        "generated_at": now,
    }
