"""The rolling window the history cards are built from.

Profile, records, head-to-head and the series tables count only the last
`STATS_WINDOW_DAYS` of races, so they describe current form and say so on the
card. Older results stay stored; they just stop counting.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from zracing.config import utcnow
from zracing.models import StoredResult


def recent(results: Iterable[StoredResult], days: int,
           now: datetime | None = None) -> list[StoredResult]:
    """The results inside the window; all of them when `days` is 0 or less.

    A result with no start time is kept: it is rare, and dropping it would hide
    a race rather than date it.
    """
    if days <= 0:
        return list(results)
    cutoff = (now or utcnow()) - timedelta(days=days)
    return [s for s in results if s.result.started_at is None or s.result.started_at >= cutoff]


def basis(days: int) -> str:
    """The note a card carries about what it counts."""
    return f"Based on the last {days} days" if days > 0 else "Based on every stored race"
