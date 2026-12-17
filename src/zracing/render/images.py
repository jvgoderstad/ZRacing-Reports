"""The image cards: race, group, profile, records, head-to-head, standings, style,
leaderboard, form, monthly awards and the weekly recap.

Each function takes stored data and returns PNG bytes. No I/O beyond that, so
every card can be rendered in a test, or locally with sample data to look at.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from datetime import datetime
from statistics import median

from zracing import labels
from zracing.bot.cards import format_gap, group_order
from zracing.models import (
    FieldPower,
    Flag,
    HeadToHead,
    Member,
    RaceResult,
    Segment,
    Status,
    StoredResult,
)
from zracing.monthly import Monthly
from zracing.ratings.category import THRESHOLDS, Estimate, estimate
from zracing.ratings.field import field_notes
from zracing.ratings.form import ROLLING, Form, rolling
from zracing.ratings.leaderboard import METRICS, Entry, top_percent
from zracing.ratings.moments import milestones, rivalries
from zracing.ratings.population import Population
from zracing.ratings.records import (
    CURVE,
    Records,
    best_curve,
    best_wkg,
    counts,
    earlier,
    is_race,
    position,
    power_counts,
    race_wkg,
)
from zracing.ratings.segments import Row as SegmentRow
from zracing.ratings.segments import clock
from zracing.ratings.standings import Standing, beat_line, mixed_categories
from zracing.ratings.style import Duration, Style, members_in, style
from zracing.ratings.window import basis
from zracing.render.canvas import (
    ACCENT,
    BAD,
    BLUE,
    GAP,
    GOLD,
    GOOD,
    GRID,
    LABEL,
    MUTED,
    PAD,
    SILVER,
    STATUS_COLOURS,
    TEXT,
    WIDTH,
    Canvas,
    Series,
    podium_colour,
)
from zracing.signups import Group, Preview, SegmentBest

INNER = WIDTH - 2 * PAD
HALF = (INNER - GAP) / 2
CURVE_TICKS = [(5, "5s"), (15, "15s"), (30, "30s"), (60, "1m"), (120, "2m"), (300, "5m"),
               (1200, "20m")]

FLAG_TEXT = {
    Flag.NO_HR: "no HR",
    Flag.POWER_ANOMALY: "power anomaly",
    Flag.UPGRADE: "cat enforcement",
    Flag.UNRANKED: "unranked",
}


# -- shared pieces --------------------------------------------------------------


def _clock(seconds: float | None) -> str:
    if not seconds:
        return "—"
    seconds = round(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def _placing(result: RaceResult) -> str:
    if result.status is Status.DQ:
        return "DQ"
    place = position(result)
    field = result.field_size_cat or result.field_size_overall
    if not place:
        return "—"
    return f"P{place} / {field}" if field else f"P{place}"


def _place_colour(result: RaceResult) -> str:
    if result.status is Status.DQ:
        return BAD
    place = position(result)
    field = result.field_size_cat or result.field_size_overall
    if podium := podium_colour(place):
        return podium
    if place and field and place / field <= 0.25:
        return GOOD
    return TEXT




def _when(value: datetime | None, fmt: str = "%-d %b %Y") -> str:
    return value.strftime(fmt) if value else "—"


def _header(c: Canvas, title: str, subtitle: str, kicker: str,
            status: Status | None = None) -> None:
    c.label(PAD, c.y, kicker, fill=ACCENT)
    if status is not None:
        text, fill, fg = STATUS_COLOURS[str(status)]
        c.pill(WIDTH - PAD, c.y - 6, text, fill, fg, anchor_right=True)
    c.y += 38
    c.text(PAD, c.y, title, 44, "bold", max_width=INNER)
    c.y += 60
    if subtitle:
        c.text(PAD, c.y, subtitle, 26, fill=MUTED, max_width=INNER)
        c.y += 40
    c.y += 12


def _chips(c: Canvas, chips: Sequence[tuple[str, str]]) -> None:
    """A row of stat tiles: (value, caption)."""
    if not chips:
        return
    w = (INNER - GAP * (len(chips) - 1)) / len(chips)
    for i, (value, caption) in enumerate(chips):
        x = PAD + i * (w + GAP)
        c.panel(x, c.y, w, 104)
        c.text(x + w / 2, c.y + 22, value, 34, "bold", anchor="ma", max_width=w - 20)
        c.text(x + w / 2, c.y + 66, caption, 20, "semibold", fill=MUTED, anchor="ma",
               max_width=w - 20)
    c.y += 104 + GAP


def _footer(c: Canvas, left: str, right: str = "") -> None:
    c.text(PAD, c.y, left, 20, fill=MUTED, max_width=INNER * 0.7)
    if right:
        c.text(WIDTH - PAD, c.y, right, 20, fill=MUTED, anchor="ra")
    c.y += 26


def _span(days: int) -> str:
    return f"last {days} days" if days > 0 else "all stored races"


def _curve_points(values: dict[str, float]) -> list[tuple[float, float]]:
    return [(secs, values[name]) for name, _, secs in CURVE if values.get(name)]


# -- race card ------------------------------------------------------------------


def race_card(stored: StoredResult, others: Sequence[StoredResult],
              history: Sequence[StoredResult], field: Sequence[FieldPower] = (),
              segments: Sequence[str] = ()) -> bytes:
    """One member's finish: header, event and performance panels, the power
    curve with PBs marked, and how it compares with their best."""
    result = stored.result
    c = Canvas()
    title = result.event_title or f"Race {result.race_id}"
    where = " · ".join(b for b in (result.race_type, result.route, _when(result.started_at))
                       if b and b != "—")
    _header(c, stored.member.display_name, "", "zRacing Reports · race result", result.status)

    # Finish line under the name, coloured for a podium or the top quarter.
    x = PAD
    x += c.text(x, c.y - 4, _placing(result), 40, "bold", fill=_place_colour(result))
    if result.category:
        x += c.text(x + 16, c.y + 4, f"Cat {result.category}", 28, "semibold", fill=MUTED) + 16
    gap = format_gap(result.gap_to_winner_s)
    if gap and result.status is not Status.DQ and position(result) != 1:
        c.text(x + 18, c.y + 4, f"{gap} to winner", 28, fill=MUTED)
    c.y += 58
    c.text(PAD, c.y, title, 28, "semibold", max_width=INNER)
    c.y += 40
    if where:
        c.text(PAD, c.y, where, 24, fill=MUTED, max_width=INNER)
        c.y += 36
    marks = milestones(stored, history)
    if marks:
        c.y += 8
        x = PAD
        for mark in marks:
            x += c.pill(x, c.y, mark.upper(), GOLD, fg="#1b1a20", size=18) + 10
        c.y += 42
    c.y += 18

    event_rows = [
        ("Category", result.category or "—", None),
        ("Field", str(result.field_size_cat or result.field_size_overall or "—"), None),
        ("Overall", f"P{result.position_overall}" if result.position_overall else "—", None),
        ("Distance", f"{result.distance_km:.1f} km" if result.distance_km else "—", None),
        ("Time", _clock(result.finish_time_s), None),
        ("Start", _when(result.started_at, "%H:%M UTC"), None),
    ]
    wkg = race_wkg(result)
    hr = (f"{result.avg_hr} / {result.max_hr} bpm" if result.avg_hr and result.max_hr
          else (f"{result.avg_hr} bpm" if result.avg_hr else "—"))
    perf_rows = [
        ("Avg power", f"{result.avg_power} W" if result.avg_power else "—", None),
        ("W/kg", f"{wkg:.2f}" if wkg else "—", None),
        ("NP", f"{result.np} W" if result.np else "—", None),
        ("Heart rate", hr, BAD if Flag.NO_HR in result.flags else None),
        ("Weight", f"{result.weight_kg:.1f} kg" if result.weight_kg else "—", None),
        ("ZP points", f"{result.zp_points:+.0f}" if result.zp_points else "—", None),
    ]
    h = c.kv_panel(PAD, c.y, HALF, "Event", event_rows)
    c.kv_panel(PAD + HALF + GAP, c.y, HALF, "Performance", perf_rows)
    c.y += h + GAP

    before = earlier(stored, history)
    best = best_curve(before)
    _power_panel(c, result, best)
    if _curve_points(_curve(result)):
        series = [Series(_curve_points(_curve(result)), ACCENT, "This race")]
        if best:
            series.append(Series(_curve_points(best), MUTED, "Best before", dashed=True,
                                 dots=False, width=3))
        c.chart(PAD, c.y, INNER, 380, "Power curve", series, x_ticks=CURVE_TICKS, log_x=True,
                y_format=lambda v: f"{v:.0f} W")
        c.y += 380 + GAP

    # The card's font has no emoji: the crown stays in the text card only.
    notes = [*field_notes(result, field), *(line.removeprefix("👑 ") for line in segments)]
    beat = beat_line(result, list(others))
    if beat:
        notes.append(beat)
    notes.extend(rivalries(stored, list(others), history))
    flags = [FLAG_TEXT[f] for f in result.flags if f in FLAG_TEXT]
    if flags:
        notes.append("Flags: " + ", ".join(flags))
    if result.status is Status.DQ and result.extra_flags:
        notes.append(result.extra_flags[0])
    for note in notes:
        c.text(PAD, c.y, note, 26, "semibold", fill=TEXT, max_width=INNER)
        c.y += 38
    if notes:
        c.y += 8
    _footer(c, f"race {result.race_id} · zwiftpower.com", str(result.status).upper())
    return c.png()


def _best_place(results: Sequence[RaceResult]) -> str:
    """The best placing, with its category when the results span several."""
    placed = [(p, r) for r in results if (p := position(r))]
    if not placed:
        return "—"
    place, best = min(placed, key=lambda pr: pr[0])
    return labels.place(place, best.category, labels.mixed(results))


def _curve(result: RaceResult) -> dict[str, float]:
    return {name: getattr(result, name) for name, _, _ in CURVE if getattr(result, name)}


def _power_panel(c: Canvas, result: RaceResult, best_before: dict[str, float]) -> None:
    """Seven columns, 5s to 20m: watts, W/kg, and a PB marker."""
    cols = [(name, label) for name, label, _ in CURVE if getattr(result, name)]
    if not cols:
        return
    clean = power_counts(result)
    any_pb = clean and any(getattr(result, n) > best_before.get(n, float("inf")) for n, _ in cols)
    h = 222 if any_pb else 182
    c.panel(PAD, c.y, INNER, h)
    c.label(PAD + 24, c.y + 24, "Power")
    w = (INNER - 48) / len(cols)
    for i, (name, label) in enumerate(cols):
        x = PAD + 24 + i * w + w / 2
        watts = getattr(result, name)
        pb = clean and best_before.get(name) and watts > best_before[name]
        c.text(x, c.y + 70, label, 22, "semibold", fill=MUTED, anchor="ma")
        c.text(x, c.y + 100, f"{watts}", 34, "bold", fill=ACCENT if pb else TEXT, anchor="ma")
        sub = f"{watts / result.weight_kg:.1f} W/kg" if result.weight_kg else "W"
        c.text(x, c.y + 142, sub, 19, fill=MUTED, anchor="ma")
        if pb:
            c.pill(x - 22, c.y + 172, "PB", ACCENT, size=15)
    c.y += h + GAP


# -- group card -----------------------------------------------------------------


def group_card(results: Sequence[StoredResult]) -> bytes:
    """Everyone from the group in one race, in finishing order."""
    ordered = group_order(list(results))
    first = ordered[0].result
    c = Canvas()
    where = " · ".join(b for b in (first.race_type, first.route, _when(first.started_at))
                       if b and b != "—")
    _header(c, first.event_title or f"Race {first.race_id}", where,
            f"Group result · {len(ordered)} members")

    leader = next((s.result.finish_time_s for s in ordered
                   if s.result.status is not Status.DQ and s.result.finish_time_s), None)
    slowest = max((s.result.finish_time_s or 0 for s in ordered
                   if s.result.status is not Status.DQ), default=0)
    row_h = 92
    h = 70 + row_h * len(ordered) + 10
    c.panel(PAD, c.y, INNER, h)
    c.label(PAD + 24, c.y + 24, "Finishing order")
    for i, stored in enumerate(ordered, start=1):
        result = stored.result
        y = c.y + 70 + (i - 1) * row_h
        if i > 1:
            c.draw.line((PAD + 24, y - 8, PAD + INNER - 24, y - 8), fill=GRID, width=1)
        badge = podium_colour(i) or GRID
        c.dot(PAD + 52, y + 32, 24, badge)
        c.text(PAD + 52, y + 32, str(i), 24, "bold", fill="#1b1a20" if i <= 3 else TEXT,
               anchor="mm")
        c.text(PAD + 96, y + 4, stored.member.display_name, 28, "semibold", max_width=330)
        detail = " · ".join(b for b in (f"Cat {result.category}" if result.category else "",
                                         _placing(result)) if b)
        c.text(PAD + 96, y + 42, detail, 22, fill=MUTED, max_width=330)
        wkg = race_wkg(result)
        c.text(PAD + 600, y + 6, f"{wkg:.2f} W/kg" if wkg else "", 24, "semibold",
               fill=MUTED, anchor="ra")
        if result.status is Status.DQ:
            c.text(PAD + INNER - 24, y + 18, "DQ", 28, "bold", fill=BAD, anchor="ra")
            continue
        behind = (result.finish_time_s or 0) - (leader or 0)
        c.text(PAD + INNER - 24, y + 6, "leader" if i == 1 else f"+{_clock(behind)}", 26,
               "bold", fill=GOOD if i == 1 else TEXT, anchor="ra")
        if leader and slowest > leader:
            fraction = 1 - behind / (slowest - leader + 1e-9)
            c.bar(PAD + 640, y + 50, INNER - 640 - 24, 10, max(0.04, fraction), BLUE)
    c.y += h + GAP
    _footer(c, f"race {first.race_id}", "zRacing Reports")
    return c.png()


# -- profile --------------------------------------------------------------------


def profile_card(member: Member, results: Sequence[StoredResult], recent: int = 6,
                 days: int = 90, population: Population | None = None) -> bytes:
    """Race history: headline numbers, two trends, the latest races as rows."""
    mine = sorted((s for s in results if s.result.zwift_id == member.zwift_id),
                  key=lambda s: s.result.started_at.timestamp() if s.result.started_at else 0)
    # Group rides stay in the list of rows, labelled, but count for nothing.
    raced = [s.result for s in mine if is_race(s.result)]
    counted = [r for r in raced if counts(r)]
    places = [p for r in counted if (p := position(r))]
    wkgs = [w for r in counted if (w := race_wkg(r))]
    c = Canvas()
    _header(c, member.display_name, f"Race history · {len(raced)} races · {_span(days)}",
            "zRacing Reports · profile")
    _chips(c, [
        (str(len(counted)), "races"),
        (str(sum(p == 1 for p in places)), "wins"),
        (str(sum(p <= 3 for p in places)), "podiums"),
        (_best_place(counted), "best finish"),
        (f"{sum(wkgs) / len(wkgs):.1f}" if wkgs else "—", "avg W/kg"),
    ])
    guess = estimate(counted)
    if guess:
        _category_gauge(c, guess)
    profile = style(member, members_in(results), results, population)
    if profile.durations and profile.ranked:
        _radar_panel(c, profile)

    last = raced[-10:]
    top = [(i, 100 * p / f) for i, r in enumerate(last, start=1)
           if counts(r) and (p := position(r))
           and (f := r.field_size_cat or r.field_size_overall)]
    trend_w = [(i, w) for i, r in enumerate(last, start=1) if (w := race_wkg(r))]
    ticks = [(i, _when(r.started_at, "%-d/%-m")) for i, r in enumerate(last, start=1)]
    c.chart(PAD, c.y, HALF, 330, "Finish (top %)", [Series(top, ACCENT)], x_ticks=ticks[::2],
            invert_y=True, y_range=(0, 100), y_format=lambda v: f"{v:.0f}%", legend=False)
    c.chart(PAD + HALF + GAP, c.y, HALF, 330, "Race W/kg", [Series(trend_w, BLUE)],
            x_ticks=ticks[::2], y_format=lambda v: f"{v:.2f}", legend=False)
    c.y += 330 + GAP

    for stored in list(reversed(mine))[:recent]:
        _race_row(c, stored.result)
    if not mine:
        c.text(PAD, c.y, "No races recorded yet.", 26, fill=MUTED)
        c.y += 40
    _footer(c, basis(days), "zRacing Reports")
    return c.png()


def _race_row(c: Canvas, result: RaceResult) -> None:
    h = 112
    c.panel(PAD, c.y, INNER, h)
    c.text(PAD + 24, c.y + 18, _when(result.started_at, "%-d %b").upper(), 20, "bold",
           fill=LABEL)
    c.text(PAD + 24, c.y + 46, result.event_title or f"Race {result.race_id}", 27,
           "semibold", max_width=560)
    sub = " · ".join(b for b in (f"Cat {result.category}" if result.category else "",
                                 labels.short_type(result.race_type), result.route or "")
                     if b)
    c.text(PAD + 24, c.y + 80, sub, 20, fill=MUTED, max_width=560)
    wkg = race_wkg(result)
    c.text(PAD + 720, c.y + 26, f"{wkg:.2f}" if wkg else "—", 30, "bold", anchor="ma")
    c.text(PAD + 720, c.y + 66, "W/kg", 19, fill=MUTED, anchor="ma")
    c.text(PAD + INNER - 24, c.y + 24, _placing(result).replace(" ", ""), 32, "bold",
           fill=_place_colour(result), anchor="ra")
    pts = f"{result.zp_points:+.0f} pts" if result.zp_points else ""
    c.text(PAD + INNER - 24, c.y + 66, pts, 19, fill=MUTED, anchor="ra")
    c.y += h + 12


# -- records --------------------------------------------------------------------


def records_card(record: Records, results: Sequence[StoredResult], days: int = 90) -> bytes:
    """Bests since linking: finish, and the power profile with where each came from."""
    member = record.member
    mine = [s.result for s in results if s.result.zwift_id == member.zwift_id]
    c = Canvas()
    _header(c, member.display_name, f"Personal records · {_span(days)}",
            "zRacing Reports · records")
    _chips(c, [
        (str(record.races), "races"),
        (str(record.wins), "wins"),
        (str(record.podiums), "podiums"),
        (labels.place(int(record.best_finish.value), record.best_finish.stored.result.category,
                      record.mixed) if record.best_finish else "—", "best finish"),
    ])

    rows = [(label, record.power.get(label)) for _, label, _ in CURVE]
    rows = [(label, best) for label, best in rows if best]
    if rows:
        row_h = 64
        h = 70 + row_h * len(rows) + 6
        c.panel(PAD, c.y, INNER, h)
        c.label(PAD + 24, c.y + 24, "Power profile")
        for i, (label, best) in enumerate(rows):
            y = c.y + 72 + i * row_h
            if i:
                c.draw.line((PAD + 24, y - 12, PAD + INNER - 24, y - 12), fill=GRID, width=1)
            source = best.stored.result
            c.text(PAD + 24, y, label, 26, "semibold", fill=MUTED)
            c.text(PAD + 230, y, f"{best.value:.0f} W", 28, "bold", anchor="ra")
            wkg = f"{best.value / source.weight_kg:.1f} W/kg" if source.weight_kg else ""
            c.text(PAD + 380, y + 2, wkg, 24, fill=MUTED, anchor="ra")
            where = f"{_when(source.started_at, '%-d %b')} · {source.event_title or source.race_id}"
            c.text(PAD + 410, y + 2, where, 22, fill=MUTED, max_width=INNER - 410 - 24)
        c.y += h + GAP

    best = best_curve(mine)
    latest = max(mine, key=lambda r: r.started_at.timestamp() if r.started_at else 0,
                 default=None)
    series = []
    if best:
        series.append(Series(_curve_points(best), ACCENT, "Best"))
    if latest and _curve_points(_curve(latest)):
        series.append(Series(_curve_points(_curve(latest)), MUTED, "Latest race", dashed=True,
                             dots=False, width=3))
    if series:
        c.chart(PAD, c.y, INNER, 380, "Best power curve", series, x_ticks=CURVE_TICKS,
                log_x=True, y_format=lambda v: f"{v:.0f} W")
        c.y += 380 + GAP
    if not record.races:
        c.text(PAD, c.y, "No races recorded yet.", 26, fill=MUTED)
        c.y += 40
    _footer(c, f"{basis(days)} · anomaly-flagged power never counts", "zRacing Reports")
    return c.png()


# -- head to head -----------------------------------------------------------------

A_COLOUR, B_COLOUR = ACCENT, BLUE
DIM = "#4a4656"  # the bar of whoever is behind on that row
H2H_POWER = (("peak_1m", "Best 1m"), ("peak_5m", "Best 5m"), ("peak_20m", "Best 20m"))


def _short(name: str) -> str:
    return name.split()[0][:14] if name.split() else name


def _overall(result: RaceResult) -> int | None:
    """The placing a head-to-head compares: overall, so two categories still line up."""
    return result.position_overall or result.position_cat




def _wkg_curve(results: Sequence[RaceResult]) -> list[tuple[float, float]]:
    points = []
    for name, _, secs in CURVE:
        best = best_wkg(results, name)
        if best:
            points.append((secs, best[0]))
    return points


def h2h_card(record: HeadToHead, history: Sequence[StoredResult], days: int = 90) -> bytes:
    """Two riders: the scoreline, how they compare on everything stored, both
    power curves in W/kg, and every race they rode together."""
    a, b = record.member_a, record.member_b
    ra = [s.result for s in history if s.result.zwift_id == a.zwift_id and counts(s.result)]
    rb = [s.result for s in history if s.result.zwift_id == b.zwift_id and counts(s.result)]
    c = Canvas()
    c.label(PAD, c.y, "zRacing Reports · head to head", fill=ACCENT)
    c.y += 42
    _scoreline(c, record)

    _compare_panel(c, a, b, _comparison(ra, rb, record))

    series = [s for s in (Series(_wkg_curve(ra), A_COLOUR, _short(a.display_name)),
                          Series(_wkg_curve(rb), B_COLOUR, _short(b.display_name))) if s.points]
    if series:
        c.chart(PAD, c.y, INNER, 380, "Best power curve · W/kg", series, x_ticks=CURVE_TICKS,
                log_x=True, y_format=lambda v: f"{v:.1f}")
        c.y += 380 + GAP

    gaps = [(i, rb_.finish_time_s - ra_.finish_time_s)
            for i, (ra_, rb_) in enumerate(record.shared, start=1)
            if ra_.finish_time_s and rb_.finish_time_s]
    if len(gaps) >= 2:
        ticks = [(i, _when(pair[0].started_at, "%-d/%-m"))
                 for i, pair in enumerate(record.shared, start=1)]
        step = max(1, len(ticks) // 6)
        c.chart(PAD, c.y, INNER, 320, f"Gap per race · above 0 = {_short(a.display_name)} ahead",
                [Series(gaps, A_COLOUR)], x_ticks=ticks[::step], legend=False, baseline=0,
                y_format=lambda v: format_gap(v) or "")
        c.y += 320 + GAP

    if record.shared:
        _shared_races(c, record)
    _footer(c, f"{basis(days)} · placings compare overall position", "zRacing Reports")
    return c.png()


def _scoreline(c: Canvas, record: HeadToHead) -> None:
    a, b = record.member_a, record.member_b
    h = 222
    c.panel(PAD, c.y, INNER, h)
    mid = PAD + INNER / 2
    side = INNER / 2 - 20
    c.dot(PAD + 34, c.y + 50, 9, A_COLOUR)
    c.text(PAD + 54, c.y + 32, a.display_name, 32, "bold", max_width=side - 40)
    c.dot(PAD + INNER - 34, c.y + 50, 9, B_COLOUR)
    c.text(PAD + INNER - 54, c.y + 32, b.display_name, 32, "bold", anchor="ra",
           max_width=side - 40)
    lead_a, lead_b = record.wins_a > record.wins_b, record.wins_b > record.wins_a
    c.text(mid - 44, c.y + 122, str(record.wins_a), 84, "bold",
           fill=A_COLOUR if lead_a else TEXT, anchor="rm")
    c.text(mid, c.y + 118, "–", 60, "bold", fill=MUTED, anchor="mm")
    c.text(mid + 44, c.y + 122, str(record.wins_b), 84, "bold",
           fill=B_COLOUR if lead_b else TEXT, anchor="lm")
    if record.races_together:
        sub = f"{record.races_together} race{'s' if record.races_together != 1 else ''} together"
        average = record.average_margin_s
        if average:
            leader = a if average < 0 else b
            sub += f" · avg margin {_clock(abs(average))} to {_short(leader.display_name)}"
    else:
        sub = "Not raced each other yet · comparing every stored race"
    c.text(mid, c.y + 180, sub, 23, fill=MUTED, anchor="ma", max_width=INNER - 48)
    c.y += h + GAP


# (label, value a, value b, sub a, sub b, higher is better)
Row = tuple[str, float | None, float | None, str, str, bool]


def _comparison(ra: Sequence[RaceResult], rb: Sequence[RaceResult],
                record: HeadToHead) -> list[tuple[Row, str]]:
    """The rows of the comparison panel, each with its value format."""
    def places(rs):
        return [p for r in rs if (p := position(r))]

    def avgrace_wkg(rs):
        values = [w for r in rs if (w := race_wkg(r))]
        return sum(values) / len(values) if values else None

    def best_category(rs):
        placed = [(p, r) for r in rs if (p := position(r))]
        return min(placed, key=lambda pr: pr[0])[1].category if placed else ""

    pa, pb = places(ra), places(rb)
    ca, cb = best_category(ra), best_category(rb)
    # Each best finish says its category when the two came from different ones.
    sa, sb = (f"Cat {ca}", f"Cat {cb}") if ca and cb and ca != cb else ("", "")
    rows: list[tuple[Row, str]] = [
        (("Races", len(ra), len(rb), "", "", True), "{:.0f}"),
        (("Wins", sum(p == 1 for p in pa), sum(p == 1 for p in pb), "", "", True), "{:.0f}"),
        (("Podiums", sum(p <= 3 for p in pa), sum(p <= 3 for p in pb), "", "", True), "{:.0f}"),
        (("Best finish", min(pa, default=None), min(pb, default=None), sa, sb, False), "P{:.0f}"),
        (("Avg race W/kg", avgrace_wkg(ra), avgrace_wkg(rb), "", "", True), "{:.2f}"),
    ]
    for name, label in H2H_POWER:
        best_a, best_b = best_wkg(ra, name), best_wkg(rb, name)
        rows.append(((label, best_a and best_a[0], best_b and best_b[0],
                      f"{best_a[1]} W" if best_a else "", f"{best_b[1]} W" if best_b else "",
                      True), "{:.1f}"))
    rows.append((("ZP points", sum(r.zp_points or 0 for r in ra),
                  sum(r.zp_points or 0 for r in rb), "", "", True), "{:.0f}"))
    return rows


def _compare_panel(c: Canvas, a: Member, b: Member, rows: list[tuple[Row, str]]) -> None:
    row_h = 66
    h = 74 + row_h * len(rows) + 8
    c.panel(PAD, c.y, INNER, h)
    c.label(PAD + 24, c.y + 24, "Comparison")
    mid = PAD + INNER / 2
    half_label = 105
    bar_len = INNER / 2 - half_label - 150
    for i, ((label, va, vb, sa, sb, higher), fmt) in enumerate(rows):
        y = c.y + 76 + i * row_h
        if i:
            c.draw.line((PAD + 24, y - 10, PAD + INNER - 24, y - 10), fill=GRID, width=1)
        c.text(mid, y + 14, label, 22, "semibold", fill=MUTED, anchor="mm")
        win_a = win_b = False
        if va is not None and vb is not None and va != vb:
            win_a = (va > vb) == higher
            win_b = not win_a
        top = max(v for v in (va, vb, 0) if v is not None)
        low = min((v for v in (va, vb) if v), default=0)
        for value, sub, win, colour, sign in ((va, sa, win_a, A_COLOUR, -1),
                                              (vb, sb, win_b, B_COLOUR, 1)):
            vx = PAD + 24 if sign < 0 else PAD + INNER - 24
            anchor = "la" if sign < 0 else "ra"
            text = fmt.format(value) if value is not None else "—"
            c.text(vx, y - 2, text, 28, "bold", fill=colour if win else TEXT, anchor=anchor)
            if sub:
                c.text(vx, y + 30, sub, 18, fill=MUTED, anchor=anchor)
            if not value:
                continue
            fraction = (value / top if higher else low / value) if top else 0
            length = max(8, bar_len * fraction)
            start = mid + sign * half_label
            x0, x1 = (start - length, start) if sign < 0 else (start, start + length)
            c.draw.rounded_rectangle((x0, y + 8, x1, y + 20), radius=6,
                                     fill=colour if win else DIM)
    c.y += h + GAP


def _shared_races(c: Canvas, record: HeadToHead) -> None:
    a, b = record.member_a, record.member_b
    shown = list(reversed(record.shared))[:8]
    row_h = 76
    h = 96 + row_h * len(shown)
    c.panel(PAD, c.y, INNER, h)
    col_a, col_b = PAD + 640, PAD + 770
    c.text(PAD + 24, c.y + 26, "RACES TOGETHER", 20, "bold", fill=LABEL)
    c.text(col_a, c.y + 26, _short(a.display_name).upper(), 20, "bold", fill=A_COLOUR,
           anchor="ra", max_width=120)
    c.text(col_b, c.y + 26, _short(b.display_name).upper(), 20, "bold", fill=B_COLOUR,
           anchor="ra", max_width=120)
    c.text(PAD + INNER - 24, c.y + 26, "GAP", 20, "bold", fill=LABEL, anchor="ra")
    c.draw.line((PAD + 24, c.y + 70, PAD + INNER - 24, c.y + 70), fill=GRID, width=2)
    for i, (res_a, res_b) in enumerate(shown):
        y = c.y + 88 + i * row_h
        c.text(PAD + 24, y, _when(res_a.started_at, "%-d %b").upper(), 18, "bold", fill=LABEL)
        c.text(PAD + 24, y + 26, res_a.event_title or f"Race {res_a.race_id}", 24, "semibold",
               max_width=col_a - PAD - 24 - 120)
        pa, pb = _overall(res_a), _overall(res_b)
        a_ahead = bool(pa and pb and pa < pb)
        b_ahead = bool(pa and pb and pb < pa)
        c.text(col_a, y + 14, f"P{pa}" if pa else "—", 28, "bold",
               fill=A_COLOUR if a_ahead else MUTED, anchor="ra")
        c.text(col_b, y + 14, f"P{pb}" if pb else "—", 28, "bold",
               fill=B_COLOUR if b_ahead else MUTED, anchor="ra")
        if res_a.category and res_b.category and res_a.category != res_b.category:
            c.text(col_a, y + 48, f"Cat {res_a.category}", 17, fill=MUTED, anchor="ra")
            c.text(col_b, y + 48, f"Cat {res_b.category}", 17, fill=MUTED, anchor="ra")
        if res_a.finish_time_s and res_b.finish_time_s:
            gap = abs(res_a.finish_time_s - res_b.finish_time_s)
            c.text(PAD + INNER - 24, y + 16, _clock(gap) if gap >= 1 else "same time", 24,
                   "semibold", fill=A_COLOUR if a_ahead else (B_COLOUR if b_ahead else TEXT),
                   anchor="ra")
    c.y += h + GAP


# -- standings ------------------------------------------------------------------


def standings_card(series_name: str, table: Sequence[Standing], races: int,
                   days: int = 90) -> bytes:
    """One series' table, ranked on ZwiftPower points."""
    c = Canvas()
    riders = len(table)
    _header(c, series_name,
            f"{races} race{'s' if races != 1 else ''} · {riders} rider{'s' if riders != 1 else ''}"
            f" · ZwiftPower points · {_span(days)}", "zRacing Reports · standings")
    rated = any(s.velo_gained is not None for s in table)
    mixed = mixed_categories(list(table))
    top = max((abs(s.velo_gained or 0) if rated else s.zp_points) for s in table) if table else 0
    row_h = 78
    h = 96 + row_h * max(1, len(table))
    c.panel(PAD, c.y, INNER, h)
    cols = [("#", PAD + 40, "ma"), ("RIDER", PAD + 90, "la"),
            ("VELO" if rated else "PTS", PAD + 620, "ra"), ("RACES", PAD + 730, "ra"),
            ("WINS", PAD + 820, "ra"), ("BEST", PAD + INNER - 24, "ra")]
    for name, x, anchor in cols:
        c.text(x, c.y + 26, name, 20, "bold", fill=LABEL, anchor=anchor)
    c.draw.line((PAD + 24, c.y + 70, PAD + INNER - 24, c.y + 70), fill=GRID, width=2)
    for i, s in enumerate(table, start=1):
        y = c.y + 92 + (i - 1) * row_h
        badge = podium_colour(i)
        if badge:
            c.dot(PAD + 40, y + 20, 21, badge)
        c.text(PAD + 40, y + 20, str(i), 24, "bold", fill="#1b1a20" if badge else MUTED,
               anchor="mm")
        c.text(PAD + 90, y + 2, s.member.display_name, 28, "semibold", max_width=370)
        score = (s.velo_gained or 0) if rated else s.zp_points
        c.bar(PAD + 90, y + 44, 370, 9, (abs(score) / top) if top else 0, ACCENT)
        c.text(PAD + 620, y + 2, f"{score:.0f}", 30, "bold", anchor="ra")
        c.text(PAD + 730, y + 4, str(s.races), 27, fill=MUTED, anchor="ra")
        c.text(PAD + 820, y + 4, str(s.wins), 27, fill=MUTED, anchor="ra")
        best = labels.place(s.best_position, s.best_category, mixed)
        c.text(PAD + INNER - 24, y + 4, best, 27, "semibold",
               fill=podium_colour(s.best_position) or TEXT, anchor="ra")
    if not table:
        c.text(PAD + INNER / 2, c.y + 110, "No races in this series yet", 26, fill=MUTED,
               anchor="ma")
    c.y += h + GAP
    _footer(c, f"{basis(days)} · ties go to the better best finish", "zRacing Reports")
    return c.png()


def series_overview_card(series: Sequence[tuple[str, Sequence[StoredResult], Sequence[Standing]]],
                         limit: int = 12, days: int = 90) -> bytes:
    """Every series the group has raced, latest first: a tile each with its top three."""
    c = Canvas()
    races = len({s.race_id for _, results, _ in series for s in results})
    _header(c, "Series",
            f"{len(series)} series · {races} race{'s' if races != 1 else ''} · {_span(days)}",
            "zRacing Reports · standings")
    if not series:
        c.text(PAD, c.y, "No races recorded yet.", 26, fill=MUTED)
        c.y += 40
    tile_h = 236
    for i, (name, results, table) in enumerate(series[:limit]):
        x = PAD + (i % 2) * (HALF + GAP)
        y = c.y + (i // 2) * (tile_h + GAP)
        _series_tile(c, x, y, name, results, table)
    rows = (min(len(series), limit) + 1) // 2
    c.y += rows * (tile_h + GAP)
    more = f"…and {len(series) - limit} more · " if len(series) > limit else ""
    _footer(c, f"{basis(days)} · {more}/standings series:<name> for the table",
            "zRacing Reports")
    return c.png()


def _series_tile(c: Canvas, x: float, y: float, name: str, results: Sequence[StoredResult],
                 table: Sequence[Standing]) -> None:
    c.panel(x, y, HALF, 236)
    races = len({s.race_id for s in results})
    latest = max((s.result.started_at for s in results if s.result.started_at), default=None)
    # Shrink a long series name before truncating it: the end often says which season.
    size = next((n for n in range(25, 18, -1) if c.width_of(name, n, "bold") <= HALF - 44), 19)
    c.text(x + 22, y + 20 + (25 - size) // 2, name, size, "bold", max_width=HALF - 44)
    meta = [f"{races} race{'s' if races != 1 else ''}",
            f"{len(table)} rider{'s' if len(table) != 1 else ''}"]
    if latest:
        meta.append(f"last {_when(latest, '%-d %b')}")
    c.text(x + 22, y + 56, " · ".join(meta), 20, fill=MUTED, max_width=HALF - 44)
    c.draw.line((x + 22, y + 92, x + HALF - 22, y + 92), fill=GRID, width=1)
    for j, standing in enumerate(table[:3], start=1):
        ry = y + 108 + (j - 1) * 40
        badge = podium_colour(j)
        c.dot(x + 36, ry + 14, 13, badge or GRID)
        c.text(x + 36, ry + 14, str(j), 17, "bold", fill="#1b1a20", anchor="mm")
        c.text(x + 60, ry, standing.member.display_name, 23, "semibold" if j == 1 else "regular",
               max_width=HALF - 60 - 110)
        c.text(x + HALF - 22, ry, f"{standing.zp_points:.0f} pts", 22,
               "bold" if j == 1 else "regular", fill=TEXT if j == 1 else MUTED, anchor="ra")


# -- category gauge ---------------------------------------------------------------

GAUGE_MIN, GAUGE_MAX = 1.5, 5.2
GAUGE_COLOURS = {"D": "#4a6fa5", "C": "#3f9a6b", "B": "#c9a227", "A": "#d0603a",
                 "A+": "#b03a5b"}


def _category_gauge(c: Canvas, guess: Estimate) -> None:
    """Estimated FTP on a W/kg scale cut at the category lines."""
    h = 214
    c.panel(PAD, c.y, INNER, h)
    c.label(PAD + 24, c.y + 24, "Category estimate")
    c.pill(PAD + INNER - 24, c.y + 16, f"CAT {guess.category}",
           GAUGE_COLOURS[guess.category], anchor_right=True, size=20)
    line = f"Est. FTP {guess.ftp_wkg:.2f} W/kg · {guess.ftp_watts} W"
    if guess.next_category:
        need = []
        if guess.wkg_to_next:
            need.append(f"{guess.wkg_to_next:.2f} W/kg")
        if guess.watts_to_next:
            need.append(f"{guess.watts_to_next} W")
        line += f"  ·  {' and '.join(need) or 'right on the line'} to Cat {guess.next_category}"
    else:
        line += "  ·  top category"
    c.text(PAD + 24, c.y + 62, line, 24, "semibold", max_width=INNER - 48)

    left, right = PAD + 24, PAD + INNER - 24
    bar_y = c.y + 134

    def gx(wkg: float) -> float:
        f = (min(max(wkg, GAUGE_MIN), GAUGE_MAX) - GAUGE_MIN) / (GAUGE_MAX - GAUGE_MIN)
        return left + f * (right - left)

    bands = [(cat, low) for cat, low, _ in reversed(THRESHOLDS)]
    for i, (cat, low) in enumerate(bands):
        high = bands[i + 1][1] if i + 1 < len(bands) else GAUGE_MAX
        x0, x1 = gx(max(low, GAUGE_MIN)), gx(high)
        c.draw.rectangle((x0, bar_y, x1, bar_y + 16), fill=GAUGE_COLOURS[cat])
        c.text((x0 + x1) / 2, bar_y + 26, cat, 19, "bold", fill=MUTED, anchor="ma")
        if low > GAUGE_MIN:
            c.text(x0, bar_y - 22, f"{low:.1f}", 17, fill=MUTED, anchor="ma")
    mx = gx(guess.ftp_wkg)
    c.draw.polygon([(mx - 11, bar_y - 6), (mx + 11, bar_y - 6), (mx, bar_y + 10)], fill=TEXT)
    c.draw.line((mx, bar_y, mx, bar_y + 16), fill=TEXT, width=3)
    c.y += h + GAP


# -- leaderboard ------------------------------------------------------------------


def leaderboard_card(key: str, entries: Sequence[Entry], days: int = 90) -> bytes:
    """Every member ranked on one metric."""
    metric = METRICS[key]
    c = Canvas()
    _header(c, metric.label,
            f"{len(entries)} rider{'s' if len(entries) != 1 else ''} · {_span(days)}",
            "zRacing Reports · leaderboard")
    row_h = 80
    h = 40 + row_h * max(1, len(entries))
    c.panel(PAD, c.y, INNER, h)
    best = entries[0].value if entries else 0
    for i, entry in enumerate(entries, start=1):
        y = c.y + 26 + (i - 1) * row_h
        if i > 1:
            c.draw.line((PAD + 24, y - 12, PAD + INNER - 24, y - 12), fill=GRID, width=1)
        badge = podium_colour(i)
        if badge:
            c.dot(PAD + 46, y + 22, 21, badge)
        c.text(PAD + 46, y + 22, str(i), 24, "bold", fill="#1b1a20" if badge else MUTED,
               anchor="mm")
        c.text(PAD + 90, y + 2, entry.member.display_name, 28, "semibold", max_width=440)
        if metric.higher_is_better:
            fraction = entry.value / best if best else 0
        else:
            fraction = best / entry.value if entry.value else 1
        c.bar(PAD + 90, y + 44, 440, 9, fraction, ACCENT if i == 1 else BLUE)
        c.text(PAD + INNER - 24, y, metric.format.format(entry.value), 32, "bold",
               fill=badge or TEXT, anchor="ra")
        if entry.detail:
            c.text(PAD + INNER - 24, y + 42, entry.detail, 19, fill=MUTED, anchor="ra")
    if not entries:
        c.text(PAD + INNER / 2, c.y + 50, "No races in the window yet", 26, fill=MUTED,
               anchor="ma")
    c.y += h + GAP
    _footer(c, basis(days), "zRacing Reports")
    return c.png()


# -- segments ---------------------------------------------------------------------


def segment_card(segment: Segment, rows: Sequence[SegmentRow]) -> bytes:
    """One KOM or sprint: every member's fastest time on it, all time."""
    c = Canvas()
    kind = segment.kind or "Segment"
    _header(c, segment.name,
            f"{kind} · {len(rows)} rider{'s' if len(rows) != 1 else ''} · all time",
            "zRacing Reports · segments")
    row_h = 86
    h = 40 + row_h * max(1, len(rows))
    c.panel(PAD, c.y, INNER, h)
    best = rows[0].effort.seconds if rows else 0
    for i, row in enumerate(rows, start=1):
        e = row.effort
        y = c.y + 26 + (i - 1) * row_h
        if i > 1:
            c.draw.line((PAD + 24, y - 12, PAD + INNER - 24, y - 12), fill=GRID, width=1)
        badge = podium_colour(i)
        if badge:
            c.dot(PAD + 46, y + 22, 21, badge)
        c.text(PAD + 46, y + 22, str(i), 24, "bold", fill="#1b1a20" if badge else MUTED,
               anchor="mm")
        c.text(PAD + 90, y, row.member.display_name, 28, "semibold", max_width=470)
        when = _when(e.started_at, "%-d %b %Y")
        c.text(PAD + 90, y + 40, " · ".join(b for b in (when, e.event_title) if b and b != "—"),
               19, fill=MUTED, max_width=470)
        c.text(PAD + INNER - 24, y, clock(e.seconds), 32, "bold", fill=badge or TEXT,
               anchor="ra")
        power = " · ".join(b for b in (f"{e.wkg:.1f} W/kg" if e.wkg else "",
                                       f"{e.watts} W" if e.watts else "") if b)
        gap = f"+{e.seconds - best:.1f}s" if i > 1 else ""
        c.text(PAD + INNER - 24, y + 42, " · ".join(b for b in (gap, power) if b), 19,
               fill=MUTED, anchor="ra")
    if not rows:
        c.text(PAD + INNER / 2, c.y + 50, "No member has a time here yet", 26, fill=MUTED,
               anchor="ma")
    c.y += h + GAP
    _footer(c, "Races and group rides · times from ZwiftPower", "zRacing Reports")
    return c.png()


# -- race preview -------------------------------------------------------------------


def preview_card(p: Preview) -> bytes:
    """A race some members signed up for: where each stands on 20-minute W/kg
    among everyone signed up in their category, and the group's bests on the
    route's KOMs and sprints."""
    c = Canvas()
    riding = sum(len(g.members) for g in p.groups)
    where = " · ".join(b for b in (p.route, f"{p.start:%a %-d %b · %H:%M} UTC") if b)
    # "ZRL 26/27: Fast & Fresh : Open Olive League Division 2 - Race 5" does not
    # fit: the series goes above, the part that says which race is the title.
    title, lead = p.title, ""
    if c.width_of(title, 44, "bold") > INNER and ":" in title:
        *parts, title = [part.strip() for part in p.title.split(":")]
        lead = " · ".join(part for part in parts if part)
    _header(c, title, lead or where, "zRacing Reports · race preview")
    if lead:
        c.y -= 12
        c.text(PAD, c.y, where, 26, fill=MUTED, max_width=INNER)
        c.y += 52
    _chips(c, [(str(riding), "of us riding"),
               (str(sum(g.riders for g in p.groups)), "signed up in our cats"),
               (" ".join(g.category or "—" for g in p.groups), "categories")])
    for group in p.groups:
        _field_panel(c, group)
    if p.segments:
        _segment_bests(c, p.segments)
    _footer(c, "20-min W/kg: ZwiftPower's 90-day best, everyone signed up",
            f"event {p.event_id}")
    return c.png()


def _field_panel(c: Canvas, g: Group) -> None:
    """One category: every rider signed up as a dot on a W/kg line, the
    members in orange, then each member's rank in it."""
    row_h = 58
    x0, y0 = PAD, c.y
    left, right = x0 + 40, x0 + INNER - 40
    field = g.field
    mine = [w for _, w in g.members if w]
    values = field + mine
    lo = math.floor(min(values) * 2) / 2 if values else 0.0
    hi = max(math.ceil(max(values) * 2) / 2, lo + 1) if values else 1.0

    def px(v: float) -> float:
        return left + (v - lo) / (hi - lo) * (right - left)

    # ZwiftPower rounds to 0.1 W/kg, so riders pile up: the strip grows with
    # the tallest pile instead of running it into the labels.
    tallest = max(Counter(round((px(v) - left) / 13) for v in field).values(), default=0)
    strip_h = max(150, 13 * tallest + 92)
    h = 74 + strip_h + row_h * len(g.members) + 18
    c.panel(x0, y0, INNER, h)
    title = f"Cat {g.category} · {g.riders} riders" if g.category else f"{g.riders} riders"
    c.label(x0 + 24, y0 + 24, title.upper())
    if values:
        med = median(field) if field else None
        top = field[:10]
        top_avg = sum(top) / len(top) if top else None
        axis = y0 + 74 + strip_h - 40

        tick = lo
        while tick <= hi + 1e-9:
            x = px(tick)
            c.draw.line((x, axis, x, axis + 8), fill=GRID, width=2)
            c.text(x, axis + 12, f"{tick:.1f}", 18, fill=MUTED, anchor="ma")
            tick += 0.5
        c.draw.line((left, axis, right, axis), fill=GRID, width=2)
        marks = [(med, GOLD, "median", 0)]
        if len(field) > len(top):
            marks.append((top_avg, GOOD, f"top {len(top)}", 24))
        for v, colour, text, row in marks:
            if v is None:
                continue
            x = px(v)
            c.draw.line((x, axis - strip_h + 62 + row, x, axis), fill=colour, width=2)
            c.text(x, axis - strip_h + 36 + row, f"{text} {v:.1f}", 18, "semibold",
                   fill=colour, anchor="ma")
        # Everyone signed up, stacked where they fall; the members in orange.
        ours = Counter(mine)
        stacks: dict[int, int] = {}
        for v in sorted(field):
            slot = round((px(v) - left) / 13)
            n = stacks.get(slot, 0)
            stacks[slot] = n + 1
            x, y = left + slot * 13, axis - 12 - n * 13
            if ours[v]:
                ours[v] -= 1
                c.dot(x, y, 8, ACCENT)
            else:
                c.dot(x, y, 5.5, MUTED)
    y = y0 + 74 + strip_h
    ranked = sorted(field, reverse=True)
    for i, (name, v) in enumerate(g.members):
        ry = y + i * row_h
        c.draw.line((x0 + 24, ry - 6, x0 + INNER - 24, ry - 6), fill=GRID, width=1)
        c.dot(x0 + 34, ry + 22, 7, ACCENT)
        c.text(x0 + 52, ry + 6, name, 26, "semibold", max_width=440)
        if not v:
            c.text(x0 + INNER - 24, ry + 6, "no 90-day figure", 22, fill=MUTED, anchor="ra")
            continue
        rank = 1 + sum(1 for w in ranked if w > v)
        c.text(x0 + INNER - 24, ry + 2, f"{v:.1f} W/kg", 28, "bold", anchor="ra")
        bits = [f"#{rank} of {len(ranked)}"]
        if ranked:
            delta = v - median(ranked)
            bits.append(f"{delta:+.1f} vs median")
        c.text(x0 + INNER - 190, ry + 8, " · ".join(bits), 20, fill=MUTED, anchor="ra")
    c.y += h + GAP


def _segment_bests(c: Canvas, bests: Sequence[SegmentBest]) -> None:
    row_h = 56
    h = 70 + row_h * len(bests) + 10
    c.panel(PAD, c.y, INNER, h)
    c.label(PAD + 24, c.y + 24, "KOMS & SPRINTS · OUR BEST ON THIS ROUTE")
    for i, best in enumerate(bests):
        ry = c.y + 70 + i * row_h
        w = c.pill(PAD + 24, ry, best.kind.upper(), BLUE if best.kind == "KOM" else GOLD,
                   "#1b1a20", size=17)
        c.text(PAD + 24 + w + 14, ry + 2, best.name, 26, "semibold", max_width=480)
        c.text(PAD + INNER - 24, ry, clock(best.seconds), 28, "bold", anchor="ra")
        c.text(PAD + INNER - 150, ry + 6, best.holder, 21, fill=MUTED, anchor="ra",
               max_width=260)
    c.y += h + GAP


# -- form -------------------------------------------------------------------------


def form_card(data: Form, days: int = 90) -> bytes:
    """The last 30 days against the rest of the window, with rolling averages."""
    c = Canvas()
    _header(c, data.member.display_name, f"Form · last 30 days against the rest of {_span(days)}",
            "zRacing Reports · form")
    trend = {"up": ("ON THE WAY UP", GOOD), "down": ("DIPPING", BAD),
             "steady": ("STEADY", GRID)}[data.trend]
    c.pill(WIDTH - PAD, PAD - 6, trend[0], trend[1], fg="#1b1a20" if data.trend != "steady"
           else TEXT, anchor_right=True)

    def delta(change: float | None, fmt: str, better_up: bool,
              steady: float) -> tuple[str, str]:
        if change is None:
            return "", MUTED
        if abs(change) < steady:
            return "about the same as before", MUTED
        good = change > 0 if better_up else change < 0
        return fmt.format(change), GOOD if good else BAD

    chips = [
        (str(data.recent_races), "races, 30 days", ("", MUTED)),
        (f"{data.recent_wkg:.2f}" if data.recent_wkg else "—", "avg W/kg, 30 days",
         delta(data.wkg_change, "{:+.2f} vs before", True, 0.005)),
        (f"{data.recent_top:.0f}%" if data.recent_top else "—", "avg finish, top %",
         delta(data.top_change, "{:+.0f} pts vs before", False, 0.5)),
    ]
    w = (INNER - GAP * 2) / 3
    for i, (value, caption, (change, colour)) in enumerate(chips):
        x = PAD + i * (w + GAP)
        c.panel(x, c.y, w, 132)
        c.text(x + w / 2, c.y + 18, value, 36, "bold", anchor="ma")
        c.text(x + w / 2, c.y + 64, caption, 20, "semibold", fill=MUTED, anchor="ma")
        if change:
            c.text(x + w / 2, c.y + 94, change, 20, "bold", fill=colour, anchor="ma")
    c.y += 132 + GAP

    races = data.races[-20:]
    ticks = [(i, _when(r.started_at, "%-d/%-m")) for i, r in enumerate(races, start=1)]
    step = max(1, len(ticks) // 6)
    wkg = [(i, w) for i, r in enumerate(races, start=1) if (w := race_wkg(r))]
    top = [(i, t) for i, r in enumerate(races, start=1) if (t := top_percent(r))]
    for title, points, colour, extra in (
        ("Race W/kg", wkg, BLUE, {"y_format": lambda v: f"{v:.2f}"}),
        ("Finish (top %)", top, ACCENT, {"invert_y": True, "y_range": (0, 100),
                                         "y_format": lambda v: f"{v:.0f}%"}),
    ):
        avg = rolling([v for _, v in points])
        series = [Series(points, MUTED, "Race", dots=True, line=False, width=3),
                  Series([(x, a) for (x, _), a in zip(points, avg, strict=True)], colour,
                         f"Average of last {ROLLING}", dots=False)]
        c.chart(PAD, c.y, INNER, 340, title, series, x_ticks=ticks[::step], **extra)
        c.y += 340 + GAP
    _footer(c, basis(days), "zRacing Reports")
    return c.png()


# -- monthly awards ---------------------------------------------------------------


def monthly_card(data: Monthly) -> bytes:
    """The month's awards, one tile each."""
    c = Canvas()
    _header(c, f"{data.start:%B} awards", f"{data.start:%B %Y} · from stored results",
            "zRacing Reports · monthly awards")
    _chips(c, [(str(data.races), "races"), (str(data.riders), "riders"),
               (str(data.group_races), "raced together")])
    tile_h = 168
    for i, award in enumerate(data.awards):
        x = PAD + (i % 2) * (HALF + GAP)
        y = c.y + (i // 2) * (tile_h + GAP)
        # An odd one out at the end takes the whole row: often the rivalry, two names.
        w = INNER if i == len(data.awards) - 1 and i % 2 == 0 else HALF
        c.panel(x, y, w, tile_h)
        c.label(x + 22, y + 22, award.title, fill=GOLD)
        c.text(x + 22, y + 62, award.winner, 30, "bold", max_width=w - 44)
        c.text(x + 22, y + 110, award.detail, 21, fill=MUTED, max_width=w - 44)
    c.y += ((len(data.awards) + 1) // 2) * (tile_h + GAP)
    _footer(c, "Built from stored results", "zRacing Reports")
    return c.png()


# -- rider style ------------------------------------------------------------------

STYLE_COLOURS = {"Sprinter": ACCENT, "Puncheur": GOOD, "Pursuiter": GOLD, "Climber": BLUE,
                 "TT": SILVER, "All-rounder": LABEL, "Unranked": MUTED}


def style_card(data: Style, days: int = 90) -> bytes:
    """Where a rider's power curve ranks against the race field, and the style that names."""
    c = Canvas()
    races = f"{data.races} race{'s' if data.races != 1 else ''}"
    against = f"Ranked in their category in {races}" if data.ranked else "Power profile"
    _header(c, data.member.display_name, f"{against} · {_span(days)}",
            "zRacing Reports · rider style")
    colour = STYLE_COLOURS[data.label]

    h = 150
    c.panel(PAD, c.y, INNER, h)
    c.label(PAD + 24, c.y + 22, "Style")
    c.text(PAD + 24, c.y + 52, data.label.upper() if data.durations else "NOT ENOUGH DATA",
           46, "bold", fill=colour)
    blurb = data.blurb if data.durations else "No race in the window has power and weight."
    c.text(PAD + 24, c.y + 110, blurb, 22, fill=MUTED, max_width=INNER - 48)
    c.y += h + GAP

    if data.durations and data.ranked:
        best, worst = data.strongest, data.weakest
        _chips(c, [
            (f"{best.label} top {best.top}%", f"strongest · #{best.rank} of {best.of} here"),
            (f"{worst.label} top {worst.top}%", f"weakest · #{worst.rank} of {worst.of} here"),
        ])
        _style_bars(c, data.durations)
        h = 560
        c.panel(PAD, c.y, INNER, h)
        c.label(PAD + 24, c.y + 22, "Power radar · percentile")
        _radar_legend(c, PAD + INNER - 24, c.y + 22, data, anchor_right=True)
        _radar(c, PAD + INNER / 2, c.y + 290, 180, data, label_size=22)
        c.text(PAD + INNER / 2, c.y + h - 36,
               "Edge = first in the field · inner ring = last", 19, fill=MUTED, anchor="ma")
        c.y += h + GAP
    # Not "against N racers": each race ranks the rider among their own category
    # in it, a few dozen riders, and the ranks are averaged over their races.
    _footer(c, "Ranked race by race within their own category, then averaged"
            if data.ranked else basis(days), "zRacing Reports")
    return c.png()


def _rider_colour(data: Style) -> str:
    """The rider's shape on the radar: the style's colour, orange for an all-rounder
    (whose label colour is grey, which would vanish against the grid)."""
    return ACCENT if data.label in ("All-rounder", "Unranked") else STYLE_COLOURS[data.label]


def _radar(c: Canvas, cx: float, cy: float, r: float, data: Style,
           label_size: int = 20) -> None:
    """The rider over the members' average, each axis a percentile of the race field."""
    d = data.durations
    c.radar(cx, cy, r, [x.label for x in d], [
        ([Duration.spread(x.group_pct) for x in d], BLUE),
        ([Duration.spread(x.pct) for x in d], _rider_colour(data)),
    ], label_size=label_size)


def _radar_legend(c: Canvas, x: float, y: float, data: Style, anchor_right: bool = False) -> None:
    items = [(_short(data.member.display_name), _rider_colour(data)), ("Members' average", BLUE)]
    if anchor_right:
        for text, colour in reversed(items):
            w = c.width_of(text, 19, "semibold")
            c.text(x, y + 2, text, 19, "semibold", fill=MUTED, anchor="ra")
            c.dot(x - w - 14, y + 13, 7, colour)
            x -= w + 40
        return
    for text, colour in items:
        c.dot(x + 7, y + 13, 7, colour)
        c.text(x + 22, y + 2, text, 19, "semibold", fill=MUTED)
        y += 32


def _radar_panel(c: Canvas, data: Style) -> None:
    """Profile's compact power profile: the radar, and the style beside it."""
    h = 350
    c.panel(PAD, c.y, INNER, h)
    c.label(PAD + 24, c.y + 22, "Power profile")
    _radar(c, PAD + 230, c.y + 205, 108, data, label_size=18)
    x = PAD + 470
    width = INNER - 470 - 24
    c.text(x, c.y + 62, "STYLE", 18, "bold", fill=LABEL)
    c.text(x, c.y + 86, data.label, 34, "bold", fill=STYLE_COLOURS[data.label])
    best, worst = data.strongest, data.weakest
    c.text(x, c.y + 142, f"Best   {best.label} {best.wkg:.1f} W/kg · top {best.top}%",
           21, max_width=width)
    c.text(x, c.y + 174, f"Worst  {worst.label} {worst.wkg:.1f} W/kg · top {worst.top}%",
           21, fill=MUTED, max_width=width)
    _radar_legend(c, x, c.y + 222, data)
    c.text(x, c.y + h - 40, f"Rank in the field, {data.races} races · /style for more", 17,
           fill=MUTED, max_width=width)
    c.y += h + GAP


def _style_bars(c: Canvas, durations: Sequence[Duration]) -> None:
    """Each duration's average percentile in the race field, as a bar from 0 to 100."""
    row_h = 72
    h = 74 + row_h * len(durations) + 6
    c.panel(PAD, c.y, INNER, h)
    c.label(PAD + 24, c.y + 22, "Best effort · rank in category · average percentile")
    x0, length = PAD + 380, 250
    for i, d in enumerate(durations):
        y = c.y + 74 + i * row_h
        c.text(PAD + 24, y + 4, d.label, 24, "semibold", fill=MUTED)
        c.text(PAD + 110, y + 2, f"{d.wkg:.1f}", 26, "bold")
        c.text(PAD + 172, y + 6, "W/kg", 19, fill=MUTED)
        c.text(PAD + 110, y + 36, " · ".join(b for b in (f"{d.watts} W", _when(d.when, "%-d %b"))
                                             if b != "—"), 19, fill=MUTED)
        pct = d.pct or 0
        colour = GOOD if pct >= 50 else ACCENT
        c.draw.rounded_rectangle((x0, y + 8, x0 + length, y + 26), radius=6, fill=GRID)
        if pct * length / 100 >= 12:
            c.draw.rounded_rectangle((x0, y + 8, x0 + pct * length / 100, y + 26), radius=6,
                                     fill=colour)
        c.text(x0 + length + 24, y + 2, f"top {d.top}%", 26, "bold", fill=colour)
        c.text(PAD + INNER - 24, y + 4, f"#{d.rank} of {d.of}", 22, fill=MUTED, anchor="ra")
    c.y += h + GAP


# -- weekly recap -----------------------------------------------------------------


def digest_card(week_start: datetime, week_end: datetime, rows: Sequence, *,
                wins: Sequence[str], podiums: Sequence[str], pbs: Sequence[str],
                group_races: int, mixed: bool = False) -> bytes:
    """The Monday recap: who raced, who won, who got faster. `mixed`: the week's
    races came from more than one category, so each best finish says which."""
    c = Canvas()
    _header(c, f"Week {week_start:%V}", f"{week_start:%-d %b} – {week_end:%-d %b %Y}",
            "zRacing Reports · weekly recap")
    total = sum(r.races for r in rows)
    _chips(c, [(str(total), "races"), (str(len(rows)), "riders"),
               (str(group_races), "raced together"), (str(len(pbs)), "PBs")])

    row_h = 64
    h = 92 + row_h * len(rows)
    c.panel(PAD, c.y, INNER, h)
    for name, x, anchor in (("RIDER", PAD + 24, "la"), ("RACES", PAD + 600, "ra"),
                            ("BEST", PAD + 740, "ra"), ("PTS", PAD + INNER - 24, "ra")):
        c.text(x, c.y + 26, name, 20, "bold", fill=LABEL, anchor=anchor)
    c.draw.line((PAD + 24, c.y + 70, PAD + INNER - 24, c.y + 70), fill=GRID, width=2)
    for i, r in enumerate(sorted(rows, key=lambda r: (-r.races, -r.points))):
        y = c.y + 90 + i * row_h
        c.text(PAD + 24, y, r.name, 27, "semibold", max_width=480)
        c.text(PAD + 600, y, str(r.races), 27, anchor="ra")
        best = labels.place(r.best, r.category, mixed)
        c.text(PAD + 740, y, best, 27, "semibold", fill=podium_colour(r.best) or TEXT,
               anchor="ra")
        c.text(PAD + INNER - 24, y, f"{r.points:+.0f}" if r.points else "—", 27, fill=MUTED,
               anchor="ra")
    c.y += h + GAP

    for title, items, colour in (("Wins", wins, "#f2c14e"), ("Podiums", podiums, "#c9d0da"),
                                 ("Personal bests", pbs, ACCENT)):
        if not items:
            continue
        shown = list(items)[:6]
        h = 70 + 40 * len(shown) + (40 if len(items) > 6 else 0) + 10
        c.panel(PAD, c.y, INNER, h)
        c.label(PAD + 24, c.y + 24, title, fill=colour)
        for j, item in enumerate(shown):
            c.text(PAD + 24, c.y + 68 + j * 40, item, 24, max_width=INNER - 48)
        if len(items) > 6:
            c.text(PAD + 24, c.y + 68 + 6 * 40, f"…and {len(items) - 6} more", 22, fill=MUTED)
        c.y += h + GAP
    _footer(c, "Built from stored results", "zRacing Reports")
    return c.png()


def ping() -> bytes:
    """A tiny image, so `zracing doctor` can check the endpoint renders."""
    c = Canvas(width=200, height=60)
    c.y = 0
    c.text(100, 30, "ok", 24, "bold", fill=GOOD, anchor="mm")
    c.y = 60 - PAD
    return c.png()
