"""The image cards render, at sensible sizes, from full and sparse data."""

from __future__ import annotations

import io
from dataclasses import replace

import pytest
from PIL import Image

from tests.conftest import make_stored
from zracing.bot.cards import DigestRow
from zracing.models import Flag, Status
from zracing.ratings.records import records
from zracing.ratings.standings import head_to_head, standings
from zracing.render import images
from zracing.render.service import NotFound, image_url, render, version
from zracing.storage.memory import MemoryStore


def size(png: bytes) -> tuple[int, int]:
    image = Image.open(io.BytesIO(png))
    assert image.format == "PNG"
    return image.size


@pytest.fixture
def race(members):
    mine = make_stored(members[0])
    theirs = make_stored(members[1], zwift_id=1002, finish_time_s=3016.0, position_cat=6)
    return mine, [mine, theirs]


def test_race_card(race):
    mine, others = race
    width, height = size(images.race_card(mine, others, others))
    assert width == 1000 and 900 < height < 2000


def test_race_card_survives_a_sparse_dq(members):
    bare = make_stored(members[0], status=Status.DQ, flags=(Flag.DISQUALIFIED,), event_title="",
                       route=None, distance_km=None, avg_power=None, wkg=None, np=None,
                       peak_5s=None, peak_15s=None, peak_30s=None, peak_1m=None, peak_2m=None,
                       peak_5m=None, peak_20m=None, avg_hr=None, max_hr=None, weight_kg=None,
                       finish_time_s=None, gap_to_winner_s=None)
    assert size(images.race_card(bare, [bare], [bare]))[0] == 1000


def test_group_profile_records_standings_and_digest(members, race):
    from datetime import UTC, datetime

    mine, others = race
    assert size(images.group_card(others))[0] == 1000
    assert size(images.profile_card(members[0], others))[0] == 1000
    assert size(images.profile_card(members[0], []))[0] == 1000
    assert size(images.records_card(records(members[0], others), others))[0] == 1000
    assert size(images.standings_card("Series", standings(members, others), 1))[0] == 1000
    assert size(images.standings_card("Empty", [], 0))[0] == 1000
    week = datetime(2026, 10, 12, tzinfo=UTC)
    rows = [DigestRow("jorgen", 2, 30.0, 4)]
    assert size(images.digest_card(week, week, rows, wins=["a"], podiums=[], pbs=["b"] * 9,
                                   group_races=1))[0] == 1000


def test_h2h_card_with_and_without_shared_races(members):
    from datetime import UTC, datetime, timedelta

    start = datetime(2026, 10, 1, 18, tzinfo=UTC)
    history = []
    for i in range(3):
        when = start + timedelta(days=i)
        history.append(make_stored(members[0], race_id=str(i), started_at=when,
                                   position_overall=10 + i, finish_time_s=3000.0 + i))
        history.append(make_stored(members[1], race_id=str(i), zwift_id=1002, started_at=when,
                                   position_overall=12 - i, finish_time_s=3001.0 - 4 * i))
    record = head_to_head(members[0], members[1], history)
    assert [pair[0].race_id for pair in record.shared] == ["0", "1", "2"]
    width, height = size(images.h2h_card(record, history))
    assert width == 1000 and height > 1800  # scoreline, comparison, curve, gap trend, races
    alone = head_to_head(members[0], members[1], history[::2])
    assert alone.races_together == 0
    assert size(images.h2h_card(alone, history[::2]))[0] == 1000
    assert size(images.h2h_card(alone, []))[0] == 1000


def test_series_overview_card(members, race):
    _, others = race
    tiles = [(f"Series {i} with a rather long name that will not fit", others,
              standings(members, others)) for i in range(14)]
    width, height = size(images.series_overview_card(tiles))
    assert width == 1000 and height > 1500  # twelve tiles in six rows, the rest summarised
    assert size(images.series_overview_card([]))[0] == 1000


def test_a_long_name_is_truncated_not_overflowing(members):
    long = replace(members[0], display_name="A" * 120)
    stored = make_stored(long, event_title="B" * 300)
    assert size(images.race_card(stored, [stored], [stored]))[0] == 1000


def test_service_renders_from_the_store(members, race):
    mine, others = race
    store = MemoryStore(members=members)
    for stored in others:
        store.save_result(stored)
    assert size(render("result", {"race": "4488123", "rider": "1001"}, store, 0))[0] == 1000
    assert size(render("group", {"race": "4488123"}, store, 0))[0] == 1000
    assert size(render("profile", {"rider": "1001"}, store, 0))[0] == 1000
    assert size(render("standings", {"series": "ZHR Morning Race"}, store, 0))[0] == 1000
    assert size(render("h2h", {"a": "1001", "b": "1002"}, store, 0))[0] == 1000
    assert size(render("series", {}, store, 0))[0] == 1000
    assert size(render("ping", {}, None))[0] == 200
    with pytest.raises(NotFound):
        render("result", {"race": "999", "rider": "1001"}, store)
    with pytest.raises(ValueError):
        render("nonsense", {}, store)


def test_image_urls_carry_a_version(config):
    from zracing.config import Config

    assert image_url(config, "profile", "x", rider=1) is None  # no public URL configured
    public = Config(public_url="https://z.example/")
    url = image_url(public, "result", version("a"), race=1, rider=2)
    assert url == f"https://z.example/api/image?kind=result&race=1&rider=2&v={version('a')}"
    assert version("a") != version("b")


def test_new_cards_render(members, race):
    from datetime import UTC, datetime

    from zracing.monthly import monthly_data
    from zracing.ratings.form import form
    from zracing.ratings.leaderboard import METRICS, leaderboard

    _, others = race
    for key in METRICS:
        assert size(images.leaderboard_card(key, leaderboard(members, others, key)))[0] == 1000
    assert size(images.leaderboard_card("20m", []))[0] == 1000
    now = datetime(2026, 9, 1, tzinfo=UTC)
    assert size(images.form_card(form(members[0], others, now)))[0] == 1000
    assert size(images.form_card(form(members[0], [], now)))[0] == 1000
    data = monthly_data(members, others, datetime(2026, 8, 1, tzinfo=UTC))
    assert size(images.monthly_card(data))[0] == 1000


def test_service_renders_the_new_kinds(members, race):
    _, others = race
    store = MemoryStore(members=members)
    for stored in others:
        store.save_result(stored)
    assert size(render("leaderboard", {"metric": "wkg"}, store, 0))[0] == 1000
    assert size(render("form", {"rider": "1001"}, store, 0))[0] == 1000
    assert size(render("monthly", {"month": "2026-08-01"}, store, 0))[0] == 1000
    with pytest.raises(NotFound):
        render("monthly", {"month": "2020-01-01"}, store, 0)
    with pytest.raises(ValueError):
        render("leaderboard", {"metric": "nope"}, store, 0)


def test_a_new_design_gives_every_image_a_new_url(monkeypatch):
    """Discord caches by URL for good: same data, new drawing code, new URL."""
    import zracing.render.service as service

    before = version("same data")
    monkeypatch.setattr(service, "design", lambda: "redrawn")
    assert version("same data") != before


def test_style_card_and_service(members, race):
    from zracing.ratings.style import style

    _, others = race
    assert size(images.style_card(style(members[0], members, others)))[0] == 1000
    assert size(images.style_card(style(members[0], members, [])))[0] == 1000
    store = MemoryStore(members=members)
    for stored in others:
        store.save_result(stored)
    assert size(render("style", {"rider": "1001"}, store, 0))[0] == 1000


def test_style_and_profile_with_a_population(members, race):
    from tests.test_style import population
    from zracing.ratings.population import STATE_KEY
    from zracing.ratings.style import style

    _, others = race
    from tests.test_style import FLAT

    pop = population([(m, FLAT, 75.0) for m in members])
    ranked = style(members[0], members, others, pop)
    assert ranked.ranked
    assert size(images.style_card(ranked))[0] == 1000
    store = MemoryStore(members=members)
    for stored in others:
        store.save_result(stored)
    store.set_state(STATE_KEY, pop.as_state())
    assert size(render("style", {"rider": "1001"}, store, 0))[0] == 1000
    assert size(render("profile", {"rider": "1001"}, store, 0))[0] == 1000


def test_race_card_with_its_category_field(race):
    from tests.test_field import field

    stored, others = race
    rows = [replace(p, category=stored.result.category) for p in field()]
    assert size(images.race_card(stored, others, others, rows))[0] == 1000


def test_segment_card_and_service(members):
    from zracing.models import Segment, SegmentEffort

    store = MemoryStore(members=members)
    store.save_segments([Segment(38, "Titans Grove Forward", "KOM")])
    store.save_efforts([SegmentEffort("1", m.zwift_id, 38, 250.0 + i, wkg=4.9, watts=346,
                                      event_title="ZRL Race 3") for i, m in enumerate(members)])
    assert size(render("segment", {"id": "38"}, store, 0))[0] == 1000
    try:
        render("segment", {"id": "99"}, store, 0)
    except NotFound:
        pass
    else:
        raise AssertionError("an unknown segment is not found")
