"""Races the members signed up for: a "who's in?" nudge and a preview.

ZwiftPower's list of the next few days' events says, for each, how many of the
riders the bot's Zwift account follows have signed up (providers/zwift.py
keeps that account following every member). Only those events' sign-up lists
are read, and the members found in them get

  * a nudge as soon as their sign-up is seen, so others can join in, and
  * a preview `preview_hours` before the start: the route, the group's best
    times on its KOMs and sprints, and how each member stacks up in their
    category on ZwiftPower's own 20-minute figures for everyone signed up.

A race first seen inside the preview window gets the preview only. Both are
edited, never posted twice, as members join or drop out.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from zracing.bot.cards import Card
from zracing.models import Member, Signup, Upcoming
from zracing.ratings.segments import EPOCH, KOM, SPRINT, board, clock
from zracing.storage.base import Store

STATE_KEY = "signups"
TOP = 10
MAX_SEGMENTS = 4
ROUTE_RACES = 3
"""How many past events on the same route the preview reads segments from."""


@dataclass(frozen=True, slots=True)
class Rider:
    member: Member
    signup: Signup


def zwift_url(event_id: str) -> str:
    """The event in Zwift's own event page, where riders can sign up."""
    return f"https://www.zwift.com/events/view/{event_id}"


def riders(signups: Sequence[Signup], members: Sequence[Member]) -> list[Rider]:
    by_id = {m.zwift_id: m for m in members}
    found = [Rider(by_id[s.zwift_id], s) for s in signups if s.zwift_id in by_id]
    return sorted(found, key=lambda r: (r.signup.category or "~", r.member.display_name))


def when(event: Upcoming) -> str:
    """Discord shows these in each reader's own time zone."""
    stamp = int(event.start.timestamp())
    return f"<t:{stamp}:F> · <t:{stamp}:R>"


def where(event: Upcoming) -> str | None:
    if not event.route:
        return None
    laps = f" · {event.laps} laps" if event.laps > 1 else ""
    kind = f"{event.race_type} · " if event.race_type else ""
    return f"📍 {kind}{event.route}{laps}"


def _names(found: Sequence[Rider]) -> str:
    return ", ".join(f"{r.member.display_name}" + (f" ({r.signup.category})"
                                                   if r.signup.category else "")
                     for r in found)


def nudge_card(event: Upcoming, found: Sequence[Rider]) -> Card:
    lines = [f"🚴 Signed up: {_names(found)}"]
    if (place := where(event)) is not None:
        lines.append(place)
    lines.append("Anyone joining? Sign up in the Companion app.")
    return Card(title=f"📣 {event.title}"[:250], subtitle=when(event), lines=lines,
                footer="ZRacing Reports · sign-ups", colour=0x5865F2,
                url=zwift_url(event.event_id))


def field_line(rider: Rider, signups: Sequence[Signup]) -> str:
    """Where one member stands among everyone signed up in their category."""
    cat = rider.signup.category
    pool = [s for s in signups if s.category == cat] if cat else list(signups)
    head = f"**{rider.member.display_name}**" + (f" · Cat {cat}" if cat else "")
    head += f" · {len(pool)} riders"
    figures = sorted((s.wkg_20m for s in pool if s.wkg_20m), reverse=True)
    mine = rider.signup.wkg_20m
    if not figures or not mine:
        return head
    rank = 1 + sum(1 for value in figures if value > mine)
    top = figures[:TOP]
    return (f"{head} · #{rank} of {len(figures)} on 20-min W/kg ({mine:.1f}) · "
            f"median {median(figures):.1f} · top {len(top)} {sum(top) / len(top):.1f}")


def route_segments(event: Upcoming, store: Store, members: Sequence[Member]) -> list[str]:
    """The group's best on each KOM and sprint of the route, from the latest
    events on it the members rode."""
    if not event.route:
        return []
    seen: list[str] = []
    for stored in sorted(store.all_results(), key=lambda s: s.result.started_at or EPOCH,
                         reverse=True):
        if stored.result.route == event.route and stored.race_id not in seen:
            seen.append(stored.race_id)
        if len(seen) == ROUTE_RACES:
            break
    ids = list(dict.fromkeys(e.segment_id for race_id in seen
                             for e in store.efforts(race_id=race_id)))
    if not ids:
        return []
    segments = store.segments()
    ids = [sid for sid in ids if (seg := segments.get(sid)) and seg.kind in (KOM, SPRINT)]
    efforts = store.efforts(segment_ids=ids[:MAX_SEGMENTS]) if ids else []
    lines = []
    for sid in ids[:MAX_SEGMENTS]:
        if rows := board(sid, efforts, members):
            seg, best = segments[sid], rows[0]
            icon = "⛰" if seg.kind == KOM else "⚡"
            lines.append(f"{icon} {seg.name}: group best {clock(best.effort.seconds)} "
                         f"by {best.member.display_name}")
    return lines


def preview_card(event: Upcoming, found: Sequence[Rider], signups: Sequence[Signup],
                 segment_lines: Sequence[str] = ()) -> Card:
    lines = []
    if (place := where(event)) is not None:
        lines += [place, ""]
    lines += [field_line(rider, signups) for rider in found]
    if segment_lines:
        lines += ["", *segment_lines]
    return Card(title=f"🔜 {event.title}"[:250], subtitle=when(event), lines=lines,
                footer="ZRacing Reports · preview · ZwiftPower's 20-min figures",
                colour=0xF97316, url=zwift_url(event.event_id))
