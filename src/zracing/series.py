"""Race series, read off the event name.

ZwiftPower has no notion of a series: a result carries an event name and that
is all. So a series is whatever is left of the name once the parts that change
from race to race are cut away — the round number, the division or category,
the start time:

    NCF eCUP 26/27 - Sesong 1 - Runde 1 - Sc - H     -> NCF eCUP 26/27 - Sesong 1
    Zwift Racing League 26/27: Fast & Fresh : Open…  -> Zwift Racing League 26/27: Fast & Fresh
    Tour de Zwift Stage 3: Watopia                   -> Tour de Zwift
    Stage 2 - Makuri Madness - Urumaze               -> Makuri Madness
    Stage 1 - Race - Tour of Watopia 2026            -> Tour of Watopia 2026
    PACK 1.5 Weekly Wind Down                        -> PACK 1.5 Weekly Wind Down

A name with nothing to cut is its own series, which is right for a recurring
weekly race. The rules are heuristics and will sometimes split or merge two
series; every rule is one line here, with a test beside it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from zracing.models import StoredResult

_SEP = r"(?:\s*[-:|–—,/]\s*|\s+)"

# The race-to-race counter, and everything after it: "Round 3", "Runde 1",
# "Stage 2", "Race #4", "Week 6", "R5", "#12".
_ROUND = re.compile(
    _SEP
    + r"(?:round|runde|rnd|rd|stage|etappe|etapa|race|leg|week|uke|wk|heat|day|dag)"
    + r"\s*\.?\s*#?\d+\b(?![:.]\d).*$"
    + r"|" + _SEP + r"(?:r\d+|#\d+)\b.*$",
    re.IGNORECASE,
)

# A division, category, region or pen named after a separator, and everything
# after it: " : Open EMEA…", " - Div 2", " - Cat B", " - Sc - H".
_SPLIT = re.compile(
    r"\s*[-:|–—]\s*"
    r"(?:open|women|womens|men|mens|mixed|div(?:ision)?\b|cat(?:egory)?\b|pen\b|group\b"
    r"|[a-e]\+?\b|sc\b|emea\w*|americas?\b|apac\b|asia\b|oceania\b|europe\b"
    r"|east\b|west\b|north\b|south\b)"
    r".*$",
    re.IGNORECASE,
)

# A start time: "@ 18:00", "18:30 UTC".
_TIME = re.compile(r"\s*@?\s*\b\d{1,2}[:.]\d{2}\b.*$")

# A short bracketed tag at the end: "(B)", "[EMEA]", "(Cat C)".
_TAG = re.compile(r"\s*[\(\[][^\)\]]{0,24}[\)\]]\s*$")

_TRAILING = " -:|–—,/"

# Zwift's own series lead with the stage and end with the route:
# "Stage 2 - Makuri Madness - Urumaze". The counter comes off the front, a
# bare "Race -" after it too, and the last part is the route.
_LEADING = re.compile(
    r"^(?:round|runde|stage|etappe|etapa|race|leg|week|uke|heat|day|dag)\s*\.?\s*#?\d+"
    r"\s*[-:|–—]\s*",
    re.IGNORECASE,
)
_GENERIC = re.compile(r"^(?:race|ride|group ride|event)\s*[-:|–—]\s*", re.IGNORECASE)
_PARTS = re.compile(r"\s+[-|–—]\s+")  # " - " splits; "DURA-ACE" does not


def _without_leading_stage(name: str) -> str:
    lead = _LEADING.match(name)
    if not lead:
        return name
    rest = _GENERIC.sub("", name[lead.end():])
    parts = _PARTS.split(rest)
    return " - ".join(parts[:-1]) if len(parts) > 1 else rest


def series_name(title: str) -> str:
    """The series an event name belongs to. Never empty for a non-empty name."""
    name = " ".join((title or "").split())
    if not name:
        return ""
    name = _without_leading_stage(name)
    for pattern in (_TIME, _ROUND, _SPLIT):
        name = pattern.sub("", name).rstrip(_TRAILING)
    while _TAG.search(name):
        name = _TAG.sub("", name).rstrip(_TRAILING)
    return name or " ".join(title.split())


def by_series(results: Iterable[StoredResult]) -> dict[str, list[StoredResult]]:
    """Results grouped by series, most recently raced series first."""
    groups: dict[str, list[StoredResult]] = {}
    for stored in results:
        name = series_name(stored.result.event_title)
        if name:
            groups.setdefault(name, []).append(stored)
    return dict(sorted(groups.items(), key=lambda item: _latest(item[1]), reverse=True))


def find(query: str, names: Iterable[str]) -> list[str]:
    """Series matching a query: an exact name wins, else every name containing it."""
    wanted = query.casefold().strip()
    names = list(names)
    exact = [name for name in names if name.casefold() == wanted]
    return exact or [name for name in names if wanted in name.casefold()]


def _latest(results: list[StoredResult]) -> float:
    return max((s.result.started_at.timestamp() for s in results if s.result.started_at), default=0)
