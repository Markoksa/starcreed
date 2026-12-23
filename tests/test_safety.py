"""Guards for the two things a copied quick start could get wrong: the bind address and the password."""

from pathlib import Path

import pytest

from starcreed import __main__ as cli
from starcreed.config import Settings, is_loopback, password_problem
from starcreed.web import create_app

ROOT = Path(__file__).resolve().parent.parent


def test_default_bind_is_loopback_for_run_and_demo():
    parser = cli.build_parser()
    assert parser.parse_args(["run"]).host == "127.0.0.1"
    assert parser.parse_args(["demo"]).host == "127.0.0.1"


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "127.0.0.53"])
def test_loopback_addresses(host):
    assert is_loopback(host) is True


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "10.0.0.5", "example.com", "", "::"])
def test_non_loopback_addresses(host):
    assert is_loopback(host) is False


def test_refuses_a_public_bind_without_the_flag(capsys):
    assert cli.main(["run", "--host", "0.0.0.0"]) == 2
    assert "refusing to listen" in capsys.readouterr().err


def test_refuses_a_weak_password_before_starting(capsys):
    assert cli.main(["run", "--host", "0.0.0.0", "--allow-remote", "--password", "change-me"]) == 2
    assert "refusing to start" in capsys.readouterr().err


@pytest.mark.parametrize("weak", ["change-me", "changeme", "password", "admin", "starcreed", "demo", "short"])
def test_known_weak_passwords_are_rejected(weak):
    assert password_problem(weak) is not None


@pytest.mark.parametrize("strong", ["correct-horse-battery-9", "Tf9!mQ2zLp0xWv", "a" * 12])
def test_strong_passwords_pass(strong):
    assert password_problem(strong) is None


def test_app_refuses_to_bootstrap_with_a_weak_password(tmp_path):
    settings = Settings(data_dir=tmp_path / "data", first_password="change-me").prepare()
    with pytest.raises(ValueError, match="refusing to create the login"):
        create_app(settings, start_scheduler=False)


def test_dockerfile_binds_with_the_explicit_flag():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert '"--host", "0.0.0.0"' in text
    assert '"--allow-remote"' in text


def test_readme_publishes_the_container_on_loopback_and_ships_no_default_password():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "127.0.0.1:8000:8000" in text
    assert "change-me" not in text
    assert "STARCREED_PASSWORD=change" not in text
