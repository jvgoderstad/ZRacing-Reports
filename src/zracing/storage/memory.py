"""In-memory store: the test double, and a usable dry-run mode.

`zracing dry-run` uses this so a new deployment can watch a poll cycle happen
before any Supabase project exists.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Any

from zracing.config import utcnow
from zracing.models import FieldPower, Member, Segment, SegmentEffort, StoredResult


class MemoryStore:
    def __init__(self, members: list[Member] | None = None) -> None:
        self._members: dict[int, Member] = {m.discord_id: m for m in (members or [])}
        self._results: dict[tuple[str, int], StoredResult] = {}
        self._state: dict[str, dict[str, Any]] = {}
        self._field: dict[tuple[str, int], FieldPower] = {}
        self._efforts: dict[tuple[str, int, int], SegmentEffort] = {}
        self._segments: dict[int, Segment] = {}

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

    def results_for_race(self, race_id: str) -> list[StoredResult]:
        return [s for s in self._results.values() if s.race_id == str(race_id)]

    def all_results(self) -> list[StoredResult]:
        return sorted(self._results.values(), key=_started_at_key, reverse=True)

    def results_since(self, since: datetime) -> list[StoredResult]:
        return [s for s in self.all_results()
                if s.result.started_at is not None and s.result.started_at >= since]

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

    def races_missing_meta(self) -> dict[str, tuple[bool, bool]]:
        return {s.race_id: (not s.result.route, s.result.race_type is None)
                for s in self._results.values()
                if not s.result.route or s.result.race_type is None}

    def set_race_meta(self, race_id: str, route: str | None, distance_km: float | None,
                      race_type: str | None) -> None:
        for key, stored in self._results.items():
            if stored.race_id == str(race_id):
                r = stored.result
                result = replace(r, route=route or r.route,
                                 distance_km=r.distance_km or distance_km,
                                 race_type=r.race_type if race_type is None else race_type)
                self._results[key] = replace(stored, result=result)

    # -- field --------------------------------------------------------------

    def save_field(self, powers: list[FieldPower]) -> None:
        for power in powers:
            self._field[(power.race_id, power.zwift_id)] = power

    def save_efforts(self, efforts: list[SegmentEffort]) -> None:
        for e in efforts:
            self._efforts[(e.race_id, e.zwift_id, e.segment_id)] = e

    def efforts(self, *, segment_ids: list[int] | None = None,
                race_id: str | None = None) -> list[SegmentEffort]:
        return [e for e in self._efforts.values()
                if (segment_ids is None or e.segment_id in segment_ids)
                and (race_id is None or e.race_id == str(race_id))]

    def effort_race_ids(self) -> set[str]:
        return {e.race_id for e in self._efforts.values()}

    def segments(self) -> dict[int, Segment]:
        return dict(self._segments)

    def save_segments(self, segments: list[Segment]) -> None:
        for s in segments:
            self._segments[s.id] = s

    def field_for_race(self, race_id: str) -> list[FieldPower]:
        return [p for p in self._field.values() if p.race_id == str(race_id)]

    def field_since(self, since: datetime) -> list[FieldPower]:
        return [p for p in self._field.values()
                if p.started_at is not None and p.started_at >= since]

    # -- state --------------------------------------------------------------

    def get_state(self, key: str) -> dict[str, Any]:
        return dict(self._state.get(key, {}))

    def set_state(self, key: str, value: dict[str, Any]) -> None:
        self._state[key] = dict(value)


def _started_at_key(stored: StoredResult) -> float:
    started = stored.result.started_at
    return started.timestamp() if started else 0.0
