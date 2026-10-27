"""Races the members signed up for: a "who's in?" nudge and a preview.

ZwiftPower lists the next few days' events, some 500 races, too many to read
every sign-up list. The bot reads the lists of the races in a series the
members have raced lately (ZRL, a league, a weekly race: the same title with
other numbers in it), plus any ZwiftPower marks as having riders the bot's
account follows signed up. The members found in them get

  * a nudge as soon as their sign-up is seen, so others can join in, and
  * a preview `preview_hours` before the start: the route, the group's best
    times on its KOMs and sprints, and how each member stacks up in their
    category on ZwiftPower's own 20-minute figures for everyone signed up.

A race first seen inside the preview window gets the preview only. Both are
edited, never posted twice, as members join or drop out. A one-off race, in no
series a member has raced, goes unseen.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median

from zracing.bot.cards import Card
from zracing.models import Member, Signup, StoredResult, Upcoming
from zracing.ratings.records import is_race
from zracing.ratings.segments import EPOCH, KOM, SPRINT, board, clock
from zracing.storage.base import Store

STATE_KEY = "signups"
TOP = 10
MAX_SEGMENTS = 4
ROUTE_RACES = 3
"""How many past events on the same route the preview reads segments from."""


SERIES_DAYS = 60
"""A series counts while a member raced in it this recently."""
MAX_CANDIDATES = 15
"""Sign-up lists read per poll."""
RARE = 6
"""A series with at most this many races in the list (ZRL, a league, a weekly
race) is read days ahead; one that runs every hour only near its start."""


def series_key(title: str) -> str:
    """A race's title without its numbers and punctuation: "ZRL 26/27 ... Race 4"
    and "... Race 5" are one series."""
    return " ".join(re.sub(r"[^a-z]+", " ", html.unescape(title).lower()).split())


def series(history: Iterable[StoredResult], now: datetime) -> set[str]:
    """The series the members raced in lately."""
    since = now - timedelta(days=SERIES_DAYS)
    return {series_key(s.result.event_title) for s in history
            if is_race(s.result) and s.result.started_at and s.result.started_at >= since
            and s.result.event_title}


def candidates(events: Iterable[Upcoming], keys: set[str], known: Iterable[str],
               now: datetime, soon: timedelta) -> list[Upcoming]:
    """The upcoming races whose sign-up lists are worth reading this poll:
    those already posted about, those ZwiftPower marks as followed, every race
    of a rare series, and a frequent series' races starting within `soon`."""
    known = set(known)
    races = [e for e in events if e.is_race and e.start > now]
    count = Counter(series_key(e.title) for e in races)

    def rank(e: Upcoming) -> int | None:
        key = series_key(e.title)
        if e.event_id in known:
            return 0
        if e.friends:
            return 1
        if key in keys and count[key] <= RARE:
            return 2
        if key in keys and e.start - now <= soon:
            return 3
        return None

    ranked = [(r, e) for e in races if (r := rank(e)) is not None]
    return [e for _, e in sorted(ranked, key=lambda re_: (re_[0], re_[1].start))][
        :MAX_CANDIDATES]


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
    return (f"{head} · #{rank} of {len(figures)} on 90-day 20-min W/kg ({mine:.1f}) · "
            f"median {median(figures):.1f} · top {len(top)} {sum(top) / len(top):.1f}")


@dataclass(frozen=True, slots=True)
class SegmentBest:
    kind: str
    name: str
    seconds: float
    holder: str


def route_segments(route: str | None, store: Store,
                   members: Sequence[Member]) -> list[SegmentBest]:
    """The group's best on each KOM and sprint of a route, from the latest
    events on it the members rode."""
    if not route:
        return []
    seen: list[str] = []
    for stored in sorted(store.all_results(), key=lambda s: s.result.started_at or EPOCH,
                         reverse=True):
        if stored.result.route == route and stored.race_id not in seen:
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
    found = []
    for sid in ids[:MAX_SEGMENTS]:
        if rows := board(sid, efforts, members):
            found.append(SegmentBest(segments[sid].kind, segments[sid].name,
                                     rows[0].effort.seconds, rows[0].member.display_name))
    return found


def segment_text(best: SegmentBest) -> str:
    icon = "⛰" if best.kind == KOM else "⚡"
    return f"{icon} {best.name}: group best {clock(best.seconds)} by {best.holder}"


def field_state(found: Sequence[Rider], signups: Sequence[Signup]) -> dict:
    """What the preview image is drawn from, kept with the race's sign-up state:
    each members' category's 20-minute figures, best first, and its size."""
    cats = {r.signup.category for r in found}
    return {
        "field": {cat: sorted((s.wkg_20m for s in signups if s.category == cat and s.wkg_20m),
                              reverse=True) for cat in cats},
        "sizes": {cat: sum(1 for s in signups if s.category == cat) for cat in cats},
        "wkg": {str(r.member.zwift_id): r.signup.wkg_20m for r in found},
    }


@dataclass(frozen=True, slots=True)
class Group:
    category: str
    riders: int
    """Everyone signed up in the category."""
    field: list[float]
    """The 20-minute figures of those with one, best first."""
    members: list[tuple[str, float | None]]


@dataclass(frozen=True, slots=True)
class Preview:
    event_id: str
    title: str
    start: datetime
    route: str | None
    groups: list[Group]
    segments: list[SegmentBest]


def load_preview(event_id: str, store: Store) -> Preview | None:
    """A race's preview, from what the poll stored about its sign-ups."""
    entry = (store.get_state(STATE_KEY).get("events") or {}).get(event_id)
    if not entry or not entry.get("riders") or "field" not in entry:
        return None
    members = store.list_members()
    names = {str(m.zwift_id): m.display_name for m in members}
    cats = entry.get("cats") or {}
    groups = []
    for cat in sorted(entry["field"], key=lambda c: c or "~"):
        mine = sorted(((names.get(str(z), str(z)), entry["wkg"].get(str(z)))
                       for z in entry["riders"] if cats.get(str(z), "") == cat),
                      key=lambda m: -(m[1] or 0))
        groups.append(Group(cat, entry["sizes"].get(cat, 0), entry["field"][cat], mine))
    return Preview(event_id, entry.get("title") or f"Event {event_id}",
                   datetime.fromisoformat(entry["start"]), entry.get("route"), groups,
                   route_segments(entry.get("route"), store, members))


def preview_card(event: Upcoming, found: Sequence[Rider], signups: Sequence[Signup],
                 segments: Sequence[SegmentBest] = ()) -> Card:
    """The preview as text; the poll adds the image. The time stays text either
    way: Discord shows it in each reader's own time zone, an image cannot."""
    lines = []
    if (place := where(event)) is not None:
        lines += [place, ""]
    lines += [field_line(rider, signups) for rider in found]
    if segments:
        lines += ["", *map(segment_text, segments)]
    riding = f"🚴 {len(found)} of us riding: {_names(found)}"
    return Card(title=f"🔜 {event.title}"[:250], subtitle=when(event), lines=lines,
                footer="ZRacing Reports · preview · ZwiftPower's 90-day best 20-min W/kg",
                colour=0xF97316, url=zwift_url(event.event_id),
                summary=f"{when(event)}\n{riding}")
