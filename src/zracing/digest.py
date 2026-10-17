"""The weekly recap: who raced, who won, who set a PB.

Built entirely from stored results — no ZwiftPower requests — and posted by the
first poll cycle on DIGEST_WEEKDAY at or after DIGEST_HOUR (UTC). The week
covered is the seven days up to midnight that morning.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from zracing.bot.cards import Card, DigestRow, render_digest
from zracing.models import Member, StoredResult
from zracing.ratings.records import counts, new_pbs, position


def build_digest(
    members: list[Member], history: list[StoredResult], now: datetime
) -> Card | None:
    """The recap card, or None for a week with no races at all."""
    end = now.replace(hour=0, minute=0, second=0, microsecond=0)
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

    rows: list[DigestRow] = []
    for member in members:
        mine = [s.result for s in week if s.result.zwift_id == member.zwift_id]
        if mine:
            places = [p for r in mine if (p := position(r))]
            rows.append(
                DigestRow(
                    name=member.display_name,
                    races=len(mine),
                    points=sum(r.zp_points or 0 for r in mine),
                    best=min(places, default=None),
                )
            )

    wins, podiums, pbs = [], [], []
    for stored in sorted(week, key=lambda s: s.result.started_at):
        name, title = stored.member.display_name, stored.result.event_title or "a race"
        place = position(stored.result)
        if place == 1:
            wins.append(f"{name} — {title}")
        elif place in (2, 3):
            podiums.append(f"{name} P{place} — {title}")
        pbs.extend(f"{name} {pb}" for pb in new_pbs(stored, history))

    riders_per_race: dict[str, set[int]] = {}
    for stored in week:
        riders_per_race.setdefault(stored.race_id, set()).add(stored.result.zwift_id)
    group_races = sum(len(riders) > 1 for riders in riders_per_race.values())

    return render_digest(
        start,
        end - timedelta(days=1),
        rows,
        wins=wins,
        podiums=podiums,
        pbs=pbs,
        group_races=group_races,
    )
