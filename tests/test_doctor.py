"""`zracing doctor`, offline: every network call is faked."""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from zracing import discord_app, doctor
from zracing.config import Config


def jwt(role: str) -> str:
    claims = base64.urlsafe_b64encode(json.dumps({"role": role}).encode()).decode().rstrip("=")
    return f"header.{claims}.signature"


@pytest.mark.parametrize(
    ("key", "role"),
    [
        ("sb_secret_abc", "secret"),
        ("sb_publishable_abc", "publishable"),
        (jwt("service_role"), "secret"),
        (jwt("anon"), "publishable"),
        ("nonsense", "unknown"),
    ],
)
def test_it_tells_the_supabase_keys_apart(key, role):
    assert doctor.key_role(key) == role


def run(config: Config, **kwargs) -> tuple[bool, str]:
    lines: list[str] = []
    ok = doctor.run(config, out=lines.append, **kwargs)
    return ok, "\n".join(lines)


def test_an_empty_setup_fails_and_says_what_to_set():
    ok, text = run(Config())
    assert not ok
    for name in doctor.REQUIRED:
        assert f"FAIL  {name} is not set" in text
    assert "Fix the first FAIL" in text


def test_the_publishable_key_is_caught_before_anything_else():
    ok, text = run(Config(supabase_url="https://x.supabase.co", supabase_key="sb_publishable_x"))
    assert "publishable/anon key" in text


def test_a_deleted_webhook_fails(monkeypatch):
    monkeypatch.setattr(doctor.httpx, "get", lambda url, **kw: httpx.Response(404))
    _, text = run(Config(results_webhook_url="https://discord.com/api/webhooks/1/x"))
    assert "RESULTS_WEBHOOK_URL: Discord says 404" in text


def test_a_live_webhook_passes(monkeypatch):
    monkeypatch.setattr(
        doctor.httpx,
        "get",
        lambda url, **kw: httpx.Response(200, json={"name": "ZRacing", "channel_id": "42"}),
    )
    _, text = run(Config(results_webhook_url="https://discord.com/api/webhooks/1/x"))
    assert "OK    RESULTS_WEBHOOK_URL: “ZRacing” in channel 42" in text


@pytest.fixture
def discord(monkeypatch):
    app = {"id": "99", "name": "ZRacing", "verify_key": "ab" * 32,
           "interactions_endpoint_url": "https://z.vercel.app/api/interactions"}
    monkeypatch.setattr(discord_app, "application", lambda token: app)
    monkeypatch.setattr(discord_app, "_call", lambda *a, **kw: {"name": "The Group"})
    return app


def test_a_wrong_public_key_on_vercel_is_named(monkeypatch, discord):
    monkeypatch.setattr(
        doctor.httpx,
        "get",
        lambda url, **kw: httpx.Response(200, json={"public_key": "cd" * 32, "missing": []}),
    )
    _, text = run(Config(discord_bot_token="t", discord_guild_id="1"))
    assert "bot is in “The Group”" in text
    assert "does not match" in text
    assert f"set it to {'ab' * 32}" in text


def test_a_correct_endpoint_passes(monkeypatch, discord):
    monkeypatch.setattr(
        doctor.httpx,
        "get",
        lambda url, **kw: httpx.Response(200, json={"public_key": "ab" * 32, "missing": []}),
    )
    _, text = run(Config(discord_bot_token="t", discord_guild_id="1"))
    assert "OK    interactions endpoint configured" in text


def test_no_endpoint_is_a_warning_with_the_fix(discord):
    discord["interactions_endpoint_url"] = None
    _, text = run(Config(discord_bot_token="t"))
    assert "WARN  no Interactions Endpoint URL" in text
    assert "interactions_url" in text


def test_recent_races_are_listed_newest_first(monkeypatch):
    """ZwiftPower's race log is not in date order; the list must be."""
    from zracing.providers import zwiftpower

    rows = [
        {"zid": "5081119", "event_date": 1755820800, "event_title": "Oldest"},
        {"zid": "5736550", "event_date": 1792000000, "event_title": "Newest"},
        {"zid": "5728420", "event_date": 1791000000, "event_title": "Middle"},
    ]
    monkeypatch.setattr(zwiftpower, "_fetch_profile", lambda zwift_id: {"data": rows})
    _, text = run(Config(zwiftpower_username="u", zwiftpower_password="p"), zwift_id=1)
    listed = text.split("most recent:")[1]
    assert listed.index("Newest") < listed.index("Middle") < listed.index("Oldest")


def test_field_names_and_course_hints_are_reported(monkeypatch):
    """When a card is missing something, doctor shows where ZwiftPower keeps it."""
    from zracing.providers import zwiftpower

    rows = [{"zid": "5736550", "event_date": 1792000000, "event_title": "Race", "zwid": 1}]
    monkeypatch.setattr(zwiftpower, "_fetch_profile", lambda zwift_id: {"data": rows})
    monkeypatch.setattr(zwiftpower, "_fetch_result_payload", lambda race_id: {
        "data": [{"zwid": 1, "w5": [900, 0]}], "route_name": "Volcano Circuit"})
    _, text = run(Config(zwiftpower_username="u", zwiftpower_password="p"), zwift_id=1)
    assert "profile row fields: event_date, event_title, zid, zwid" in text
    assert "race 5736550 course hints: route_name='Volcano Circuit'" in text
    assert "race row fields: w5, zwid" in text
