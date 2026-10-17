"""Rider style: where the power curve ranks among the racers in the population."""

from __future__ import annotations

from tests.conftest import make_stored
from zracing.models import CURVE_FIELDS, FieldPower, Flag, Member
from zracing.ratings.population import MIN_RIDERS, Population, build
from zracing.ratings.style import RADAR_FLOOR, Duration, style

FLAT = (11.0, 9.0, 7.0, 5.5, 4.5, 3.6, 3.1)


def rider(member, shape, weight=75.0, **kw):
    watts = {f: round(w * weight) for f, w in zip(CURVE_FIELDS, shape, strict=True)}
    return make_stored(member, zwift_id=member.zwift_id, weight_kg=weight, **watts, **kw)


def group(*shapes):
    members = [Member(i, 1000 + i, f"rider{i}") for i in range(len(shapes))]
    history = [rider(m, s) for m, s in zip(members, shapes, strict=True)]
    return members, history


def population(n=50, shape=FLAT, weight=75.0) -> Population:
    """n racers with the same shape, from 70% to 130% of it, all at one weight."""
    rows = []
    for i in range(n):
        scale = 0.7 + 0.6 * i / (n - 1)
        watts = {f: round(w * scale * weight) for f, w in zip(CURVE_FIELDS, shape, strict=True)}
        rows.append(FieldPower(race_id=str(i % 7), zwift_id=5000 + i, started_at=None,
                               weight_kg=weight, **watts))
    return build(rows, "2026-10-17T00:00:00+00:00")


def test_percentiles_read_off_the_population():
    pop = population()
    assert pop.riders == 50 and pop.races == 7 and pop.usable
    assert pop.percentile("peak_20m", 3.1) == 50.0
    assert pop.percentile("peak_20m", 1.0) == 0.0
    assert pop.percentile("peak_20m", 9.9) == 100.0
    assert 70 < pop.percentile("peak_20m", 3.1 * 1.15) < 80
    assert Population.from_state(pop.as_state()) == pop
    assert Population.from_state({}) is None


def test_a_strong_kick_and_a_weak_twenty_minutes_is_a_sprinter():
    members, history = group((14.0, 11.0, 8.0, 5.6, 4.4, 3.4, 2.9), FLAT, FLAT)
    data = style(members[0], members, history, population())
    assert data.label == "Sprinter" and data.population == 50
    assert data.strongest.label == "5s" and data.strongest.rank == 1
    assert data.weakest.label == "20m" and data.weakest.rank == 3
    assert data.strongest.top < 10


def test_puncheur_pursuiter_and_climber():
    punch = (11.0, 9.0, 7.6, 6.6, 5.0, 3.7, 3.1)
    pursuit = (11.0, 9.0, 7.0, 5.6, 4.7, 4.3, 3.3)
    climb = (11.0, 9.0, 7.0, 5.5, 4.5, 3.7, 3.7)
    members, history = group(punch, pursuit)
    pop = population()
    assert style(members[0], members, history, pop).label == "Puncheur"
    assert style(members[1], members, history, pop).label == "Pursuiter"
    light = Member(7, 1007, "light")  # high W/kg, modest watts
    assert style(light, [light], [rider(light, climb, weight=60.0)], pop).label == "Climber"


def test_a_heavy_rider_with_big_watts_for_twenty_minutes_is_a_tt_rider():
    member = Member(1, 1001, "big")
    shape = (10.0, 8.0, 6.3, 5.0, 4.1, 3.4, 3.15)  # middling in W/kg everywhere
    history = [rider(member, shape, weight=100.0)]
    data = style(member, [member], history, population())
    assert data.durations[-1].pct_watts > data.durations[-1].pct
    assert data.label == "TT"


def test_an_even_curve_is_an_all_rounder():
    members, history = group(tuple(w * 1.1 for w in FLAT))
    data = style(members[0], members, history, population())
    assert data.label == "All-rounder"


def test_unranked_without_a_population_and_bad_power_never_counts():
    members, history = group((14.0, 11.5, 8.0, 5.6, 4.4, 3.4, 2.9), FLAT)
    assert style(members[0], members, history).label == "Unranked"
    small = population(n=MIN_RIDERS - 1)
    data = style(members[0], members, history, small)
    assert not data.ranked and data.population == 0
    lone = Member(9, 1009, "anomaly")
    bad = rider(lone, FLAT, flags=(Flag.POWER_ANOMALY,))
    assert style(lone, [lone, *members], [bad, *history], population()).durations == []


def test_radar_spreads_percentiles_from_the_floor_to_the_edge():
    assert Duration.spread(0) == RADAR_FLOOR
    assert Duration.spread(None) == RADAR_FLOOR
    assert Duration.spread(100) == 1.0
    assert RADAR_FLOOR < Duration.spread(50) < 1.0
