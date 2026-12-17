"""Rider style: where a power curve ranks highest against the race field.

Every duration is read as the rider's average percentile in the fields of
their races (see population.py). The duration where the rider ranks highest
names the style, the way ZwiftRacing.app names its phenotypes:

    Sprinter     5s, 15s, 30s
    Puncheur     1m, 2m
    Pursuiter    5m
    Climber      20m, in W/kg
    TT           20m, in watts
    All-rounder  the best rank is no more than STANDOUT points above the average

Both W/kg and watts are ranked, so a heavy rider's raw power still counts. The
numbers shown are the rider's bests in the window, with their rank among the
members. Power anomalies never count (see records.best_wkg).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from zracing.models import Member, StoredResult
from zracing.ratings.population import Population
from zracing.ratings.records import CURVE, best_effort, counts

STANDOUT = 5.0
"""Percentile points the best rank must clear the average by to stand out."""
RADAR_FLOOR = 0.2
"""The radar's inner ring: last in the field, so nobody is a dot."""

TYPES = {
    "peak_5s": "Sprinter", "peak_15s": "Sprinter", "peak_30s": "Sprinter",
    "peak_1m": "Puncheur", "peak_2m": "Puncheur",
    "peak_5m": "Pursuiter",
    "peak_20m": "Climber",
}
BLURBS = {
    "Sprinter": "Ranks highest in short, explosive efforts: the bunch kick and the jump.",
    "Puncheur": "Ranks highest from 1 to 2 minutes: short climbs, attacks, bridging.",
    "Pursuiter": "Ranks highest over 5 minutes: long attacks, bridging, hard climbs.",
    "Climber": "Ranks highest for 20 minutes in W/kg: long climbs and hard races.",
    "TT": "Ranks highest for 20 minutes in raw watts: flat, fast and in the wind.",
    "All-rounder": "No duration ranks well above the rest: even across the curve.",
    "Unranked": "Not enough racers stored yet to rank against.",
}


@dataclass(slots=True)
class Duration:
    name: str
    label: str
    wkg: float
    watts: int
    group_wkg: float
    """The members' average best at this duration."""
    rank: int
    of: int
    """Rank among the members with power at this duration."""
    pct: float | None = None
    """Average percentile in the race field in W/kg: 90 means ahead of 90%."""
    pct_watts: float | None = None
    group_pct: float | None = None
    """The members' average percentile at this duration."""
    when: datetime | None = None
    """When the best was set: the race's start."""

    @property
    def top(self) -> int:
        """The 'top N%' a card shows; never top 0%."""
        return max(1, round(100 - (self.pct or 0)))

    @staticmethod
    def spread(pct: float | None) -> float:
        """Where a percentile sits on the radar: RADAR_FLOOR at 0, 1 at 100."""
        return RADAR_FLOOR + (1 - RADAR_FLOOR) * (pct or 0) / 100


@dataclass(slots=True)
class Style:
    member: Member
    riders: int
    """Members with power in the window, this one included."""
    population: int = 0
    """Racers in all the members' races; 0 when the population is not built yet."""
    races: int = 0
    """This rider's races the ranks average over."""
    durations: list[Duration] = field(default_factory=list)
    label: str = "Unranked"

    @property
    def ranked(self) -> bool:
        return self.label != "Unranked"

    @property
    def blurb(self) -> str:
        return BLURBS[self.label]

    @property
    def strongest(self) -> Duration | None:
        return max(self.durations, key=lambda d: d.pct or 0, default=None)

    @property
    def weakest(self) -> Duration | None:
        return min(self.durations, key=lambda d: d.pct or 0, default=None)


def _bests(results: list) -> dict[str, tuple[float, int, datetime | None]]:
    out = {}
    for name, _, _ in CURVE:
        best = best_effort(results, name)
        if best:
            out[name] = (best[0], best[1], best[2].started_at)
    return out


def members_in(history: Iterable[StoredResult]) -> list[Member]:
    """The members who appear in these results, once each."""
    return list({s.member.zwift_id: s.member for s in history}.values())


def label_for(durations: list[Duration]) -> str:
    """The style from ranked durations, by the rules in the module docstring."""
    points = [(d.pct, d.name, "wkg") for d in durations if d.pct is not None]
    points += [(d.pct_watts, d.name, "watts") for d in durations if d.pct_watts is not None]
    if not points:
        return "Unranked"
    # A tie between W/kg and watts goes to W/kg: TT is for watts that rank higher.
    best, name, metric = max(points, key=lambda p: (p[0], p[2] == "wkg"))
    if best - sum(p for p, _, _ in points) / len(points) <= STANDOUT:
        return "All-rounder"
    if name == "peak_20m" and metric == "watts":
        return "TT"
    return TYPES[name]


def style(member: Member, members: Iterable[Member], history: Iterable[StoredResult],
          population: Population | None = None) -> Style:
    """This member's style from their ranks in `population`, with their bests and
    their rank among the members."""
    history = list(history)
    curves = {}
    for m in members:
        mine = [s.result for s in history if s.result.zwift_id == m.zwift_id and counts(s.result)]
        bests = _bests(mine)
        if bests:
            curves[m.zwift_id] = bests
    usable = population is not None and population.usable
    data = Style(member=member, riders=len(curves),
                 population=population.riders if usable else 0)
    own = curves.get(member.zwift_id)
    if not own:
        return data
    ranks = population.ranks(member.zwift_id) if usable else None
    others = [r for z in curves if usable and (r := population.ranks(z))]
    data.races = ranks.races if ranks else 0
    for name, label, _ in CURVE:
        if name not in own:
            continue
        values = [c[name][0] for c in curves.values() if name in c]
        wkg, watts, when = own[name]
        group = sum(values) / len(values)
        d = Duration(name, label, wkg, watts, group, 1 + sum(v > wkg for v in values),
                     len(values), when=when)
        if ranks:
            d.pct = ranks.wkg.get(name)
            d.pct_watts = ranks.watts.get(name)
            group_pcts = [r.wkg[name] for r in others if name in r.wkg]
            d.group_pct = sum(group_pcts) / len(group_pcts) if group_pcts else None
        data.durations.append(d)
    if ranks:
        data.label = label_for(data.durations)
    return data
