from __future__ import annotations

from datetime import UTC, datetime

import pytest

from zracing.config import Config
from zracing.models import Member, RaceResult, Status, StoredResult

RACE_START = datetime(2026, 8, 19, 6, 30, tzinfo=UTC)


@pytest.fixture
def config() -> Config:
    # Text replies by default; the image path has its own tests.
    # Fixtures race on a fixed date, so the tests count every stored race.
    return Config(public_url="", stats_window_days=0)


@pytest.fixture
def members() -> list[Member]:
    return [
        Member(discord_id=1, zwift_id=1001, display_name="jorgen"),
        Member(discord_id=2, zwift_id=1002, display_name="sondre"),
    ]


def make_result(**overrides) -> RaceResult:
    base = dict(
        race_id="4488123",
        zwift_id=1001,
        event_title="ZHR Morning Race",
        route="Watopia Figure 8",
        distance_km=34.2,
        started_at=RACE_START,
        category="B",
        position_cat=4,
        position_overall=11,
        field_size_cat=41,
        field_size_overall=98,
        finish_time_s=3012.0,
        gap_to_winner_s=12.0,
        avg_power=268,
        wkg=3.6,
        np=281,
        peak_20m=291,
        peak_5m=348,
        peak_1m=512,
        peak_5s=980,
        peak_15s=760,
        peak_30s=610,
        peak_2m=420,
        avg_hr=162,
        max_hr=181,
        weight_kg=74.0,
        zp_points=18.0,
        status=Status.PROVISIONAL,
    )
    base.update(overrides)
    return RaceResult(**base)


def make_stored(member: Member, **overrides) -> StoredResult:
    stored_fields = {
        key: overrides.pop(key)
        for key in ("discord_message_id", "posted_at", "last_checked_at", "recheck_count")
        if key in overrides
    }
    overrides.setdefault("zwift_id", member.zwift_id)
    return StoredResult(result=make_result(**overrides), member=member, **stored_fields)
