from __future__ import annotations

from tests.conftest import make_stored
from zracing.models import Flag, Status
from zracing.ratings.standings import beat_line, head_to_head, profile_summary, standings


def test_phase_one_ranks_on_zwiftpower_points(members):
    results = [
        make_stored(members[0], race_id="1", zp_points=18.0),
        make_stored(members[0], race_id="2", zp_points=12.0),
        make_stored(members[1], race_id="1", zwift_id=1002, zp_points=25.0),
    ]
    table = standings(members, results)
    assert [s.member.display_name for s in table] == ["jorgen", "sondre"]
    assert table[0].zp_points == 30.0
    assert table[0].races == 2


def test_phase_two_ranks_on_velo_gained(members):
    """One branch, right here, and nothing else moves."""
    results = [
        make_stored(members[0], race_id="1", zp_points=99.0, velo_delta=3.0),
        make_stored(members[1], race_id="1", zwift_id=1002, zp_points=1.0, velo_delta=40.0),
    ]
    table = standings(members, results)
    assert [s.member.display_name for s in table] == ["sondre", "jorgen"]
    assert table[0].velo_gained == 40.0


def test_only_members_who_rode_are_in_the_table(members):
    table = standings(members, [make_stored(members[0], zp_points=18.0)])
    assert [s.member.display_name for s in table] == ["jorgen"]


def test_points_tie_goes_to_the_better_finish(members):
    results = [
        make_stored(members[0], race_id="1", zp_points=10.0, position_cat=5),
        make_stored(members[1], race_id="1", zwift_id=1002, zp_points=10.0, position_cat=2),
    ]
    assert standings(members, results)[0].member.display_name == "sondre"


def test_a_dq_scores_nothing(members):
    results = [
        make_stored(
            members[0], race_id="1", zp_points=18.0, status=Status.DQ, flags=(Flag.DISQUALIFIED,)
        )
    ]
    assert standings(members, results) == []


def test_head_to_head_only_counts_shared_races(members):
    results = [
        make_stored(members[0], race_id="1", position_overall=4, finish_time_s=3000.0),
        make_stored(
            members[1], race_id="1", zwift_id=1002, position_overall=9, finish_time_s=3020.0
        ),
        make_stored(members[0], race_id="2", position_overall=1, finish_time_s=2900.0),
    ]
    record = head_to_head(members[0], members[1], results)
    assert record.races_together == 1
    assert (record.wins_a, record.wins_b) == (1, 0)
    assert record.average_margin_s == -20.0


def test_beat_line_picks_the_nearest_member(members):
    mine = make_stored(members[0], finish_time_s=3000.0)
    close = make_stored(members[1], zwift_id=1002, finish_time_s=3004.0)
    assert beat_line(mine.result, [mine, close]) == "Beat @sondre by 4s"
    assert beat_line(mine.result, [mine]) is None


def test_profile_summary_is_the_whole_record_and_last_five(members):
    results = [make_stored(members[0], race_id=str(i), zp_points=1.0) for i in range(7)]
    results.append(make_stored(members[1], race_id="x", zwift_id=1002))
    summary = profile_summary(members[0], results)
    assert len(summary.recent) == 5
    assert summary.standing.races == 7
