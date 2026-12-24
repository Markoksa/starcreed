"""SQLite storage: bots, plans, transactions, subscribers, sync runs."""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    username TEXT PRIMARY KEY,
    pw_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bots (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    username TEXT,
    token_enc TEXT NOT NULL,
    ingest_secret TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'XTR',
    created_at TEXT NOT NULL,
    last_sync TEXT,
    last_error TEXT
);

CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY,
    bot_id TEXT NOT NULL,
    name TEXT NOT NULL,
    stars INTEGER NOT NULL,
    period_days INTEGER NOT NULL DEFAULT 30,
    payload_prefix TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    bot_id TEXT NOT NULL,
    tg_id TEXT NOT NULL,
    user_id INTEGER,
    username TEXT,
    display_name TEXT,
    amount INTEGER NOT NULL,
    nanostars INTEGER NOT NULL DEFAULT 0,
    ts INTEGER NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT,
    plan_id TEXT,
    period_days INTEGER,
    subscription_expiration INTEGER,
    currency TEXT NOT NULL DEFAULT 'XTR',
    partner_type TEXT,
    transaction_type TEXT,
    refunded INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'api',
    raw TEXT
);
CREATE INDEX IF NOT EXISTS tx_bot_ts ON transactions (bot_id, ts);
CREATE INDEX IF NOT EXISTS tx_tg ON transactions (bot_id, tg_id);
CREATE INDEX IF NOT EXISTS tx_user ON transactions (bot_id, user_id, ts);

CREATE TABLE IF NOT EXISTS subscribers (
    id TEXT PRIMARY KEY,
    bot_id TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    username TEXT,
    display_name TEXT,
    plan_id TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    last_payment_at INTEGER,
    expires_at INTEGER,
    monthly_stars REAL NOT NULL DEFAULT 0,
    payments INTEGER NOT NULL DEFAULT 0,
    stars_paid INTEGER NOT NULL DEFAULT 0,
    stars_refunded INTEGER NOT NULL DEFAULT 0,
    UNIQUE (bot_id, user_id)
);

CREATE TABLE IF NOT EXISTS syncs (
    id TEXT PRIMARY KEY,
    bot_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    added INTEGER NOT NULL DEFAULT 0,
    pages INTEGER NOT NULL DEFAULT 0,
    error TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


class Vault:
    """Encrypts bot tokens at rest with a key file next to the database."""

    def __init__(self, key_path: Path):
        if key_path.exists():
            key = key_path.read_bytes()
        else:
            key = Fernet.generate_key()
            key_path.write_bytes(key)
            try:
                key_path.chmod(0o600)
            except OSError:
                pass
        self._fernet = Fernet(key)

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, blob: str) -> str:
        try:
            return self._fernet.decrypt(blob.encode()).decode()
        except InvalidToken as exc:
            raise ValueError("stored token cannot be decrypted with the current key file") from exc


class DB:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # -- plumbing ---------------------------------------------------------
    def q(self, sql: str, params=()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params=()) -> dict | None:
        rows = self.q(sql, params)
        return rows[0] if rows else None

    def x(self, sql: str, params=()) -> int:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur.lastrowid

    @contextmanager
    def tx(self):
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- settings ---------------------------------------------------------
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self.one("SELECT value FROM settings WHERE key = ?", (key,))
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.x(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    # -- bots -------------------------------------------------------------
    def create_bot(self, name: str, token_enc: str, username: str | None = None, currency: str = "XTR") -> dict:
        bot_id = new_id("bot")
        self.x(
            "INSERT INTO bots (id, name, username, token_enc, ingest_secret, currency, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (bot_id, name, username, token_enc, secrets.token_urlsafe(24), currency, now_iso()),
        )
        return self.get_bot(bot_id)

    def get_bot(self, bot_id: str) -> dict | None:
        return self.one("SELECT * FROM bots WHERE id = ?", (bot_id,))

    def bots(self) -> list[dict]:
        return self.q("SELECT * FROM bots ORDER BY created_at ASC")

    def delete_bot(self, bot_id: str) -> None:
        with self.tx() as conn:
            conn.execute("DELETE FROM transactions WHERE bot_id = ?", (bot_id,))
            conn.execute("DELETE FROM subscribers WHERE bot_id = ?", (bot_id,))
            conn.execute("DELETE FROM plans WHERE bot_id = ?", (bot_id,))
            conn.execute("DELETE FROM syncs WHERE bot_id = ?", (bot_id,))
            conn.execute("DELETE FROM bots WHERE id = ?", (bot_id,))

    def touch_sync(self, bot_id: str, error: str | None = None) -> None:
        self.x("UPDATE bots SET last_sync = ?, last_error = ? WHERE id = ?", (now_iso(), error, bot_id))

    # -- plans ------------------------------------------------------------
    def add_plan(self, bot_id: str, name: str, stars: int, period_days: int, payload_prefix: str) -> dict:
        plan_id = new_id("plan")
        self.x(
            "INSERT INTO plans (id, bot_id, name, stars, period_days, payload_prefix, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (plan_id, bot_id, name, stars, period_days, payload_prefix, now_iso()),
        )
        return self.get_plan(plan_id)

    def get_plan(self, plan_id: str) -> dict | None:
        return self.one("SELECT * FROM plans WHERE id = ?", (plan_id,))

    def plans(self, bot_id: str) -> list[dict]:
        return self.q("SELECT * FROM plans WHERE bot_id = ? ORDER BY stars ASC", (bot_id,))

    def update_plan(self, plan_id: str, **fields) -> None:
        allowed = {k: v for k, v in fields.items() if k in ("name", "stars", "period_days", "payload_prefix")}
        if not allowed:
            return
        sets = ", ".join(f"{k} = ?" for k in allowed)
        self.x(f"UPDATE plans SET {sets} WHERE id = ?", (*allowed.values(), plan_id))

    def delete_plan(self, plan_id: str) -> None:
        self.x("DELETE FROM plans WHERE id = ?", (plan_id,))

    # -- transactions -----------------------------------------------------
    def add_transaction(self, row: dict) -> bool:
        tx_id = f"{row['bot_id']}:{row['tg_id']}:{row['kind']}:{row['ts']}"
        existing = self.one("SELECT id FROM transactions WHERE id = ?", (tx_id,))
        if existing:
            return False
        self.x(
            "INSERT INTO transactions (id, bot_id, tg_id, user_id, username, display_name, amount, nanostars, ts, "
            "kind, payload, plan_id, period_days, subscription_expiration, currency, partner_type, transaction_type, "
            "refunded, source, raw) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                tx_id, row["bot_id"], row["tg_id"], row.get("user_id"), row.get("username"),
                row.get("display_name"), row["amount"], row.get("nanostars", 0), row["ts"], row["kind"],
                row.get("payload"), row.get("plan_id"), row.get("period_days"),
                row.get("subscription_expiration"), row.get("currency", "XTR"),
                row.get("partner_type"), row.get("transaction_type"), row.get("refunded", 0),
                row.get("source", "api"), json.dumps(row.get("raw") or {}, ensure_ascii=False),
            ),
        )
        return True

    def find_transaction(self, bot_id: str, tg_id: str, kind: str = "payment") -> dict | None:
        return self.one(
            "SELECT * FROM transactions WHERE bot_id = ? AND tg_id = ? AND kind = ? ORDER BY ts DESC LIMIT 1",
            (bot_id, tg_id, kind),
        )

    def mark_refunded(self, bot_id: str, tg_id: str) -> None:
        self.x("UPDATE transactions SET refunded = 1 WHERE bot_id = ? AND tg_id = ?", (bot_id, tg_id))

    def transactions(self, bot_id: str, kind: str | None = None, limit: int = 200, offset: int = 0) -> list[dict]:
        sql = "SELECT * FROM transactions WHERE bot_id = ?"
        params: list = [bot_id]
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        sql += " ORDER BY ts DESC LIMIT ? OFFSET ?"
        params += [limit, offset]
        return self.q(sql, params)

    def count_transactions(self, bot_id: str, kind: str | None = None) -> int:
        sql = "SELECT COUNT(*) AS n FROM transactions WHERE bot_id = ?"
        params: list = [bot_id]
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        return self.one(sql, params)["n"]

    # -- subscribers ------------------------------------------------------
    def get_subscriber(self, bot_id: str, user_id: int) -> dict | None:
        return self.one("SELECT * FROM subscribers WHERE bot_id = ? AND user_id = ?", (bot_id, user_id))

    def upsert_subscriber(self, row: dict) -> None:
        existing = self.get_subscriber(row["bot_id"], row["user_id"])
        if existing:
            merged = {**existing, **row}
            self.x(
                "UPDATE subscribers SET username = ?, display_name = ?, plan_id = ?, status = ?, last_payment_at = ?, "
                "expires_at = ?, monthly_stars = ?, payments = ?, stars_paid = ?, stars_refunded = ? "
                "WHERE id = ?",
                (
                    merged.get("username"), merged.get("display_name"), merged.get("plan_id"), merged.get("status"),
                    merged.get("last_payment_at"), merged.get("expires_at"), merged.get("monthly_stars", 0),
                    merged.get("payments", 0), merged.get("stars_paid", 0), merged.get("stars_refunded", 0),
                    existing["id"],
                ),
            )
            return
        self.x(
            "INSERT INTO subscribers (id, bot_id, user_id, username, display_name, plan_id, status, last_payment_at, "
            "expires_at, monthly_stars, payments, stars_paid, stars_refunded) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                new_id("sub"), row["bot_id"], row["user_id"], row.get("username"), row.get("display_name"),
                row.get("plan_id"), row.get("status", "active"), row.get("last_payment_at"), row.get("expires_at"),
                row.get("monthly_stars", 0), row.get("payments", 0), row.get("stars_paid", 0),
                row.get("stars_refunded", 0),
            ),
        )

    def subscribers(self, bot_id: str) -> list[dict]:
        return self.q("SELECT * FROM subscribers WHERE bot_id = ?", (bot_id,))

    # -- sync runs --------------------------------------------------------
    def start_sync(self, bot_id: str) -> str:
        sync_id = new_id("sync")
        self.x(
            "INSERT INTO syncs (id, bot_id, started_at) VALUES (?, ?, ?)", (sync_id, bot_id, now_iso())
        )
        return sync_id

    def finish_sync(self, sync_id: str, added: int, pages: int, error: str | None = None) -> None:
        self.x(
            "UPDATE syncs SET finished_at = ?, added = ?, pages = ?, error = ? WHERE id = ?",
            (now_iso(), added, pages, error, sync_id),
        )

    def last_sync(self, bot_id: str) -> dict | None:
        return self.one("SELECT * FROM syncs WHERE bot_id = ? ORDER BY started_at DESC LIMIT 1", (bot_id,))
