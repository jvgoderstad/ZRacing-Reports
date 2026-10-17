"""Rider style: the shape of a power curve, measured against the group's.

Every duration is read as the rider's best W/kg divided by the group's average
best W/kg at that duration, so 1.10 is "10% above the group". Where the curve
is strongest relative to the group names the style:

    Sprinter     5s and 15s
    Puncheur     30s to 2m
    Diesel       5m and 20m
    All-rounder  no part of the curve stands out by STANDOUT or more

It compares members with each other, not with the world: a group of climbers
still has a sprinter. Power anomalies never count (see records.best_wkg).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from zracing.models import Member, StoredResult
from zracing.ratings.records import CURVE, best_wkg, counts

MIN_RIDERS = 3
"""Fewer riders with power than this and "the group" means very little."""
STANDOUT = 0.06
RADAR_FLOOR = 0.2
"""The radar's inner ring: where the group's lowest sits, so nobody is a dot."""

ZONES: dict[str, tuple[str, ...]] = {
    "Sprinter": ("peak_5s", "peak_15s"),
    "Puncheur": ("peak_30s", "peak_1m", "peak_2m"),
    "Diesel": ("peak_5m", "peak_20m"),
}
BLURBS = {
    "Sprinter": "Strongest in short, explosive efforts: the bunch kick and the jump.",
    "Puncheur": "Best from 30 seconds to 2 minutes: short climbs, attacks, bridging.",
    "Diesel": "Stronger the longer it goes: breakaways, long climbs and steady pulls.",
    "All-rounder": "No part of the curve stands out from the rest of the group.",
}


@dataclass(slots=True)
class Duration:
    name: str
    label: str
    wkg: float
    watts: int
    group_wkg: float
    """The group's average best at this duration."""
    group_best: float
    """The best in the group at this duration: the radar's outer edge."""
    group_low: float
    """The lowest in the group at this duration: the radar's inner ring."""
    rank: int
    of: int

    @property
    def ratio(self) -> float:
        return self.wkg / self.group_wkg

    def spread(self, wkg: float) -> float:
        """Where `wkg` sits between the group's lowest and best, for the radar:
        RADAR_FLOOR at the lowest, 1 at the best. A ratio of the best squeezes
        everyone into the outer tenth, where shapes cannot be told apart."""
        span = self.group_best - self.group_low
        if span <= 0:
            return 1.0
        return RADAR_FLOOR + (1 - RADAR_FLOOR) * (wkg - self.group_low) / span


@dataclass(slots=True)
class Style:
    member: Member
    riders: int
    """Members with power in the window, this one included."""
    durations: list[Duration] = field(default_factory=list)
    label: str = "All-rounder"

    @property
    def blurb(self) -> str:
        return BLURBS[self.label]

    @property
    def enough_riders(self) -> bool:
        return self.riders >= MIN_RIDERS

    @property
    def strongest(self) -> Duration | None:
        return max(self.durations, key=lambda d: d.ratio, default=None)

    @property
    def weakest(self) -> Duration | None:
        return min(self.durations, key=lambda d: d.ratio, default=None)


def _bests(results: list) -> dict[str, tuple[float, int]]:
    out = {}
    for name, _, _ in CURVE:
        best = best_wkg(results, name)
        if best:
            out[name] = best
    return out


def members_in(history: Iterable[StoredResult]) -> list[Member]:
    """The members who appear in these results, once each."""
    return list({s.member.zwift_id: s.member for s in history}.values())


def style(member: Member, members: Iterable[Member], history: Iterable[StoredResult]) -> Style:
    """This member's style against everyone with power in `history`."""
    history = list(history)
    curves = {}
    for m in members:
        mine = [s.result for s in history if s.result.zwift_id == m.zwift_id and counts(s.result)]
        bests = _bests(mine)
        if bests:
            curves[m.zwift_id] = bests
    data = Style(member=member, riders=len(curves))
    own = curves.get(member.zwift_id)
    if not own:
        return data
    for name, label, _ in CURVE:
        if name not in own:
            continue
        values = [c[name][0] for c in curves.values() if name in c]
        wkg, watts = own[name]
        rank = 1 + sum(v > wkg for v in values)
        data.durations.append(Duration(name, label, wkg, watts, sum(values) / len(values),
                                       max(values), min(values), rank, len(values)))
    ratios = {d.name: d.ratio for d in data.durations}
    scores = {}
    for zone, names in ZONES.items():
        found = [ratios[n] for n in names if n in ratios]
        if found:
            scores[zone] = sum(found) / len(found)
    if data.enough_riders and len(scores) >= 2:
        top = max(scores, key=scores.get)
        if scores[top] - min(scores.values()) >= STANDOUT:
            data.label = top
    return data
