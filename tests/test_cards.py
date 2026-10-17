from __future__ import annotations

from tests.conftest import make_stored
from zracing.bot.cards import render_card, render_group_card
from zracing.models import Flag, Status


def test_card_matches_the_brief(members):
    mine = make_stored(members[0])
    theirs = make_stored(members[1], zwift_id=1002, position_cat=6, finish_time_s=3016.0)
    card = render_card(mine, others=[mine, theirs])
    text = card.as_text()

    assert "ZHR Morning Race — Watopia Figure 8" in text
    assert "Cat B · 34.2 km · 19 Aug" in text
    assert "P4 / 41" in text
    assert "+18 pts" in text
    assert "+0:12 to winner" in text
    assert "268 W · 3.6 W/kg · NP 281" in text
    assert "20m 291 W  ·  5m 348 W  ·  1m 512 W" in text
    assert "Beat @sondre by 4s" in text
    assert "⚠︎ provisional" in text
    assert "Season" not in text


def test_card_links_to_the_race_and_shows_its_id(members):
    card = render_card(make_stored(members[0]))
    assert card.url == "https://zwiftpower.com/events.php?zid=4488123"
    assert card.to_embed_dict()["url"] == card.url
    assert card.footer.endswith("race 4488123")


def test_card_shows_personal_bests(members):
    card = render_card(make_stored(members[0]), pbs=["5m 348 W (was 331 W)"])
    assert "🔥 PB  5m 348 W (was 331 W)" in card.as_text()


def test_two_power_lines_maximum(members):
    card = render_card(make_stored(members[0]))
    power_lines = [line for line in card.lines if " W" in line]
    assert len(power_lines) == 2


def test_dq_is_said_plainly(members):
    stored = make_stored(members[0], status=Status.DQ, flags=(Flag.DISQUALIFIED,))
    card = render_card(stored)
    assert "DQ" in card.as_text()
    assert "✖ disqualified" in card.footer
    assert "to winner" not in card.as_text()


def test_flags_are_shown_without_drama(members):
    card = render_card(make_stored(members[0], flags=(Flag.NO_HR,)))
    assert "no HR" in card.footer
    assert "provisional" in card.footer


def test_phase_two_swaps_points_for_velo(members):
    """Same layout, one field."""
    stored = make_stored(members[0], velo_delta=18.0, velo_after=1547.0, velo_rated=True)
    text = render_card(stored).as_text()
    assert "vELO ▲ +18 → 1547" in text
    assert "pts" not in text


def test_unrated_races_say_so(members):
    stored = make_stored(members[0], velo_rated=False, zp_points=18.0)
    assert "unrated" in render_card(stored).as_text()


def test_card_survives_a_sparse_result(members):
    stored = make_stored(
        members[0],
        event_title="",
        route=None,
        distance_km=None,
        avg_power=None,
        wkg=None,
        np=None,
        peak_20m=None,
        peak_5m=None,
        peak_1m=None,
        zp_points=None,
        gap_to_winner_s=None,
        field_size_cat=None,
        field_size_overall=None,
    )
    text = render_card(stored).as_text()
    assert "Race 4488123" in text
    assert "P4" in text


def test_group_card_orders_members_by_finish_time(members):
    slow = make_stored(members[0], finish_time_s=3020.0, position_cat=9)
    fast = make_stored(members[1], zwift_id=1002, finish_time_s=3000.0, position_cat=3)
    card = render_group_card([slow, fast])
    text = card.as_text()
    assert card.title.startswith("👥 ZHR Morning Race")
    assert text.index("sondre") < text.index("jorgen")
    assert "+0:20" in text
    assert card.footer == "2 members · race 4488123"


def test_group_card_puts_a_dq_last(members):
    dq = make_stored(members[1], zwift_id=1002, finish_time_s=2900.0, status=Status.DQ)
    card = render_group_card([dq, make_stored(members[0])])
    text = card.as_text()
    assert text.index("jorgen") < text.index("sondre")
    assert "sondre" in text and "DQ" in text
