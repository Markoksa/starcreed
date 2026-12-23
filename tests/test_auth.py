import os
import time

import pytest

from starcreed import auth
from starcreed.store import DB


def test_password_roundtrip():
    stored = auth.hash_password("correct horse")
    assert stored.startswith("pbkdf2$")
    assert auth.verify_password("correct horse", stored)
    assert not auth.verify_password("wrong horse", stored)


def test_password_salted_differently():
    a = auth.hash_password("same")
    b = auth.hash_password("same")
    assert a != b
    assert auth.verify_password("same", a) and auth.verify_password("same", b)


@pytest.mark.parametrize("stored", ["", "garbage", "scrypt$1$2$3$4", "pbkdf2$x$y$z"])
def test_verify_password_rejects_broken_records(stored):
    assert auth.verify_password("anything", stored) is False


def test_session_roundtrip(tmp_path):
    sessions = auth.Sessions(b"k" * 32)
    token = sessions.issue("admin")
    assert sessions.check(token) == "admin"


def test_session_rejects_tampering(tmp_path):
    sessions = auth.Sessions(b"k" * 32)
    token = sessions.issue("admin")
    assert sessions.check(token[:-1] + ("0" if token[-1] != "0" else "1")) is None
    assert sessions.check(None) is None
    assert sessions.check("nodot") is None


def test_session_expires():
    sessions = auth.Sessions(b"k" * 32, ttl_hours=0)
    token = sessions.issue("admin")
    time.sleep(1.05)
    assert sessions.check(token) is None


def test_session_key_is_persistent(tmp_path):
    path = tmp_path / "session.key"
    first = auth.load_or_create_key(path)
    second = auth.load_or_create_key(path)
    assert first == second and len(first) == 32
    if os.name != "nt":  # Windows has no POSIX mode bits to assert on
        assert path.stat().st_mode & 0o777 == 0o600


def test_ensure_user_creates_once(tmp_path):
    from starcreed.web import ensure_user

    db = DB(tmp_path / "u.db")
    user, generated = ensure_user(db, None)
    assert user == "admin" and generated and len(generated) > 8
    again, second_generated = ensure_user(db, "other")
    assert again == "admin" and second_generated is None
    row = db.one("SELECT * FROM users WHERE username = ?", ("admin",))
    assert auth.verify_password(generated, row["pw_hash"])
    db.close()
