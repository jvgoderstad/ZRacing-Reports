"""Season standings, profiles and head-to-head.

Phase 1 ranks on ZwiftPower points accumulated within the season: real data, no
invented maths, and it disappears cleanly when vELO arrives. Phase 2 switches
the sort key to vELO gained within the season — one branch, right here, and
nothing else moves.

There is no custom Elo and there will not be one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from zracing.config import Config
from zracing.models import HeadToHead, Member, RaceResult, Season, Status, StoredResult
from zracing.ratings.clean import clean_from_history


@dataclass(slots=True)
class Standing:
    member: Member
    races: int = 0
    zp_points: float = 0.0
    velo_gained: float | None = None
    clean: float = 5.0
    wins: int = 0
    podiums: int = 0
    best_position: int | None = None

    @property
    def sort_key(self) -> tuple[float, float, int]:
        primary = self.velo_gained if self.velo_gained is not None else self.zp_points
        return (-primary, -self.clean, -self.races)


@dataclass(slots=True)
class ProfileSummary:
    member: Member
    standing: Standing
    recent: list[StoredResult] = field(default_factory=list)
    rank: int | None = None
    field_size: int | None = None


def _counts(result: RaceResult) -> tuple[int, int]:
    position = result.position_cat or result.position_overall
    if position is None or result.status is Status.DQ:
        return 0, 0
    return int(position == 1), int(position <= 3)


def standings(
    members: list[Member],
    results: list[StoredResult],
    season: Season | None,
    config: Config,
) -> list[Standing]:
    """Rank the group for a season. Results outside the season are ignored."""
    by_zwift_id: dict[int, list[RaceResult]] = {m.zwift_id: [] for m in members}
    for stored in results:
        if stored.result.zwift_id not in by_zwift_id:
            continue
        if season and not season.contains(stored.result.started_at):
            continue
        by_zwift_id[stored.result.zwift_id].append(stored.result)

    table: list[Standing] = []
    for member in members:
        scored = by_zwift_id.get(member.zwift_id, [])
        counted = [r for r in scored if r.status is not Status.DQ]
        wins = podiums = 0
        best: int | None = None
        for result in scored:
            win, podium = _counts(result)
            wins += win
            podiums += podium
            position = result.position_cat or result.position_overall
            if position and result.status is not Status.DQ:
                best = position if best is None else min(best, position)

        velo_gained = _velo_gained(counted)
        table.append(
            Standing(
                member=member,
                races=len(counted),
                zp_points=round(sum(r.zp_points or 0.0 for r in counted), 1),
                velo_gained=velo_gained,
                clean=clean_from_history(scored, config),
                wins=wins,
                podiums=podiums,
                best_position=best,
            )
        )

    table.sort(key=lambda standing: standing.sort_key)
    return table


def _velo_gained(results: list[RaceResult]) -> float | None:
    """Phase 2's sort key. Stays None while nothing carries a vELO delta."""
    deltas = [r.velo_delta for r in results if r.velo_delta is not None]
    return round(sum(deltas), 1) if deltas else None


def profile_summary(
    member: Member,
    members: list[Member],
    results: list[StoredResult],
    season: Season | None,
    config: Config,
    recent: int = 5,
) -> ProfileSummary:
    table = standings(members, results, season, config)
    standing = next((s for s in table if s.member.zwift_id == member.zwift_id), Standing(member))
    rank = next(
        (i + 1 for i, s in enumerate(table) if s.member.zwift_id == member.zwift_id),
        None,
    )
    mine = [s for s in results if s.result.zwift_id == member.zwift_id]
    mine.sort(key=_started_key, reverse=True)
    return ProfileSummary(
        member=member,
        standing=standing,
        recent=mine[:recent],
        rank=rank,
        field_size=len(table) or None,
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
        if Status.DQ in (result_a.status, result_b.status):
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
    return record


def beat_line(result: RaceResult, others: list[StoredResult]) -> str | None:
    """"Beat @sondre by 4s" — the line that makes the card a group event."""
    if not result.finish_time_s:
        return None
    beaten: list[tuple[float, str]] = []
    for stored in others:
        other = stored.result
        if other.zwift_id == result.zwift_id or other.status is Status.DQ:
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
