"""A simulated live shop for the demo: new payments land every few seconds."""

from __future__ import annotations

import json
import random
import threading
import time

from . import ingest

FIRST_NAMES = ["Amina", "Yusuf", "Lina", "Omar", "Sara", "Karim", "Nadia", "Tariq", "Hana", "Rami"]
PLANS = [("sub_monthly", 120, 30), ("sub_quarterly", 300, 90), ("sub_yearly", 1000, 365)]


class LiveShop(threading.Thread):
    """Writes one new payment per interval so the dashboard visibly moves."""

    def __init__(self, db, bot_id: str, interval: float = 6.0, seed: int | None = None):
        super().__init__(name="starcreed-demo", daemon=True)
        self.db = db
        self.bot_id = bot_id
        self.interval = interval
        self.random = random.Random(seed)
        self._stop = threading.Event()
        self.counter = 0

    def run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.step()
            except Exception:  # noqa: BLE001 - the demo must never take the server down
                pass

    def step(self) -> None:
        self.counter += 1
        now = int(time.time())
        due = [s for s in self.db.subscribers(self.bot_id) if int(s.get("expires_at") or 0) < now + 35 * 86400]
        if due and self.random.random() < 0.75:
            sub = self.random.choice(due)
            prefix, stars, days = PLANS[0]
            user_id, name, username = sub["user_id"], sub.get("display_name"), sub.get("username")
        else:
            user_id = 2000 + self.counter
            name = self.random.choice(FIRST_NAMES)
            username = name.lower() + str(self.counter)
            prefix, stars, days = self.random.choice(PLANS)
        tx = {
            "id": f"live_{self.counter:05d}",
            "amount": stars,
            "date": int(time.time()),
            "source": {
                "type": "user",
                "transaction_type": "invoice_payment",
                "user": {"id": user_id, "is_bot": False, "first_name": name, "username": username},
                "invoice_payload": f"{prefix}:{user_id}",
                "subscription_period": days * 86400,
            },
        }
        ingest.ingest_transactions(self.db, self.bot_id, [tx])
        stored = self.db.get_setting(f"balance:{self.bot_id}")
        balance = json.loads(stored) if stored else {"amount": 0}
        self.db.set_setting(
            f"balance:{self.bot_id}",
            json.dumps({"amount": int(balance.get("amount") or 0) + stars, "checked_at": int(time.time())}),
        )

    def stop(self) -> None:
        self._stop.set()
