"""In-memory store: the test double, and a usable dry-run mode.

`zracing --dry-run` uses this so a new deployment can watch a poll cycle happen
before any Supabase project exists.
"""

from __future__ import annotations

from dataclasses import replace

from zracing.config import utcnow
from zracing.models import Member, Rating, Season, StoredResult


class MemoryStore:
    def __init__(self, members: list[Member] | None = None, season: Season | None = None) -> None:
        self._members: dict[int, Member] = {m.discord_id: m for m in (members or [])}
        self._results: dict[tuple[str, int], StoredResult] = {}
        self._ratings: dict[tuple[int, int], Rating] = {}
        self._season = season

    # -- members --------------------------------------------------------------

    def list_members(self) -> list[Member]:
        return list(self._members.values())

    def get_member_by_discord_id(self, discord_id: int) -> Member | None:
        return self._members.get(discord_id)

    def get_member_by_zwift_id(self, zwift_id: int) -> Member | None:
        return next((m for m in self._members.values() if m.zwift_id == zwift_id), None)

    def link_member(self, member: Member) -> Member:
        member = member if member.linked_at else Member(
            discord_id=member.discord_id,
            zwift_id=member.zwift_id,
            display_name=member.display_name,
            linked_at=utcnow(),
        )
        self._members[member.discord_id] = member
        return member

    # -- results --------------------------------------------------------------

    def get_result(self, race_id: str, zwift_id: int) -> StoredResult | None:
        return self._results.get((str(race_id), zwift_id))

    def save_result(self, stored: StoredResult) -> StoredResult:
        self._results[(stored.race_id, stored.result.zwift_id)] = stored
        return stored

    def results_for_member(self, zwift_id: int, limit: int | None = None) -> list[StoredResult]:
        rows = [s for s in self._results.values() if s.result.zwift_id == zwift_id]
        rows.sort(key=_started_at_key, reverse=True)
        return rows[:limit] if limit else rows

    def results_for_race(self, race_id: str) -> list[StoredResult]:
        return [s for s in self._results.values() if s.race_id == str(race_id)]

    def all_results(self) -> list[StoredResult]:
        return sorted(self._results.values(), key=_started_at_key, reverse=True)

    def open_results(self) -> list[StoredResult]:
        return [
            s for s in self._results.values() if not s.result.is_final or s.recheck_requested
        ]

    def mark_due(self, race_id: str, zwift_id: int) -> bool:
        stored = self._results.get((str(race_id), zwift_id))
        if stored is None:
            return False
        self._results[(str(race_id), zwift_id)] = replace(stored, recheck_requested=True)
        return True

    def known_race_ids(self, zwift_id: int) -> set[str]:
        return {race_id for race_id, zid in self._results if zid == zwift_id}

    # -- seasons and ratings --------------------------------------------------

    def current_season(self) -> Season | None:
        return self._season

    def set_season(self, season: Season) -> None:
        self._season = season

    def get_rating(self, member_id: int, season_id: int) -> Rating | None:
        return self._ratings.get((member_id, season_id))

    def save_rating(self, rating: Rating) -> Rating:
        self._ratings[(rating.member_id, rating.season_id)] = rating
        return rating


def _started_at_key(stored: StoredResult) -> float:
    started = stored.result.started_at
    return started.timestamp() if started else 0.0
