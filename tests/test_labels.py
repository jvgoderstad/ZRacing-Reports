"""Race type and category labels, shown only where they tell the reader something."""

from __future__ import annotations

from datetime import timedelta

from tests.conftest import RACE_START, make_result, make_stored
from zracing import labels
from zracing.models import Member
from zracing.providers import mapping


def test_race_type_from_format_tags_and_name():
    assert labels.race_type("TYPE_RIDE TYPE_RIDE ", "Stage 1 - Tour of Watopia") == "Group ride"
    assert labels.race_type("TYPE_RACE TYPE_TIME_TRIAL", "Zwift TT Club") == "Time trial"
    assert labels.race_type("TYPE_RACE", "SISU Tour - Stage 1 (iTT)") == "Time trial"
    assert labels.race_type("TYPE_RACE", "ZRL Race 3 - TTT") == "Team time trial"
    assert labels.race_type("TYPE_TEAM_TIME_TRIAL", "Zwift Racing League") == "Team time trial"
    assert labels.race_type("TYPE_RACE", "Zwift Crit Racing Club - Castle Crit") == "Crit"
    assert labels.race_type("TYPE_RACE", "Stage 2 - Race - Tour of Watopia") == ""
    assert labels.race_type("TYPE_RACE", "WTRL - Triad Cup - R1/3 - by TT1") == ""
    assert labels.short_type("Time trial") == "TT" and labels.short_type("") == ""


def test_the_profile_row_gives_the_detection_its_race_type():
    row = {"zid": "1", "zwid": 1, "event_title": "GTN Kit Unlock Ride", "f_t": "TYPE_RIDE "}
    assert mapping.detection_from_profile_row(row, 1).race_type == "Group ride"


def test_categories_only_show_when_they_vary():
    same = [make_result(category="C"), make_result(category="C")]
    assert not labels.mixed(same)
    assert labels.mixed([*same, make_result(category="B")])
    assert labels.place(3, "C", False) == "P3"
    assert labels.place(3, "C", True) == "P3 · C"
    assert labels.place(None, "C", True) == "—"


def test_the_recap_names_each_best_finish_category_when_they_differ():
    from zracing.digest import digest_data

    members = [Member(1, 1001, "jorgen"), Member(2, 1002, "sondre")]
    a = make_stored(members[0], race_id="1", category="B", position_cat=5)
    b = make_stored(members[1], race_id="2", zwift_id=1002, category="D", position_cat=2)
    end = RACE_START + timedelta(days=2)
    digest = digest_data(members, [a, b], end)
    assert digest.mixed
    assert {(r.best, r.category) for r in digest.rows} == {(5, "B"), (2, "D")}
    assert digest.podiums == ["sondre P2 (Cat D) — ZHR Morning Race"]
    same = digest_data(members, [a], end)
    assert not same.mixed


def test_standings_and_records_mark_mixed_categories():
    from zracing.ratings.records import records
    from zracing.ratings.standings import mixed_categories, standings

    member = Member(1, 1001, "jorgen")
    history = [make_stored(member, race_id="1", category="B", position_cat=7),
               make_stored(member, race_id="2", category="C", position_cat=2)]
    record = records(member, history)
    assert record.mixed and record.best_finish.stored.result.category == "C"
    table = standings([member], history)
    assert table[0].best_category == "C"
    assert not mixed_categories(table)  # one rider, one best: nothing to tell apart


def test_group_rides_count_for_nothing():
    from zracing.digest import digest_data
    from zracing.ratings.moments import milestones
    from zracing.ratings.records import records
    from zracing.ratings.standings import beat_line, head_to_head, standings

    a, b = Member(1, 1001, "jorgen"), Member(2, 1002, "sondre")
    race = make_stored(a, race_id="1", position_cat=4)
    ride_a = make_stored(a, race_id="2", position_cat=1, race_type="Group ride")
    ride_b = make_stored(b, race_id="2", zwift_id=1002, position_cat=2,
                         race_type="Group ride", finish_time_s=4000.0)
    history = [race, ride_a, ride_b]

    record = records(a, history)
    assert (record.races, record.wins) == (1, 0)
    assert standings([a], history)[0].races == 1
    assert head_to_head(a, b, history).shared == []
    assert beat_line(ride_a.result, [ride_b]) is None
    assert milestones(ride_a, history) == []
    digest = digest_data([a, b], history, RACE_START + timedelta(days=2))
    assert [(r.name, r.races) for r in digest.rows] == [("jorgen", 1)]
    assert digest.wins == []
