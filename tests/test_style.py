"""Rider style: the shape of the power curve against the group."""

from __future__ import annotations

from tests.conftest import make_stored
from zracing.models import Flag, Member
from zracing.ratings.style import style

FIELDS = ("peak_5s", "peak_15s", "peak_30s", "peak_1m", "peak_2m", "peak_5m", "peak_20m")
FLAT = (11.0, 9.0, 7.0, 5.5, 4.5, 3.6, 3.1)


def rider(member, shape, **kw):
    watts = {f: round(w * 80) for f, w in zip(FIELDS, shape, strict=True)}
    return make_stored(member, zwift_id=member.zwift_id, weight_kg=80.0, **watts, **kw)


def group(*shapes):
    members = [Member(i, 1000 + i, f"rider{i}") for i in range(len(shapes))]
    history = [rider(m, s) for m, s in zip(members, shapes, strict=True)]
    return members, history


def test_a_strong_kick_and_a_weak_twenty_minutes_is_a_sprinter():
    members, history = group((13.0, 10.5, 7.5, 5.5, 4.3, 3.3, 2.7), FLAT, FLAT)
    data = style(members[0], members, history)
    assert data.label == "Sprinter"
    assert data.strongest.label == "5s" and data.strongest.rank == 1
    assert data.weakest.label == "20m" and data.weakest.rank == 3


def test_diesel_and_puncheur():
    diesel = (10.0, 8.2, 6.6, 5.4, 4.6, 4.0, 3.6)
    punch = (10.8, 9.0, 7.8, 6.3, 5.1, 3.7, 3.1)
    members, history = group(diesel, punch, FLAT)
    assert style(members[0], members, history).label == "Diesel"
    assert style(members[1], members, history).label == "Puncheur"


def test_the_rider_in_the_middle_is_an_all_rounder():
    sprinter = (13.0, 10.5, 7.5, 5.5, 4.3, 3.3, 2.7)
    diesel = (10.0, 8.2, 6.6, 5.4, 4.6, 4.0, 3.6)
    middle = tuple((a + b) / 2 for a, b in zip(sprinter, diesel, strict=True))
    members, history = group(sprinter, diesel, middle)
    assert style(members[2], members, history).label == "All-rounder"


def test_needs_three_riders_and_ignores_bad_power():
    members, history = group((13.0, 10.5, 7.5, 5.5, 4.3, 3.3, 2.7), FLAT)
    data = style(members[0], members, history)
    assert not data.enough_riders and data.label == "All-rounder"
    lone = Member(9, 1009, "anomaly")
    bad = rider(lone, FLAT, flags=(Flag.POWER_ANOMALY,))
    assert style(lone, [lone, *members], [bad, *history]).durations == []


def test_radar_spreads_each_axis_from_the_groups_lowest_to_its_best():
    from zracing.ratings.style import RADAR_FLOOR

    members, history = group((13.0, 10.5, 7.5, 5.5, 4.3, 3.3, 2.7), FLAT, FLAT)
    sprint = style(members[0], members, history).durations[0]  # 5s: best in the group
    assert sprint.spread(sprint.wkg) == 1.0
    assert sprint.spread(sprint.group_low) == RADAR_FLOOR
    assert RADAR_FLOOR < sprint.spread(sprint.group_wkg) < 1.0
