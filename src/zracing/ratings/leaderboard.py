"""One number, every member, best first: what /leaderboard ranks."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from zracing.models import Member, RaceResult, StoredResult
from zracing.ratings.records import best_wkg, counts, position, race_wkg


@dataclass(frozen=True, slots=True)
class Metric:
    label: str
    format: str
    higher_is_better: bool = True


METRICS: dict[str, Metric] = {
    "20m": Metric("Best 20m W/kg", "{:.2f}"),
    "5m": Metric("Best 5m W/kg", "{:.2f}"),
    "1m": Metric("Best 1m W/kg", "{:.2f}"),
    "15s": Metric("Best 15s W/kg", "{:.1f}"),
    "wkg": Metric("Average race W/kg", "{:.2f}"),
    "finish": Metric("Average finish (top %)", "{:.0f}%", higher_is_better=False),
    "races": Metric("Races", "{:.0f}"),
    "wins": Metric("Wins", "{:.0f}"),
    "podiums": Metric("Podiums", "{:.0f}"),
    "points": Metric("ZwiftPower points", "{:.0f}"),
}
CURVE_FIELDS = {"20m": "peak_20m", "5m": "peak_5m", "1m": "peak_1m", "15s": "peak_15s"}


@dataclass(slots=True)
class Entry:
    member: Member
    value: float
    detail: str = ""


def top_percent(result: RaceResult) -> float | None:
    place = position(result)
    field = result.field_size_cat or result.field_size_overall
    return 100 * place / field if place and field else None


def _value(key: str, results: list[RaceResult]) -> tuple[float, str] | None:
    if key in CURVE_FIELDS:
        best = best_wkg(results, CURVE_FIELDS[key])
        return (best[0], f"{best[1]} W") if best else None
    if key in ("wkg", "finish"):
        read: Callable[[RaceResult], float | None] = race_wkg if key == "wkg" else top_percent
        values = [v for r in results if (v := read(r))]
        if not values:
            return None
        return sum(values) / len(values), f"{len(values)} race{'s' if len(values) != 1 else ''}"
    places = [p for r in results if (p := position(r))]
    if key == "races":
        return float(len(results)), ""
    if key == "wins":
        return float(sum(p == 1 for p in places)), ""
    if key == "podiums":
        return float(sum(p <= 3 for p in places)), ""
    if key == "points":
        return sum(r.zp_points or 0 for r in results), f"{len(results)} races"
    raise ValueError(f"unknown metric {key!r}")


def leaderboard(members: Iterable[Member], history: Iterable[StoredResult],
                key: str) -> list[Entry]:
    """Every member with a value for this metric, best first."""
    metric = METRICS[key]
    history = list(history)
    entries = []
    for member in members:
        mine = [s.result for s in history
                if s.result.zwift_id == member.zwift_id and counts(s.result)]
        if not mine:
            continue
        found = _value(key, mine)
        if found is not None:
            entries.append(Entry(member, found[0], found[1]))
    entries.sort(key=lambda e: (-e.value if metric.higher_is_better else e.value,
                                e.member.display_name))
    return entries
