"""The lines that make a card personal: milestones and rivalries.

Both are read from results the bot has stored, so "first win" means the first
one on record and a race count is a count of tracked races — the card says so.
Each function looks only at races before this one, so a card says the same
thing however many times it is re-rendered.
"""

from __future__ import annotations

from collections.abc import Iterable

from zracing.models import RaceResult, StoredResult
from zracing.ratings.records import counts, earlier, position

RACE_MILESTONES = (10, 25, 50, 75, 100, 150, 200, 250, 300, 400, 500)
CATEGORY_ORDER = ("E", "D", "C", "B", "A", "A+")


def _category_rank(category: str | None) -> int | None:
    cat = (category or "").strip().upper()
    return CATEGORY_ORDER.index(cat) if cat in CATEGORY_ORDER else None


def _by_start(results: list[RaceResult]) -> list[RaceResult]:
    return sorted(results, key=lambda r: r.started_at.timestamp() if r.started_at else 0)


def milestones(stored: StoredResult, history: Iterable[StoredResult]) -> list[str]:
    """["25th race tracked", "First recorded podium", "First race in Cat B"]"""
    result = stored.result
    if not counts(result):
        return []
    before = _by_start([r for r in earlier(stored, history) if counts(r)])
    found = []
    number = len(before) + 1
    if number in RACE_MILESTONES:
        found.append(f"{number}th race tracked")
    place = position(result)
    places = [p for r in before if (p := position(r))]
    if place == 1 and 1 not in places:
        found.append("First recorded win")
    elif place and place <= 3 and not any(p <= 3 for p in places):
        found.append("First recorded podium")
    # The pen ridden, not the rider's category: racing up (a ZRL team's pen)
    # is no upgrade, so only a first race in a pen above every earlier one counts.
    rank = _category_rank(result.category)
    ranks = [r for r in (_category_rank(e.category) for e in before) if r is not None]
    if rank is not None and ranks and rank > max(ranks):
        found.append(f"First race in Cat {result.category.strip().upper()}")
    return found


def _overall(result: RaceResult) -> int | None:
    if not counts(result):
        return None
    return result.position_overall or result.position_cat


def rivalries(stored: StoredResult, others: Iterable[StoredResult],
              history: Iterable[StoredResult], limit: int = 2) -> list[str]:
    """Streaks against the other members in this race, the rarest first:
    ["First time ahead of Sondre in 4 races", "3 in a row ahead of Erik"]."""
    result = stored.result
    mine = _overall(result)
    if mine is None:
        return []
    history = list(history)
    my_races = {s.race_id: s.result for s in history
                if s.result.zwift_id == result.zwift_id and s.race_id != stored.race_id}
    found: list[tuple[int, str]] = []
    for other in others:
        theirs = _overall(other.result)
        if other.result.zwift_id == result.zwift_id or theirs is None or theirs < mine:
            continue  # only lines about finishing ahead
        shared = []
        for s in history:
            if s.result.zwift_id != other.result.zwift_id or s.race_id not in my_races:
                continue
            a, b = _overall(my_races[s.race_id]), _overall(s.result)
            mine_then = my_races[s.race_id]
            if a and b and a != b and (mine_then.started_at is None or result.started_at is None
                                       or mine_then.started_at < result.started_at):
                shared.append((mine_then.started_at.timestamp() if mine_then.started_at else 0,
                               a < b))
        outcomes = [ahead for _, ahead in sorted(shared)]
        if not outcomes or theirs == mine:
            continue
        behind = 0
        for ahead in reversed(outcomes):
            if ahead:
                break
            behind += 1
        name = other.member.display_name
        if behind >= 2:
            found.append((1000 + behind, f"First time ahead of {name} in {behind + 1} races"))
            continue
        streak = 1
        for ahead in reversed(outcomes):
            if not ahead:
                break
            streak += 1
        if streak >= 3:
            found.append((streak, f"{streak} in a row ahead of {name}"))
    return [line for _, line in sorted(found, reverse=True)[:limit]]
