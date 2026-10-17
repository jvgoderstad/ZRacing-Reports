"""The six image cards: race, group, profile, records, standings, weekly recap.

Each function takes stored data and returns PNG bytes. No I/O beyond that, so
every card can be rendered in a test, or locally with sample data to look at.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from zracing.bot.cards import format_gap, group_order
from zracing.models import Flag, Member, RaceResult, Status, StoredResult
from zracing.ratings.records import CURVE, Records, best_curve, earlier, position, power_counts
from zracing.ratings.standings import Standing, beat_line
from zracing.render.canvas import (
    ACCENT,
    BAD,
    BLUE,
    GAP,
    GOOD,
    GRID,
    LABEL,
    MUTED,
    PAD,
    STATUS_COLOURS,
    TEXT,
    WIDTH,
    Canvas,
    Series,
    podium_colour,
)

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


def _wkg(result: RaceResult) -> float | None:
    if result.wkg:
        return result.wkg
    if result.avg_power and result.weight_kg:
        return result.avg_power / result.weight_kg
    return None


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


def _curve_points(values: dict[str, float]) -> list[tuple[float, float]]:
    return [(secs, values[name]) for name, _, secs in CURVE if values.get(name)]


# -- race card ------------------------------------------------------------------


def race_card(stored: StoredResult, others: Sequence[StoredResult],
              history: Sequence[StoredResult]) -> bytes:
    """One member's finish: header, event and performance panels, the power
    curve with PBs marked, and how it compares with their best."""
    result = stored.result
    c = Canvas()
    title = result.event_title or f"Race {result.race_id}"
    where = " · ".join(b for b in (result.route, _when(result.started_at)) if b and b != "—")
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
    c.y += 18

    event_rows = [
        ("Category", result.category or "—", None),
        ("Field", str(result.field_size_cat or result.field_size_overall or "—"), None),
        ("Overall", f"P{result.position_overall}" if result.position_overall else "—", None),
        ("Distance", f"{result.distance_km:.1f} km" if result.distance_km else "—", None),
        ("Time", _clock(result.finish_time_s), None),
        ("Start", _when(result.started_at, "%H:%M UTC"), None),
    ]
    wkg = _wkg(result)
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

    notes = []
    beat = beat_line(result, list(others))
    if beat:
        notes.append(beat)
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


def _curve(result: RaceResult) -> dict[str, float]:
    return {name: getattr(result, name) for name, _, _ in CURVE if getattr(result, name)}


def _power_panel(c: Canvas, result: RaceResult, best_before: dict[str, float]) -> None:
    """Seven columns, 5s to 20m: watts, W/kg, and a PB marker."""
    cols = [(name, label) for name, label, _ in CURVE if getattr(result, name)]
    if not cols:
        return
    h = 222
    c.panel(PAD, c.y, INNER, h)
    c.label(PAD + 24, c.y + 24, "Power")
    w = (INNER - 48) / len(cols)
    clean = power_counts(result)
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
    where = " · ".join(b for b in (first.route, _when(first.started_at)) if b and b != "—")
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
        wkg = _wkg(result)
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


def profile_card(member: Member, results: Sequence[StoredResult], recent: int = 6) -> bytes:
    """Race history: headline numbers, two trends, the latest races as rows."""
    mine = sorted((s for s in results if s.result.zwift_id == member.zwift_id),
                  key=lambda s: s.result.started_at.timestamp() if s.result.started_at else 0)
    counted = [s.result for s in mine if s.result.status is not Status.DQ]
    places = [p for r in counted if (p := position(r))]
    wkgs = [w for r in counted if (w := _wkg(r))]
    c = Canvas()
    _header(c, member.display_name, f"Race history · {len(mine)} races stored",
            "zRacing Reports · profile")
    _chips(c, [
        (str(len(counted)), "races"),
        (str(sum(p == 1 for p in places)), "wins"),
        (str(sum(p <= 3 for p in places)), "podiums"),
        (f"P{min(places)}" if places else "—", "best finish"),
        (f"{sum(wkgs) / len(wkgs):.1f}" if wkgs else "—", "avg W/kg"),
    ])

    last = [s.result for s in mine[-10:]]
    top = [(i, 100 * p / f) for i, r in enumerate(last, start=1)
           if r.status is not Status.DQ and (p := position(r))
           and (f := r.field_size_cat or r.field_size_overall)]
    trend_w = [(i, w) for i, r in enumerate(last, start=1) if (w := _wkg(r))]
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
    _footer(c, "Races since linking, plus 90 days of history", "zRacing Reports")
    return c.png()


def _race_row(c: Canvas, result: RaceResult) -> None:
    h = 112
    c.panel(PAD, c.y, INNER, h)
    c.text(PAD + 24, c.y + 18, _when(result.started_at, "%-d %b").upper(), 20, "bold",
           fill=LABEL)
    c.text(PAD + 24, c.y + 46, result.event_title or f"Race {result.race_id}", 27,
           "semibold", max_width=560)
    sub = " · ".join(b for b in (f"Cat {result.category}" if result.category else "",
                                 result.route or "") if b)
    c.text(PAD + 24, c.y + 80, sub, 20, fill=MUTED, max_width=560)
    wkg = _wkg(result)
    c.text(PAD + 720, c.y + 26, f"{wkg:.2f}" if wkg else "—", 30, "bold", anchor="ma")
    c.text(PAD + 720, c.y + 66, "W/kg", 19, fill=MUTED, anchor="ma")
    c.text(PAD + INNER - 24, c.y + 24, _placing(result).replace(" ", ""), 32, "bold",
           fill=_place_colour(result), anchor="ra")
    pts = f"{result.zp_points:+.0f} pts" if result.zp_points else ""
    c.text(PAD + INNER - 24, c.y + 66, pts, 19, fill=MUTED, anchor="ra")
    c.y += h + 12


# -- records --------------------------------------------------------------------


def records_card(record: Records, results: Sequence[StoredResult]) -> bytes:
    """Bests since linking: finish, and the power profile with where each came from."""
    member = record.member
    mine = [s.result for s in results if s.result.zwift_id == member.zwift_id]
    c = Canvas()
    _header(c, member.display_name, "Personal records · from races the bot has stored",
            "zRacing Reports · records")
    _chips(c, [
        (str(record.races), "races"),
        (str(record.wins), "wins"),
        (str(record.podiums), "podiums"),
        (f"P{record.best_finish.value:.0f}" if record.best_finish else "—", "best finish"),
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
    _footer(c, "Power ZwiftPower flagged as an anomaly never counts", "zRacing Reports")
    return c.png()


# -- standings ------------------------------------------------------------------


def standings_card(series_name: str, table: Sequence[Standing], races: int) -> bytes:
    """One series' table, ranked on ZwiftPower points."""
    c = Canvas()
    riders = len(table)
    _header(c, series_name,
            f"{races} race{'s' if races != 1 else ''} · {riders} rider{'s' if riders != 1 else ''}"
            " · ranked on ZwiftPower points", "zRacing Reports · standings")
    rated = any(s.velo_gained is not None for s in table)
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
        best = f"P{s.best_position}" if s.best_position else "—"
        c.text(PAD + INNER - 24, y + 4, best, 27, "semibold",
               fill=podium_colour(s.best_position) or TEXT, anchor="ra")
    if not table:
        c.text(PAD + INNER / 2, c.y + 110, "No races in this series yet", 26, fill=MUTED,
               anchor="ma")
    c.y += h + GAP
    _footer(c, "Ties go to the better best finish", "zRacing Reports")
    return c.png()


# -- weekly recap -----------------------------------------------------------------


def digest_card(week_start: datetime, week_end: datetime, rows: Sequence, *,
                wins: Sequence[str], podiums: Sequence[str], pbs: Sequence[str],
                group_races: int) -> bytes:
    """The Monday recap: who raced, who won, who got faster."""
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
        best = f"P{r.best}" if r.best else "—"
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
