"""Standings, profiles and head-to-head.

Standings rank whatever results they are handed — in practice one race series
(see `zracing.series`) — on ZwiftPower points: real data, no invented maths.
Phase 2 switches the sort key to vELO gained, one branch, right here.

There is no custom Elo and there will not be one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from zracing.models import HeadToHead, Member, RaceResult, StoredResult
from zracing.ratings.records import counts, position


@dataclass(slots=True)
class Standing:
    member: Member
    races: int = 0
    zp_points: float = 0.0
    velo_gained: float | None = None
    wins: int = 0
    podiums: int = 0
    best_position: int | None = None
    best_category: str = ""
    """The category of the best finish."""

    @property
    def sort_key(self) -> tuple[float, int, int]:
        primary = self.velo_gained if self.velo_gained is not None else self.zp_points
        return (-primary, self.best_position or 10_000, -self.races)


@dataclass(slots=True)
class ProfileSummary:
    member: Member
    standing: Standing
    recent: list[StoredResult] = field(default_factory=list)


def standings(members: list[Member], results: list[StoredResult]) -> list[Standing]:
    """Rank the members who rode any of these results. A DQ scores nothing."""
    by_zwift_id: dict[int, list[RaceResult]] = {}
    for stored in results:
        by_zwift_id.setdefault(stored.result.zwift_id, []).append(stored.result)

    table: list[Standing] = []
    for member in members:
        scored = [r for r in by_zwift_id.get(member.zwift_id, []) if counts(r)]
        if not scored:
            continue
        places = [p for r in scored if (p := position(r))]
        best = min(((p, r) for r in scored if (p := position(r))), key=lambda pr: pr[0],
                   default=None)
        table.append(
            Standing(
                member=member,
                races=len(scored),
                zp_points=round(sum(r.zp_points or 0.0 for r in scored), 1),
                velo_gained=_velo_gained(scored),
                wins=sum(p == 1 for p in places),
                podiums=sum(p <= 3 for p in places),
                best_position=min(places, default=None),
                best_category=best[1].category if best else "",
            )
        )
    table.sort(key=lambda standing: standing.sort_key)
    return table


def mixed_categories(table: list[Standing]) -> bool:
    """Whether the best finishes in this table came from different categories."""
    return len({s.best_category for s in table if s.best_category}) > 1


def _velo_gained(results: list[RaceResult]) -> float | None:
    """Phase 2's sort key. Stays None while nothing carries a vELO delta."""
    deltas = [r.velo_delta for r in results if r.velo_delta is not None]
    return round(sum(deltas), 1) if deltas else None


def profile_summary(member: Member, results: list[StoredResult], recent: int = 5) -> ProfileSummary:
    """A member's whole record, and their latest races."""
    mine = [s for s in results if s.result.zwift_id == member.zwift_id]
    table = standings([member], mine)
    mine.sort(key=_started_key, reverse=True)
    return ProfileSummary(
        member=member,
        standing=table[0] if table else Standing(member),
        recent=mine[:recent],
    )


def head_to_head(a: Member, b: Member, results: list[StoredResult]) -> HeadToHead:
    """Only races both rode count, and only finishes that stood."""
    record = HeadToHead(member_a=a, member_b=b)
    by_race: dict[str, dict[int, RaceResult]] = {}
    for stored in results:
        if stored.result.zwift_id in (a.zwift_id, b.zwift_id):
            by_race.setdefault(stored.race_id, {})[stored.result.zwift_id] = stored.result

    for pair in by_race.values():
        result_a, result_b = pair.get(a.zwift_id), pair.get(b.zwift_id)
        if not result_a or not result_b:
            continue
        if not (counts(result_a) and counts(result_b)):
            continue
        position_a = result_a.position_overall or result_a.position_cat
        position_b = result_b.position_overall or result_b.position_cat
        if position_a is None or position_b is None:
            continue
        record.races_together += 1
        if position_a < position_b:
            record.wins_a += 1
        elif position_b < position_a:
            record.wins_b += 1
        if result_a.finish_time_s and result_b.finish_time_s:
            record.margins_s.append(result_a.finish_time_s - result_b.finish_time_s)
        record.shared.append((result_a, result_b))
    record.shared.sort(key=lambda pair: _when(pair[0]))
    return record


def _when(result: RaceResult) -> float:
    return result.started_at.timestamp() if result.started_at else 0.0


def beat_line(result: RaceResult, others: list[StoredResult]) -> str | None:
    """"Beat @sondre by 4s" — the line that makes the card a group event."""
    if not result.finish_time_s or not counts(result):
        return None
    beaten: list[tuple[float, str]] = []
    for stored in others:
        other = stored.result
        if other.zwift_id == result.zwift_id or not counts(other):
            continue
        if not other.finish_time_s:
            continue
        margin = other.finish_time_s - result.finish_time_s
        if margin > 0:
            beaten.append((margin, stored.member.display_name))
    if not beaten:
        return None
    margin, name = min(beaten)
    return f"Beat @{name} by {_short_gap(margin)}"


def _short_gap(seconds: float) -> str:
    seconds = round(seconds)
    if seconds < 60:
        return f"{seconds}s"
    return f"{seconds // 60}:{seconds % 60:02d}"


def _started_key(stored: StoredResult) -> float:
    started = stored.result.started_at
    return started.timestamp() if started else 0.0
