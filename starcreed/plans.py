"""Plans and the payload -> plan mapping."""

from __future__ import annotations


def monthly_value(stars: int, period_days: int) -> float:
    if not period_days or period_days <= 0:
        period_days = 30
    return round(stars * 30.0 / period_days, 2)


def match(plans: list[dict], payload: str | None) -> dict | None:
    """Longest payload prefix wins; an empty prefix matches anything."""
    if not payload:
        payload = ""
    best = None
    for plan in plans:
        prefix = plan.get("payload_prefix") or ""
        if prefix and not payload.startswith(prefix):
            continue
        if best is None or len(prefix) > len(best.get("payload_prefix") or ""):
            best = plan
    return best


def suggest_prefix(payload: str | None) -> str:
    """`sub_monthly:42` -> `sub_monthly`, so the form can prefill something useful."""
    if not payload:
        return ""
    for separator in (":", "|", "=", "-", "_"):
        if separator in payload:
            head = payload.split(separator, 1)[0]
            if head:
                return head + separator
    return payload


def validate(stars: int, period_days: int) -> list[str]:
    errors = []
    if stars <= 0:
        errors.append("price must be a positive number of Stars")
    if period_days <= 0 or period_days > 366:
        errors.append("period must be between 1 and 366 days")
    return errors
