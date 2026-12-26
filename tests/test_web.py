import json

import pytest


def connect(client, token="123:fixture", name=None):
    response = client.post("/api/bots", json={"token": token, "name": name})
    assert response.status_code == 200, response.text
    return response.json()["bot"]


def test_api_requires_auth(client):
    for path in ("/api/me", "/api/bots", "/api/overview", "/api/subscribers", "/api/plans", "/api/audit" if False else "/api/transactions"):
        assert client.get(path).status_code == 401, path


def test_login_rejects_wrong_password(client):
    assert client.post("/api/login", json={"username": "admin", "password": "nope"}).status_code == 401
    assert client.post("/api/login", json={"username": "ghost", "password": "nope"}).status_code == 401


def test_login_then_me(client):
    assert client.post("/api/login", json={"username": "admin", "password": "correct-horse-battery-9"}).status_code == 200
    body = client.get("/api/me").json()
    assert body["user"] == "admin" and body["fixtures"] is True


def test_login_is_throttled_after_five_failures(client):
    for _ in range(5):
        assert client.post("/api/login", json={"username": "admin", "password": "wrong"}).status_code == 401
    assert client.post("/api/login", json={"username": "admin", "password": "wrong"}).status_code == 429
    assert client.post("/api/login", json={"username": "admin", "password": "correct-horse-battery-9"}).status_code == 429


def test_logout_clears_session(logged_in):
    assert logged_in.post("/api/logout").status_code == 200
    assert logged_in.get("/api/me").status_code == 401


def test_connect_bot_pulls_first_sync(logged_in):
    bot = connect(logged_in, name="Fixture Shop")
    assert bot["username"] == "fixtureshop_bot"
    assert bot["token_hint"].startswith("…")
    bots = logged_in.get("/api/bots").json()["bots"]
    assert len(bots) == 1
    assert bots[0]["last_error"] is None


def test_connect_bot_rejects_empty_token(logged_in):
    assert logged_in.post("/api/bots", json={"token": ""}).status_code == 400


def test_overview_shape(logged_in):
    connect(logged_in)
    data = logged_in.get("/api/overview?days=30").json()
    assert data["kpis"]["active_subscribers"] >= 3
    assert data["kpis"]["mrr_stars"] > 0
    assert len(data["series"]) == 30
    assert data["bot"]["username"] == "fixtureshop_bot"
    assert "telegram" in data


def test_overview_rejects_bad_window(logged_in):
    connect(logged_in)
    assert logged_in.get("/api/overview?days=2").status_code == 422


def test_overview_without_bot_is_404(logged_in):
    assert logged_in.get("/api/overview").status_code == 404


def test_unknown_bot_is_404(logged_in):
    connect(logged_in)
    assert logged_in.get("/api/overview?bot_id=bot_nope").status_code == 404


def test_subscribers_list_and_filters(logged_in):
    connect(logged_in)
    rows = logged_in.get("/api/subscribers").json()["subscribers"]
    assert len(rows) == 5
    active = logged_in.get("/api/subscribers?status=active").json()["subscribers"]
    assert all(row["state"] == "active" for row in active)
    refunded = logged_in.get("/api/subscribers?status=refunded").json()["subscribers"]
    assert [row["user_id"] for row in refunded] == [503]
    assert logged_in.get("/api/subscribers?q=ali").json()["count"] == 1


def test_transactions_and_kind_filter(logged_in):
    connect(logged_in)
    everything = logged_in.get("/api/transactions").json()
    assert everything["count"] == 8
    refunds = logged_in.get("/api/transactions?kind=refund").json()
    assert refunds["count"] == 1
    assert refunds["transactions"][0]["amount"] == -120


def test_plans_crud_and_remap(logged_in):
    connect(logged_in)
    created = logged_in.post("/api/plans", json={"name": "Monthly", "stars": 120, "period_days": 30, "payload_prefix": "sub_monthly"}).json()["plan"]
    assert created["monthly_stars"] == 120
    plans = logged_in.get("/api/plans").json()["plans"]
    assert len(plans) == 1
    by_plan = logged_in.get("/api/overview").json()["by_plan"]
    assert any(row["name"] == "Monthly" for row in by_plan)
    patched = logged_in.patch(f"/api/plans/{created['id']}", json={"stars": 150}).json()["plan"]
    assert patched["stars"] == 150
    assert logged_in.delete(f"/api/plans/{created['id']}").json() == {"ok": True}
    assert logged_in.get("/api/plans").json()["plans"] == []


def test_plan_validation(logged_in):
    connect(logged_in)
    assert logged_in.post("/api/plans", json={"name": "Bad", "stars": 0, "period_days": 30}).status_code == 400
    assert logged_in.post("/api/plans", json={"name": "Bad", "stars": 10, "period_days": 900}).status_code == 400


def test_export_subscribers_csv(logged_in):
    connect(logged_in)
    response = logged_in.get("/api/export/subscribers.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    lines = response.text.strip().splitlines()
    assert lines[0].startswith("user_id,username,name,plan,status")
    assert len(lines) == 6


def test_export_transactions_csv(logged_in):
    connect(logged_in)
    response = logged_in.get("/api/export/transactions.csv")
    lines = response.text.strip().splitlines()
    assert lines[0].startswith("date_utc,kind,user_id")
    assert len(lines) == 9


def test_ingest_accepts_update_and_changes_numbers(logged_in):
    bot = connect(logged_in)
    info = logged_in.get(f"/api/ingest-info/{bot['id']}").json()
    assert bot["id"] in info["url"] and bot["ingest_secret"] in info["url"]
    update = {
        "update_id": 5,
        "message": {
            "date": 1798000000,
            "from": {"id": 991, "first_name": "Nia", "username": "nia"},
            "successful_payment": {
                "currency": "XTR",
                "total_amount": 120,
                "invoice_payload": "sub_monthly:991",
                "telegram_payment_charge_id": "chg_991",
                "provider_payment_charge_id": "prov_991",
            },
        },
    }
    response = logged_in.post(f"/api/ingest/{bot['id']}/{bot['ingest_secret']}", json=update)
    assert response.json()["added"] is True
    assert logged_in.get("/api/subscribers?q=nia").json()["count"] == 1


def test_ingest_rejects_wrong_secret(logged_in):
    bot = connect(logged_in)
    assert logged_in.post(f"/api/ingest/{bot['id']}/wrong", json={"message": {}}).status_code == 404


def test_ingest_rejects_non_json(logged_in):
    bot = connect(logged_in)
    response = logged_in.post(
        f"/api/ingest/{bot['id']}/{bot['ingest_secret']}",
        content=b"not json",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 400


def test_refresh_pulls_again(logged_in):
    connect(logged_in)
    result = logged_in.post(f"/api/bots/{logged_in.get('/api/bots').json()['bots'][0]['id']}/refresh").json()
    assert result["added"] == 0


def test_delete_bot_removes_data(logged_in):
    bot = connect(logged_in)
    assert logged_in.delete(f"/api/bots/{bot['id']}").json() == {"ok": True}
    assert logged_in.get("/api/bots").json()["bots"] == []
    assert logged_in.get("/api/overview").status_code == 404


def test_healthz_and_pages(client):
    assert client.get("/api/healthz").json()["ok"] is True
    index = client.get("/")
    assert index.status_code == 200 and "Starcreed" in index.text
    css = client.get("/static/style.css")
    assert css.status_code == 200 and "--accent" in css.text
    js = client.get("/static/app.js")
    assert js.status_code == 200 and "renderKpis" in js.text


def test_error_body_is_json(client):
    response = client.get("/api/me")
    assert response.status_code == 401
    assert response.json()["error"] == "sign in first"


def test_session_cookie_is_secure_only_when_it_should_be(app):
    from fastapi.testclient import TestClient

    with TestClient(app, base_url="http://127.0.0.1") as loopback:
        response = loopback.post("/api/login", json={"username": "admin", "password": "correct-horse-battery-9"})
        cookie = response.headers["set-cookie"]
        assert "httponly" in cookie.lower()
        assert "secure" not in cookie.lower()

    with TestClient(app, base_url="https://starcreed.example") as remote:
        response = remote.post("/api/login", json={"username": "admin", "password": "correct-horse-battery-9"})
        assert "secure" in response.headers["set-cookie"].lower()


def test_transactions_show_the_plan_a_refund_reverses(logged_in):
    connect(logged_in)
    logged_in.post("/api/plans", json={"name": "Monthly", "stars": 120, "period_days": 30, "payload_prefix": "sub_monthly"})
    refunds = logged_in.get("/api/transactions?kind=refund").json()["transactions"]
    assert [row["plan_name"] for row in refunds] == ["Monthly"]
