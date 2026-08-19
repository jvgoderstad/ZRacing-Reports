"""Clean — the Safety Rating analogue.

Ours, works from day one, and nothing else provides it. Starts at 5.00, rises
slowly for finishes with no ZwiftPower flags, drops sharply for DQs and power
anomalies. A disciplined rider can outrank a stronger sloppy one, which is the
tension that makes SR interesting.

Clean is always recomputed from history rather than nudged in place. Results
are revised for a day after the finish — a rider who gains 0.08 at 20:05 and is
disqualified at 23:00 must end up where a DQ leaves them, not 0.08 above it.
"""

from __future__ import annotations

from collections.abc import Iterable

from zracing.config import Config
from zracing.models import Flag, RaceResult, Status


def clean_delta(result: RaceResult, config: Config) -> float:
    """What one result is worth.

    Missing heart rate is the brief's open question. Default is to show it on
    the card and not score it: a dead strap is not a moral failing. Set
    CLEAN_EXEMPT_MISSING_HR=false to score it like any other flag.
    """
    flags = set(result.flags)

    if config.clean_exempt_missing_hr:
        flags.discard(Flag.NO_HR)

    if Flag.DISQUALIFIED in flags or result.status is Status.DQ:
        return -config.clean_penalty_dq
    if flags & {Flag.POWER_ANOMALY, Flag.UPGRADE}:
        return -config.clean_penalty_flagged
    if flags:
        # Everything left is a soft marker (unranked, or a scored missing HR).
        return -config.clean_penalty_flagged / 2
    return config.clean_gain


def clean_from_history(results: Iterable[RaceResult], config: Config) -> float:
    """Replay every result in order and return the current Clean."""
    clean = config.clean_start
    for result in sorted(results, key=_ordering):
        clean = min(config.clean_max, max(config.clean_min, clean + clean_delta(result, config)))
    return round(clean, 2)


def _ordering(result: RaceResult) -> float:
    return result.started_at.timestamp() if result.started_at else 0.0
