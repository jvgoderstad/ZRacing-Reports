"""Supabase-backed store.

Supabase over SQLite so state survives container rebuilds and the tables can be
read from a browser when something looks wrong at seven in the morning.

The schema keys races by `zwift_event_id` and members by `discord_id`; this
class owns the translation between those natural keys and the surrogate ids the
`results` and `ratings` tables use.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from zracing.config import utcnow
from zracing.models import Flag, Member, RaceResult, Rating, Season, Status, StoredResult

log = logging.getLogger(__name__)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


class SupabaseStore:
    def __init__(self, client: Any) -> None:
        self._db = client
        self._member_ids: dict[int, int] = {}   # zwift_id -> members.id
        self._race_ids: dict[str, int] = {}     # zwift_event_id -> races.id

    @classmethod
    def connect(cls, url: str, key: str) -> SupabaseStore:
        from supabase import create_client

        return cls(create_client(url, key))

    # -- members --------------------------------------------------------------

    def list_members(self) -> list[Member]:
        rows = self._db.table("members").select("*").execute().data or []
        for row in rows:
            self._member_ids[int(row["zwift_id"])] = int(row["id"])
        return [self._member(row) for row in rows]

    def get_member_by_discord_id(self, discord_id: int) -> Member | None:
        rows = (
            self._db.table("members")
            .select("*")
            .eq("discord_id", discord_id)
            .limit(1)
            .execute()
            .data
        )
        return self._member(rows[0]) if rows else None

    def get_member_by_zwift_id(self, zwift_id: int) -> Member | None:
        rows = (
            self._db.table("members").select("*").eq("zwift_id", zwift_id).limit(1).execute().data
        )
        return self._member(rows[0]) if rows else None

    def link_member(self, member: Member) -> Member:
        payload = {
            "discord_id": member.discord_id,
            "zwift_id": member.zwift_id,
            "display_name": member.display_name,
            "linked_at": _iso(member.linked_at or utcnow()),
        }
        rows = self._db.table("members").upsert(payload, on_conflict="discord_id").execute().data
        return self._member(rows[0]) if rows else member

    def _member(self, row: dict[str, Any]) -> Member:
        self._member_ids[int(row["zwift_id"])] = int(row["id"])
        return Member(
            discord_id=int(row["discord_id"]),
            zwift_id=int(row["zwift_id"]),
            display_name=row.get("display_name") or "",
            linked_at=_dt(row.get("linked_at")),
        )

    def member_row_id(self, zwift_id: int) -> int | None:
        if zwift_id not in self._member_ids:
            self.get_member_by_zwift_id(zwift_id)
        return self._member_ids.get(zwift_id)

    # -- races ----------------------------------------------------------------

    def _race_row_id(self, result: RaceResult) -> int:
        cached = self._race_ids.get(result.race_id)
        if cached:
            return cached
        payload = {
            "zwift_event_id": result.race_id,
            "name": result.event_title,
            "route": result.route,
            "distance_km": result.distance_km,
            "started_at": _iso(result.started_at),
            "category": result.category,
        }
        rows = self._db.table("races").upsert(payload, on_conflict="zwift_event_id").execute().data
        race_id = int(rows[0]["id"])
        self._race_ids[result.race_id] = race_id
        return race_id

    # -- results --------------------------------------------------------------

    def get_result(self, race_id: str, zwift_id: int) -> StoredResult | None:
        member_id = self.member_row_id(zwift_id)
        if member_id is None:
            return None
        rows = (
            self._db.table("results")
            .select("*, races(*), members(*)")
            .eq("member_id", member_id)
            .eq("races.zwift_event_id", str(race_id))
            .limit(1)
            .execute()
            .data
        )
        rows = [row for row in rows or [] if row.get("races")]
        return self._stored(rows[0]) if rows else None

    def save_result(self, stored: StoredResult) -> StoredResult:
        result = stored.result
        member_id = self.member_row_id(result.zwift_id)
        if member_id is None:
            raise ValueError(f"no linked member for zwift id {result.zwift_id}")
        payload = {
            "member_id": member_id,
            "race_id": self._race_row_id(result),
            "position_cat": result.position_cat,
            "position_overall": result.position_overall,
            "field_size_cat": result.field_size_cat,
            "field_size_overall": result.field_size_overall,
            "finish_time_s": result.finish_time_s,
            "gap_to_winner_s": result.gap_to_winner_s,
            "avg_power": result.avg_power,
            "wkg": result.wkg,
            "np": result.np,
            "peak_20m": result.peak_20m,
            "peak_5m": result.peak_5m,
            "peak_1m": result.peak_1m,
            "zp_points": result.zp_points,
            "velo_before": result.velo_before,
            "velo_after": result.velo_after,
            "velo_delta": result.velo_delta,
            "velo_rated": result.velo_rated,
            "flags": [str(flag) for flag in result.flags],
            "extra_flags": list(result.extra_flags),
            "status": str(result.status),
            "is_final": result.is_final,
            "discord_message_id": stored.discord_message_id,
            "posted_at": _iso(stored.posted_at),
            "last_checked_at": _iso(stored.last_checked_at),
            "recheck_count": stored.recheck_count,
            "recheck_requested": stored.recheck_requested,
        }
        self._db.table("results").upsert(payload, on_conflict="member_id,race_id").execute()
        return stored

    def results_for_member(self, zwift_id: int, limit: int | None = None) -> list[StoredResult]:
        member_id = self.member_row_id(zwift_id)
        if member_id is None:
            return []
        query = (
            self._db.table("results")
            .select("*, races(*), members(*)")
            .eq("member_id", member_id)
            .order("id", desc=True)
        )
        if limit:
            query = query.limit(limit)
        return [self._stored(row) for row in query.execute().data or []]

    def results_for_race(self, race_id: str) -> list[StoredResult]:
        rows = (
            self._db.table("results")
            .select("*, races!inner(*), members(*)")
            .eq("races.zwift_event_id", str(race_id))
            .execute()
            .data
        ) or []
        return [self._stored(row) for row in rows]

    def all_results(self, limit: int = 2000) -> list[StoredResult]:
        rows = (
            self._db.table("results")
            .select("*, races(*), members(*)")
            .order("id", desc=True)
            .limit(limit)
            .execute()
            .data
        ) or []
        return [self._stored(row) for row in rows]

    def open_results(self) -> list[StoredResult]:
        rows = (
            self._db.table("results")
            .select("*, races(*), members(*)")
            .or_("is_final.eq.false,recheck_requested.eq.true")
            .execute()
            .data
        ) or []
        return [self._stored(row) for row in rows]

    def mark_due(self, race_id: str, zwift_id: int) -> bool:
        member_id = self.member_row_id(zwift_id)
        race_row_id = self._race_ids.get(str(race_id))
        if race_row_id is None:
            races = (
                self._db.table("races")
                .select("id")
                .eq("zwift_event_id", str(race_id))
                .limit(1)
                .execute()
                .data
            ) or []
            if not races:
                return False
            race_row_id = int(races[0]["id"])
            self._race_ids[str(race_id)] = race_row_id
        if member_id is None:
            return False
        updated = (
            self._db.table("results")
            .update({"recheck_requested": True})
            .eq("member_id", member_id)
            .eq("race_id", race_row_id)
            .execute()
            .data
        ) or []
        return bool(updated)

    def known_race_ids(self, zwift_id: int) -> set[str]:
        member_id = self.member_row_id(zwift_id)
        if member_id is None:
            return set()
        rows = (
            self._db.table("results")
            .select("races(zwift_event_id)")
            .eq("member_id", member_id)
            .execute()
            .data
        ) or []
        return {str(row["races"]["zwift_event_id"]) for row in rows if row.get("races")}

    def _stored(self, row: dict[str, Any]) -> StoredResult:
        race = row.get("races") or {}
        member_row = row.get("members") or {}
        member = self._member(member_row) if member_row else Member(0, 0, "unknown")
        result = RaceResult(
            race_id=str(race.get("zwift_event_id") or ""),
            zwift_id=member.zwift_id,
            event_title=race.get("name") or "",
            route=race.get("route"),
            distance_km=race.get("distance_km"),
            started_at=_dt(race.get("started_at")),
            category=race.get("category") or "",
            position_cat=row.get("position_cat"),
            position_overall=row.get("position_overall"),
            field_size_cat=row.get("field_size_cat"),
            field_size_overall=row.get("field_size_overall"),
            finish_time_s=row.get("finish_time_s"),
            gap_to_winner_s=row.get("gap_to_winner_s"),
            avg_power=row.get("avg_power"),
            wkg=row.get("wkg"),
            np=row.get("np"),
            peak_20m=row.get("peak_20m"),
            peak_5m=row.get("peak_5m"),
            peak_1m=row.get("peak_1m"),
            zp_points=row.get("zp_points"),
            velo_before=row.get("velo_before"),
            velo_after=row.get("velo_after"),
            velo_delta=row.get("velo_delta"),
            velo_rated=row.get("velo_rated"),
            flags=tuple(Flag(f) for f in row.get("flags") or [] if f in set(Flag)),
            extra_flags=tuple(row.get("extra_flags") or []),
            status=Status(row.get("status") or "provisional"),
            is_final=bool(row.get("is_final")),
        )
        return StoredResult(
            result=result,
            member=member,
            discord_message_id=row.get("discord_message_id"),
            posted_at=_dt(row.get("posted_at")),
            last_checked_at=_dt(row.get("last_checked_at")),
            recheck_count=int(row.get("recheck_count") or 0),
            recheck_requested=bool(row.get("recheck_requested")),
        )

    # -- seasons and ratings --------------------------------------------------

    def current_season(self) -> Season | None:
        now = _iso(utcnow())
        rows = (
            self._db.table("seasons")
            .select("*")
            .lte("starts_at", now)
            .gte("ends_at", now)
            .limit(1)
            .execute()
            .data
        ) or []
        if not rows:
            return None
        row = rows[0]
        return Season(
            id=int(row["id"]),
            name=row.get("name") or "",
            starts_at=_dt(row["starts_at"]),  # type: ignore[arg-type]
            ends_at=_dt(row["ends_at"]),  # type: ignore[arg-type]
        )

    def get_rating(self, member_id: int, season_id: int) -> Rating | None:
        rows = (
            self._db.table("ratings")
            .select("*")
            .eq("member_id", member_id)
            .eq("season_id", season_id)
            .limit(1)
            .execute()
            .data
        ) or []
        if not rows:
            return None
        row = rows[0]
        return Rating(
            member_id=member_id,
            season_id=season_id,
            clean=float(row.get("clean") or 5.0),
            races_count=int(row.get("races_count") or 0),
            zp_points=float(row.get("zp_points") or 0.0),
            velo=row.get("velo"),
            velo_rank=row.get("velo_rank"),
        )

    def save_rating(self, rating: Rating) -> Rating:
        payload = {
            "member_id": rating.member_id,
            "season_id": rating.season_id,
            "clean": round(rating.clean, 2),
            "races_count": rating.races_count,
            "zp_points": rating.zp_points,
            "velo": rating.velo,
            "velo_rank": rating.velo_rank,
        }
        self._db.table("ratings").upsert(payload, on_conflict="member_id,season_id").execute()
        return rating
