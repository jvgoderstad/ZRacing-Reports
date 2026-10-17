from __future__ import annotations

import os

import pytest

from zracing import app
from zracing.interactions import PONG, misconfigured


def test_dotenv_fills_gaps_without_overriding(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# comment\nZR_TEST_A='from file'\nZR_TEST_B=from file\nZR_TEST_EMPTY=\n")
    monkeypatch.setenv("ZR_TEST_B", "from shell")
    monkeypatch.delenv("ZR_TEST_A", raising=False)
    monkeypatch.delenv("ZR_TEST_EMPTY", raising=False)

    app.load_dotenv(env)

    assert os.environ["ZR_TEST_A"] == "from file"
    assert os.environ["ZR_TEST_B"] == "from shell"
    assert "ZR_TEST_EMPTY" not in os.environ
    monkeypatch.delenv("ZR_TEST_A")


def test_poll_refuses_to_start_half_configured(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for name in ("RESULTS_WEBHOOK_URL", "SUPABASE_URL", "SUPABASE_KEY",
                 "ZWIFTPOWER_USERNAME", "ZWIFTPOWER_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(SystemExit, match="zracing doctor"):
        app.main(["poll"])


def test_a_misconfigured_endpoint_still_answers_pings_and_explains_itself():
    assert misconfigured({"type": 1}, ["SUPABASE_KEY"]) == {"type": PONG}
    reply = misconfigured({"type": 2}, ["SUPABASE_KEY"])
    assert "SUPABASE_KEY" in reply["data"]["content"]
