from datetime import UTC, datetime, timedelta

from zracing.config import Config
from zracing.seasons import current_season, season_at

START = datetime(2026, 8, 20, tzinfo=UTC)


def test_season_one_starts_at_season_start():
    season = season_at(Config(season_start=START), START)
    assert season.id == 1 and season.name == "Season 1"
    assert season.starts_at == START
    assert season.ends_at == START + timedelta(weeks=6)


def test_seasons_roll_over_with_no_gap():
    config = Config(season_start=START)
    last_of_one = season_at(config, START + timedelta(weeks=6) - timedelta(seconds=1))
    first_of_two = season_at(config, START + timedelta(weeks=6))
    assert last_of_one.id == 1
    assert first_of_two.id == 2
    assert first_of_two.starts_at == last_of_one.ends_at


def test_nothing_runs_before_the_first_season():
    assert season_at(Config(season_start=START), START - timedelta(days=1)) is None


def test_the_season_length_is_configurable():
    config = Config(season_start=START, season_weeks=4)
    assert season_at(config, START + timedelta(weeks=9)).id == 3


def test_current_season_uses_the_given_clock():
    config = Config(season_start=START)
    assert current_season(config, now=datetime(2026, 10, 17, tzinfo=UTC)).name == "Season 2"
