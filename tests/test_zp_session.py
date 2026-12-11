"""The zpdatafetch adapters: log in once, reuse the session, retry fresh.

The library's own sync fetchers never log in, which ZwiftPower answers with a
403 for every request. These tests stand in a fake `zpdatafetch` module so the
login behaviour is pinned down without credentials or a network.
"""

from __future__ import annotations

import json
import sys
import types

import pytest

from zracing.providers import zwiftpower


class FakeZP:
    instances: list[FakeZP] = []

    def __init__(self):
        self.logged_in = False
        self.closed = False
        self.urls: list[str] = []
        self.fail_next = False
        FakeZP.instances.append(self)

    def init_client(self):
        home = '<a href="/app.php/user/oauth/login/oauthzpsso?sid=1">Login</a>'
        self._client = types.SimpleNamespace(get=lambda url: types.SimpleNamespace(text=home))

    def login_url(self, url=None):
        if url:
            self.login_from = url
        return getattr(self, "login_from", "")

    def login(self):
        self.logged_in = True

    def fetch_json(self, url):
        if not self.logged_in:
            raise RuntimeError("403 Forbidden: Missing Key-Pair-Id")
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("403 Forbidden: session expired")
        self.urls.append(url)
        return json.dumps({"data": [{"url": url}]})

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def fake_library(monkeypatch):
    module = types.ModuleType("zpdatafetch")
    module.ZP = FakeZP
    module.Cyclist = type("Cyclist", (), {"_url": "https://zp/profile/", "_url_end": "_all.json"})
    module.Result = type("Result", (), {"_url": "https://zp/results/", "_url_end": "_view.json"})
    monkeypatch.setitem(sys.modules, "zpdatafetch", module)
    FakeZP.instances = []
    zwiftpower._reset_session()
    yield
    zwiftpower._reset_session()


def test_it_logs_in_before_fetching():
    payload = zwiftpower._fetch_profile(7574336)
    assert payload == {"data": [{"url": "https://zp/profile/7574336_all.json"}]}
    assert FakeZP.instances[0].logged_in


def test_one_login_serves_every_request_in_a_cycle():
    zwiftpower._fetch_profile(1001)
    zwiftpower._fetch_profile(1002)
    zwiftpower._fetch_result_payload(4488123)
    assert len(FakeZP.instances) == 1
    assert FakeZP.instances[0].urls[-1] == "https://zp/results/4488123_view.json"


def test_a_failed_request_logs_in_afresh_next_time():
    zwiftpower._fetch_profile(1001)
    first = FakeZP.instances[0]
    first.fail_next = True

    with pytest.raises(RuntimeError):
        zwiftpower._fetch_profile(1001)
    assert first.closed

    zwiftpower._fetch_profile(1001)
    assert len(FakeZP.instances) == 2 and FakeZP.instances[1].logged_in


def test_the_login_starts_from_the_home_pages_login_link():
    zwiftpower._fetch_json("https://zwiftpower.com/x.json")
    assert FakeZP.instances[-1].login_from == (
        "https://zwiftpower.com/app.php/user/oauth/login/oauthzpsso?sid=1")
