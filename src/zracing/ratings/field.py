"""A member's race against the rest of their category in it.

Two kinds of line for the race card, both from the field rows the poller stores
(see population.py):

    What it took   the category winner's and top ten's 20-minute W/kg, beside
                   the member's: how far off the front they were, in power.
    Standouts      a duration where the member ranked near the top of the
                   category in this race: "Best 15s in Cat C: 8.9 W/kg (of 38)".
                   Only when it is notable, at most two.

Nothing shows for a race with too small a category, no places or no power.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from zracing.models import FieldPower, RaceResult
from zracing.ratings.population import MIN_FIELD
from zracing.ratings.records import CURVE, power_counts

LABELS = {"peak_5s": "5s", "peak_15s": "15s", "peak_30s": "30s", "peak_1m": "1 min",
          "peak_2m": "2 min", "peak_5m": "5 min", "peak_20m": "20 min"}
TOP_SHARE = 0.10
"""A rank in this top share of a category of ten or more is a standout."""
TOP_RANK = 3
"""And so is any of the top three."""
MAX_STANDOUTS = 2


@dataclass(frozen=True, slots=True)
class Benchmark:
    category: str
    winner: float | None
    """The category winner's 20-minute W/kg."""
    top10: float | None
    """The average 20-minute W/kg of the category's top ten finishers."""
    mine: float | None
    won: bool


def _peers(result: RaceResult, field: Sequence[FieldPower]) -> list[FieldPower]:
    """The member's category in this race, the member included."""
    if not result.category:
        return []
    rows = [p for p in field if p.category == result.category]
    return rows if len(rows) >= MIN_FIELD else []


def _wkg(p: FieldPower | RaceResult, name: str) -> float | None:
    watts, kg = getattr(p, name), p.weight_kg
    return watts / kg if watts and kg else None


def benchmark(result: RaceResult, field: Sequence[FieldPower]) -> Benchmark | None:
    placed = sorted((p for p in _peers(result, field) if p.position and _wkg(p, "peak_20m")),
                    key=lambda p: p.position)
    if not placed:
        return None
    top = placed[:10]
    winner = placed[0] if placed[0].position == 1 else None
    return Benchmark(
        category=result.category,
        winner=_wkg(winner, "peak_20m") if winner else None,
        top10=sum(_wkg(p, "peak_20m") for p in top) / len(top),
        mine=_wkg(result, "peak_20m") if power_counts(result) else None,
        won=winner is not None and winner.zwift_id == result.zwift_id,
    )


def benchmark_line(b: Benchmark) -> str | None:
    """'Cat C winner 3.62 W/kg for 20 min · top 10 3.31 · you 3.08'."""
    top = f"top 10 {b.top10:.2f}" if b.top10 else ""
    if b.won:
        return f"Won Cat {b.category} on {b.mine:.2f} W/kg for 20 min · {top}" if b.mine else None
    if b.winner is None or b.mine is None:
        return None
    return f"Cat {b.category} winner {b.winner:.2f} W/kg for 20 min · {top} · you {b.mine:.2f}"


def standouts(result: RaceResult, field: Sequence[FieldPower]) -> list[str]:
    """The member's notable ranks in their category, best first, never two
    neighbouring durations (a big 5s is usually a big 15s too)."""
    peers = [p for p in _peers(result, field) if p.zwift_id != result.zwift_id]
    if not peers or not power_counts(result):
        return []
    found = []
    for i, (name, _, _) in enumerate(CURVE):
        mine = _wkg(result, name)
        values = [v for p in peers if (v := _wkg(p, name)) is not None]
        if mine is None or len(values) + 1 < MIN_FIELD:
            continue
        rank, of = 1 + sum(v > mine for v in values), len(values) + 1
        if rank <= TOP_RANK or (of >= 10 and rank <= of * TOP_SHARE):
            found.append((rank / of, i, name, mine, rank, of))
    picked: list[tuple] = []
    for item in sorted(found):
        if all(abs(item[1] - other[1]) > 1 for other in picked):
            picked.append(item)
        if len(picked) == MAX_STANDOUTS:
            break
    return [_standout(result.category, *item[2:]) for item in picked]


def _standout(category: str, name: str, wkg: float, rank: int, of: int) -> str:
    label = LABELS[name]
    if rank == 1:
        return f"Best {label} in Cat {category}: {wkg:.1f} W/kg (of {of})"
    if rank <= TOP_RANK:
        nth = {2: "2nd", 3: "3rd"}[rank]
        return f"{nth}-best {label} in Cat {category}: {wkg:.1f} W/kg (of {of})"
    return f"Top {max(1, round(100 * rank / of))}% for {label} in Cat {category}: {wkg:.1f} W/kg"


def field_notes(result: RaceResult, field: Sequence[FieldPower]) -> list[str]:
    """Every field line for this result's card: what it took, then standouts."""
    notes = []
    b = benchmark(result, field)
    if b and (line := benchmark_line(b)):
        notes.append(line)
    return notes + standouts(result, field)
