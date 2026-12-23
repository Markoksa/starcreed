"""End to end: the real server, started the way a user starts it, over real HTTP."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
PASSWORD = "e2e-run-strong-password"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for(url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(url, timeout=1.0).status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.2)
    raise AssertionError(f"server did not start at {url}")


def start(command: list[str], data: Path, port: int) -> subprocess.Popen:
    env = {**os.environ, "STARCREED_PASSWORD": PASSWORD}
    return subprocess.Popen(
        [sys.executable, "-m", "starcreed", *command, "--data", str(data), "--port", str(port)],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    port = free_port()
    data = tmp_path_factory.mktemp("e2e")
    proc = start(["run", "--fixtures", str(FIXTURES), "--no-scheduler", "--log-level", "error"], data, port)
    base = f"http://127.0.0.1:{port}"
    try:
        wait_for(base + "/api/healthz")
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_full_journey_over_http(server):
    client = httpx.Client(base_url=server, timeout=15.0)
    assert client.post("/api/login", json={"username": "admin", "password": PASSWORD}).status_code == 200

    connected = client.post("/api/bots", json={"token": "1:fixture", "name": "E2E Shop"}).json()
    assert connected["first_sync"]["added"] == 8
    bot_id = connected["bot"]["id"]

    overview = client.get("/api/overview", params={"bot_id": bot_id, "days": 30}).json()
    assert overview["kpis"]["active_subscribers"] == 4
    assert overview["kpis"]["refunds_count"] == 1
    assert len(overview["series"]) == 30

    plan = client.post(
        "/api/plans",
        params={"bot_id": bot_id},
        json={"name": "Monthly", "stars": 120, "period_days": 30, "payload_prefix": "sub_monthly"},
    ).json()["plan"]
    assert plan["monthly_stars"] == 120
    by_plan = client.get("/api/overview", params={"bot_id": bot_id}).json()["by_plan"]
    assert any(row["name"] == "Monthly" for row in by_plan)

    csv_response = client.get("/api/export/subscribers.csv", params={"bot_id": bot_id})
    assert csv_response.status_code == 200
    assert csv_response.text.splitlines()[0].startswith("user_id,username,name,plan,status")
    assert len(csv_response.text.strip().splitlines()) == 6

    ingest_url = client.get(f"/api/ingest-info/{bot_id}").json()["url"]
    update = {
        "update_id": 42,
        "message": {
            "date": int(time.time()),
            "from": {"id": 880, "first_name": "E2E", "username": "e2euser"},
            "successful_payment": {
                "currency": "XTR",
                "total_amount": 120,
                "invoice_payload": "sub_monthly:880",
                "telegram_payment_charge_id": "chg_880",
                "provider_payment_charge_id": "prov_880",
            },
        },
    }
    assert client.post(ingest_url, json=update).json()["added"] is True
    assert client.get("/api/subscribers", params={"bot_id": bot_id, "q": "e2euser"}).json()["count"] == 1
    after = client.get("/api/overview", params={"bot_id": bot_id}).json()
    assert after["kpis"]["active_subscribers"] == 5


def test_dashboard_page_is_served(server):
    page = httpx.get(server + "/", timeout=10.0)
    assert page.status_code == 200
    for marker in ("Starcreed", "kpi-grid", "app.js", 'id="chart"'):
        assert marker in page.text
    assert httpx.get(server + "/static/style.css", timeout=10.0).status_code == 200
    assert httpx.get(server + "/static/app.js", timeout=10.0).status_code == 200


def test_demo_command_seeds_a_mapped_fleet(tmp_path):
    port = free_port()
    proc = start(["demo", "--fixtures", str(FIXTURES / "demo"), "--still", "--log-level", "error"], tmp_path / "demo", port)
    base = f"http://127.0.0.1:{port}"
    try:
        wait_for(base + "/api/healthz")
        client = httpx.Client(base_url=base, timeout=15.0)
        assert client.post("/api/login", json={"username": "admin", "password": PASSWORD}).status_code == 200
        overview = client.get("/api/overview").json()
        assert overview["kpis"]["active_subscribers"] > 10
        names = {row["name"] for row in overview["by_plan"]}
        assert {"Monthly", "Quarterly", "Yearly"}.issubset(names)
        assert overview["telegram"]["balance_stars"] == 18420
        assert overview["telegram"]["withdrawn_stars"] == 9000
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def _wait_for_line(path: Path, needle: str, timeout: float = 40.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.exists():
            for line in path.read_text(errors="replace").splitlines():
                if needle in line:
                    return line.split(needle, 1)[1].strip()
        time.sleep(0.2)
    raise AssertionError(f"{needle!r} never appeared in {path}")


def test_quick_start_demo_prints_a_password_that_works(tmp_path):
    """The README's first command, from a clean folder, then sign in with what it printed."""
    port = free_port()
    data = tmp_path / "quick"
    log = tmp_path / "demo.log"
    env = {k: v for k, v in os.environ.items() if k != "STARCREED_PASSWORD"}
    with log.open("w") as handle:
        proc = subprocess.Popen(
            [sys.executable, "-m", "starcreed", "demo", "--data", str(data), "--port", str(port),
             "--fixtures", str(FIXTURES / "demo"), "--still", "--log-level", "error"],
            cwd=str(ROOT), env=env, stdout=handle, stderr=subprocess.STDOUT,
        )
    try:
        password = _wait_for_line(log, "shown once:")
        assert len(password) >= 12
        base = f"http://127.0.0.1:{port}"
        wait_for(base + "/api/healthz")
        assert httpx.post(base + "/api/login", json={"username": "admin", "password": password}).status_code == 200
        assert httpx.post(base + "/api/login", json={"username": "admin", "password": "wrong"}).status_code == 401
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_passwd_resets_a_lost_password(tmp_path):
    data = tmp_path / "reset"
    env = {k: v for k, v in os.environ.items() if k != "STARCREED_PASSWORD"}
    first = subprocess.run(
        [sys.executable, "-m", "starcreed", "passwd", "--data", str(data)],
        cwd=str(ROOT), env=env, capture_output=True, text=True,
    )
    assert first.returncode == 1  # nothing to reset before the first run
    from starcreed import auth
    from starcreed.store import DB

    db = DB(data / "starcreed.db")
    db.x("INSERT INTO users (username, pw_hash, created_at) VALUES (?, ?, ?)",
         ("admin", auth.hash_password("original-password-1"), "2026-12-23T00:00:00+00:00"))
    db.close()
    second = subprocess.run(
        [sys.executable, "-m", "starcreed", "passwd", "--data", str(data)],
        cwd=str(ROOT), env=env, capture_output=True, text=True,
    )
    assert second.returncode == 0, second.stderr
    new_password = second.stdout.split("shown once:", 1)[1].strip()
    check = DB(data / "starcreed.db")
    row = check.one("SELECT pw_hash FROM users WHERE username = 'admin'")
    check.close()
    assert auth.verify_password(new_password, row["pw_hash"])
    assert not auth.verify_password("original-password-1", row["pw_hash"])
