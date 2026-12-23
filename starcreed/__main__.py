"""Command line: run the dashboard, pull once, or start the demo."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__
from .config import Settings, settings_from_env
from .sync import sync_all
from .web import create_app


def _settings(args) -> Settings:
    settings = Settings(
        data_dir=Path(args.data),
        fixtures=Path(args.fixtures) if args.fixtures else None,
        sync_hours=float(args.sync_hours),
        first_password=args.password or os.environ.get("STARCREED_PASSWORD"),
        telegram_base=os.environ.get("STARCREED_TELEGRAM_BASE", "https://api.telegram.org"),
    )
    return settings.prepare()


def cmd_run(args) -> int:
    settings = _settings(args)
    app = create_app(settings, start_scheduler=not args.no_scheduler)
    password = app.state.generated_password
    print(f"Starcreed {__version__} on http://{args.host}:{args.port}")
    print(f"Sign in as {app.state.admin_user}" + (f" with the password {password}" if password else ""))
    if settings.fixtures:
        print(f"Fixture mode: replaying recorded Telegram responses from {settings.fixtures}")
    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)
    return 0


def cmd_demo(args) -> int:
    args.fixtures = args.fixtures or str(Path(__file__).resolve().parent.parent / "fixtures" / "demo")
    args.no_scheduler = True
    settings = _settings(args)
    app = create_app(settings, start_scheduler=False)
    service = app.state.service
    if not service.db.bots():
        me = service.client_for({}).get_me()
        bot = service.db.create_bot(
            name="Fixture Shop",
            token_enc=service.vault.encrypt("fixture"),
            username=me.get("username"),
        )
        service.db.add_plan(bot["id"], "Monthly", 120, 30, "sub_monthly")
        service.db.add_plan(bot["id"], "Quarterly", 300, 90, "sub_quarterly")
        service.db.add_plan(bot["id"], "Yearly", 1000, 365, "sub_yearly")
        sync_all(service.db, service.client_for)
        bot = service.db.get_bot(bot["id"])
    if not args.still:
        from .demo import LiveShop

        LiveShop(service.db, bot["id"], interval=args.live_interval).start()
    print(f"Starcreed demo on http://{args.host}:{args.port} (fixture data, no bot needed)")
    if not args.still:
        print(f"Demo shop: a new payment lands every {args.live_interval}s so the numbers move.")
    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)
    return 0


def cmd_sync(args) -> int:
    settings = _settings(args)
    app = create_app(settings, start_scheduler=False)
    service = app.state.service
    if not service.db.bots():
        print("no bot connected yet")
        return 1
    results = sync_all(service.db, service.client_for)
    for row in results:
        state = "error" if row.get("error") else "ok"
        print(f"{row['name']}: {state} added={row['added']} pages={row['pages']}" + (f" error={row['error']}" if row.get("error") else ""))
    return 0 if all(not row.get("error") for row in results) else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="starcreed", description="Revenue and churn for Telegram Stars subscriptions.")
    parser.add_argument("--version", action="version", version=f"starcreed {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data", default=os.environ.get("STARCREED_DATA", "data"), help="data folder (SQLite + keys)")
    common.add_argument("--fixtures", default=None, help="replay recorded Telegram responses instead of calling the API")
    common.add_argument("--password", default=None, help="password for the first run")
    common.add_argument("--sync-hours", default=24, help="hours between automatic pulls")
    common.add_argument("--log-level", default="warning")

    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", parents=[common], help="start the dashboard")
    run.add_argument("--host", default="127.0.0.1")
    run.add_argument("--port", type=int, default=8000)
    run.add_argument("--no-scheduler", action="store_true", help="do not pull on a timer")
    run.set_defaults(func=cmd_run)

    demo = sub.add_parser("demo", parents=[common], help="run with recorded sample data")
    demo.add_argument("--host", default="127.0.0.1")
    demo.add_argument("--port", type=int, default=8000)
    demo.add_argument("--still", action="store_true", help="do not simulate new payments")
    demo.add_argument("--live-interval", type=float, default=6.0, help="seconds between simulated payments")
    demo.set_defaults(func=cmd_demo)

    sync = sub.add_parser("sync", parents=[common], help="pull once and exit")
    sync.set_defaults(func=cmd_sync)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
