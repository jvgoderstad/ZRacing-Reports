"""The weekly recap: who raced, who won, who set a PB.

Built entirely from stored results — no ZwiftPower requests — and posted by the
first poll cycle on DIGEST_WEEKDAY at or after DIGEST_HOUR (UTC). The week
covered is the seven days up to midnight that morning.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from zracing import labels
from zracing.bot.cards import Card, DigestRow, render_digest
from zracing.models import Member, StoredResult
from zracing.ratings.records import counts, new_pbs, position


@dataclass(slots=True)
class Digest:
    start: datetime
    end: datetime
    """Midnight the morning it posts; the week covered ends just before."""
    rows: list[DigestRow]
    wins: list[str]
    podiums: list[str]
    pbs: list[str]
    group_races: int
    mixed: bool = False
    """The week's races came from more than one category."""

    @property
    def last_day(self) -> datetime:
        return self.end - timedelta(days=1)


def week_end(now: datetime) -> datetime:
    """Midnight this morning: the end of the week a recap posted now covers."""
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def build_digest(
    members: list[Member], history: list[StoredResult], now: datetime
) -> Card | None:
    """The recap card, or None for a week with no races at all."""
    digest = digest_data(members, history, week_end(now))
    if digest is None:
        return None
    return render_digest(
        digest.start,
        digest.last_day,
        digest.rows,
        wins=digest.wins,
        podiums=digest.podiums,
        pbs=digest.pbs,
        group_races=digest.group_races,
        mixed=digest.mixed,
    )


def digest_data(
    members: list[Member], history: list[StoredResult], end: datetime
) -> Digest | None:
    """The week up to `end`, or None when nobody raced."""
    start = end - timedelta(days=7)
    linked = {member.zwift_id: member for member in members}
    week = [
        stored
        for stored in history
        if stored.result.zwift_id in linked
        and stored.result.started_at
        and start <= stored.result.started_at < end
        and counts(stored.result)
    ]
    if not week:
        return None

    mixed = labels.mixed(s.result for s in week)
    rows: list[DigestRow] = []
    for member in members:
        mine = [s.result for s in week if s.result.zwift_id == member.zwift_id]
        if mine:
            placed = [(p, r) for r in mine if (p := position(r))]
            best = min(placed, key=lambda pr: pr[0], default=None)
            rows.append(
                DigestRow(
                    name=member.display_name,
                    races=len(mine),
                    points=sum(r.zp_points or 0 for r in mine),
                    best=best[0] if best else None,
                    category=best[1].category if best else "",
                )
            )

    wins, podiums, pbs = [], [], []
    for stored in sorted(week, key=lambda s: s.result.started_at):
        name, title = stored.member.display_name, stored.result.event_title or "a race"
        place = position(stored.result)
        cat = f" (Cat {stored.result.category})" if mixed and stored.result.category else ""
        if place == 1:
            wins.append(f"{name}{cat} — {title}")
        elif place in (2, 3):
            podiums.append(f"{name} P{place}{cat} — {title}")
        pbs.extend(f"{name} {pb}" for pb in new_pbs(stored, history))

    riders_per_race: dict[str, set[int]] = {}
    for stored in week:
        riders_per_race.setdefault(stored.race_id, set()).add(stored.result.zwift_id)
    group_races = sum(len(riders) > 1 for riders in riders_per_race.values())

    return Digest(start, end, rows, wins, podiums, pbs, group_races, mixed)
