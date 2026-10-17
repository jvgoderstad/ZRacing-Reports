"""The rolling window the history cards are built from.

Profile, records, head-to-head, the series tables, the leaderboard and form
count only the last `STATS_WINDOW_DAYS` of races, so they describe current
form and say so on the card. Older results stay stored — a full history
import is thousands of rows — and still count for PBs, milestones and
rivalries on race cards.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from zracing.config import utcnow
from zracing.models import StoredResult
from zracing.storage.base import Store


def cutoff(days: int, now: datetime | None = None) -> datetime | None:
    """Where the window starts; None when `days` is 0 or less (everything)."""
    return (now or utcnow()) - timedelta(days=days) if days > 0 else None


def recent(results: Iterable[StoredResult], days: int,
           now: datetime | None = None) -> list[StoredResult]:
    """The results inside the window; all of them when `days` is 0 or less.
    A result with no start time is outside any window."""
    start = cutoff(days, now)
    if start is None:
        return list(results)
    return [s for s in results if s.result.started_at and s.result.started_at >= start]


def windowed(store: Store, days: int) -> list[StoredResult]:
    """The window, filtered by the database rather than in Python: Discord wants
    a reply within three seconds, and the whole history is too much to fetch."""
    start = cutoff(days)
    return store.all_results() if start is None else store.results_since(start)


def basis(days: int) -> str:
    """The note a card carries about what it counts."""
    return f"Based on the last {days} days" if days > 0 else "Based on every stored race"
