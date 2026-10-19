"""The monthly awards: posted on the 1st for the month before.

Built from stored results, like the weekly recap, by the first poll cycle on
the 1st at or after DIGEST_HOUR (UTC). Five awards, each skipped in a month
that has nothing to give it to:

    Most races       who raced most
    Best finish      the best placing of the month
    Biggest gain     average race W/kg against the 60 days before the month
    Biggest PB       the largest step up on the power curve, in percent
    Rivalry          the pair who raced each other most, and the score
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from zracing import labels
from zracing.models import Member, RaceResult, StoredResult
from zracing.ratings.records import CURVE, counts, earlier, position, power_counts, race_wkg

GAIN_BASELINE_DAYS = 60


@dataclass(slots=True)
class Award:
    title: str
    winner: str
    detail: str


@dataclass(slots=True)
class Monthly:
    start: datetime
    """Midnight on the 1st of the month covered."""
    races: int
    riders: int
    group_races: int
    awards: list[Award] = field(default_factory=list)


def month_start(when: datetime) -> datetime:
    return when.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def previous_month(now: datetime) -> datetime:
    """Midnight on the 1st of last month."""
    return month_start(month_start(now) - timedelta(days=1))


def _next_month(start: datetime) -> datetime:
    return month_start(start + timedelta(days=32))


def monthly_data(members: Iterable[Member], history: Iterable[StoredResult],
                 start: datetime) -> Monthly | None:
    """The awards for the month starting at `start`, or None when nobody raced."""
    end = _next_month(start)
    history = list(history)
    linked = {m.zwift_id: m for m in members}
    month = [s for s in history
             if s.result.zwift_id in linked and s.result.started_at
             and start <= s.result.started_at < end and counts(s.result)]
    if not month:
        return None

    by_rider: dict[int, list[StoredResult]] = {}
    for stored in month:
        by_rider.setdefault(stored.result.zwift_id, []).append(stored)
    riders_per_race: dict[str, set[int]] = {}
    for stored in month:
        riders_per_race.setdefault(stored.race_id, set()).add(stored.result.zwift_id)

    data = Monthly(start, len(riders_per_race), len(by_rider),
                   sum(len(r) > 1 for r in riders_per_race.values()))
    name = {zid: m.display_name for zid, m in linked.items()}

    # Most races
    most = max(by_rider.items(), key=lambda item: (len(item[1]), -item[0]))
    data.awards.append(Award("Most races", name[most[0]], f"{len(most[1])} races"))

    # Best finish
    placed = [(p, s) for s in month if (p := position(s.result))]
    if placed:
        place, stored = min(placed, key=lambda item: (item[0], item[1].result.started_at))
        title = stored.result.event_title or f"race {stored.race_id}"
        shown = labels.place(place, stored.result.category,
                             labels.mixed(s.result for s in month), sep=" Cat ")
        data.awards.append(Award("Best finish", name[stored.result.zwift_id],
                                 f"{shown} · {title}"))

    # Biggest W/kg gain
    gains = []
    for zid, stored in by_rider.items():
        now_wkg = [w for s in stored if (w := race_wkg(s.result))]
        before = [w for s in history
                  if s.result.zwift_id == zid and s.result.started_at and counts(s.result)
                  and start - timedelta(days=GAIN_BASELINE_DAYS) <= s.result.started_at < start
                  and (w := race_wkg(s.result))]
        if len(now_wkg) >= 2 and len(before) >= 2:
            gain = sum(now_wkg) / len(now_wkg) - sum(before) / len(before)
            if gain > 0:
                gains.append((gain, zid))
    if gains:
        gain, zid = max(gains)
        data.awards.append(Award("Biggest W/kg gain", name[zid],
                                 f"+{gain:.2f} W/kg on the 60 days before"))

    # Biggest PB
    pbs = []
    for stored in month:
        if not power_counts(stored.result):
            continue
        prior = [r for r in earlier(stored, history) if power_counts(r)]
        for field_name, label, _ in CURVE:
            value = getattr(stored.result, field_name)
            previous = [v for r in prior if (v := getattr(r, field_name))]
            if value and previous and value > max(previous):
                pct = 100 * (value / max(previous) - 1)
                pbs.append((pct, stored, label, value, max(previous)))
    if pbs:
        pct, stored, label, value, was = max(pbs, key=lambda item: item[0])
        data.awards.append(Award("Biggest PB", name[stored.result.zwift_id],
                                 f"{label} {value} W, +{pct:.0f}% (was {was} W)"))

    # Rivalry of the month
    pairs: dict[tuple[int, int], list[int]] = {}
    results_by_race: dict[str, dict[int, RaceResult]] = {}
    for stored in month:
        results_by_race.setdefault(stored.race_id, {})[stored.result.zwift_id] = stored.result
    for riders in results_by_race.values():
        ids = sorted(riders)
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                pa = riders[a].position_overall or riders[a].position_cat
                pb = riders[b].position_overall or riders[b].position_cat
                if pa and pb and pa != pb:
                    pairs.setdefault((a, b), []).append(1 if pa < pb else 0)
    if pairs:
        (a, b), wins = max(pairs.items(), key=lambda item: (len(item[1]), item[0]))
        if len(wins) >= 2:
            score_a, score_b = sum(wins), len(wins) - sum(wins)
            data.awards.append(Award("Rivalry of the month", f"{name[a]} vs {name[b]}",
                                     f"{score_a}–{score_b} over {len(wins)} races"))
    return data


def monthly_text(data: Monthly) -> list[str]:
    """The card lines, for the text fallback and the image's version hash."""
    lines = [f"    {data.races} races by {data.riders} riders"
             + (f" · {data.group_races} raced together" if data.group_races else ""), ""]
    for award in data.awards:
        lines.append(f"    🏆 {award.title}: {award.winner} — {award.detail}")
    return lines
