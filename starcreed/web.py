"""HTTP layer: the JSON API and the single-page dashboard."""

from __future__ import annotations

import hmac
import time
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, auth, csvio, ingest, metrics, plans as plans_mod, sync as sync_mod
from .config import Settings, is_loopback, password_problem
from .store import DB, Vault, new_id, now_iso
from .telegram import FixtureClient, TelegramClient, TelegramError

STATIC = Path(__file__).parent / "static"
COOKIE = "sc_session"
MAX_FAILED_LOGINS = 5
LOGIN_WINDOW = 300


class Service:
    """Everything the routes need, created once per app."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.db = DB(settings.db_path)
        self.vault = Vault(settings.key_path)
        self.sessions = auth.Sessions(auth.load_or_create_key(settings.session_key_path), settings.session_hours)
        self.scheduler: sync_mod.Scheduler | None = None
        self._logins: dict[str, list[float]] = {}

    # -- bots -------------------------------------------------------------
    def client_for(self, bot: dict):
        if self.settings.fixtures:
            return FixtureClient(self.settings.fixtures)
        return TelegramClient(self.vault.decrypt(bot["token_enc"]), base=self.settings.telegram_base)

    def connect_bot(self, token: str, name: str | None = None) -> dict:
        token = (token or "").strip()
        if not token:
            raise HTTPException(400, "paste a bot token")
        client = (
            FixtureClient(self.settings.fixtures)
            if self.settings.fixtures
            else TelegramClient(token, base=self.settings.telegram_base)
        )
        try:
            me = client.get_me()
        except TelegramError as exc:
            raise HTTPException(400, f"Telegram refused the token: {exc}") from exc
        username = me.get("username")
        bot = self.db.create_bot(
            name=name or (f"@{username}" if username else "Bot"),
            token_enc=self.vault.encrypt(token),
            username=username,
        )
        result = sync_mod.sync_bot(self.db, client, bot["id"])
        return {**self.db.get_bot(bot["id"]), "first_sync": result}

    def mask(self, bot: dict) -> dict:
        token = ""
        try:
            raw = self.vault.decrypt(bot["token_enc"])
            token = "…" + raw[-4:] if raw else ""
        except ValueError:
            token = "unreadable"
        return {
            "id": bot["id"],
            "name": bot["name"],
            "username": bot.get("username"),
            "token_hint": token,
            "created_at": bot.get("created_at"),
            "last_sync": bot.get("last_sync"),
            "last_error": bot.get("last_error"),
            "ingest_secret": bot.get("ingest_secret"),
        }

    # -- login throttle ---------------------------------------------------
    def login_blocked(self, ip: str) -> bool:
        hits = [t for t in self._logins.get(ip, []) if t > time.time() - LOGIN_WINDOW]
        self._logins[ip] = hits
        return len(hits) >= MAX_FAILED_LOGINS

    def login_failed(self, ip: str) -> None:
        self._logins.setdefault(ip, []).append(time.time())


def ensure_user(db: DB, password: str | None) -> tuple[str, str | None]:
    """Create the single user on first run. Returns (username, generated password or None)."""
    existing = db.one("SELECT username FROM users LIMIT 1")
    if existing:
        return existing["username"], None
    import secrets

    generated = None
    if not password:
        generated = secrets.token_urlsafe(12)
        password = generated
    db.x(
        "INSERT INTO users (username, pw_hash, created_at) VALUES (?, ?, ?)",
        ("admin", auth.hash_password(password), now_iso()),
    )
    return "admin", generated


def create_app(settings: Settings, start_scheduler: bool = True) -> FastAPI:
    settings.prepare()
    if settings.first_password and password_problem(settings.first_password):
        raise ValueError(
            f"refusing to create the login with that password: {password_problem(settings.first_password)}"
        )
    service = Service(settings)
    app = FastAPI(title="Starcreed", version=__version__, docs_url=None, redoc_url=None)
    app.state.service = service
    username, generated = ensure_user(service.db, settings.first_password)

    def current_user(request: Request) -> str:
        user = service.sessions.check(request.cookies.get(COOKIE))
        if not user:
            raise HTTPException(401, "sign in first")
        return user

    def pick_bot(bot_id: str | None) -> dict:
        if bot_id:
            bot = service.db.get_bot(bot_id)
            if not bot:
                raise HTTPException(404, "no such bot")
            return bot
        bots = service.db.bots()
        if not bots:
            raise HTTPException(404, "connect a bot first")
        return bots[0]

    # -- auth -------------------------------------------------------------
    @app.post("/api/login")
    async def login(request: Request, response: Response):
        body = await request.json()
        ip = request.client.host if request.client else "local"
        if service.login_blocked(ip):
            raise HTTPException(429, "too many attempts, wait five minutes")
        row = service.db.one("SELECT * FROM users WHERE username = ?", (body.get("username", ""),))
        if not row or not auth.verify_password(body.get("password", ""), row["pw_hash"]):
            service.login_failed(ip)
            raise HTTPException(401, "wrong username or password")
        token = service.sessions.issue(row["username"])
        secure = request.url.scheme == "https" or not is_loopback(request.url.hostname or "")
        response.set_cookie(
            COOKIE,
            token,
            httponly=True,
            samesite="lax",
            secure=secure,
            max_age=settings.session_hours * 3600,
        )
        return {"ok": True, "user": row["username"]}

    @app.post("/api/logout")
    async def logout(response: Response):
        response.delete_cookie(COOKIE)
        return {"ok": True}

    @app.get("/api/me")
    async def me(user: str = Depends(current_user)):
        return {"user": user, "version": __version__, "fixtures": bool(settings.fixtures)}

    # -- bots -------------------------------------------------------------
    @app.get("/api/bots")
    async def list_bots(user: str = Depends(current_user)):
        return {"bots": [service.mask(b) for b in service.db.bots()]}

    @app.post("/api/bots")
    async def add_bot(request: Request, user: str = Depends(current_user)):
        body = await request.json()
        bot = service.connect_bot(body.get("token", ""), body.get("name"))
        return {"bot": service.mask(bot), "first_sync": bot.get("first_sync")}

    @app.delete("/api/bots/{bot_id}")
    async def remove_bot(bot_id: str, user: str = Depends(current_user)):
        if not service.db.get_bot(bot_id):
            raise HTTPException(404, "no such bot")
        service.db.delete_bot(bot_id)
        return {"ok": True}

    @app.post("/api/bots/{bot_id}/refresh")
    async def refresh(bot_id: str, user: str = Depends(current_user)):
        bot = pick_bot(bot_id)
        result = sync_mod.sync_bot(service.db, service.client_for(bot), bot["id"])
        if result.get("error"):
            raise HTTPException(502, f"sync failed: {result['error']}")
        return result

    @app.get("/api/ingest-info/{bot_id}")
    async def ingest_info(bot_id: str, request: Request, user: str = Depends(current_user)):
        bot = pick_bot(bot_id)
        base = str(request.base_url).rstrip("/")
        return {
            "url": f"{base}/api/ingest/{bot['id']}/{bot['ingest_secret']}",
            "hint": "POST the raw Telegram update here, or forward only the message object.",
        }

    # -- dashboard --------------------------------------------------------
    @app.get("/api/overview")
    async def overview(
        bot_id: str | None = None,
        days: int = Query(30, ge=7, le=365),
        user: str = Depends(current_user),
    ):
        bot = pick_bot(bot_id)
        data = metrics.overview(service.db, bot["id"], days=days)
        return {"bot": service.mask(bot), **data}

    @app.get("/api/subscribers")
    async def subscribers(
        bot_id: str | None = None,
        status: str = "all",
        q: str | None = None,
        user: str = Depends(current_user),
    ):
        bot = pick_bot(bot_id)
        rows = metrics.subscriber_rows(service.db, bot["id"], status=status, query=q)
        return {"subscribers": rows[:500], "count": len(rows)}

    @app.get("/api/transactions")
    async def transactions(
        bot_id: str | None = None,
        kind: str | None = None,
        limit: int = Query(200, ge=1, le=1000),
        user: str = Depends(current_user),
    ):
        bot = pick_bot(bot_id)
        rows = service.db.transactions(bot["id"], kind=kind, limit=limit)
        plans = {p["id"]: p["name"] for p in service.db.plans(bot["id"])}
        for row in rows:
            row["plan_name"] = plans.get(row.get("plan_id") or "", "")
            row.pop("raw", None)
        return {"transactions": rows, "count": service.db.count_transactions(bot["id"], kind)}

    # -- plans ------------------------------------------------------------
    @app.get("/api/plans")
    async def list_plans(bot_id: str | None = None, user: str = Depends(current_user)):
        bot = pick_bot(bot_id)
        rows = service.db.plans(bot["id"])
        for row in rows:
            row["monthly_stars"] = plans_mod.monthly_value(row["stars"], row["period_days"])
        return {"plans": rows}

    @app.post("/api/plans")
    async def add_plan(request: Request, bot_id: str | None = None, user: str = Depends(current_user)):
        bot = pick_bot(bot_id)
        body = await request.json()
        stars = int(body.get("stars") or 0)
        period = int(body.get("period_days") or 30)
        errors = plans_mod.validate(stars, period)
        if errors:
            raise HTTPException(400, "; ".join(errors))
        name = (body.get("name") or "").strip() or f"{stars} Stars / {period}d"
        plan = service.db.add_plan(bot["id"], name, stars, period, (body.get("payload_prefix") or "").strip())
        ingest.remap_transactions(service.db, bot["id"])
        return {"plan": {**plan, "monthly_stars": plans_mod.monthly_value(plan["stars"], plan["period_days"])}}

    @app.patch("/api/plans/{plan_id}")
    async def edit_plan(plan_id: str, request: Request, user: str = Depends(current_user)):
        if not service.db.get_plan(plan_id):
            raise HTTPException(404, "no such plan")
        body = await request.json()
        fields = {}
        if "name" in body:
            fields["name"] = str(body["name"]).strip()
        if "stars" in body:
            fields["stars"] = int(body["stars"])
        if "period_days" in body:
            fields["period_days"] = int(body["period_days"])
        if "payload_prefix" in body:
            fields["payload_prefix"] = str(body["payload_prefix"]).strip()
        errors = plans_mod.validate(fields.get("stars", 1), fields.get("period_days", 30))
        if errors:
            raise HTTPException(400, "; ".join(errors))
        service.db.update_plan(plan_id, **fields)
        plan = service.db.get_plan(plan_id)
        ingest.remap_transactions(service.db, plan["bot_id"])
        return {"plan": {**plan, "monthly_stars": plans_mod.monthly_value(plan["stars"], plan["period_days"])}}

    @app.delete("/api/plans/{plan_id}")
    async def remove_plan(plan_id: str, user: str = Depends(current_user)):
        plan = service.db.get_plan(plan_id)
        if not plan:
            raise HTTPException(404, "no such plan")
        service.db.delete_plan(plan_id)
        ingest.remap_transactions(service.db, plan["bot_id"])
        return {"ok": True}

    # -- exports ----------------------------------------------------------
    @app.get("/api/export/subscribers.csv")
    async def export_subscribers(bot_id: str | None = None, user: str = Depends(current_user)):
        bot = pick_bot(bot_id)
        rows = metrics.subscriber_rows(service.db, bot["id"])
        return Response(
            csvio.subscribers_csv(rows),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="starcreed-subscribers-{bot["id"]}.csv"'},
        )

    @app.get("/api/export/transactions.csv")
    async def export_transactions(bot_id: str | None = None, user: str = Depends(current_user)):
        bot = pick_bot(bot_id)
        rows = service.db.transactions(bot["id"], limit=100000)
        names = {p["id"]: p["name"] for p in service.db.plans(bot["id"])}
        return Response(
            csvio.transactions_csv(rows, names),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="starcreed-transactions-{bot["id"]}.csv"'},
        )

    # -- ingest -----------------------------------------------------------
    @app.post("/api/ingest/{bot_id}/{secret}")
    async def ingest_route(bot_id: str, secret: str, request: Request):
        bot = service.db.get_bot(bot_id)
        if not bot or not hmac.compare_digest(secret.encode(), str(bot["ingest_secret"]).encode()):
            raise HTTPException(404, "unknown endpoint")
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "expected JSON")
        result = ingest_update_safe(service, bot_id, body)
        return result

    @app.get("/api/healthz")
    async def healthz():
        return {"ok": True, "version": __version__}

    # -- pages ------------------------------------------------------------
    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    # -- background -------------------------------------------------------
    if start_scheduler:
        service.scheduler = sync_mod.Scheduler(service.db, service.client_for, settings.sync_hours)
        service.scheduler.start()
    app.state.generated_password = generated
    app.state.admin_user = username
    return app


def ingest_update_safe(service: Service, bot_id: str, body: dict) -> dict:
    from .ingest import ingest_update

    update = body if "update_id" in body or "message" in body else {"message": body}
    return ingest_update(service.db, bot_id, update)
