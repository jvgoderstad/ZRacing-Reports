"""The stats window: history cards count recent races only."""

from __future__ import annotations

from datetime import timedelta

from tests.conftest import RACE_START, make_stored
from zracing.bot.handlers import Commands
from zracing.config import Config
from zracing.ratings.window import basis, recent
from zracing.storage.memory import MemoryStore


def test_recent_keeps_the_window_only(members):
    now = RACE_START + timedelta(days=100)
    old = make_stored(members[0], race_id="old")
    new = make_stored(members[0], race_id="new", started_at=now - timedelta(days=5))
    undated = make_stored(members[0], race_id="undated", started_at=None)
    kept = recent([old, new, undated], 90, now)
    assert [s.race_id for s in kept] == ["new"]  # undated is outside any window
    assert len(recent([old, new], 0, now)) == 2  # 0 counts everything


def test_basis_reads_as_a_note():
    assert basis(90) == "Based on the last 90 days"
    assert basis(0) == "Based on every stored race"


def test_replies_leave_out_races_older_than_the_window(members):
    store = MemoryStore(members=members)
    store.save_result(make_stored(members[0]))  # RACE_START, long ago by now
    handlers = Commands(store, Config(public_url="", stats_window_days=1))
    assert "0 races" in handlers.profile(1, "jorgen").content
    assert handlers.series_choices("") == []


def test_windowed_asks_the_store_for_the_window_only(members):
    from zracing.ratings.window import windowed

    store = MemoryStore(members=members)
    store.save_result(make_stored(members[0]))  # RACE_START, long ago by now
    assert windowed(store, 1) == []
    assert len(windowed(store, 0)) == 1
