"""The poll cycle.

One cycle: ask the provider what each member has finished, card anything new,
and re-check anything still open. GitHub Actions runs one every hour
(`zracing poll`). Five members means five light requests per cycle, issued one
at a time.

The provider is synchronous — `zpdatafetch` is — so every call is pushed to a
worker thread.

Silent failure is the default failure mode of a poller. Two cycles in a row
where nothing at all comes back for anyone gets posted to the alerts channel.
Each cycle is a fresh process, so the count lives in the store.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Protocol

from zracing.bot.cards import Card, render_card, render_group_card
from zracing.config import Config, utcnow
from zracing.digest import build_digest, week_end
from zracing.models import Member, RaceDetection, RaceResult, Segment, Status, StoredResult
from zracing.monthly import monthly_data, monthly_text, previous_month
from zracing.providers.base import ResultsProvider
from zracing.ratings import population
from zracing.ratings.field import field_notes
from zracing.ratings.moments import milestones, rivalries
from zracing.ratings.records import is_race, new_pbs
from zracing.ratings.segments import kind_for, segment_lines
from zracing.ratings.window import cutoff
from zracing.render.service import image_url, version
from zracing.revision import apply_revision, is_due
from zracing.signups import STATE_KEY as SIGNUPS_KEY
from zracing.signups import (
    candidates,
    field_state,
    nudge_card,
    preview_card,
    riders,
    route_segments,
    series,
)
from zracing.storage.base import Store

log = logging.getLogger(__name__)

WATCHDOG_KEY = "watchdog"
DIGEST_KEY = "digest"
MONTHLY_KEY = "monthly"
HEARTBEAT_KEY = "heartbeat"
FOLLOW_KEY = "zwift_follows"
FOLLOW_RETRY = timedelta(hours=24)
SIGNUPS_KEPT = timedelta(days=1)
SIGNUPS_RETRY = timedelta(hours=2)
"""How long a race whose sign-up list ZwiftPower refused is left alone: short
enough to ask again before its preview, an hour before the start."""
"""When the last cycle ran and what it did: what /status reads."""
POPULATION_MAX_AGE = timedelta(hours=12)
"""Rebuild the population at least this often, so the window keeps sliding."""


def history_key(zwift_id: int) -> str:
    """Marks a member whose race history has been imported."""
    return f"history:{zwift_id}"


def group_key(race_id: str) -> str:
    """Where a race's group card message id is kept."""
    return f"group:{race_id}"


class Publisher(Protocol):
    """What the poller needs from Discord, and nothing more."""

    async def post_card(self, card: Card) -> int | None: ...
    async def edit_card(self, message_id: int, card: Card) -> None: ...
    async def alert(self, message: str) -> None: ...


@dataclass(slots=True)
class CycleReport:
    """What one cycle did. Returned for logging, tests and `/recheck`."""

    detections: int = 0
    posted: int = 0
    rechecked: int = 0
    edited: int = 0
    finalised: int = 0
    group_cards: int = 0
    imported: int = 0
    errors: int = 0
    touched: set[str] = field(default_factory=set)
    """Races whose member cards were posted or edited this cycle."""

    @property
    def empty(self) -> bool:
        return self.detections == 0 and self.rechecked == 0


class Poller:
    def __init__(
        self,
        provider: ResultsProvider,
        store: Store,
        publisher: Publisher,
        config: Config,
        follower: Callable[[list[int]], dict[int, str]] | None = None,
    ) -> None:
        self.provider = provider
        self.store = store
        self.publisher = publisher
        self.config = config
        self.follower = follower or _default_follower(config)
        """Makes the bot's Zwift account follow riders; None when it cannot."""
        self._field_saved: set[str] = set()
        """Races whose field this process has stored: one save per race."""
        self._segments_saved: set[str] = set()
        """Events whose segment times this process has fetched."""

    # -- cycle ----------------------------------------------------------------

    async def run_cycle(self) -> CycleReport:
        report = CycleReport()
        started_at = utcnow()
        members = await asyncio.to_thread(self.store.list_members)
        if not members:
            log.info("no linked members; nothing to poll")
            return report

        await self._detect_and_post(members, report)
        await self._recheck_open(report, since=started_at)
        await self._group_cards(report)
        await self._watchdog(report, members)
        await self._digest(members)
        await self._monthly(members)
        await self._follow(members)
        await self._signups(members)
        await self.rebuild_population()
        await self._heartbeat(report)
        log.info(
            "cycle: %d detections, %d posted, %d rechecked, %d edited, %d final, "
            "%d group, %d imported, %d errors",
            report.detections, report.posted, report.rechecked, report.edited,
            report.finalised, report.group_cards, report.imported, report.errors,
        )
        return report

    async def _detect_and_post(self, members: list[Member], report: CycleReport) -> None:
        detections = await asyncio.to_thread(self.provider.poll_members, members)
        await self._fill_routes(detections)
        by_zwift_id = {member.zwift_id: member for member in members}
        now = utcnow()
        cutoff = now - timedelta(hours=self.config.backfill_window_hours)
        importing = await self._members_to_import(members)
        history_cutoff = now - timedelta(days=self.config.history_days)
        import_failed: set[int] = set()
        seen: set[int] = set()

        # Fetch and store everything new before rendering anything. Two members
        # in the same race are detected in the same cycle, and a card that says
        # "Beat @sondre by 4s" needs sondre's result already on the table.
        fresh: list[StoredResult] = []
        for detection in detections:
            member = by_zwift_id.get(detection.zwift_id)
            if member is None:
                continue
            seen.add(member.zwift_id)
            started = detection.started_at
            if started and started < cutoff:
                # Too old for a card. Stored silently, once, if this member's
                # history has not been imported yet; otherwise ignored.
                if member.zwift_id in importing and started >= history_cutoff:
                    if not await self._import(member, detection, report):
                        import_failed.add(member.zwift_id)
                continue
            existing = await asyncio.to_thread(
                self.store.get_result, detection.race_id, detection.zwift_id
            )
            if existing is not None:
                continue
            report.detections += 1
            try:
                stored = await self._store_new(member, detection)
            except Exception:
                report.errors += 1
                log.exception(
                    "failed to fetch race %s for %s", detection.race_id, member.display_name
                )
                continue
            # Group rides are stored for /profile's history, never carded.
            if stored is not None and is_race(stored.result):
                fresh.append(stored)
            if stored is not None:
                # Every member's race list on ZwiftPower updates on its own
                # clock, but the result page fetched just now has them all.
                # Teammates in it are stored now, from the same cached page,
                # so their cards come in this cycle rather than a later one.
                for mate in await self._teammates(members, member, detection):
                    if is_race(mate.result):
                        fresh.append(mate)
                    report.detections += 1

        for stored in fresh:
            try:
                await self._post(stored, report)
            except Exception:
                report.errors += 1
                log.exception("failed to card race %s", stored.race_id)

        # Only a member whose profile came back, and whose every import landed,
        # is done; anyone else is retried next cycle, skipping what is stored.
        for zwift_id in (importing & seen) - import_failed:
            await asyncio.to_thread(
                self.store.set_state,
                history_key(zwift_id),
                {"imported": now.isoformat(), "days": self.config.history_days},
            )

    async def _teammates(self, members: list[Member], member: Member,
                         detection: RaceDetection) -> list[StoredResult]:
        """The other members in a race just fetched who are not stored yet.
        No extra request: the provider still holds the page it just fetched."""
        found = []
        for other in members:
            if other.zwift_id == member.zwift_id:
                continue
            existing = await asyncio.to_thread(self.store.get_result, detection.race_id,
                                               other.zwift_id)
            if existing is not None:
                continue
            try:
                stored = await self._store_new(other, replace(detection,
                                                              zwift_id=other.zwift_id))
            except Exception:
                log.exception("failed to store teammate %s in race %s", other.display_name,
                              detection.race_id)
                continue
            if stored is not None:
                found.append(stored)
        return found

    async def _members_to_import(self, members: list[Member]) -> set[int]:
        if self.config.history_days <= 0:
            return set()
        pending = set()
        for member in members:
            state = await asyncio.to_thread(self.store.get_state, history_key(member.zwift_id))
            if not state.get("imported"):
                pending.add(member.zwift_id)
        return pending

    async def _import(self, member: Member, detection: RaceDetection, report: CycleReport) -> bool:
        """Store one past race as final, without a card. False if it failed."""
        existing = await asyncio.to_thread(
            self.store.get_result, detection.race_id, detection.zwift_id
        )
        if existing is not None:
            return True
        try:
            stored = await self._store_new(member, detection, imported=True)
        except Exception:
            report.errors += 1
            log.exception("failed to import race %s for %s", detection.race_id, member.display_name)
            return False
        if stored is not None:
            report.imported += 1
        return True

    async def _store_new(
        self, member: Member, detection: RaceDetection, imported: bool = False
    ) -> StoredResult | None:
        result = await asyncio.to_thread(self.provider.fetch_result, detection.race_id, member)
        if result is None:
            # Detected, but the rider has no row in the result yet. Next cycle.
            log.info("race %s has no row for %s yet", detection.race_id, member.display_name)
            return None
        result = _with_detection_metadata(result, detection)
        if is_race(result):
            await self._save_field(result.race_id, result.started_at)
        # Group rides too: a KOM is a KOM, whatever the event.
        await self._save_segments(result)
        if imported or not is_race(result):
            # Days old, ZwiftPower's review is long over; or a group ride, which
            # has no result worth re-checking. Either way, never re-check it.
            status = Status.FINAL if result.status is Status.PROVISIONAL else result.status
            result = replace(result, is_final=True, status=status)
        stored = StoredResult(
            result=result,
            member=member,
            last_checked_at=utcnow(),
        )
        return await asyncio.to_thread(self.store.save_result, stored)

    async def _post(self, stored: StoredResult, report: CycleReport) -> StoredResult:
        card = await self._render(stored)
        message_id = await self.publisher.post_card(card)
        stored = replace(stored, discord_message_id=message_id, posted_at=utcnow())
        await asyncio.to_thread(self.store.save_result, stored)
        report.posted += 1
        report.touched.add(stored.race_id)
        return stored

    async def _recheck_open(self, report: CycleReport, since: datetime) -> None:
        open_results = await asyncio.to_thread(self.store.open_results)
        for stored in open_results:
            # A result carded moments ago in this same cycle has had no chance
            # to change, and re-fetching it would be a second request for one
            # race in one cycle.
            if stored.last_checked_at and stored.last_checked_at >= since:
                continue
            if not is_due(stored, self.config):
                continue
            try:
                await self.recheck(stored, report)
            except Exception:
                report.errors += 1
                log.exception("re-check failed for race %s", stored.race_id)
                continue
            # The re-check just fetched the whole result page: any member in it
            # who is still missing (their own race list lagging) is carded now,
            # while the race is recent enough to card at all.
            window = utcnow() - timedelta(hours=self.config.backfill_window_hours)
            if not stored.result.started_at or stored.result.started_at < window:
                continue
            members = await asyncio.to_thread(self.store.list_members)
            for mate in await self._teammates(members, stored.member,
                                              _detection_of(stored.result)):
                report.detections += 1
                if is_race(mate.result):
                    try:
                        await self._post(mate, report)
                    except Exception:
                        report.errors += 1
                        log.exception("failed to card race %s", mate.race_id)

    async def recheck(
        self, stored: StoredResult, report: CycleReport | None = None
    ) -> StoredResult:
        """Re-fetch one stored result and PATCH its card if anything moved, or
        always when someone asked for the re-check (/recheck also mends a card
        whose image Discord failed to load)."""
        report = report or CycleReport()
        invalidate = getattr(self.provider, "invalidate", None)
        if callable(invalidate):
            await asyncio.to_thread(invalidate, stored.race_id)

        fresh = await asyncio.to_thread(self.provider.fetch_result, stored.race_id, stored.member)
        updated, changed = apply_revision(stored, fresh, self.config)
        report.rechecked += 1
        if fresh is not None and is_race(updated.result):
            # The field's numbers settle too (ZwiftPower fills in the short
            # power later): store them again from the page just fetched.
            self._field_saved.discard(stored.race_id)
            await self._save_field(stored.race_id, updated.result.started_at)

        if updated.discord_message_id is None:
            # Stored but never carded — the first post failed. This is the
            # retry, not a duplicate. A group ride is never carded at all.
            if is_race(updated.result):
                updated = await self._post(updated, report)
        elif changed or stored.recheck_requested:
            card = await self._render(updated)
            await self.publisher.edit_card(updated.discord_message_id, card)
            report.edited += 1
            report.touched.add(updated.race_id)

        if updated.result.is_final:
            report.finalised += 1
        await asyncio.to_thread(self.store.save_result, updated)
        return updated

    # -- routes ---------------------------------------------------------------

    async def _fill_routes(self, detections: list[RaceDetection]) -> None:
        """Give stored races the route and race type their profile rows name.
        Free: the rows came with this cycle's detection. Mostly a one-off for
        races stored before these were read; new races arrive with theirs."""
        known = {d.race_id: d for d in detections if d.route or d.race_type is not None}
        if not known:
            return
        try:
            missing = await asyncio.to_thread(self.store.races_missing_meta)
            for race_id in missing.keys() & known.keys():
                d, (no_route, no_type) = known[race_id], missing[race_id]
                route = d.route if no_route else None
                race_type = d.race_type if no_type else None
                if route or race_type is not None:
                    await asyncio.to_thread(self.store.set_race_meta, race_id, route,
                                            d.distance_km if route else None, race_type)
        except Exception:
            log.exception("filling in routes and race types failed")

    # -- segments -------------------------------------------------------------

    async def _save_segments(self, result: RaceResult) -> int:
        """Store the members' KOM and sprint times in one event, and name any
        segment not seen before. Returns the efforts stored; never fatal."""
        fetch = getattr(self.provider, "fetch_efforts", None)
        if not callable(fetch) or result.race_id in self._segments_saved:
            return 0
        self._segments_saved.add(result.race_id)
        try:
            members = await asyncio.to_thread(self.store.list_members)
            efforts = await asyncio.to_thread(
                fetch, result.race_id, result.started_at, result.event_title,
                {m.zwift_id for m in members})
            if not efforts:
                return 0
            await asyncio.to_thread(self.store.save_efforts, efforts)
            known = await asyncio.to_thread(self.store.segments)
            unknown = {e.segment_id for e in efforts} - known.keys()
            name = getattr(self.provider, "fetch_segment_names", None)
            if unknown and callable(name):
                names = await asyncio.to_thread(name, result.race_id, result.category or "A")
                new = [Segment(sid, names[sid],
                               kind_for(names[sid], [e.seconds for e in efforts
                                                     if e.segment_id == sid]))
                       for sid in sorted(unknown) if sid in names]
                await asyncio.to_thread(self.store.save_segments, new)
            return len(efforts)
        except Exception:
            log.exception("failed to store segment times for race %s", result.race_id)
            return 0

    async def _reclassify_segments(self) -> None:
        """Re-decide every stored segment's kind with today's rules: free, no
        requests, and how an improved rule reaches segments named before it."""
        segments = await asyncio.to_thread(self.store.segments)
        if not segments:
            return
        times: dict[int, list[float]] = {}
        for e in await asyncio.to_thread(self.store.efforts):
            times.setdefault(e.segment_id, []).append(e.seconds)
        changed = [replace(s, kind=kind) for s in segments.values()
                   if (kind := kind_for(s.name, times.get(s.id, []))) != s.kind]
        if changed:
            await asyncio.to_thread(self.store.save_segments, changed)
            log.info("reclassified %d segments", len(changed))

    async def import_segments(self, days: int, budget_s: float | None = None) -> int:
        """Store the members' segment times for every stored event from the last
        `days` (0 is all), races and group rides, skipping events already done.
        One ZwiftPower request per event, plus one per event with a new segment."""
        started = time.monotonic()
        await self._reclassify_segments()
        start = cutoff(days) or datetime(1970, 1, 1, tzinfo=UTC)
        have = await asyncio.to_thread(self.store.effort_race_ids)
        events: dict[str, RaceResult] = {}
        for stored in await asyncio.to_thread(self.store.results_since, start):
            if stored.race_id not in have:
                events.setdefault(stored.race_id, stored.result)
        count = 0
        for result in events.values():
            if budget_s is not None and time.monotonic() - started > budget_s:
                log.warning("segment import stopped at its time budget; run it again")
                break
            count += await self._save_segments(result)
        log.info("stored %d segment times from %d events", count, len(events))
        return count

    # -- population -----------------------------------------------------------

    async def _save_field(self, race_id: str, started_at: datetime | None) -> bool:
        """Store everyone's power in a race the provider just fetched. False if
        nothing could be stored. Never fatal: a missing field only thins the
        population a little."""
        fetch = getattr(self.provider, "fetch_field", None)
        if not callable(fetch) or race_id in self._field_saved:
            return race_id in self._field_saved
        try:
            powers = await asyncio.to_thread(fetch, race_id, started_at)
            await asyncio.to_thread(self.store.save_field, powers)
        except Exception:
            log.exception("failed to store the field of race %s", race_id)
            return False
        self._field_saved.add(race_id)
        return True

    async def rebuild_population(self, force: bool = False) -> population.Population | None:
        """Recompute the style population when a race came in or it has aged."""
        try:
            state = await asyncio.to_thread(self.store.get_state, population.STATE_KEY)
            built = state.get("computed_at")
            stale = not built or utcnow() - datetime.fromisoformat(built) > POPULATION_MAX_AGE
            if not (force or self._field_saved or stale):
                return None
            start = cutoff(self.config.stats_window_days) or datetime(1970, 1, 1, tzinfo=UTC)
            # Group rides are not races: their field ranks nothing.
            rides = {s.race_id for s in await asyncio.to_thread(self.store.results_since, start)
                     if not is_race(s.result)}
            powers = [p for p in await asyncio.to_thread(self.store.field_since, start)
                      if p.race_id not in rides]
            members = await asyncio.to_thread(self.store.list_members)
            built = population.build(powers, [m.zwift_id for m in members], utcnow().isoformat())
            await asyncio.to_thread(self.store.set_state, population.STATE_KEY, built.as_state())
            return built
        except Exception:
            log.exception("population rebuild failed")
            return None

    async def import_field(self, days: int, budget_s: float | None = None) -> int:
        """Store the field of every stored race from the last `days` (0 is all)
        whose field is not stored yet, or was stored before categories and
        places were, then rebuild the population.

        One ZwiftPower request per race; a re-run skips what is stored."""
        started = time.monotonic()
        start = cutoff(days) or datetime(1970, 1, 1, tzinfo=UTC)
        have = {p.race_id for p in await asyncio.to_thread(self.store.field_since, start)
                if p.category is not None and p.position is not None}
        races: dict[str, datetime | None] = {}
        for stored in await asyncio.to_thread(self.store.results_since, start):
            if is_race(stored.result):
                races.setdefault(stored.race_id, stored.result.started_at)
        stored_count = 0
        for race_id, started_at in races.items():
            if race_id in have:
                continue
            if budget_s is not None and time.monotonic() - started > budget_s:
                log.warning("field import stopped at its time budget; run it again to continue")
                break
            if await self._save_field(race_id, started_at):
                stored_count += 1
        built = await self.rebuild_population(force=True)
        log.info("stored the field of %d races; population %d riders", stored_count,
                 built.riders if built else 0)
        return stored_count

    # -- refresh --------------------------------------------------------------

    async def import_history(self, days: int = 0, budget_s: float | None = None) -> int:
        """Store every past race each member has on ZwiftPower, without cards.

        `days` limits how far back (0 is everything). Races inside the card
        window are left to the poll cycle, which cards them. One ZwiftPower
        request per race, at the provider's polite pace, so a long history
        takes a while: `budget_s` stops cleanly before the job's time limit,
        and a re-run skips everything already stored.
        """
        started = time.monotonic()
        now = utcnow()
        members = await asyncio.to_thread(self.store.list_members)
        detections = await asyncio.to_thread(self.provider.poll_members, members)
        by_zwift_id = {member.zwift_id: member for member in members}
        card_cutoff = now - timedelta(hours=self.config.backfill_window_hours)
        since = now - timedelta(days=days) if days > 0 else None
        report = CycleReport()
        failures = {m.zwift_id: 0 for m in members}
        seen = {d.zwift_id for d in detections}
        done = True
        for detection in sorted(detections, key=lambda d: d.started_at or now, reverse=True):
            member = by_zwift_id.get(detection.zwift_id)
            started_at = detection.started_at
            if member is None or started_at is None or started_at >= card_cutoff:
                continue
            if since is not None and started_at < since:
                continue
            if budget_s is not None and time.monotonic() - started > budget_s:
                log.warning("import stopped at its time budget; run it again to continue")
                done = False
                break
            if not await self._import(member, detection, report):
                failures[member.zwift_id] += 1
        if done:
            # Only a member whose profile came back and whose every race landed.
            for zwift_id, failed in failures.items():
                if zwift_id in seen and not failed:
                    await asyncio.to_thread(
                        self.store.set_state, history_key(zwift_id),
                        {"imported": now.isoformat(), "days": days or "all"},
                    )
        await self.rebuild_population()
        log.info("imported %d past results (%d errors)%s", report.imported, report.errors,
                 "" if done else " — not finished")
        return report.imported

    async def refresh(self, days: int) -> int:
        """Re-fetch stored results from the last `days` that predate the power
        curve, HR and weight fields, and fill them in.

        Review state and Discord bookkeeping are kept as stored, and no card is
        touched: this is a data backfill, not a re-check.
        """
        since = utcnow() - timedelta(days=days)
        stale = [
            stored
            for stored in await asyncio.to_thread(self.store.all_results)
            if stored.result.peak_5s is None
            and stored.result.started_at
            and stored.result.started_at >= since
        ]
        refreshed = 0
        for stored in stale:
            try:
                fresh = await asyncio.to_thread(
                    self.provider.fetch_result, stored.race_id, stored.member
                )
            except Exception:
                log.exception("refresh failed for race %s", stored.race_id)
                continue
            if fresh is None:
                continue
            merged = stored.result.merged_with(fresh)
            merged = replace(merged, status=stored.result.status, is_final=stored.result.is_final)
            await asyncio.to_thread(self.store.save_result, replace(stored, result=merged))
            refreshed += 1
        log.info("refreshed %d of %d stored results", refreshed, len(stale))
        return refreshed

    # -- card assembly --------------------------------------------------------

    async def _render(self, stored: StoredResult) -> Card:
        others = await asyncio.to_thread(self.store.results_for_race, stored.race_id)
        history = await asyncio.to_thread(self.store.all_results)
        field = await asyncio.to_thread(self.store.field_for_race, stored.race_id)
        card = render_card(
            stored, others=others, pbs=new_pbs(stored, history),
            milestones=milestones(stored, history), rivalries=rivalries(stored, others, history),
            field=field_notes(stored.result, field),
            segments=await asyncio.to_thread(segment_lines, self.store, stored),
        )
        card.image_url = image_url(
            # The re-check count makes every edit a new image URL: Discord
            # never fetches a URL again once it failed to load it.
            self.config, "result", version(card.as_text(), card.summary, stored.recheck_count),
            race=stored.race_id, rider=stored.result.zwift_id,
        )
        return card

    # -- group cards ----------------------------------------------------------

    async def _group_cards(self, report: CycleReport) -> None:
        """One extra card per race that two or more members rode.

        Posted when the second member's result lands, and patched whenever any
        member's card in that race changes — same rule as the member cards:
        never a second group card for one race.
        """
        for race_id in sorted(report.touched):
            try:
                results = await asyncio.to_thread(self.store.results_for_race, race_id)
                if len(results) < 2:
                    continue
                card = render_group_card(results)
                card.image_url = image_url(
                    self.config, "group", version(card.as_text()), race=race_id
                )
                key = group_key(race_id)
                state = await asyncio.to_thread(self.store.get_state, key)
                if state.get("message_id"):
                    await self.publisher.edit_card(int(state["message_id"]), card)
                else:
                    message_id = await self.publisher.post_card(card)
                    if message_id is not None:
                        await asyncio.to_thread(
                            self.store.set_state, key, {"message_id": message_id}
                        )
                report.group_cards += 1
            except Exception:
                report.errors += 1
                log.exception("group card failed for race %s", race_id)

    # -- weekly digest --------------------------------------------------------

    async def _digest(self, members: list[Member]) -> None:
        """Post last week's recap, once, on the first cycle it is due."""
        now = utcnow()
        day, hour = self.config.digest_weekday, self.config.digest_hour
        if day < 0 or now.weekday() != day or now.hour < hour:
            return
        week = f"{now:%G-W%V}"
        try:
            state = await asyncio.to_thread(self.store.get_state, DIGEST_KEY)
            if state.get("week") == week:
                return
            history = await asyncio.to_thread(self.store.all_results)
            card = build_digest(members, history, now)
            if card is not None:
                card.image_url = image_url(
                    self.config, "digest", version(card.as_text()),
                    end=week_end(now).date().isoformat(),
                )
                await self.publisher.post_card(card)
            await asyncio.to_thread(self.store.set_state, DIGEST_KEY, {"week": week})
        except Exception:
            # Not a ZwiftPower failure, so not the watchdog's business; the next
            # cycle simply tries again.
            log.exception("weekly digest failed")

    # -- monthly awards -------------------------------------------------------

    async def _monthly(self, members: list[Member]) -> None:
        """Post last month's awards, once, on the first cycle of the 1st that is due."""
        now = utcnow()
        if not self.config.monthly_awards or now.day != 1 or now.hour < self.config.digest_hour:
            return
        start = previous_month(now)
        month = f"{start:%Y-%m}"
        try:
            state = await asyncio.to_thread(self.store.get_state, MONTHLY_KEY)
            if state.get("month") == month:
                return
            history = await asyncio.to_thread(self.store.all_results)
            data = monthly_data(members, history, start)
            if data is not None:
                card = Card(
                    title=f"🏆 {start:%B} awards",
                    subtitle=f"{start:%B %Y}",
                    lines=monthly_text(data),
                    footer="ZRacing Reports · monthly",
                    colour=0xF2C14E,
                    summary=f"{data.races} races · {len(data.awards)} awards",
                )
                card.image_url = image_url(self.config, "monthly", version(card.as_text()),
                                           month=start.date().isoformat())
                await self.publisher.post_card(card)
            await asyncio.to_thread(self.store.set_state, MONTHLY_KEY, {"month": month})
        except Exception:
            log.exception("monthly awards failed")

    # -- sign-ups -------------------------------------------------------------

    async def _follow(self, members: list[Member]) -> None:
        """Have the bot's Zwift account follow every member, which is what makes
        their sign-ups show on ZwiftPower's event list. Once per new member;
        a failure is retried a day later."""
        if not self.config.zwift_follow or self.follower is None:
            return
        state: dict = {}
        try:
            state = await asyncio.to_thread(self.store.get_state, FOLLOW_KEY)
            done = set(state.get("done") or [])
            missing = [m.zwift_id for m in members if m.zwift_id not in done]
            tried = state.get("tried")
            if not missing or (tried and utcnow() - datetime.fromisoformat(tried)
                               < FOLLOW_RETRY):
                return
            statuses = await asyncio.to_thread(self.follower, missing)
            done |= {zwift_id for zwift_id, status in statuses.items() if status}
            failed = [z for z in missing if z not in done]
            await asyncio.to_thread(self.store.set_state, FOLLOW_KEY, {
                "done": sorted(done), "tried": utcnow().isoformat() if failed else None,
                "pending": sorted(z for z, s in statuses.items() if s == "REQUESTS_TO_FOLLOW"),
            })
        except Exception:
            log.exception("following members on Zwift failed")
            try:
                await asyncio.to_thread(self.store.set_state, FOLLOW_KEY,
                                        {**state, "tried": utcnow().isoformat()})
            except Exception:
                log.exception("could not record the failed follow")

    async def _signups(self, members: list[Member]) -> None:
        """Nudge and preview the races members signed up for (signups.py)."""
        fetch = getattr(self.provider, "fetch_upcoming", None)
        if self.config.preview_hours <= 0 or not callable(fetch):
            return
        try:
            now = utcnow()
            window = timedelta(hours=self.config.preview_hours)
            events = await asyncio.to_thread(fetch)
            state = await asyncio.to_thread(self.store.get_state, SIGNUPS_KEY)
            known = {event_id: entry for event_id, entry in (state.get("events") or {}).items()
                     if datetime.fromisoformat(entry["start"]) > now - SIGNUPS_KEPT}
            keys = series(await asyncio.to_thread(self.store.all_results), now)
            refused = {event_id: at for event_id, at in (state.get("refused") or {}).items()
                       if now - datetime.fromisoformat(at) < SIGNUPS_RETRY}
            open_events = [e for e in events if e.event_id not in refused]
            for event in candidates(open_events, keys, known, now, window + timedelta(hours=1)):
                entry = known.get(event.event_id)
                signups = await asyncio.to_thread(self.provider.fetch_signups, event.event_id)
                if signups is None:
                    refused[event.event_id] = now.isoformat()
                    continue
                found = riders(signups, members)
                ids = sorted(r.member.zwift_id for r in found)
                entry = entry or {"start": event.start.isoformat(), "riders": [],
                                  "nudge": None, "preview": None}
                changed = ids != entry["riders"]
                entry["riders"] = ids
                # What /upcoming lists, without asking ZwiftPower again.
                entry |= {"title": event.title, "route": event.route,
                          "cats": {str(r.member.zwift_id): r.signup.category for r in found},
                          **field_state(found, signups)}
                if found or entry["nudge"] or entry["preview"]:
                    known[event.event_id] = entry
                if not found:
                    continue
                if event.start - now <= window:
                    if entry["preview"] is None or changed:
                        segments = await asyncio.to_thread(route_segments, event.route,
                                                           self.store, members)
                        card = preview_card(event, found, signups, segments)
                        card.image_url = image_url(
                            self.config, "preview", version(card.as_text(), entry["field"]),
                            event=event.event_id)
                        # The image is drawn from the stored state: store it before
                        # anyone asks for it.
                        await asyncio.to_thread(self.store.set_state, SIGNUPS_KEY,
                                                {"events": known, "refused": refused})
                        entry["preview"] = await self._post_or_edit(entry["preview"], card)
                elif entry["nudge"] is None or changed:
                    entry["nudge"] = await self._post_or_edit(entry["nudge"],
                                                              nudge_card(event, found))
            await asyncio.to_thread(self.store.set_state, SIGNUPS_KEY,
                                    {"events": known, "refused": refused})
        except Exception:
            log.exception("sign-up posts failed")

    async def _post_or_edit(self, message_id: int | None, card: Card) -> int | None:
        if message_id is None:
            return await self.publisher.post_card(card)
        await self.publisher.edit_card(message_id, card)
        return message_id

    # -- heartbeat ------------------------------------------------------------

    async def _heartbeat(self, report: CycleReport) -> None:
        try:
            await asyncio.to_thread(self.store.set_state, HEARTBEAT_KEY, {
                "at": utcnow().isoformat(), "detections": report.detections,
                "posted": report.posted, "edited": report.edited,
                "imported": report.imported, "errors": report.errors,
            })
        except Exception:
            log.exception("heartbeat failed")

    # -- watchdog -------------------------------------------------------------

    async def _watchdog(self, report: CycleReport, members: list[Member]) -> None:
        """Two dead cycles in a row is a broken bot, not a quiet Tuesday.

        "Nothing to do" is normal. "Nothing came back for anybody, twice" is the
        shape a ZwiftPower login change takes, and it looks exactly like a quiet
        week until someone asks why their race never appeared.
        """
        state = await asyncio.to_thread(self.store.get_state, WATCHDOG_KEY)
        dead_cycles = int(state.get("dead_cycles", 0))
        alerted = bool(state.get("alerted", False))

        healthy = getattr(self.provider, "healthy", True)
        if report.errors == 0 and healthy:
            if alerted:
                await self.publisher.alert("Poller recovered — results are flowing again.")
            if dead_cycles or alerted:
                await asyncio.to_thread(self.store.set_state, WATCHDOG_KEY, {})
            return

        dead_cycles += 1
        if dead_cycles >= 2 and not alerted:
            alerted = True
            await self.publisher.alert(
                f"Poller has failed for {dead_cycles} cycles running "
                f"({len(members)} members, {report.errors} errors this cycle). "
                f"ZwiftPower login or layout has probably changed — check the "
                f"poll workflow's log."
            )
        await asyncio.to_thread(
            self.store.set_state,
            WATCHDOG_KEY,
            {"dead_cycles": dead_cycles, "alerted": alerted},
        )


def _detection_of(result: RaceResult) -> RaceDetection:
    """A stored result's race, as detection would have seen it."""
    return RaceDetection(
        race_id=result.race_id, zwift_id=result.zwift_id, event_title=result.event_title,
        started_at=result.started_at, category=result.category, route=result.route,
        distance_km=result.distance_km, race_type=result.race_type,
    )


def _with_detection_metadata(result: RaceResult, detection: RaceDetection) -> RaceResult:
    """The per-race payload has no event name, date or route; the profile row does."""
    return replace(
        result,
        event_title=result.event_title or detection.event_title,
        started_at=result.started_at or detection.started_at,
        category=result.category or detection.category,
        route=result.route or detection.route,
        distance_km=result.distance_km or detection.distance_km,
        race_type=result.race_type if result.race_type is not None else detection.race_type,
    )


def _default_follower(config: Config) -> Callable[[list[int]], dict[int, str]] | None:
    """Follows riders from the account the bot logs in to ZwiftPower with:
    ZwiftPower's logins are Zwift's."""
    if not (config.zwift_follow and config.zwiftpower_username and config.zwiftpower_password):
        return None
    from zracing.providers.zwift import follow_all

    def follow(zwift_ids: list[int]) -> dict[int, str]:
        return follow_all(config.zwiftpower_username, config.zwiftpower_password, zwift_ids)

    return follow
