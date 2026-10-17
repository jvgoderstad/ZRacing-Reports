"""Leaderboard, category estimate, form and monthly awards."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.conftest import make_stored
from zracing.models import Flag, Member
from zracing.monthly import monthly_data, previous_month
from zracing.ratings.category import estimate
from zracing.ratings.form import form, rolling
from zracing.ratings.leaderboard import leaderboard

NOW = datetime(2026, 11, 1, 9, tzinfo=UTC)


def ride(member, race_id, days_ago, **kw):
    kw.setdefault("zwift_id", member.zwift_id)
    return make_stored(member, race_id=race_id, started_at=NOW - timedelta(days=days_ago), **kw)


@pytest.fixture
def three():
    return [Member(1, 1001, "jorgen"), Member(2, 1002, "sondre"), Member(3, 1003, "erik")]


def test_leaderboard_ranks_best_first_and_skips_bad_power(three):
    a, b, c = three
    history = [
        ride(a, "1", 3, peak_20m=300, weight_kg=75.0),  # 4.0 W/kg
        ride(b, "1", 3, peak_20m=280, weight_kg=80.0),  # 3.5
        ride(c, "1", 3, peak_20m=500, weight_kg=70.0, flags=(Flag.POWER_ANOMALY,)),
    ]
    board = leaderboard(three, history, "20m")
    assert [e.member.display_name for e in board] == ["jorgen", "sondre"]
    assert board[0].value == pytest.approx(4.0) and board[0].detail == "300 W"


def test_finish_leaderboard_is_lower_is_better(three):
    a, b, _ = three
    history = [ride(a, "1", 3, position_cat=30, field_size_cat=60),
               ride(b, "1", 3, position_cat=6, field_size_cat=60)]
    assert [e.member.display_name for e in leaderboard(three, history, "finish")] == [
        "sondre", "jorgen"]
    with pytest.raises(KeyError):
        leaderboard(three, history, "nonsense")


def test_category_estimate_uses_watts_as_well_as_wkg(three):
    a = three[0]
    # 95% of 20m: 3.42 W/kg but only 190 W — W/kg says B, watts keep it at C.
    light = estimate([ride(a, "1", 3, peak_20m=200, weight_kg=55.6).result])
    assert light.category == "C" and light.next_category == "B"
    assert light.wkg_to_next == 0 and light.watts_to_next == 10
    strong = estimate([ride(a, "1", 3, peak_20m=380, weight_kg=75.0).result])
    assert strong.category == "A+" and strong.next_category is None
    assert estimate([]) is None


def test_form_trends_up_on_a_better_month(three):
    a = three[0]
    history = [ride(a, str(i), d, wkg=w) for i, (d, w) in
               enumerate([(80, 2.3), (60, 2.4), (45, 2.3), (20, 2.7), (10, 2.8)])]
    data = form(a, history, NOW)
    assert data.recent_races == 2
    assert data.wkg_change == pytest.approx(2.75 - 2.333, abs=0.01)
    assert data.trend == "up"
    assert form(a, [], NOW).trend == "steady"
    assert rolling([1, 2, 3, 4], 2) == [1, 1.5, 2.5, 3.5]


def test_monthly_awards(three):
    a, b, _ = three
    start = previous_month(NOW)
    assert start == datetime(2026, 10, 1, tzinfo=UTC)
    history = [
        ride(a, "0", 50, wkg=2.0, peak_1m=300), ride(a, "00", 45, wkg=2.0, peak_1m=300),
        ride(a, "1", 20, wkg=2.5, position_overall=5, peak_1m=360),
        ride(b, "1", 20, wkg=3.0, position_overall=9),
        ride(a, "2", 10, wkg=2.6, position_overall=12, peak_1m=320),
        ride(b, "2", 10, wkg=3.1, position_overall=3, position_cat=2),
    ]
    data = monthly_data(three, history, start)
    awards = {award.title: award for award in data.awards}
    assert awards["Most races"].winner == "jorgen"
    assert awards["Best finish"].winner == "sondre"
    assert awards["Biggest W/kg gain"].detail.startswith("+0.55")
    assert awards["Biggest PB"].detail.startswith("1m 360 W, +20%")
    assert awards["Rivalry of the month"].detail == "1–1 over 2 races"
    assert monthly_data(three, history, datetime(2026, 1, 1, tzinfo=UTC)) is None
