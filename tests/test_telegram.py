import json

import httpx
import pytest

from starcreed.telegram import FixtureClient, TelegramClient, TelegramError, TelegramThrottled, make_client


def mock_transport(handler):
    return httpx.MockTransport(handler)


def test_client_posts_to_method_url_and_returns_result():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"ok": True, "result": {"id": 1, "username": "shop_bot"}})

    client = TelegramClient("123:abc", transport=mock_transport(handler))
    assert client.get_me()["username"] == "shop_bot"
    assert seen["url"] == "https://api.telegram.org/bot123:abc/getMe"
    assert seen["body"] == {}


def test_client_sends_pagination_parameters():
    captured = {}

    def handler(request):
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": {"transactions": []}})

    client = TelegramClient("1:a", transport=mock_transport(handler))
    assert client.get_star_transactions(offset=100, limit=50) == []
    assert captured == {"offset": 100, "limit": 50}


def test_client_raises_on_not_ok():
    def handler(request):
        return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})

    client = TelegramClient("bad:token", transport=mock_transport(handler))
    with pytest.raises(TelegramError, match="Unauthorized"):
        client.get_me()


def test_client_reports_a_throttled_call_with_its_countdown():
    def handler(request):
        return httpx.Response(
            429,
            json={
                "ok": False,
                "error_code": 429,
                "description": "Too Many Requests: retry after 30",
                "parameters": {"retry_after": 30},
            },
        )

    client = TelegramClient("1:a", transport=mock_transport(handler))
    with pytest.raises(TelegramThrottled) as caught:
        client.get_star_transactions()
    assert caught.value.retry_after == 30
    assert "retry after 30" in str(caught.value)


def test_client_treats_a_bare_429_as_throttling():
    client = TelegramClient("1:a", transport=mock_transport(lambda request: httpx.Response(429, text="slow down")))
    with pytest.raises(TelegramThrottled):
        client.get_me()


def test_client_raises_on_network_error():
    def handler(request):
        raise httpx.ConnectError("boom")

    client = TelegramClient("1:a", transport=mock_transport(handler))
    with pytest.raises(TelegramError, match="cannot reach Telegram"):
        client.get_me()


def test_client_raises_on_non_json():
    client = TelegramClient("1:a", transport=mock_transport(lambda request: httpx.Response(502, text="<html>")))
    with pytest.raises(TelegramError):
        client.get_me()


def test_client_balance():
    client = TelegramClient(
        "1:a",
        transport=mock_transport(lambda request: httpx.Response(200, json={"ok": True, "result": {"amount": 240}})),
    )
    assert client.get_my_star_balance()["amount"] == 240


def test_fixture_client_replays_pages():
    client = FixtureClient("fixtures")
    assert client.get_me()["username"] == "fixtureshop_bot"
    first = client.get_star_transactions(offset=0, limit=3)
    assert len(first) == 3
    second = client.get_star_transactions(offset=3, limit=100)
    assert len(second) == 5
    assert client.get_star_transactions(offset=100) == []
    assert client.get_my_star_balance()["amount"] == 2450


def test_make_client_chooses_fixture_when_asked():
    assert isinstance(make_client("t", fixtures="fixtures"), FixtureClient)
    assert isinstance(make_client("t"), TelegramClient)
