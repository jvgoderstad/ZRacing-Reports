"""Result revision — the single most important behaviour in this bot.

ZwiftPower results are provisional at first. Category enforcement, missing heart
rate, power anomalies and ZADA reviews all land hours after the finish, and
positions shift as riders above get removed.

    Post the card as soon as the result appears, marked provisional.
    Re-check at +2h, +8h and +24h. Mark final at 24h, or when flags settle.
    On change, PATCH the existing message. Never post a second card.
    On a DQ, edit the card and say so plainly.

A card that quietly updates from P4 to P3 is charming. Three cards for one race
is spam.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from zracing.config import Config, utcnow
from zracing.models import Flag, RaceResult, Status, StoredResult

# Fields a viewer of the card can actually see. A revision that moves nothing
# here is not worth an edit.
CARD_FIELDS = (
    "position_cat",
    "position_overall",
    "field_size_cat",
    "field_size_overall",
    "finish_time_s",
    "gap_to_winner_s",
    "avg_power",
    "wkg",
    "np",
    "peak_20m",
    "peak_5m",
    "peak_1m",
    "peak_5s",
    "peak_15s",
    "peak_30s",
    "peak_2m",
    "avg_hr",
    "max_hr",
    "zp_points",
    "velo_delta",
    "velo_after",
    "velo_rated",
    "flags",
    "status",
    "event_title",
    "route",
    "distance_km",
    "race_type",
    "category",
)


def _anchor(stored: StoredResult) -> datetime | None:
    """When the clock started: the race, or failing that when we first saw it."""
    return stored.result.started_at or stored.posted_at


def next_check_at(stored: StoredResult, config: Config) -> datetime | None:
    """When this result is next due a re-check, or None once it is final."""
    if stored.result.is_final:
        return None
    anchor = _anchor(stored)
    if anchor is None:
        return None
    offsets = config.recheck_offsets
    if stored.recheck_count >= len(offsets):
        return None
    return anchor + offsets[stored.recheck_count]


def is_due(stored: StoredResult, config: Config, now: datetime | None = None) -> bool:
    if stored.recheck_requested:
        return True
    due = next_check_at(stored, config)
    if due is None:
        return False
    return (now or utcnow()) >= due


def should_finalise(
    stored: StoredResult,
    config: Config,
    now: datetime | None = None,
    previous_status: Status | None = None,
) -> bool:
    """Final at 24h, or as soon as a DQ has held through one further check.

    A removal is the one outcome that does not drift back, so once the same DQ
    has come back twice there is nothing left to watch for. One sighting is not
    enough: a rider can be missing from a payload mid-recalculation.
    """
    anchor = _anchor(stored)
    now = now or utcnow()
    if anchor is not None and now - anchor >= config.final_after:
        return True
    return stored.result.status is Status.DQ and previous_status is Status.DQ


def card_changed(before: RaceResult, after: RaceResult) -> bool:
    return any(getattr(before, name) != getattr(after, name) for name in CARD_FIELDS)


def as_disqualified(result: RaceResult) -> RaceResult:
    """A member who was in the field and is not any more has been removed."""
    flags = tuple(dict.fromkeys((*result.flags, Flag.DISQUALIFIED)))
    return replace(result, flags=flags, status=Status.DQ)


def apply_revision(
    stored: StoredResult,
    fresh: RaceResult | None,
    config: Config,
    now: datetime | None = None,
) -> tuple[StoredResult, bool]:
    """Fold a re-check into stored state.

    Returns the updated record and whether the card needs a PATCH. `fresh` of
    None means the member is no longer in the field — a DQ, not a fetch to
    retry, because the provider already retried.
    """
    now = now or utcnow()
    if fresh is None:
        updated_result = as_disqualified(stored.result)
    else:
        updated_result = stored.result.merged_with(fresh)

    candidate = replace(
        stored,
        result=updated_result,
        last_checked_at=now,
        recheck_count=stored.recheck_count + 1,
        recheck_requested=False,
    )
    final = should_finalise(candidate, config, now, previous_status=stored.result.status)
    if final and updated_result.status is Status.PROVISIONAL:
        updated_result = replace(updated_result, status=Status.FINAL)
    updated_result = replace(updated_result, is_final=final)

    candidate = replace(candidate, result=updated_result)
    return candidate, card_changed(stored.result, updated_result)
