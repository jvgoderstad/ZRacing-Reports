"""The keyring shim. Step 1 of the build order depends on this working."""

from __future__ import annotations

import keyring
import pytest

from zracing import keyring_env


@pytest.fixture(autouse=True)
def shim(monkeypatch):
    monkeypatch.delenv("ZWIFTPOWER_USERNAME", raising=False)
    monkeypatch.delenv("ZWIFTPOWER_PASSWORD", raising=False)
    previous = keyring.get_keyring()
    backend = keyring_env.install()
    yield backend
    keyring.set_keyring(previous)


def test_reads_the_credentials_zpdatafetch_asks_for(monkeypatch):
    monkeypatch.setenv("ZWIFTPOWER_USERNAME", "not-my-racing-account")
    monkeypatch.setenv("ZWIFTPOWER_PASSWORD", "hunter2")
    assert keyring.get_password("zpdatafetch", "username") == "not-my-racing-account"
    assert keyring.get_password("zpdatafetch", "password") == "hunter2"


def test_missing_credentials_are_none_not_empty_strings():
    assert keyring.get_password("zpdatafetch", "username") is None


def test_phase_two_authorization_header_is_already_wired(monkeypatch):
    monkeypatch.setenv("ZWIFTRACING_AUTHORIZATION", "abc123")
    assert keyring.get_password("zrdatafetch", "authorization") == "abc123"


def test_generic_names_work_for_anything_else(monkeypatch):
    monkeypatch.setenv("ZRACING_KEYRING__SOMEWHERE__TOKEN", "xyz")
    assert keyring.get_password("somewhere", "token") == "xyz"


def test_writes_stay_in_memory(shim):
    """Nothing in a container should be persisting credentials."""
    keyring.set_password("zpdatafetch", "username", "written")
    assert keyring.get_password("zpdatafetch", "username") == "written"
    keyring.delete_password("zpdatafetch", "username")
    assert keyring.get_password("zpdatafetch", "username") is None


def test_zpdatafetch_can_read_through_the_shim(monkeypatch):
    """The shim's real contract, checked against the library itself."""
    zpdatafetch = pytest.importorskip("zpdatafetch")
    monkeypatch.setenv("ZWIFTPOWER_USERNAME", "demo")
    monkeypatch.setenv("ZWIFTPOWER_PASSWORD", "secret")
    config = zpdatafetch.Config()
    config.load()
    assert config.verify_credentials_exist()
    assert config.username == "demo"
