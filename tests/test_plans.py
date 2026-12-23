import pytest

from starcreed import plans


def test_monthly_value_normalises_period():
    assert plans.monthly_value(120, 30) == 120.0
    assert plans.monthly_value(300, 90) == 100.0
    assert plans.monthly_value(1000, 365) == 82.19
    assert plans.monthly_value(120, 0) == 120.0


def test_match_uses_longest_prefix():
    rows = [
        {"id": "a", "payload_prefix": "sub"},
        {"id": "b", "payload_prefix": "sub_monthly"},
        {"id": "c", "payload_prefix": ""},
    ]
    assert plans.match(rows, "sub_monthly:42")["id"] == "b"
    assert plans.match(rows, "sub_yearly:42")["id"] == "a"
    assert plans.match(rows, "other")["id"] == "c"


def test_match_without_wildcard():
    rows = [{"id": "a", "payload_prefix": "sub_monthly"}]
    assert plans.match(rows, "promo") is None
    assert plans.match(rows, None) is None
    assert plans.match([], "anything") is None


def test_suggest_prefix():
    assert plans.suggest_prefix("sub_monthly:501") == "sub_monthly:"
    assert plans.suggest_prefix("plan|gold") == "plan|"
    assert plans.suggest_prefix("promo") == "promo"
    assert plans.suggest_prefix(None) == ""


@pytest.mark.parametrize(
    "stars,days,expected",
    [(0, 30, True), (-5, 30, True), (120, 0, True), (120, 400, True), (120, 30, False)],
)
def test_validate(stars, days, expected):
    assert bool(plans.validate(stars, days)) is expected
