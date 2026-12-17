"""Text for the slash commands.

Pure functions so the phone-sized layout can be tested without Discord. Same
rule as the card: readable on a phone, everything long behind a scroll nobody
wants.
"""

from __future__ import annotations

from datetime import datetime

from zracing import labels
from zracing.bot.cards import event_url, format_gap, group_lines, group_order
from zracing.models import HeadToHead, Member, Segment, Status, StoredResult
from zracing.ratings.form import Form
from zracing.ratings.leaderboard import METRICS, Entry
from zracing.ratings.population import Population
from zracing.ratings.records import POWER_METRICS, Records
from zracing.ratings.segments import clock
from zracing.ratings.standings import ProfileSummary, Standing, mixed_categories
from zracing.ratings.style import Style


def standings_table(table: list[Standing], series: str) -> str:
    """One series' table: points, races, best finish."""
    if not table:
        return f"No races in **{series}** yet."
    rated = any(standing.velo_gained is not None for standing in table)
    score_header = "vELO" if rated else "pts"
    mixed = mixed_categories(table)
    width = 9 if mixed else 6
    lines = [f"**{series}**",
             f"`{'#':<3}{'rider':<14}{score_header:>6}{'races':>7}{'best':>{width}}`"]
    for index, standing in enumerate(table, start=1):
        # A member with no rated race yet sits at zero rather than blank: the
        # table has to stay a table.
        score = (standing.velo_gained or 0.0) if rated else standing.zp_points
        best = labels.place(standing.best_position, standing.best_category, mixed, sep=" ")
        lines.append(
            f"`{index:<3}{standing.member.display_name[:13]:<14}"
            f"{score:>6.0f}{standing.races:>7}{best:>{width}}`"
        )
    return "\n".join(lines)


def series_overview(series: list[tuple[str, list[Standing]]], limit: int = 12) -> str:
    """Every series the group has raced, latest first, with its leader."""
    if not series:
        return "No races recorded yet."
    lines = ["**Series** — `/standings series:<name>` for the full table", ""]
    for name, table in series[:limit]:
        races = sum(s.races for s in table)
        line = f"**{name}** — {races} result{'s' if races != 1 else ''}"
        if table:
            line += f" · leader {table[0].member.display_name} {table[0].zp_points:.0f} pts"
        lines.append(line)
    if len(series) > limit:
        lines.append(f"…and {len(series) - limit} more")
    return "\n".join(lines)


def profile_text(summary: ProfileSummary) -> str:
    standing = summary.standing
    head = [f"**{summary.member.display_name}**", f"{standing.races} races"]
    if standing.wins:
        head.append(f"{standing.wins} win{'s' if standing.wins > 1 else ''}")
    if standing.podiums:
        head.append(f"{standing.podiums} podium{'s' if standing.podiums > 1 else ''}")
    if standing.best_position and not standing.wins:
        head.append(f"best P{standing.best_position}")

    lines = [" · ".join(head), ""]
    if not summary.recent:
        lines.append("No races recorded yet.")
        return "\n".join(lines)

    lines.append("**Last 5**")
    for stored in summary.recent:
        lines.append(f"`{_recent_line(stored)}`")
    return "\n".join(lines)


def records_text(record: Records) -> str:
    """Bests since the rider was linked."""
    name = record.member.display_name
    if not record.races:
        return f"**{name}** has no races recorded yet."
    counted = ((record.races, "race"), (record.wins, "win"), (record.podiums, "podium"))
    tally = " · ".join(f"{n} {noun}{'' if n == 1 else 's'}" for n, noun in counted)
    lines = [f"**{name} — records**", tally, ""]
    if record.best_finish:
        best = record.best_finish
        shown = labels.place(int(best.value), best.stored.result.category, record.mixed,
                             sep=" ")
        lines.append(f"`{'best finish':<12}{shown:<9}{_race_label(best.stored)}`")
    for _, label, fmt in POWER_METRICS:
        if label in record.power:
            best = record.power[label]
            lines.append(f"`{label:<12}{fmt.format(best.value):<9}{_race_label(best.stored)}`")
    return "\n".join(lines)


def race_text(results: list[StoredResult]) -> str:
    """Everyone in one race, as text — the group card on demand."""
    if not results:
        return "No member has a stored result for that race."
    result = group_order(results)[0].result
    when = f"{result.started_at:%d %b} · " if result.started_at else ""
    lines = [
        f"**{result.event_title or 'Race ' + result.race_id}**",
        f"{when}race {result.race_id} · <{event_url(result.race_id)}>",
        "",
    ]
    lines += [f"`{line.strip()}`" for line in group_lines(results)]
    return "\n".join(lines)


def _race_label(stored: StoredResult) -> str:
    result = stored.result
    when = f"{result.started_at:%d %b} " if result.started_at else ""
    return f"{when}{(result.event_title or result.race_id)[:26].rstrip(' -:')}"


def _recent_line(stored: StoredResult) -> str:
    result = stored.result
    when = result.started_at.strftime("%d %b") if result.started_at else "  —  "
    position = result.position_cat or result.position_overall
    placing = "DQ" if result.status is Status.DQ else (f"P{position}" if position else "—")
    field_size = result.field_size_cat or result.field_size_overall
    placing = f"{placing}/{field_size}" if field_size and placing != "DQ" else placing
    title = result.event_title or f"race {result.race_id}"
    if result.race_type:
        title = f"{labels.short_type(result.race_type)}: {title}"
    title = title[:24]
    points = f"{result.zp_points:+.0f}" if result.zp_points else ""
    return f"{when}  {placing:<8}{title:<25}{points:>5}"


def h2h_text(record: HeadToHead) -> str:
    a, b = record.member_a.display_name, record.member_b.display_name
    if not record.races_together:
        return f"**{a}** and **{b}** have not raced each other yet."
    lines = [
        f"**{a} {record.wins_a} — {record.wins_b} {b}**",
        f"{record.races_together} races together",
    ]
    average = record.average_margin_s
    if average is not None:
        leader, margin = (a, -average) if average < 0 else (b, average)
        lines.append(f"Average margin {format_gap(abs(margin))} to {leader}")
    return "\n".join(lines)


def help_text(commands: list[dict], poll_interval_minutes: int) -> str:
    """One line per command, built from the registered definitions so it can't
    drift from what Discord actually offers. Required options in <>, optional
    in []."""
    lines = [
        "**ZRacing Reports**",
        "Race on Zwift and a card lands here — usually within "
        f"{poll_interval_minutes} minutes or so of ZwiftPower publishing the result.",
        "",
    ]
    for command in commands:
        usage = " ".join(
            f"<{option['name']}>" if option.get("required") else f"[{option['name']}]"
            for option in command.get("options", [])
        )
        name = f"/{command['name']} {usage}".rstrip()
        lines.append(f"`{name}` — {command['description']}")
    return "\n".join(lines)


def leaderboard_text(key: str, entries: list[Entry]) -> str:
    metric = METRICS[key]
    if not entries:
        return f"No one has a {metric.label.lower()} in the window yet."
    lines = [f"**{metric.label}**"]
    for i, entry in enumerate(entries, start=1):
        value = metric.format.format(entry.value)
        lines.append(f"{i}. {entry.member.display_name} — {value}"
                     + (f" ({entry.detail})" if entry.detail else ""))
    return "\n".join(lines)


def form_text(data: Form) -> str:
    name = data.member.display_name
    if not data.races:
        return f"No races for **{name}** in the window yet."
    arrow = {"up": "↗ on the way up", "down": "↘ dipping", "steady": "→ steady"}[data.trend]
    lines = [f"**{name}** — {arrow}", f"{data.recent_races} races in the last 30 days"]
    if data.recent_wkg is not None:
        change = f" ({data.wkg_change:+.2f})" if data.wkg_change is not None else ""
        lines.append(f"Average {data.recent_wkg:.2f} W/kg{change}")
    if data.recent_top is not None:
        lines.append(f"Average finish top {data.recent_top:.0f}%")
    return "\n".join(lines)


def style_text(data: Style) -> str:
    name = data.member.display_name
    if not data.durations:
        return f"No race for **{name}** in the window has power and weight yet."
    if not data.ranked:
        return f"**{name}** — {data.blurb}"
    best, worst = data.strongest, data.weakest

    def effort(d) -> str:
        when = f", {d.when:%-d %b}" if d.when else ""
        return f"{d.label} {d.wkg:.1f} W/kg ({d.watts} W{when})"

    lines = [f"**{name}** — {data.label}", data.blurb,
             f"Strongest: {effort(best)}, top {best.top}% (#{best.rank} of {best.of} here)",
             f"Weakest: {effort(worst)}, top {worst.top}% (#{worst.rank} of {worst.of} here)",
             f"Each of {data.races} races ranks them among their own category in it; "
             f"the ranks are averaged."]
    return "\n".join(lines)


def ago(when: datetime, now: datetime) -> str:
    minutes = max(0, int((now - when).total_seconds() // 60))
    if minutes < 1:
        return "just now"
    if minutes < 90:
        return f"{minutes} min ago"
    if minutes < 48 * 60:
        return f"{minutes // 60} h ago"
    return f"{minutes // (24 * 60)} days ago"


def upcoming_text(state: dict, members: list[Member], now: datetime) -> str:
    """/upcoming: the races members have signed up for, as the poll last saw them."""
    names = {str(m.zwift_id): m.display_name for m in members}
    rows = []
    for event_id, entry in (state.get("events") or {}).items():
        start = datetime.fromisoformat(entry["start"])
        if start <= now or not entry.get("riders"):
            continue
        cats = entry.get("cats") or {}
        riders = ", ".join(names.get(str(z), str(z)) + (f" ({c})" if (c := cats.get(str(z)))
                                                         else "")
                           for z in entry["riders"])
        stamp = int(start.timestamp())
        title = entry.get("title") or f"Event {event_id}"
        rows.append((start, f"<t:{stamp}:f> (<t:{stamp}:R>) · "
                            f"[{title}](https://www.zwift.com/events/view/{event_id})\n"
                            f"    🚴 {riders}"))
    if not rows:
        return ("**Upcoming races**\nNo member sign-ups seen yet. The bot looks at races in "
                "series members have raced lately, every poll.")
    return "\n".join(["**Upcoming races**", *(text for _, text in sorted(rows))])


def status_text(*, heartbeat: dict, watchdog: dict, population: Population | None,
                members: int, now: datetime, interval_minutes: int) -> str:
    """/status: is the poll running, how did the last cycle go, how fresh is the rest."""
    lines = ["**Bot status**"]
    at = heartbeat.get("at")
    if not at:
        lines.append("⚪ No poll recorded yet — the first one after this update will show here.")
    else:
        last = datetime.fromisoformat(at)
        minutes = (now - last).total_seconds() / 60
        if minutes <= interval_minutes * 1.5:
            state = "🟢 Polling on schedule"
        elif minutes <= 3.5 * 60:
            state = "🟡 Running late — the 3-hourly GitHub schedule backs up the timer"
        else:
            state = "🔴 Stopped — check GitHub → Actions → poll"
        lines.append(f"{state} · last poll {ago(last, now)}")
        did = [f"{heartbeat.get(k, 0)} {label}" for k, label in
               (("detections", "new"), ("posted", "posted"), ("edited", "edited"),
                ("imported", "imported")) if heartbeat.get(k)]
        errors = int(heartbeat.get("errors") or 0)
        lines.append("Last cycle: " + (", ".join(did) if did else "nothing new")
                     + (f" · ⚠️ {errors} error{'s' if errors != 1 else ''}" if errors else ""))
    dead = int(watchdog.get("dead_cycles") or 0)
    if dead:
        lines.append(f"⚠️ ZwiftPower has failed {dead} cycle{'s' if dead != 1 else ''} running"
                     + (" — alert sent" if watchdog.get("alerted") else ""))
    if population and population.computed_at:
        built = datetime.fromisoformat(population.computed_at)
        lines.append(f"Style ranks: built {ago(built, now)} from {population.races} races, "
                     f"{population.riders:,} racers")
    else:
        lines.append("Style ranks: not built yet")
    lines.append(f"{members} linked member{'s' if members != 1 else ''} · "
                 f"polls every {interval_minutes} min")
    return "\n".join(lines)


def segment_text(segment: Segment, rows: list) -> str:
    """/segments: the members' fastest times on one KOM or sprint."""
    kind = segment.kind or "segment"
    if not rows:
        return f"No member has a time on **{segment.name}** yet."
    lines = [f"**{segment.name}** — {kind}, all time"]
    for i, row in enumerate(rows[:10], start=1):
        e = row.effort
        when = f"{e.started_at:%-d %b %Y}" if e.started_at else ""
        wkg = f" · {e.wkg:.1f} W/kg" if e.wkg else ""
        lines.append(f"`{i:>2}. {row.member.display_name[:16]:<17}{clock(e.seconds):>8}`"
                     f"{wkg} · {when}")
    return "\n".join(lines)
