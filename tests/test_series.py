import pytest

from tests.conftest import make_stored
from zracing.series import by_series, find, series_name


@pytest.mark.parametrize(
    ("title", "series"),
    [
        # Real names from the group's ZwiftPower history.
        ("NCF eCUP 26/27 - Sesong 1 - Runde 1 - Sc - H", "NCF eCUP 26/27 - Sesong 1"),
        ("NCF eCUP 26/27 - Sesong 1 - Runde 4 - Sc - A", "NCF eCUP 26/27 - Sesong 1"),
        ("Zwift Racing League 26/27: Fast & Fresh : Open EMEAE West Div 2",
         "Zwift Racing League 26/27: Fast & Fresh"),
        ("PACK 1.5 Weekly Wind Down", "PACK 1.5 Weekly Wind Down"),
        # Stage first, route last — how Zwift names its own series.
        ("Stage 2 - Tour of Watopia 2026", "Tour of Watopia 2026"),
        ("Stage 1 - Race - Tour of Watopia 2026", "Tour of Watopia 2026"),
        ("Stage 3 - Makuri Madness - WhatYumeziWereLost?", "Makuri Madness"),
        ("Stage 1 - ZRacing - DURA-ACE - Croissant", "ZRacing - DURA-ACE"),
        ("Stage 2 - Zwift TT - DURA-ACE - Neokyo All-Nighter", "Zwift TT - DURA-ACE"),
        ("Stage 2 - Zwift Crit Club - DURA-ACE - Mech Isle Loop", "Zwift Crit Club - DURA-ACE"),
        ("Stage 5 - Race - Tour Fever", "Tour Fever"),
        ("Zwift Racing League 26/27: Fast & Fresh : Open Olive League Division 2 - Race 3",
         "Zwift Racing League 26/27: Fast & Fresh"),
        ("NCF eCUP 26/27 - Sesong 1 - Runde 1 - Sc - Herrer", "NCF eCUP 26/27 - Sesong 1"),
        ("Friday Night Fun Race", "Friday Night Fun Race"),
        ("GTN Kit Unlock Ride", "GTN Kit Unlock Ride"),
        # Common shapes.
        ("Tour de Zwift Stage 3: Watopia", "Tour de Zwift"),
        ("KISS Racing 100 - Race #4", "KISS Racing 100"),
        ("DIRT Dadurday Race Series R5 (C)", "DIRT Dadurday Race Series"),
        ("Herd Hump Day 18:00 UTC", "Herd Hump Day"),
        ("ZRL Women - Round 2", "ZRL Women"),
        ("ZHR Morning Race", "ZHR Morning Race"),
        ("", ""),
    ],
)
def test_series_name(title, series):
    assert series_name(title) == series


def test_results_group_by_series_latest_first(members):
    from datetime import timedelta

    from tests.conftest import RACE_START

    old = make_stored(members[0], race_id="1", event_title="Cup - Round 1",
                      started_at=RACE_START - timedelta(days=9))
    crit = make_stored(members[0], race_id="2", event_title="Weekly Crit",
                       started_at=RACE_START - timedelta(days=1))
    also = make_stored(members[0], race_id="3", event_title="Cup - Round 2")
    groups = by_series([old, crit, also])
    assert list(groups) == ["Cup", "Weekly Crit"]  # Cup raced most recently
    assert {s.race_id for s in groups["Cup"]} == {"1", "3"}


def test_find_prefers_an_exact_name():
    names = ["NCF eCUP 26/27 - Sesong 1", "NCF eCUP 26/27 - Sesong 2"]
    assert find("ncf ecup 26/27 - sesong 1", names) == ["NCF eCUP 26/27 - Sesong 1"]
    assert find("ncf", names) == names
    assert find("tour", names) == []
