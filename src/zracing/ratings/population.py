"""How each member ranks against the fields of the races they rode.

ZwiftPower's result page for a race carries every finisher's power curve, not
only the members'. Each member is ranked against the riders in their own
category of each race, duration by duration, and the ranks are averaged over
the window. That compares like with like: the same course, the same day, the
same race shape, the same level. A flat race with no sprint holds everyone's 5s
down together, which is why a world-standard table (Coggan's) labels every
Zwift racer a diesel and race ranks do not. When a category is too small to
rank in, the whole race is used instead.

Ranking a member's best-of-many-races against everyone else's single race would
not be fair either: most of the field appears once, and a best of several races
is inflated, short efforts most. Per-race ranks avoid that.

The poll stores the averages, so a reply on Vercel reads one small row.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from zracing.models import CURVE_FIELDS, FieldPower
from zracing.storage.base import Store

STATE_KEY = "population"
MIN_RIDERS = 20
"""Fewer racers than this in all the members' races and ranks mean very little."""
MIN_FIELD = 5
"""Fewer riders in the category at a duration than this and the whole race is
used; fewer in the whole race and the race does not count for it."""


@dataclass(slots=True)
class Ranks:
    """One member's average percentile in their race fields, per duration:
    90 means ahead of 90% of the field."""

    races: int
    wkg: dict[str, float] = field(default_factory=dict)
    watts: dict[str, float] = field(default_factory=dict)


@dataclass(slots=True)
class Population:
    riders: int
    races: int
    members: dict[str, Ranks] = field(default_factory=dict)
    """By Zwift id, as a string: the key survives the JSON round trip."""
    computed_at: str = ""

    @property
    def usable(self) -> bool:
        return self.riders >= MIN_RIDERS

    def ranks(self, zwift_id: int) -> Ranks | None:
        return self.members.get(str(zwift_id))

    def as_state(self) -> dict[str, Any]:
        return {"riders": self.riders, "races": self.races, "computed_at": self.computed_at,
                "members": {k: {"races": r.races, "wkg": r.wkg, "watts": r.watts}
                            for k, r in self.members.items()}}

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> Population | None:
        if not state.get("riders"):
            return None
        members = {str(k): Ranks(int(v.get("races") or 0), dict(v.get("wkg") or {}),
                                 dict(v.get("watts") or {}))
                   for k, v in (state.get("members") or {}).items()}
        return cls(riders=int(state["riders"]), races=int(state.get("races") or 0),
                   members=members, computed_at=str(state.get("computed_at") or ""))


def build(powers: Iterable[FieldPower], member_ids: Iterable[int],
          computed_at: str = "") -> Population:
    """Each member's percentile in their category of each race, averaged over
    their races."""
    wanted = set(member_ids)
    by_race: dict[str, list[FieldPower]] = defaultdict(list)
    riders: set[int] = set()
    for p in powers:
        by_race[p.race_id].append(p)
        riders.add(p.zwift_id)

    sums: dict[int, dict[tuple[str, str], list[float]]] = defaultdict(lambda: defaultdict(list))
    races: dict[int, int] = defaultdict(int)
    for rows in by_race.values():
        present = [p for p in rows if p.zwift_id in wanted]
        if not present:
            continue
        for p in present:
            races[p.zwift_id] += 1
        for name in CURVE_FIELDS:
            for metric in ("wkg", "watts"):
                for p in present:
                    v = _value(p, name, metric)
                    if v is None:
                        continue
                    peers = [q for q in rows if p.category and q.category == p.category]
                    values = _values(peers, name, metric)
                    if len(values) < MIN_FIELD:
                        values = _values(rows, name, metric)
                    if len(values) < MIN_FIELD:
                        continue
                    below = bisect_left(values, v)
                    sums[p.zwift_id][(metric, name)].append(100 * below / (len(values) - 1))

    members = {}
    for zwift_id, count in races.items():
        ranks = Ranks(races=count)
        for (metric, name), pcts in sums[zwift_id].items():
            getattr(ranks, metric)[name] = round(sum(pcts) / len(pcts), 1)
        members[str(zwift_id)] = ranks
    return Population(riders=len(riders), races=len(by_race), members=members,
                      computed_at=computed_at)


def _values(rows: list[FieldPower], name: str, metric: str) -> list[float]:
    return sorted(v for p in rows if (v := _value(p, name, metric)) is not None)


def _value(p: FieldPower, name: str, metric: str) -> float | None:
    w = getattr(p, name)
    if not w:
        return None
    return w / p.weight_kg if metric == "wkg" else float(w)


def load(store: Store) -> Population | None:
    """What the last poll built, or None before the first one."""
    return Population.from_state(store.get_state(STATE_KEY))
