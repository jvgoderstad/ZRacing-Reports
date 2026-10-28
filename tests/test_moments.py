"""Milestones and rivalry lines on cards."""

from __future__ import annotations

from datetime import timedelta

from tests.conftest import RACE_START, make_stored
from zracing.bot.cards import render_card
from zracing.models import Status
from zracing.ratings.moments import milestones, rivalries


def race(member, i, **kw):
    kw.setdefault("zwift_id", member.zwift_id)
    return make_stored(member, race_id=str(i), started_at=RACE_START + timedelta(days=i), **kw)


def test_tenth_race_and_first_podium(members):
    history = [race(members[0], i, position_cat=20) for i in range(9)]
    tenth = race(members[0], 9, position_cat=3)
    assert milestones(tenth, history + [tenth]) == ["10th race tracked", "First recorded podium"]
    # Only the first: a later podium is not a milestone.
    eleventh = race(members[0], 10, position_cat=2)
    assert milestones(eleventh, history + [tenth, eleventh]) == []


def test_first_win_and_category_upgrade(members):
    before = race(members[0], 1, position_cat=2, category="C")
    win = race(members[0], 2, position_cat=1, category="B")
    assert milestones(win, [before, win]) == ["First recorded win", "First race in Cat B"]


def test_racing_up_again_after_a_lower_pen_is_no_milestone(members):
    """ZRL in C, a cup race in D, ZRL in C again: nothing new about Cat C."""
    zrl = race(members[0], 1, category="C")
    cup = race(members[0], 2, category="D")
    again = race(members[0], 3, category="C")
    assert milestones(again, [zrl, cup, again]) == []


def test_a_dq_is_never_a_milestone(members):
    history = [race(members[0], i) for i in range(9)]
    dq = race(members[0], 9, status=Status.DQ)
    assert milestones(dq, history + [dq]) == []


def _pair(members, i, mine, theirs):
    return (race(members[0], i, position_overall=mine),
            race(members[1], i, zwift_id=1002, position_overall=theirs))


def test_first_time_ahead_after_a_losing_run(members):
    history = [r for i in range(3) for r in _pair(members, i, 20, 10)]
    me, them = _pair(members, 5, 8, 12)
    lines = rivalries(me, [me, them], history + [me, them])
    assert lines == ["First time ahead of sondre in 4 races"]


def test_a_streak_of_three(members):
    history = [r for i in range(2) for r in _pair(members, i, 5, 10)]
    me, them = _pair(members, 5, 5, 10)
    assert rivalries(me, [me, them], history + [me, them]) == ["3 in a row ahead of sondre"]
    # Nothing to say when finishing behind.
    assert rivalries(them, [me, them], history + [me, them]) == []


def test_card_carries_milestones_and_rivalries(members):
    stored = make_stored(members[0])
    card = render_card(stored, milestones=["10th race tracked"],
                       rivalries=["3 in a row ahead of sondre"])
    text = card.as_text()
    assert "10th race tracked" in text and "3 in a row ahead of sondre" in text
    assert "🏅 10th race tracked" in card.summary
