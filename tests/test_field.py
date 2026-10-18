"""A member's race against the rest of their category in it."""

from __future__ import annotations

from tests.conftest import make_result
from zracing.models import CURVE_FIELDS, FieldPower, Flag
from zracing.ratings.field import benchmark, benchmark_line, field_notes, standouts

FLAT = (11.0, 9.0, 7.0, 5.5, 4.5, 3.6, 3.1)


def row(zwift_id, position, scale=1.0, category="C", shape=FLAT):
    watts = {f: round(w * scale * 75) for f, w in zip(CURVE_FIELDS, shape, strict=True)}
    return FieldPower("1", zwift_id, None, 75.0, category=category, position=position, **watts)


def field(n=20, category="C"):
    """n riders, the winner strongest, each a bit weaker than the last."""
    return [row(100 + i, i + 1, 1.3 - 0.02 * i, category) for i in range(n)]


def me(shape=FLAT, scale=1.0, **kw):
    watts = {f: round(w * scale * 75) for f, w in zip(CURVE_FIELDS, shape, strict=True)}
    return make_result(race_id="1", zwift_id=1001, category="C", weight_kg=75.0, **watts, **kw)


def test_what_it_took_compares_with_the_winner_and_the_top_ten():
    b = benchmark(me(), field())
    assert round(b.winner, 2) == round(3.1 * 1.3, 2) and not b.won
    assert b.mine < b.top10 < b.winner
    line = benchmark_line(b)
    assert line == (f"Cat C winner {b.winner:.2f} W/kg for 20 min · top 10 {b.top10:.2f}"
                    f" · you {b.mine:.2f}")


def test_a_winner_is_told_what_they_won_on():
    riders = [row(1001, 1, 1.4), *field()[1:]]
    b = benchmark(me(scale=1.4), riders)
    assert b.won
    assert benchmark_line(b) == f"Won Cat C on {b.mine:.2f} W/kg for 20 min · top 10 {b.top10:.2f}"


def test_only_the_members_own_category_counts():
    assert benchmark(me(), field(category="A")) is None
    assert benchmark(me(), field(n=3)) is None  # too few to say anything


def test_a_big_sprint_stands_out_and_its_neighbour_does_not_repeat_it():
    kick = (16.0, 12.5, 7.0, 5.5, 4.5, 3.6, 3.1)  # best 5s and 15s in the category
    lines = standouts(me(shape=kick), field())
    assert lines == ["Best 5s in Cat C: 16.0 W/kg (of 21)"]


def test_second_third_and_top_share_are_worded():
    riders = field(30)
    shape = (14.0, 9.0, 7.0, 5.5, 4.5, 3.6, 3.95)
    lines = standouts(me(shape=shape), riders)
    assert any(line.startswith(("2nd-best 5s", "3rd-best 5s", "Best 5s")) for line in lines)
    assert any("20 min in Cat C" in line for line in lines)


def test_nothing_ordinary_or_flagged_is_said():
    assert standouts(me(), field()) == []
    kick = (16.0, 12.5, 7.0, 5.5, 4.5, 3.6, 3.1)
    assert field_notes(me(shape=kick, flags=(Flag.POWER_ANOMALY,)), field())[1:] == []
