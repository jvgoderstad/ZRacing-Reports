from __future__ import annotations

from tests.conftest import make_stored
from zracing.bot import views
from zracing.models import Status
from zracing.ratings.standings import head_to_head, profile_summary, standings


def test_standings_table_shows_points_in_phase_one(members, season, config):
    results = [make_stored(members[0], zp_points=18.0)]
    text = views.standings_table(standings(members, results, season, config), season)
    assert "pts" in text and "vELO" not in text
    assert "jorgen" in text and "sondre" in text
    assert "clean" in text


def test_standings_table_switches_to_velo_when_it_exists(members, season, config):
    results = [make_stored(members[0], velo_delta=18.0)]
    text = views.standings_table(standings(members, results, season, config), season)
    assert "vELO" in text


def test_empty_standings_say_so(season):
    assert "No races yet" in views.standings_table([], season)


def test_profile_shows_clean_and_the_last_five(members, season, config):
    results = [make_stored(members[0], race_id=str(i)) for i in range(7)]
    text = views.profile_text(profile_summary(members[0], members, results, season, config))
    assert "Clean 5." in text
    assert "Last 5" in text
    assert text.count("ZHR Morning Race") == 5


def test_profile_of_a_member_with_no_races(members, season, config):
    text = views.profile_text(profile_summary(members[0], members, [], season, config))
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


def test_season_status(season):
    text = views.season_text(season, races=11)
    assert "Season 1" in text and "11 races" in text
    assert "days remaining" in text


def test_season_status_with_no_season():
    assert "No season is running" in views.season_text(None, races=0)


def test_recheck_reports_whether_anything_moved(members):
    before = make_stored(members[0])
    after = make_stored(members[0], position_cat=3, status=Status.FINAL)
    assert "Card updated" in views.recheck_text(before, after)
    assert "nothing moved" in views.recheck_text(before, before)
