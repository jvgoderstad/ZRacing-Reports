"""ZwiftPower is a free service with no published rate limits. Behave."""

from __future__ import annotations

from dataclasses import replace

from zracing.config import Config
from zracing.models import Member
from zracing.providers.zwiftpower import ZwiftPowerProvider

PROFILE = {
    "data": [
        {"zid": "4488123", "zwid": 1001, "event_title": "ZHR Morning Race",
         "event_date": 1755585000, "pos": 11, "position_in_cat": 4, "div": 20},
        {"zid": "4488999", "zwid": 1001, "event_title": "Tour de Zwift",
         "event_date": 1755485000, "pos": 3, "position_in_cat": 1, "div": 20},
    ]
}

RESULT = {
    "data": [
        {"zwid": 1001, "pos": 11, "position_in_cat": 4, "category": "B",
         "time": [3012.0, 0], "gap": [12.0, 0], "avg_power": [268, 0], "pts": 18, "hrm": True},
        {"zwid": 1002, "pos": 12, "position_in_cat": 5, "category": "B",
         "time": [3016.0, 0], "avg_power": [255, 0], "pts": 16, "hrm": True},
        {"zwid": 3003, "pos": 1, "position_in_cat": 1, "category": "A",
         "time": [2900.0, 0], "avg_power": [330, 0], "pts": 40, "hrm": True},
    ]
}

MEMBERS = [
    Member(discord_id=1, zwift_id=1001, display_name="jorgen"),
    Member(discord_id=2, zwift_id=1002, display_name="sondre"),
]


class Recorder:
    def __init__(self, profile=PROFILE, result=RESULT, fail_times=0):
        self.profile = profile
        self.result = result
        self.fail_times = fail_times
        self.profile_calls: list[int] = []
        self.result_calls: list[int] = []
        self.sleeps: list[float] = []

    def fetch_profile(self, zwift_id):
        self.profile_calls.append(zwift_id)
        return self.profile

    def fetch_result(self, race_id):
        self.result_calls.append(race_id)
        if self.fail_times > 0:
            self.fail_times -= 1
            raise ConnectionError("502 from zwiftpower")
        return self.result

    def sleep(self, seconds):
        self.sleeps.append(seconds)


def build(config, recorder):
    return ZwiftPowerProvider(
        config,
        profile_fetcher=recorder.fetch_profile,
        result_fetcher=recorder.fetch_result,
        sleep=recorder.sleep,
    )


def test_one_light_request_per_member(config):
    recorder = Recorder()
    detections = build(config, recorder).poll_members(MEMBERS)
    assert recorder.profile_calls == [1001, 1002]
    assert len(detections) == 4
    assert {d.race_id for d in detections} == {"4488123", "4488999"}


def test_requests_are_spaced_out(config):
    recorder = Recorder()
    build(replace(config, request_delay_s=2.0), recorder).poll_members(MEMBERS)
    assert any(pause > 0 for pause in recorder.sleeps)


def test_one_race_costs_one_request_however_many_members_are_in_it(config):
    recorder = Recorder()
    provider = build(config, recorder)
    for member in MEMBERS:
        provider.fetch_result("4488123", member)
    assert recorder.result_calls == [4488123]


def test_a_recheck_goes_back_to_the_source(config):
    recorder = Recorder()
    provider = build(config, recorder)
    provider.fetch_result("4488123", MEMBERS[0])
    provider.invalidate("4488123")
    provider.fetch_result("4488123", MEMBERS[0])
    assert recorder.result_calls == [4488123, 4488123]


def test_a_missing_rider_is_none_not_an_error(config):
    recorder = Recorder()
    provider = build(config, recorder)
    assert provider.fetch_result("4488123", Member(9, 9999, "nobody")) is None


def test_field_size_is_counted_within_the_category(config):
    result = build(config, Recorder()).fetch_result("4488123", MEMBERS[0])
    assert result is not None
    assert result.field_size_overall == 3
    assert result.field_size_cat == 2
    assert result.position_cat == 4


def test_failures_back_off_and_then_give_up_quietly(config):
    recorder = Recorder(fail_times=99)
    provider = build(replace(config, request_delay_s=1.0), recorder)
    assert provider.fetch_result("4488123", MEMBERS[0]) is None
    assert len(recorder.result_calls) == 4          # tried, did not hammer
    assert recorder.sleeps == sorted(recorder.sleeps)  # each wait longer than the last
    assert provider.healthy is False


def test_a_transient_failure_recovers(config):
    recorder = Recorder(fail_times=1)
    provider = build(config, recorder)
    assert provider.fetch_result("4488123", MEMBERS[0]) is not None
    assert provider.healthy is True


def test_backoff_is_capped(config):
    recorder = Recorder(fail_times=99)
    provider = build(replace(config, request_delay_s=600.0, max_backoff_s=900.0), recorder)
    provider.fetch_result("4488123", MEMBERS[0])
    assert max(recorder.sleeps) <= 900.0


def test_a_broken_profile_does_not_stop_the_other_members(config):
    class Flaky(Recorder):
        def fetch_profile(self, zwift_id):
            self.profile_calls.append(zwift_id)
            if zwift_id == 1001:
                raise ConnectionError("500")
            return PROFILE

    recorder = Flaky()
    detections = build(replace(config, request_delay_s=0.0), recorder).poll_members(MEMBERS)
    assert [d.zwift_id for d in detections] == [1002, 1002]


def test_it_satisfies_the_interface():
    from zracing.providers.base import ResultsProvider

    assert isinstance(ZwiftPowerProvider(), ResultsProvider)


def test_the_field_comes_from_the_cached_result(config):
    recorder = Recorder(result={"data": [
        {"zwid": 1001, "category": "B", "weight": [75.0, 0], "w1200": [270, 0], "w5": [900, 0]},
        {"zwid": 3003, "category": "A", "weight": [70.0, 0], "w1200": [320, 0]},
        {"zwid": 4004, "category": "C"},  # no power meter
    ]})
    provider = build(config, recorder)
    provider.fetch_result("4488123", MEMBERS[0])
    field = provider.fetch_field("4488123", None)
    assert recorder.result_calls == [4488123]
    assert [(p.zwift_id, p.peak_20m) for p in field] == [(1001, 270), (3003, 320)]


def test_a_refused_signup_list_is_tried_once_without_backoff():
    """ZwiftPower answers 403 for a list it has not opened yet, for hours."""
    calls, sleeps = [], []

    def refuse(event_id):
        calls.append(event_id)
        raise RuntimeError("403 Forbidden")

    provider = ZwiftPowerProvider(Config(request_delay_s=0), signups_fetcher=refuse,
                                  sleep=sleeps.append)
    assert provider.fetch_signups("5774445") is None
    assert calls == [5774445] and sleeps == []
    assert provider.healthy


def test_the_login_starts_from_zwiftpowers_own_login_link():
    """Since its 10 Dec 2026 maintenance the old ucp.php start lands logged out."""
    from zracing.providers.zwiftpower import login_link

    page = '<a href="/app.php/user/oauth/login/oauthzpsso?sid=c8b5&amp;x=1">Login</a>'
    assert login_link(page) == "https://zwiftpower.com/app.php/user/oauth/login/oauthzpsso?sid=c8b5&x=1"
    assert login_link("") == "https://zwiftpower.com/app.php/user/oauth/login/oauthzpsso"
