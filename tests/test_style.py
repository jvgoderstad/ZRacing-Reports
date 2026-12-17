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


def population(riders=(), n=40, races=3, shape=FLAT, weight=75.0) -> Population:
    """`races` races of n racers with the same shape, from 70% to 130% of it at
    one weight, with each (member, shape, weight) in `riders` in every one."""
    rows = []
    for race in range(races):
        for i in range(n):
            scale = 0.7 + 0.6 * i / (n - 1)
            watts = {f: round(w * scale * weight)
                     for f, w in zip(CURVE_FIELDS, shape, strict=True)}
            rows.append(FieldPower(str(race), 5000 + i, None, weight, **watts))
        for member, curve, kg in riders:
            watts = {f: round(w * kg) for f, w in zip(CURVE_FIELDS, curve, strict=True)}
            rows.append(FieldPower(str(race), member.zwift_id, None, kg, **watts))
    return build(rows, [m.zwift_id for m, _, _ in riders], "2026-10-17T00:00:00+00:00")


def ranked(*shapes, weight=75.0):
    """Members with these shapes, their history, and a population they raced in."""
    members, history = group(*shapes)
    return members, history, population([(m, s, weight) for m, s in zip(members, shapes,
                                                                          strict=True)])


def test_members_are_ranked_in_each_race_field_and_averaged():
    members, _, pop = ranked(FLAT)
    assert pop.riders == 41 and pop.races == 3 and pop.usable
    ranks = pop.ranks(members[0].zwift_id)
    assert ranks.races == 3
    assert 45 < ranks.wkg["peak_20m"] < 55  # the middle of a 70–130% field
    assert ranks.watts["peak_5s"] == ranks.wkg["peak_5s"]  # one weight for everyone
    assert pop.ranks(42) is None
    assert Population.from_state(pop.as_state()) == pop
    assert Population.from_state({}) is None


def test_a_strong_kick_and_a_weak_twenty_minutes_is_a_sprinter():
    members, history, pop = ranked((14.0, 11.0, 8.0, 5.6, 4.4, 3.4, 2.7), FLAT, FLAT)
    data = style(members[0], members, history, pop)
    assert data.label == "Sprinter" and data.population == 43 and data.races == 3
    assert data.strongest.label == "5s" and data.strongest.rank == 1
    assert data.weakest.label == "20m" and data.weakest.rank == 3
    assert data.strongest.top < 10


def test_puncheur_pursuiter_and_climber():
    punch = (11.0, 9.0, 7.6, 6.6, 5.0, 3.7, 3.1)
    pursuit = (11.0, 9.0, 7.0, 5.6, 4.7, 4.3, 3.3)
    climb = (11.0, 9.0, 7.0, 5.5, 4.5, 3.7, 3.7)
    members, history, pop = ranked(punch, pursuit)
    assert style(members[0], members, history, pop).label == "Puncheur"
    assert style(members[1], members, history, pop).label == "Pursuiter"
    light = Member(7, 1007, "light")  # high W/kg, modest watts
    pop = population([(light, climb, 60.0)])
    assert style(light, [light], [rider(light, climb, weight=60.0)], pop).label == "Climber"


def test_a_heavy_rider_with_big_watts_for_twenty_minutes_is_a_tt_rider():
    member = Member(1, 1001, "big")
    shape = (10.0, 8.0, 6.3, 5.0, 4.1, 3.4, 3.15)  # middling in W/kg everywhere
    history = [rider(member, shape, weight=100.0)]
    data = style(member, [member], history, population([(member, shape, 100.0)]))
    assert data.durations[-1].pct_watts > data.durations[-1].pct
    assert data.label == "TT"


def test_an_even_curve_is_an_all_rounder():
    members, history, pop = ranked(tuple(w * 1.1 for w in FLAT))
    data = style(members[0], members, history, pop)
    assert data.label == "All-rounder"


def test_unranked_without_a_population_and_bad_power_never_counts():
    members, history = group((14.0, 11.5, 8.0, 5.6, 4.4, 3.4, 2.9), FLAT)
    assert style(members[0], members, history).label == "Unranked"
    small = population(n=MIN_RIDERS - 3, riders=[(members[0], FLAT, 75.0)])
    data = style(members[0], members, history, small)
    assert not data.ranked and data.population == 0
    elsewhere = population()  # a population the member never raced in
    assert style(members[0], members, history, elsewhere).label == "Unranked"
    lone = Member(9, 1009, "anomaly")
    bad = rider(lone, FLAT, flags=(Flag.POWER_ANOMALY,))
    pop = population([(lone, FLAT, 75.0)])
    assert style(lone, [lone, *members], [bad, *history], pop).durations == []


def test_radar_spreads_percentiles_from_the_floor_to_the_edge():
    assert Duration.spread(0) == RADAR_FLOOR
    assert Duration.spread(None) == RADAR_FLOOR
    assert Duration.spread(100) == 1.0
    assert RADAR_FLOOR < Duration.spread(50) < 1.0


def test_members_are_ranked_in_their_own_category():
    from zracing.ratings.population import MIN_FIELD

    mine = FieldPower("1", 1001, None, 75.0, peak_20m=225, category="C")  # 3.0 W/kg
    # Four C riders below and an A field far above: top of C, bottom of the race.
    cs = [FieldPower("1", 10 + i, None, 75.0, peak_20m=150 + 10 * i, category="C")
          for i in range(MIN_FIELD - 1)]
    a_field = [FieldPower("1", 100 + i, None, 75.0, peak_20m=330 + i, category="A")
               for i in range(20)]
    pop = build([mine, *cs, *a_field], [1001])
    assert pop.ranks(1001).wkg["peak_20m"] == 100.0

    # Too few in the category: ranked against the whole race instead.
    pop = build([mine, *cs[:2], *a_field], [1001])
    assert pop.ranks(1001).wkg["peak_20m"] < 15


def test_each_best_carries_the_date_it_was_set():
    from datetime import UTC, datetime

    from zracing.bot.views import style_text

    me = Member(1, 1001, "jorgen")
    early, late = datetime(2026, 11, 2, tzinfo=UTC), datetime(2026, 12, 14, tzinfo=UTC)
    history = [rider(me, FLAT, race_id="1", started_at=early),
               rider(me, tuple(w * 1.05 for w in FLAT[:5]) + FLAT[5:], race_id="2",
                     started_at=late)]
    pop = population([(me, FLAT, 75.0)])
    data = style(me, [me], history, pop)
    when = {d.name: d.when for d in data.durations}
    assert when["peak_5s"] == late and when["peak_20m"] == early
    text = style_text(data)
    assert "W, 14 Dec)" in text or "W, 2 Nov)" in text
    assert "own category" in text and "racers across" not in text
