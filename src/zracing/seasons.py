"""Seasons, computed rather than stored.

Season 1 starts at SEASON_START and every season after it follows on for
SEASON_WEEKS with no gap, so there is nothing to seed and nothing to remember to
roll over. Nothing resets at a boundary either: Clean is slow-moving by design,
and standings simply count the races inside the window.
"""

from __future__ import annotations

from datetime import datetime

from zracing.config import Config, utcnow
from zracing.models import Season


def season_at(config: Config, when: datetime) -> Season | None:
    """The season containing `when`, or None before the first one starts."""
    if when < config.season_start:
        return None
    number = (when - config.season_start) // config.season_length + 1
    starts_at = config.season_start + (number - 1) * config.season_length
    return Season(
        id=number,
        name=f"Season {number}",
        starts_at=starts_at,
        ends_at=starts_at + config.season_length,
    )


def current_season(config: Config, now: datetime | None = None) -> Season | None:
    return season_at(config, now or utcnow())
