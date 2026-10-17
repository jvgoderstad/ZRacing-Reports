"""The population /style ranks a rider against: everyone in the members' races.

ZwiftPower's result page for a race carries every finisher's power curve, not
only the members'. Kept for the stats window, those rows are a few thousand
Zwift racers measured the same way the members are: on trainers, in races.
Ranking against them is what ZwiftRacing.app does with its whole database, and
it is why the ranks mean something where a world-standard table (Coggan's) puts
every Zwift racer down as a diesel: a race rarely holds an all-out sprint, and
everyone in the population shares that.

The poll stores the population as percentile points, so a reply on Vercel reads
one small row instead of thousands.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from zracing.models import CURVE_FIELDS, FieldPower
from zracing.storage.base import Store

STATE_KEY = "population"
POINTS = 101
"""Percentile points kept per duration: 0, 1, … 100."""
MIN_RIDERS = 20
"""Fewer riders than this and a percentile means very little."""


@dataclass(slots=True)
class Population:
    riders: int
    races: int
    wkg: dict[str, list[float]] = field(default_factory=dict)
    watts: dict[str, list[float]] = field(default_factory=dict)
    computed_at: str = ""

    @property
    def usable(self) -> bool:
        return self.riders >= MIN_RIDERS

    def percentile(self, name: str, value: float, metric: str = "wkg") -> float | None:
        """Share of the population below `value`, 0–100; None without data."""
        points = (self.wkg if metric == "wkg" else self.watts).get(name)
        if not points:
            return None
        if value <= points[0]:
            return 0.0
        if value >= points[-1]:
            return 100.0
        i = bisect_right(points, value)
        lo, hi = points[i - 1], points[i]
        frac = (value - lo) / (hi - lo) if hi > lo else 0.0
        return (i - 1 + frac) * 100 / (len(points) - 1)

    def as_state(self) -> dict[str, Any]:
        return {"riders": self.riders, "races": self.races, "computed_at": self.computed_at,
                "wkg": self.wkg, "watts": self.watts}

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> Population | None:
        if not state.get("riders"):
            return None
        return cls(riders=int(state["riders"]), races=int(state.get("races") or 0),
                   wkg=dict(state.get("wkg") or {}), watts=dict(state.get("watts") or {}),
                   computed_at=str(state.get("computed_at") or ""))


def _points(values: list[float]) -> list[float]:
    """POINTS evenly spaced percentiles of `values`, by linear interpolation."""
    values = sorted(values)
    n = len(values)
    out = []
    for k in range(POINTS):
        pos = k * (n - 1) / (POINTS - 1)
        i = int(pos)
        j = min(i + 1, n - 1)
        out.append(round(values[i] + (values[j] - values[i]) * (pos - i), 3))
    return out


def build(powers: Iterable[FieldPower], computed_at: str = "") -> Population:
    """Each rider's best per duration across these rows, as percentile points."""
    wkg: dict[str, dict[int, float]] = {name: {} for name in CURVE_FIELDS}
    watts: dict[str, dict[int, float]] = {name: {} for name in CURVE_FIELDS}
    riders: set[int] = set()
    races: set[str] = set()
    for p in powers:
        riders.add(p.zwift_id)
        races.add(p.race_id)
        for name in CURVE_FIELDS:
            w = getattr(p, name)
            if not w:
                continue
            per_kg = w / p.weight_kg
            if per_kg > wkg[name].get(p.zwift_id, 0):
                wkg[name][p.zwift_id] = per_kg
            if w > watts[name].get(p.zwift_id, 0):
                watts[name][p.zwift_id] = w
    return Population(
        riders=len(riders), races=len(races), computed_at=computed_at,
        wkg={name: _points(list(v.values())) for name, v in wkg.items() if v},
        watts={name: _points(list(v.values())) for name, v in watts.items() if v},
    )


def load(store: Store) -> Population | None:
    """The population the last poll built, or None before the first one."""
    return Population.from_state(store.get_state(STATE_KEY))
