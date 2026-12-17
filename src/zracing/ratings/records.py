"""Personal bests and records, from the races this bot has seen.

Only results stored here count, so "best" means best since the rider was
linked — ZwiftPower's own power curve is not read. A DQ never counts, and nor
does power from a result ZwiftPower flagged as a power anomaly: a PB built on a
bad file is not one.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from zracing.labels import GROUP_RIDE
from zracing.models import Flag, Member, RaceResult, Status, StoredResult

# (field on RaceResult, label, format)
POWER_METRICS: tuple[tuple[str, str, str], ...] = (
    ("peak_5s", "5s", "{:.0f} W"),
    ("peak_15s", "15s", "{:.0f} W"),
    ("peak_30s", "30s", "{:.0f} W"),
    ("peak_1m", "1m", "{:.0f} W"),
    ("peak_2m", "2m", "{:.0f} W"),
    ("peak_5m", "5m", "{:.0f} W"),
    ("peak_20m", "20m", "{:.0f} W"),
    ("wkg", "race avg", "{:.1f} W/kg"),
)

CURVE: tuple[tuple[str, str, int], ...] = (
    ("peak_5s", "5s", 5),
    ("peak_15s", "15s", 15),
    ("peak_30s", "30s", 30),
    ("peak_1m", "1m", 60),
    ("peak_2m", "2m", 120),
    ("peak_5m", "5m", 300),
    ("peak_20m", "20m", 1200),
)
"""The power curve: (field, label, seconds)."""


@dataclass(slots=True)
class Best:
    value: float
    stored: StoredResult


@dataclass(slots=True)
class Records:
    member: Member
    races: int = 0
    wins: int = 0
    podiums: int = 0
    best_finish: Best | None = None
    mixed: bool = False
    """The races counted came from more than one category, so a best finish
    needs its category beside it."""
    power: dict[str, Best] = field(default_factory=dict)
    """Keyed by label from POWER_METRICS."""


def position(result: RaceResult) -> int | None:
    """The placing a rider cares about: in their category, else overall."""
    return result.position_cat or result.position_overall


def is_race(result: RaceResult) -> bool:
    """Not a group ride: ZwiftPower logs those too, and they are history, not results."""
    return result.race_type != GROUP_RIDE


def counts(result: RaceResult) -> bool:
    """Whether a result counts for any stat: a race, and a finish that stood."""
    return result.status is not Status.DQ and is_race(result)


def power_counts(result: RaceResult) -> bool:
    return counts(result) and Flag.POWER_ANOMALY not in result.flags


def records(member: Member, results: Iterable[StoredResult]) -> Records:
    record = Records(member=member)
    categories = set()
    for stored in results:
        result = stored.result
        if result.zwift_id != member.zwift_id or not counts(result):
            continue
        record.races += 1
        if result.category:
            categories.add(result.category)
        place = position(result)
        if place:
            record.wins += place == 1
            record.podiums += place <= 3
            if record.best_finish is None or place < record.best_finish.value:
                record.best_finish = Best(place, stored)
        if not power_counts(result):
            continue
        for name, label, _ in POWER_METRICS:
            value = getattr(result, name)
            if value and (label not in record.power or value > record.power[label].value):
                record.power[label] = Best(value, stored)
    record.mixed = len(categories) > 1
    return record


def new_pbs(stored: StoredResult, history: Iterable[StoredResult]) -> list[str]:
    """What this result beat, as card-ready text: ["5m 348 W (was 331 W)"].

    Compared against the same rider's earlier races only, and only once there
    is an earlier race carrying that number — otherwise every first card would
    be a wall of PBs.
    """
    result = stored.result
    if not power_counts(result):
        return []
    earlier = [
        other.result
        for other in history
        if other.result.zwift_id == result.zwift_id
        and other.race_id != stored.race_id
        and power_counts(other.result)
        and _before(other.result, result)
    ]
    found = []
    for name, label, fmt in POWER_METRICS:
        value = getattr(result, name)
        previous = [getattr(other, name) for other in earlier if getattr(other, name)]
        if value and previous and value > max(previous):
            found.append(f"{label} {fmt.format(value)} (was {fmt.format(max(previous))})")
    return found


def _before(a: RaceResult, b: RaceResult) -> bool:
    if a.started_at is None or b.started_at is None:
        return True
    return a.started_at < b.started_at


def best_curve(results: Iterable[RaceResult]) -> dict[str, float]:
    """Best power per curve duration across these results, power anomalies excluded."""
    best: dict[str, float] = {}
    for result in results:
        if not power_counts(result):
            continue
        for name, _, _ in CURVE:
            value = getattr(result, name)
            if value and value > best.get(name, 0):
                best[name] = value
    return best


def earlier(stored: StoredResult, history: Iterable[StoredResult]) -> list[RaceResult]:
    """The same rider's races before this one."""
    result = stored.result
    return [
        other.result
        for other in history
        if other.result.zwift_id == result.zwift_id
        and other.race_id != stored.race_id
        and _before(other.result, result)
    ]


def race_wkg(result: RaceResult) -> float | None:
    """Average W/kg for the race, from ZwiftPower's figure or power over weight."""
    if result.wkg:
        return result.wkg
    if result.avg_power and result.weight_kg:
        return result.avg_power / result.weight_kg
    return None


def best_effort(results: Iterable[RaceResult],
                name: str) -> tuple[float, int, RaceResult] | None:
    """Best W/kg for one power duration (a RaceResult field), with the watts
    behind it and the race it came from. Weight comes from the same race;
    power anomalies never count."""
    best = None
    for result in results:
        watts = getattr(result, name)
        if watts and result.weight_kg and power_counts(result):
            wkg = watts / result.weight_kg
            if best is None or wkg > best[0]:
                best = (wkg, watts, result)
    return best


def best_wkg(results: Iterable[RaceResult], name: str) -> tuple[float, int] | None:
    """`best_effort` without the race."""
    best = best_effort(results, name)
    return best[:2] if best else None
