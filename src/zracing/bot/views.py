"""Text for the slash commands.

Pure functions so the phone-sized layout can be tested without a gateway. Same
rule as the card: readable on a phone, everything long behind a scroll nobody
wants.
"""

from __future__ import annotations

from zracing.bot.cards import format_gap, ordinal
from zracing.models import HeadToHead, Season, Status, StoredResult
from zracing.ratings.standings import ProfileSummary, Standing


def standings_table(table: list[Standing], season: Season | None) -> str:
    if not table:
        return "No races yet this season."
    header = f"**{season.name}**\n" if season else ""
    rated = any(standing.velo_gained is not None for standing in table)
    score_header = "vELO" if rated else "pts"
    lines = [f"`{'#':<3}{'rider':<14}{score_header:>7}{'races':>7}{'clean':>7}`"]
    for index, standing in enumerate(table, start=1):
        # A member with no rated race yet sits at zero rather than blank: the
        # table has to stay a table.
        score = (standing.velo_gained or 0.0) if rated else standing.zp_points
        lines.append(
            f"`{index:<3}{standing.member.display_name[:13]:<14}"
            f"{score:>7.0f}{standing.races:>7}{standing.clean:>7.2f}`"
        )
    return header + "\n".join(lines)


def profile_text(summary: ProfileSummary) -> str:
    standing = summary.standing
    head = [f"**{summary.member.display_name}**"]
    if summary.rank:
        head.append(f"Season {ordinal(summary.rank)} of {summary.field_size}")
    head.append(f"Clean {standing.clean:.2f}")
    head.append(f"{standing.races} races")
    if standing.wins:
        head.append(f"{standing.wins} win{'s' if standing.wins > 1 else ''}")
    elif standing.best_position:
        head.append(f"best P{standing.best_position}")

    lines = [" · ".join(head), ""]
    if not summary.recent:
        lines.append("No races recorded yet.")
        return "\n".join(lines)

    lines.append("**Last 5**")
    for stored in summary.recent:
        lines.append(f"`{_recent_line(stored)}`")
    return "\n".join(lines)


def _recent_line(stored: StoredResult) -> str:
    result = stored.result
    when = result.started_at.strftime("%d %b") if result.started_at else "  —  "
    position = result.position_cat or result.position_overall
    placing = "DQ" if result.status is Status.DQ else (f"P{position}" if position else "—")
    field_size = result.field_size_cat or result.field_size_overall
    placing = f"{placing}/{field_size}" if field_size and placing != "DQ" else placing
    title = (result.event_title or f"race {result.race_id}")[:24]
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


def season_text(season: Season | None, races: int) -> str:
    if season is None:
        return "Season 1 has not started yet."
    return (
        f"**{season.name}**\n"
        f"{season.starts_at:%d %b} → {season.ends_at:%d %b}\n"
        f"{season.days_remaining} days remaining · {races} races so far"
    )
