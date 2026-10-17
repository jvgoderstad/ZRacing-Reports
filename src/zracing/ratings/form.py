"""Current form: the last 30 days against the 90 before, race by race."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from zracing.models import Member, RaceResult, StoredResult
from zracing.ratings.leaderboard import top_percent
from zracing.ratings.records import counts, race_wkg

RECENT_DAYS = 30
ROLLING = 5
"""Races in the rolling average drawn through the points."""


@dataclass(slots=True)
class Form:
    member: Member
    races: list[RaceResult] = field(default_factory=list)
    """Oldest first."""
    recent_races: int = 0
    recent_wkg: float | None = None
    base_wkg: float | None = None
    recent_top: float | None = None
    base_top: float | None = None

    @property
    def wkg_change(self) -> float | None:
        if self.recent_wkg is None or self.base_wkg is None:
            return None
        return self.recent_wkg - self.base_wkg

    @property
    def top_change(self) -> float | None:
        """Negative is better: a smaller top-% is a better finish."""
        if self.recent_top is None or self.base_top is None:
            return None
        return self.recent_top - self.base_top

    @property
    def trend(self) -> str:
        """'up', 'down' or 'steady', from W/kg first, finishes second."""
        change = self.wkg_change
        if change is not None and abs(change) >= 0.05:
            return "up" if change > 0 else "down"
        top = self.top_change
        if top is not None and abs(top) >= 5:
            return "up" if top < 0 else "down"
        return "steady"


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def rolling(values: list[float], size: int = ROLLING) -> list[float]:
    return [sum(values[max(0, i - size + 1):i + 1]) / len(values[max(0, i - size + 1):i + 1])
            for i in range(len(values))]


def form(member: Member, history: Iterable[StoredResult], now: datetime) -> Form:
    """The rider's form from the history given — callers pass the stats window."""
    mine = sorted((s.result for s in history
                   if s.result.zwift_id == member.zwift_id and counts(s.result)
                   and s.result.started_at),
                  key=lambda r: r.started_at)
    cutoff = now - timedelta(days=RECENT_DAYS)
    recent = [r for r in mine if r.started_at >= cutoff]
    base = [r for r in mine if r.started_at < cutoff]
    return Form(
        member=member,
        races=mine,
        recent_races=len(recent),
        recent_wkg=_mean([w for r in recent if (w := race_wkg(r))]),
        base_wkg=_mean([w for r in base if (w := race_wkg(r))]),
        recent_top=_mean([t for r in recent if (t := top_percent(r))]),
        base_top=_mean([t for r in base if (t := top_percent(r))]),
    )
