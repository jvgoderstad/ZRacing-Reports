"""Supabase-backed store.

Supabase over SQLite so state survives between poll runs and the tables can be
read from a browser when something looks wrong at seven in the morning.

The schema keys races by `zwift_event_id` and members by `discord_id`; this
class owns the translation between those natural keys and the surrogate ids the
`results` table uses.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from zracing.config import utcnow
from zracing.models import (
    CURVE_FIELDS,
    FieldPower,
    Flag,
    Member,
    RaceResult,
    Segment,
    SegmentEffort,
    Status,
    StoredResult,
)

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
            "race_type": result.race_type,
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
        # `!inner` is load-bearing. Without it PostgREST filters only the
        # embedded race — every result of the member comes back, non-matching
        # ones with `races: null` — and `limit(1)` then picks an arbitrary one.
        # That made a carded race look new and post a second card.
        rows = (
            self._db.table("results")
            .select("*, races!inner(*), members(*)")
            .eq("member_id", member_id)
            .eq("races.zwift_event_id", str(race_id))
            .limit(1)
            .execute()
            .data
        ) or []
        return self._stored(rows[0]) if rows else None

    def save_result(self, stored: StoredResult) -> StoredResult:
        result = stored.result
        member_id = self.member_row_id(result.zwift_id)
        if member_id is None:
            raise ValueError(f"no linked member for zwift id {result.zwift_id}")
        payload = {
            "member_id": member_id,
            "race_id": self._race_row_id(result),
            "category": result.category,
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
            "peak_5s": result.peak_5s,
            "peak_15s": result.peak_15s,
            "peak_30s": result.peak_30s,
            "peak_2m": result.peak_2m,
            "avg_hr": result.avg_hr,
            "max_hr": result.max_hr,
            "weight_kg": result.weight_kg,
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

    def results_for_race(self, race_id: str) -> list[StoredResult]:
        rows = (
            self._db.table("results")
            .select("*, races!inner(*), members(*)")
            .eq("races.zwift_event_id", str(race_id))
            .execute()
            .data
        ) or []
        return [self._stored(row) for row in rows]

    PAGE = 1000
    """Supabase returns at most this many rows per request, whatever is asked."""

    def all_results(self) -> list[StoredResult]:
        return self._paged(lambda: self._db.table("results").select("*, races(*), members(*)"))

    def results_since(self, since: datetime) -> list[StoredResult]:
        # `!inner` so the date filter drops results, not just their embedded race.
        return self._paged(
            lambda: self._db.table("results")
            .select("*, races!inner(*), members(*)")
            .gte("races.started_at", since.isoformat())
        )

    def _paged(self, query) -> list[StoredResult]:
        """Every matching row, a page at a time: a full history import is
        thousands of rows, and one request silently stops at the first thousand."""
        rows: list[dict] = []
        while True:
            page = (
                query().order("id", desc=True)
                .range(len(rows), len(rows) + self.PAGE - 1)
                .execute()
                .data
            ) or []
            rows.extend(page)
            if len(page) < self.PAGE:
                break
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

    def _stored(self, row: dict[str, Any]) -> StoredResult:
        race = row.get("races") or {}
        member_row = row.get("members") or {}
        member = self._member(member_row) if member_row else Member(0, 0, "unknown")
        result = RaceResult(
            race_id=str(race.get("zwift_event_id") or ""),
            zwift_id=member.zwift_id,
            event_title=race.get("name") or "",
            route=race.get("route"),
            race_type=race.get("race_type"),
            distance_km=race.get("distance_km"),
            started_at=_dt(race.get("started_at")),
            # Each member's own pen; the race's is only whoever was stored
            # first, and rows from before results kept their own fall back to it.
            category=row.get("category") or race.get("category") or "",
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
            peak_5s=row.get("peak_5s"),
            peak_15s=row.get("peak_15s"),
            peak_30s=row.get("peak_30s"),
            peak_2m=row.get("peak_2m"),
            avg_hr=row.get("avg_hr"),
            max_hr=row.get("max_hr"),
            weight_kg=row.get("weight_kg"),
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

    def races_missing_meta(self) -> dict[str, tuple[bool, bool]]:
        rows: list[dict] = []
        while True:
            page = (
                self._db.table("races").select("zwift_event_id, route, race_type")
                .or_("route.is.null,race_type.is.null")
                .order("id").range(len(rows), len(rows) + self.PAGE - 1).execute().data
            ) or []
            rows.extend(page)
            if len(page) < self.PAGE:
                break
        return {str(r["zwift_event_id"]): (not r.get("route"), r.get("race_type") is None)
                for r in rows}

    def set_race_meta(self, race_id: str, route: str | None, distance_km: float | None,
                      race_type: str | None) -> None:
        payload: dict[str, Any] = {}
        if route:
            payload["route"] = route
        if distance_km:
            payload["distance_km"] = distance_km
        if race_type is not None:
            payload["race_type"] = race_type
        if payload:
            self._db.table("races").update(payload).eq("zwift_event_id", str(race_id)).execute()

    # -- field --------------------------------------------------------------

    def save_field(self, powers: list[FieldPower]) -> None:
        if not powers:
            return
        payload = [{"race_id": p.race_id, "zwift_id": p.zwift_id,
                    "started_at": _iso(p.started_at), "weight_kg": p.weight_kg,
                    "category": p.category, "position": p.position,
                    **{name: getattr(p, name) for name in CURVE_FIELDS}} for p in powers]
        self._db.table("field_powers").upsert(payload, on_conflict="race_id,zwift_id").execute()

    # -- segments -------------------------------------------------------------

    def save_efforts(self, efforts: list[SegmentEffort]) -> None:
        if not efforts:
            return
        payload = [{"race_id": e.race_id, "zwift_id": e.zwift_id, "segment_id": e.segment_id,
                    "seconds": e.seconds, "watts": e.watts, "wkg": e.wkg,
                    "started_at": _iso(e.started_at), "event_title": e.event_title}
                   for e in efforts]
        self._db.table("segment_efforts").upsert(
            payload, on_conflict="race_id,zwift_id,segment_id").execute()

    def efforts(self, *, segment_ids: list[int] | None = None,
                race_id: str | None = None) -> list[SegmentEffort]:
        rows: list[dict] = []
        while True:
            query = self._db.table("segment_efforts").select("*")
            if segment_ids is not None:
                query = query.in_("segment_id", segment_ids)
            if race_id is not None:
                query = query.eq("race_id", str(race_id))
            page = (query.order("race_id").order("zwift_id").order("segment_id")
                    .range(len(rows), len(rows) + self.PAGE - 1).execute().data) or []
            rows.extend(page)
            if len(page) < self.PAGE:
                break
        return [SegmentEffort(race_id=str(r["race_id"]), zwift_id=int(r["zwift_id"]),
                              segment_id=int(r["segment_id"]), seconds=float(r["seconds"]),
                              watts=r.get("watts"),
                              wkg=float(r["wkg"]) if r.get("wkg") is not None else None,
                              started_at=_dt(r.get("started_at")),
                              event_title=r.get("event_title") or "") for r in rows]

    def effort_race_ids(self) -> set[str]:
        ids: list[str] = []
        while True:
            page = (self._db.table("segment_efforts").select("race_id").order("race_id")
                    .range(len(ids), len(ids) + self.PAGE - 1).execute().data) or []
            ids.extend(str(r["race_id"]) for r in page)
            if len(page) < self.PAGE:
                break
        return set(ids)

    def segments(self) -> dict[int, Segment]:
        rows = self._db.table("segments").select("*").execute().data or []
        return {int(r["id"]): Segment(int(r["id"]), r["name"], r.get("kind") or "")
                for r in rows}

    def save_segments(self, segments: list[Segment]) -> None:
        if segments:
            self._db.table("segments").upsert(
                [{"id": s.id, "name": s.name, "kind": s.kind} for s in segments],
                on_conflict="id").execute()

    def field_for_race(self, race_id: str) -> list[FieldPower]:
        rows = (self._db.table("field_powers").select("*").eq("race_id", str(race_id))
                .execute().data) or []
        return [self._field_power(r) for r in rows]

    def field_since(self, since: datetime) -> list[FieldPower]:
        rows: list[dict] = []
        while True:
            page = (
                self._db.table("field_powers").select("*")
                .gte("started_at", since.isoformat())
                .order("race_id").order("zwift_id")
                .range(len(rows), len(rows) + self.PAGE - 1)
                .execute()
                .data
            ) or []
            rows.extend(page)
            if len(page) < self.PAGE:
                break
        return [self._field_power(r) for r in rows]

    @staticmethod
    def _field_power(r: dict[str, Any]) -> FieldPower:
        return FieldPower(race_id=str(r["race_id"]), zwift_id=int(r["zwift_id"]),
                          started_at=_dt(r.get("started_at")), weight_kg=float(r["weight_kg"]),
                          category=r.get("category"), position=r.get("position"),
                          **{name: r.get(name) for name in CURVE_FIELDS})

    # -- state --------------------------------------------------------------

    def get_state(self, key: str) -> dict[str, Any]:
        rows = (
            self._db.table("poller_state").select("value").eq("key", key).limit(1).execute().data
        ) or []
        return dict(rows[0]["value"] or {}) if rows else {}

    def set_state(self, key: str, value: dict[str, Any]) -> None:
        payload = {"key": key, "value": value, "updated_at": _iso(utcnow())}
        self._db.table("poller_state").upsert(payload, on_conflict="key").execute()
