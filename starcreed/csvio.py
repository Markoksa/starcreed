"""CSV exports for the subscriber and transaction tables."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone


def _iso(ts) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d %H:%M")


def subscribers_csv(rows: list[dict]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "user_id", "username", "name", "plan", "status", "last_payment_utc", "expires_utc",
            "days_left", "monthly_stars", "payments", "stars_paid", "stars_refunded",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                row.get("user_id"),
                row.get("username") or "",
                row.get("display_name") or "",
                row.get("plan_name") or "",
                row.get("state") or row.get("status") or "",
                _iso(row.get("last_payment_at")),
                _iso(row.get("expires_at")),
                row.get("days_left", ""),
                row.get("monthly_stars", 0),
                row.get("payments", 0),
                row.get("stars_paid", 0),
                row.get("stars_refunded", 0),
            ]
        )
    return buffer.getvalue()


def transactions_csv(rows: list[dict], plan_names: dict | None = None) -> str:
    plan_names = plan_names or {}
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "date_utc", "kind", "user_id", "username", "name", "amount_stars", "currency",
            "plan", "invoice_payload", "charge_id", "refunded", "source",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                _iso(row.get("ts")),
                row.get("kind"),
                row.get("user_id") or "",
                row.get("username") or "",
                row.get("display_name") or "",
                row.get("amount"),
                row.get("currency") or "XTR",
                plan_names.get(row.get("plan_id") or "", ""),
                row.get("payload") or "",
                row.get("tg_id"),
                1 if row.get("refunded") else 0,
                row.get("source"),
            ]
        )
    return buffer.getvalue()
