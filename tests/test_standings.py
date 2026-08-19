from __future__ import annotations

from tests.conftest import make_stored
from zracing.models import Flag, Status
from zracing.ratings.standings import beat_line, head_to_head, profile_summary, standings


def test_phase_one_ranks_on_zwiftpower_points(members, season, config):
    results = [
        make_stored(members[0], race_id="1", zp_points=18.0),
        make_stored(members[0], race_id="2", zp_points=12.0),
        make_stored(members[1], race_id="1", zwift_id=1002, zp_points=25.0),
    ]
    table = standings(members, results, season, config)
    assert [s.member.display_name for s in table] == ["jorgen", "sondre"]
    assert table[0].zp_points == 30.0
    assert table[0].races == 2


def test_phase_two_ranks_on_velo_gained(members, season, config):
    """One branch, right here, and nothing else moves."""
    results = [
        make_stored(members[0], race_id="1", zp_points=99.0, velo_delta=3.0),
        make_stored(members[1], race_id="1", zwift_id=1002, zp_points=1.0, velo_delta=40.0),
    ]
    table = standings(members, results, season, config)
    assert [s.member.display_name for s in table] == ["sondre", "jorgen"]
    assert table[0].velo_gained == 40.0


def test_races_outside_the_season_do_not_count(members, season, config):
    from datetime import timedelta

    from tests.conftest import RACE_START

    results = [
        make_stored(members[0], race_id="1", zp_points=18.0),
        make_stored(
            members[0], race_id="old", zp_points=999.0, started_at=RACE_START - timedelta(days=30)
        ),
    ]
    table = standings(members, results, season, config)
    assert table[0].zp_points == 18.0
    assert table[0].races == 1


def test_a_dq_scores_nothing(members, season, config):
    results = [
        make_stored(
            members[0], race_id="1", zp_points=18.0, status=Status.DQ, flags=(Flag.DISQUALIFIED,)
        )
    ]
    table = standings(members, results, season, config)
    dqd = next(s for s in table if s.member.display_name == "jorgen")
    assert dqd.zp_points == 0.0
    assert dqd.races == 0
    assert dqd.clean < 5.0
    # ...and a clean rider with no races outranks one who was disqualified.
    assert table[0].member.display_name == "sondre"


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


def test_profile_summary_reports_rank_and_last_five(members, season, config):
    results = [make_stored(members[0], race_id=str(i), zp_points=1.0) for i in range(7)]
    summary = profile_summary(members[0], members, results, season, config)
    assert summary.rank == 1
    assert len(summary.recent) == 5
    assert summary.standing.races == 7
