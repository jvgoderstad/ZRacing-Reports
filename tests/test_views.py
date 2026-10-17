from __future__ import annotations

from tests.conftest import make_stored
from zracing.bot import views
from zracing.ratings.standings import head_to_head, profile_summary, standings


def test_standings_table_shows_points_in_phase_one(members):
    results = [
        make_stored(members[0], zp_points=18.0),
        make_stored(members[1], zwift_id=1002, zp_points=9.0, position_cat=7),
    ]
    text = views.standings_table(standings(members, results), "ZHR Morning Race")
    assert "**ZHR Morning Race**" in text
    assert "pts" in text and "vELO" not in text
    assert "jorgen" in text and "sondre" in text
    assert "P4" in text and "clean" not in text.lower()


def test_standings_table_switches_to_velo_when_it_exists(members):
    results = [make_stored(members[0], velo_delta=18.0)]
    assert "vELO" in views.standings_table(standings(members, results), "Series")


def test_empty_standings_say_so():
    assert "No races in **Series** yet" in views.standings_table([], "Series")


def test_series_overview_names_each_leader(members):
    table = standings(members, [make_stored(members[0], zp_points=18.0)])
    text = views.series_overview([("NCF eCUP 26/27 - Sesong 1", table)])
    assert "**NCF eCUP 26/27 - Sesong 1** — 1 result · leader jorgen 18 pts" in text


def test_profile_shows_the_record_and_the_last_five(members):
    results = [make_stored(members[0], race_id=str(i)) for i in range(7)]
    text = views.profile_text(profile_summary(members[0], results))
    assert "7 races" in text
    assert "Clean" not in text and "Season" not in text
    assert "Last 5" in text
    assert text.count("ZHR Morning Race") == 5


def test_profile_of_a_member_with_no_races(members):
    text = views.profile_text(profile_summary(members[0], []))
    assert "No races recorded yet." in text


def test_head_to_head_reads_as_a_scoreline(members):
    results = [
        make_stored(members[0], race_id="1", position_overall=4, finish_time_s=3000.0),
        make_stored(
            members[1], race_id="1", zwift_id=1002, position_overall=9, finish_time_s=3020.0
        ),
    ]
    text = views.h2h_text(head_to_head(members[0], members[1], results))
    assert "jorgen 1 — 0 sondre" in text


def test_head_to_head_with_no_shared_races(members):
    assert "have not raced" in views.h2h_text(head_to_head(members[0], members[1], []))
