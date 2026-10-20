"""KOM and sprint boards: the members' fastest times on Zwift's segments.

ZwiftPower times every rider on every segment of an event, races and group
rides alike (its sprint results), and names the segments in its primes. The
poller keeps the members' times; the boards are all-time, ranked on time, the
way a segment leaderboard is. Group rides count here even though they count
for nothing else: a KOM is a KOM.

A segment is a KOM or a sprint by its name when the name says so, else by
the zwift-data package's type for it (climb, sprint, or a plain segment such as
a lap; MIT, data/LICENSE-zwift-data.txt), matched on the name without accents,
punctuation or direction, else by how long it takes: under a minute is a sprint.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from statistics import median

from zracing.models import Member, Segment, SegmentEffort, StoredResult
from zracing.storage.base import Store

KOM, SPRINT = "KOM", "Sprint"
SPRINT_MAX_S = 60
MAX_NOTES = 3
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


TABLE = Path(__file__).resolve().parent.parent / "data" / "segments.json"
TYPES = {"climb": KOM, "sprint": SPRINT, "segment": ""}
_NOISE = re.compile(r"\b(rev|reverse|forward|fwd|short|kom|qom|sprint|the)\b")


def _key(name: str) -> str:
    """A name without accents, punctuation, direction or kind: what ZwiftPower
    and zwift-data agree on."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    plain = re.sub(r"[^a-z0-9 ]+", " ", plain)
    return " ".join(_NOISE.sub(" ", plain).split())


@lru_cache(maxsize=1)
def _known() -> dict[str, str]:
    """zwift-data's kind by name key; a key two kinds share is no answer."""
    found: dict[str, set[str]] = {}
    for name, kind in json.loads(TABLE.read_text()):
        found.setdefault(_key(name), set()).add(TYPES.get(kind, ""))
    return {k: kinds.pop() for k, kinds in found.items() if len(kinds) == 1 and k}


def kind_for(name: str, seconds: Iterable[float] = ()) -> str:
    """KOM, Sprint or "" (a lap or plain segment): from the name when it says,
    else from zwift-data, else from the times."""
    lowered = name.lower()
    if "sprint" in lowered:
        return SPRINT
    if any(word in lowered for word in ("kom", "qom", "climb")):
        return KOM
    if re.search(r"\blap\b", lowered):
        return ""
    if (key := _key(name)) in _known():
        return _known()[key]
    times = list(seconds)
    if not times:
        return ""
    return SPRINT if median(times) < SPRINT_MAX_S else KOM


def label(segment: Segment | None, segment_id: int) -> str:
    return segment.name if segment else f"Segment {segment_id}"


def clock(seconds: float) -> str:
    """"34.6s" for a sprint, "4:15.2" once past a minute."""
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, rest = divmod(seconds, 60)
    return f"{int(minutes)}:{rest:04.1f}"


@dataclass(frozen=True, slots=True)
class Row:
    member: Member
    effort: SegmentEffort


def board(segment_id: int, efforts: Iterable[SegmentEffort], members: Sequence[Member],
          until: datetime | None = None) -> list[Row]:
    """Each member's best on one segment, fastest first; only efforts up to
    `until` when given (a race card's view at the time of its race)."""
    by_id = {m.zwift_id: m for m in members}
    best: dict[int, SegmentEffort] = {}
    for e in efforts:
        if e.segment_id != segment_id or e.zwift_id not in by_id:
            continue
        if until is not None and (e.started_at or EPOCH) > until:
            continue
        if e.zwift_id not in best or e.seconds < best[e.zwift_id].seconds:
            best[e.zwift_id] = e
    return [Row(by_id[z], e) for z, e in sorted(best.items(), key=lambda kv: kv[1].seconds)]


def segments_ridden(efforts: Iterable[SegmentEffort], segments: dict[int, Segment]
                    ) -> list[tuple[Segment, int]]:
    """Every segment with a member's time, with how many members have one,
    most-ridden first."""
    riders: dict[int, set[int]] = {}
    for e in efforts:
        riders.setdefault(e.segment_id, set()).add(e.zwift_id)
    found = [(segments.get(sid) or Segment(sid, f"Segment {sid}"), len(z))
             for sid, z in riders.items()]
    return sorted(found, key=lambda item: (-item[1], item[0].name))


def notes(zwift_id: int, race_id: str, started_at: datetime | None,
          efforts: Sequence[SegmentEffort], segments: dict[int, Segment],
          members: Sequence[Member]) -> list[str]:
    """Race card lines for one member's segment times in one event:
    a new group record, a top-three time among the members, or a PB."""
    names = {m.zwift_id: m.display_name for m in members}
    when = started_at or EPOCH
    found: list[tuple[int, str]] = []
    for mine in (e for e in efforts if e.race_id == race_id and e.zwift_id == zwift_id):
        sid = mine.segment_id
        seg = segments.get(sid)
        kind = (seg.kind if seg else "") or ""
        what = {KOM: "group KOM", SPRINT: "group sprint record"}.get(kind, "group record")
        name = label(seg, sid)
        before = [e for e in efforts if e.segment_id == sid and e.race_id != race_id
                  and (e.started_at or EPOCH) < when]
        # Members in the same event rode it at the same moment: a teammate who
        # was faster in this race holds the record, not whoever's card it is.
        rivals = [e for e in efforts if e.segment_id == sid and e.race_id == race_id
                  and e.zwift_id != zwift_id]
        if before:
            record = min(before, key=lambda e: e.seconds)
            if mine.seconds < record.seconds and all(mine.seconds <= e.seconds for e in rivals):
                holder = names.get(record.zwift_id, "someone")
                found.append((0, f"👑 New {what} on {name}: {clock(mine.seconds)} "
                                 f"(was {holder} {clock(record.seconds)})"))
                continue
        rows = board(sid, efforts, members, until=when)
        rank = next((i for i, r in enumerate(rows, 1)
                     if r.member.zwift_id == zwift_id and r.effort.race_id == race_id), None)
        if before and rank in (2, 3):
            nth = {2: "2nd", 3: "3rd"}[rank]
            found.append((1, f"{nth}-fastest of us on {name}: {clock(mine.seconds)}"))
            continue
        own = [e.seconds for e in before if e.zwift_id == zwift_id]
        if own and mine.seconds < min(own):
            found.append((2, f"PB on {name}: {clock(mine.seconds)} "
                             f"(−{min(own) - mine.seconds:.1f}s)"))
    return [text for _, text in sorted(found, key=lambda item: item[0])][:MAX_NOTES]


def segment_lines(store: Store, stored: StoredResult) -> list[str]:
    """`notes` for a stored result, read from the store: this event's times,
    then every time on the same segments, for the records and ranks."""
    mine = [e for e in store.efforts(race_id=stored.race_id)
            if e.zwift_id == stored.result.zwift_id]
    if not mine:
        return []
    efforts = store.efforts(segment_ids=sorted({e.segment_id for e in mine}))
    return notes(stored.result.zwift_id, stored.race_id, stored.result.started_at, efforts,
                 store.segments(), store.list_members())
