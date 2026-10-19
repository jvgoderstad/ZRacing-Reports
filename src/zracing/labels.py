"""Small labels for results: what kind of event it was, and the category, each
shown only where it tells the reader something.

Race type comes from ZwiftPower's format tags on the rider's race log (`f_t`):
TYPE_RACE, TYPE_RIDE (a group ride) and TYPE_TIME_TRIAL, which it adds to
TYPE_RACE. A crit or a team time trial is only told apart by the event's
name. A plain race gets no label at all: it is what the bot is for.

The category goes next to a placing when the placings around it came from
different categories, where a P3 in D and a P5 in B would otherwise read as
the same kind of number.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from zracing.models import RaceResult

GROUP_RIDE = "Group ride"
TIME_TRIAL = "Time trial"
TEAM_TIME_TRIAL = "Team time trial"
CRIT = "Crit"
SHORT = {GROUP_RIDE: "Group ride", TIME_TRIAL: "TT", TEAM_TIME_TRIAL: "TTT", CRIT: "Crit"}

_TTT = re.compile(r"\bttt\b|team time trial", re.I)
_TT = re.compile(r"\bi?tt\b|time trial", re.I)
_CRIT = re.compile(r"\bcrit(s|erium)?\b", re.I)


def race_type(tags: str | None, title: str = "") -> str:
    """The event's type from its format tags and name; "" for a plain race."""
    found = set(str(tags or "").upper().split())
    if "TYPE_RIDE" in found and "TYPE_RACE" not in found:
        return GROUP_RIDE
    if "TYPE_TEAM_TIME_TRIAL" in found or _TTT.search(title):
        return TEAM_TIME_TRIAL
    if "TYPE_TIME_TRIAL" in found or _TT.search(title):
        return TIME_TRIAL
    if _CRIT.search(title):
        return CRIT
    return ""


def short_type(kind: str | None) -> str:
    """The compact form for tight rows: "TT", "Crit", "Group ride"."""
    return SHORT.get(kind or "", kind or "")


def mixed(results: Iterable[RaceResult]) -> bool:
    """Whether these results came from more than one category."""
    return len({r.category for r in results if r.category}) > 1


def place(position: int | None, category: str, show: bool, sep: str = " · ") -> str:
    """"P3", or "P3 · C" when `show` and the category is known; "—" for none."""
    if not position:
        return "—"
    return f"P{position}{sep}{category}" if show and category else f"P{position}"
