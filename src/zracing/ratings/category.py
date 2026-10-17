"""Where a rider sits between ZwiftPower's racing categories — a guide.

ZwiftPower places riders on W/kg *and* watts from their estimated FTP, taken
here as 95% of the best 20-minute power the bot has stored. Zwift's own
category enforcement uses more than that, so the card calls this an estimate.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from zracing.models import RaceResult
from zracing.ratings.records import best_wkg

# (category, minimum W/kg, minimum watts), highest first.
THRESHOLDS: tuple[tuple[str, float, int], ...] = (
    ("A+", 4.6, 250),
    ("A", 4.0, 250),
    ("B", 3.2, 200),
    ("C", 2.5, 150),
    ("D", 0.0, 0),
)
FTP_FROM_20M = 0.95


@dataclass(slots=True)
class Estimate:
    ftp_wkg: float
    ftp_watts: int
    category: str
    next_category: str | None
    wkg_to_next: float | None
    watts_to_next: int | None


def estimate(results: Iterable[RaceResult]) -> Estimate | None:
    """The estimated category, or None without a clean 20-minute power."""
    best = best_wkg(results, "peak_20m")
    if best is None:
        return None
    wkg, watts = best[0] * FTP_FROM_20M, round(best[1] * FTP_FROM_20M)
    index = next(i for i, (_, min_wkg, min_watts) in enumerate(THRESHOLDS)
                 if wkg >= min_wkg and watts >= min_watts)
    category = THRESHOLDS[index][0]
    if index == 0:
        return Estimate(wkg, watts, category, None, None, None)
    nxt, need_wkg, need_watts = THRESHOLDS[index - 1]
    return Estimate(wkg, watts, category, nxt, max(0.0, need_wkg - wkg),
                    max(0, need_watts - watts))
