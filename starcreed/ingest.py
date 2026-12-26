"""Turn Bot API transactions and updates into payments, refunds and subscriber terms."""

from __future__ import annotations

import time

from . import plans as plans_mod

DAY = 86400


def classify(amount: int, partner_type: str | None, outgoing: bool) -> str:
    if amount > 0:
        return "payment" if partner_type == "user" else "other"
    if amount < 0:
        if partner_type == "user":
            return "refund"
        if partner_type == "fragment":
            return "withdrawal"
        return "other"
    return "other"


def normalize_transaction(bot_id: str, tx: dict) -> dict | None:
    tg_id = tx.get("id")
    if not tg_id:
        return None
    amount = int(tx.get("amount") or 0)
    outgoing = amount < 0
    partner = (tx.get("receiver") if outgoing else tx.get("source")) or {}
    partner_type = partner.get("type")
    user = partner.get("user") or {}
    kind = classify(amount, partner_type, outgoing)
    return {
        "bot_id": bot_id,
        "tg_id": str(tg_id),
        "user_id": user.get("id"),
        "username": user.get("username"),
        "display_name": " ".join(filter(None, [user.get("first_name"), user.get("last_name")])) or None,
        "amount": amount,
        "nanostars": int(tx.get("nanostar_amount") or 0),
        "ts": int(tx.get("date") or 0),
        "kind": kind,
        "payload": partner.get("invoice_payload"),
        "period_days": int(partner["subscription_period"] / DAY) if partner.get("subscription_period") else None,
        "partner_type": partner_type,
        "transaction_type": partner.get("transaction_type"),
        "currency": "XTR",
        "source": "api",
        "raw": tx,
    }


def normalize_update(bot_id: str, update: dict) -> dict | None:
    message = update.get("message") or update.get("edited_message") or update.get("channel_post") or {}
    sender = message.get("from") or {}
    ts = int(message.get("date") or time.time())
    payment = message.get("successful_payment")
    if payment:
        return {
            "bot_id": bot_id,
            "tg_id": str(payment.get("telegram_payment_charge_id")),
            "user_id": sender.get("id"),
            "username": sender.get("username"),
            "display_name": " ".join(filter(None, [sender.get("first_name"), sender.get("last_name")])) or None,
            "amount": int(payment.get("total_amount") or 0),
            "nanostars": 0,
            "ts": ts,
            "kind": "payment",
            "payload": payment.get("invoice_payload"),
            "period_days": None,
            "subscription_expiration": payment.get("subscription_expiration_date"),
            "currency": payment.get("currency") or "XTR",
            "partner_type": "user",
            "transaction_type": "invoice_payment",
            "source": "update",
            "raw": update,
        }
    refund = message.get("refunded_payment")
    if refund:
        return {
            "bot_id": bot_id,
            "tg_id": str(refund.get("telegram_payment_charge_id")),
            "user_id": sender.get("id"),
            "username": sender.get("username"),
            "display_name": " ".join(filter(None, [sender.get("first_name"), sender.get("last_name")])) or None,
            "amount": -abs(int(refund.get("total_amount") or 0)),
            "nanostars": 0,
            "ts": ts,
            "kind": "refund",
            "payload": refund.get("invoice_payload"),
            "period_days": None,
            "currency": refund.get("currency") or "XTR",
            "partner_type": "user",
            "transaction_type": "invoice_payment",
            "source": "update",
            "raw": update,
        }
    return None


def _when(tx: dict) -> int:
    """The transaction's own timestamp, or 0 when the payload carries none."""
    try:
        return int(tx.get("date") or 0)
    except (TypeError, ValueError):
        return 0


def _refunded_stars(db, bot_id: str, user_id: int) -> int:
    """What this subscriber has had refunded so far, read from the refunds on file.

    Derived rather than accumulated, so replaying the same refund cannot count it twice.
    """
    row = db.one(
        "SELECT COALESCE(SUM(ABS(amount)), 0) AS total FROM transactions "
        "WHERE bot_id = ? AND user_id = ? AND kind = 'refund'",
        (bot_id, user_id),
    )
    return int((row or {}).get("total") or 0)


def _charge_already_refunded(db, bot_id: str, tg_id) -> bool:
    if not tg_id:
        return False
    row = db.one(
        "SELECT 1 AS hit FROM transactions WHERE bot_id = ? AND tg_id = ? AND kind = 'refund'",
        (bot_id, tg_id),
    )
    return row is not None


def apply_payment(db, rec: dict, plans: list[dict], now: int | None = None) -> dict:
    """Extend the subscriber's term and record what they paid."""
    now = now or int(time.time())
    if rec.get("user_id") and _charge_already_refunded(db, rec["bot_id"], rec.get("tg_id")):
        # The refund for this charge is already on file, which happens when a
        # refunded_payment webhook lands before the pull that fetches the payment.
        # Reverse it instead of putting the charge back into MRR.
        apply_refund(db, {**rec, "amount": -abs(int(rec["amount"]))})
        return db.get_subscriber(rec["bot_id"], rec["user_id"]) or {}
    plan = plans_mod.match(plans, rec.get("payload"))
    period_days = rec.get("period_days") or (plan or {}).get("period_days") or 30
    rec["plan_id"] = (plan or {}).get("id")
    existing = db.get_subscriber(rec["bot_id"], rec["user_id"]) if rec.get("user_id") else None
    start = max(rec["ts"], int((existing or {}).get("expires_at") or 0))
    expires = rec.get("subscription_expiration") or start + period_days * DAY
    if existing and existing.get("expires_at") and rec.get("subscription_expiration"):
        expires = max(expires, int(existing["expires_at"]))
    row = {
        "bot_id": rec["bot_id"],
        "user_id": rec["user_id"],
        "username": rec.get("username"),
        "display_name": rec.get("display_name"),
        "plan_id": rec.get("plan_id"),
        "status": "active",
        "last_payment_at": rec["ts"],
        "expires_at": expires,
        "monthly_stars": plans_mod.monthly_value(rec["amount"], period_days),
        "payments": int((existing or {}).get("payments") or 0) + 1,
        "stars_paid": int((existing or {}).get("stars_paid") or 0) + rec["amount"],
        "stars_refunded": _refunded_stars(db, rec["bot_id"], rec["user_id"]),
    }
    db.upsert_subscriber(row)
    return row


def rebuild_subscriber(db, bot_id: str, user_id: int) -> dict | None:
    """Rebuild one subscriber from their payment history, ignoring refunded charges.

    A refund reverses one paid term, not the person. If they still have an earlier
    term running, that term keeps them active, with its own expiry and monthly
    value; only when nothing unrefunded is left do they leave MRR. Reading the
    history instead of adjusting the row by hand also keeps the subscriber in step
    with the terms the churn and movement numbers are built from.
    """
    existing = db.get_subscriber(bot_id, user_id)
    if not existing:
        return None
    plans = {p["id"]: p for p in db.plans(bot_id)}
    payments = db.q(
        "SELECT * FROM transactions WHERE bot_id = ? AND user_id = ? AND kind = 'payment' ORDER BY ts ASC",
        (bot_id, user_id),
    )
    row = {
        "bot_id": bot_id,
        "user_id": user_id,
        "username": existing.get("username"),
        "display_name": existing.get("display_name"),
        "plan_id": existing.get("plan_id"),
        "status": "refunded",
        "last_payment_at": existing.get("last_payment_at"),
        "expires_at": existing.get("expires_at"),
        "monthly_stars": 0,
        "payments": existing.get("payments") or 0,
        "stars_paid": existing.get("stars_paid") or 0,
        "stars_refunded": _refunded_stars(db, bot_id, user_id),
    }
    end = 0
    for payment in payments:
        if payment.get("refunded"):
            continue
        plan = plans.get(payment.get("plan_id") or "") or {}
        period = payment.get("period_days") or plan.get("period_days") or 30
        start = max(int(payment["ts"]), end)
        end = int(payment.get("subscription_expiration") or start + period * DAY)
        row.update(
            {
                "plan_id": payment.get("plan_id"),
                "status": "active",
                "last_payment_at": payment["ts"],
                "expires_at": end,
                "monthly_stars": plans_mod.monthly_value(payment["amount"], period),
            }
        )
    db.upsert_subscriber(row)
    return row


def apply_refund(db, rec: dict) -> None:
    """Reverse the payment this refund names, by charge id, and only that payment.

    Telegram reuses the original charge id on a refund, so the payment being
    reversed is unambiguous. What the subscriber is left with comes from the
    charges that were not refunded.
    """
    db.mark_refunded(rec["bot_id"], rec["tg_id"])
    if rec.get("user_id"):
        rebuild_subscriber(db, rec["bot_id"], int(rec["user_id"]))


def ingest_transactions(db, bot_id: str, txs: list[dict], now: int | None = None) -> dict:
    plans = db.plans(bot_id)
    added = payments = refunds = skipped = 0
    # getStarTransactions lists the newest transaction first and a sync walks the
    # pages newest to oldest, but each transaction has to be applied after the ones
    # it builds on: a renewal extends the term before it, and a refund reverses the
    # payment it names. Applied newest first, a first pull inflates expiry and
    # leaves refunded charges in MRR. So sort the batch into history order.
    for tx in sorted(txs, key=_when):
        rec = normalize_transaction(bot_id, tx)
        if rec is None or rec["kind"] == "other":
            skipped += 1
            continue
        if rec["kind"] in ("payment", "refund"):
            # A refund carries the payload of the payment it reverses, so it can be
            # attributed to the same plan and shown next to it in the table.
            plan = plans_mod.match(plans, rec.get("payload"))
            rec["plan_id"] = (plan or {}).get("id")
            if rec["kind"] == "payment" and not rec.get("period_days") and plan:
                rec["period_days"] = plan["period_days"]
        if not db.add_transaction(rec):
            if rec["kind"] == "payment" and rec.get("subscription_expiration"):
                _upgrade_expiry(db, rec)
            skipped += 1
            continue
        added += 1
        if rec["kind"] == "payment" and rec.get("user_id"):
            apply_payment(db, rec, plans, now=now)
            payments += 1
        elif rec["kind"] == "refund":
            apply_refund(db, rec)
            refunds += 1
    return {"added": added, "payments": payments, "refunds": refunds, "skipped": skipped}


def _upgrade_expiry(db, rec: dict) -> None:
    """An update can carry the exact expiry a plain transaction lacks; keep the better value."""
    existing = db.find_transaction(rec["bot_id"], rec["tg_id"], "payment")
    if not existing or existing.get("subscription_expiration"):
        return
    db.x(
        "UPDATE transactions SET subscription_expiration = ? WHERE id = ?",
        (rec["subscription_expiration"], existing["id"]),
    )
    if rec.get("user_id"):
        subscriber = db.get_subscriber(rec["bot_id"], rec["user_id"])
        if subscriber:
            db.x(
                "UPDATE subscribers SET expires_at = ? WHERE id = ?",
                (max(int(subscriber.get("expires_at") or 0), int(rec["subscription_expiration"])), subscriber["id"]),
            )


def _remap_kind(db, bot_id: str, plans: list[dict], kind: str) -> int:
    changed = 0
    for tx in db.transactions(bot_id, kind=kind, limit=100000):
        plan_id = (plans_mod.match(plans, tx.get("payload")) or {}).get("id")
        if plan_id != tx.get("plan_id"):
            db.x("UPDATE transactions SET plan_id = ? WHERE id = ?", (plan_id, tx["id"]))
            changed += 1
    return changed


def remap_transactions(db, bot_id: str) -> int:
    """Re-match stored payments and refunds to plans after plans are added or edited.

    Real usage connects the bot first and defines plans second, so this keeps the
    history from staying "unmapped" forever.
    """
    plans = db.plans(bot_id)
    changed = _remap_kind(db, bot_id, plans, "payment")
    changed += _remap_kind(db, bot_id, plans, "refund")
    for sub in db.subscribers(bot_id):
        last = db.one(
            "SELECT * FROM transactions WHERE bot_id = ? AND user_id = ? AND kind = 'payment' "
            "ORDER BY ts DESC LIMIT 1",
            (bot_id, sub["user_id"]),
        )
        if not last:
            continue
        plan = plans_mod.match(plans, last.get("payload"))
        period = last.get("period_days") or (plan or {}).get("period_days") or 30
        db.x(
            "UPDATE subscribers SET plan_id = ?, monthly_stars = ? WHERE id = ?",
            ((plan or {}).get("id"), plans_mod.monthly_value(last["amount"], period), sub["id"]),
        )
    return changed


def ingest_update(db, bot_id: str, update: dict, now: int | None = None) -> dict:
    rec = normalize_update(bot_id, update)
    if rec is None:
        return {"added": False, "reason": "no successful_payment or refunded_payment in update"}
    plans = db.plans(bot_id)
    if rec["kind"] in ("payment", "refund"):
        plan = plans_mod.match(plans, rec.get("payload"))
        rec["plan_id"] = (plan or {}).get("id")
        if rec["kind"] == "payment" and not rec.get("period_days") and plan:
            rec["period_days"] = plan["period_days"]
    if not db.add_transaction(rec):
        if rec["kind"] == "payment" and rec.get("subscription_expiration"):
            _upgrade_expiry(db, rec)
        return {"added": False, "reason": "already recorded", "kind": rec["kind"]}
    if rec["kind"] == "payment" and rec.get("user_id"):
        apply_payment(db, rec, plans, now=now)
    elif rec["kind"] == "refund":
        apply_refund(db, rec)
    return {"added": True, "kind": rec["kind"], "amount": rec["amount"]}
