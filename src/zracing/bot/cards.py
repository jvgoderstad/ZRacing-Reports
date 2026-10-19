"""The card.

Readable on a phone. Two power lines maximum; everything else lives behind
`/profile`. Rendering is pure — a `Card` is built from stored state and only
turned into a `discord.Embed` at the edge, which is what lets the layout be
tested without Discord.

Phase 2 swaps one field: the points figure becomes `vELO ▲ +18 → 1547`. Same
layout, same code path, one branch in `_score_line`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from zracing import labels
from zracing.models import Flag, RaceResult, Status, StoredResult
from zracing.ratings.records import position
from zracing.ratings.standings import beat_line

STATUS_FOOTERS = {
    Status.PROVISIONAL: "⚠︎ provisional",
    Status.FINAL: "final",
    Status.FLAGGED: "⚑ flagged by ZwiftPower",
    Status.DQ: "✖ disqualified",
}

FLAG_LABELS = {
    Flag.NO_HR: "no HR",
    Flag.POWER_ANOMALY: "power anomaly",
    Flag.UPGRADE: "cat enforcement",
    Flag.DISQUALIFIED: "DQ",
    Flag.UNRANKED: "unranked",
}

COLOURS = {
    Status.PROVISIONAL: 0x9AA0A6,
    Status.FINAL: 0x2ECC71,
    Status.FLAGGED: 0xE8A33D,
    Status.DQ: 0xE74C3C,
}

ORDINALS = {1: "1st", 2: "2nd", 3: "3rd"}


@dataclass(slots=True)
class Card:
    title: str
    subtitle: str
    lines: list[str] = field(default_factory=list)
    footer: str = ""
    colour: int = 0x9AA0A6
    url: str = ""
    image_url: str | None = None
    """A rendered image of the whole card. When set, the embed shows the
    image and keeps only a one-line summary as text."""
    summary: str = ""
    """The line kept as text beside an image — what a notification shows."""

    def as_text(self) -> str:
        """Plain-text rendering — used by `zracing dry-run` and by the tests."""
        body = "\n".join(line for line in self.lines if line is not None)
        return f"🏁  {self.title}\n    {self.subtitle}\n\n{body}\n    {self.footer}"

    def to_embed_dict(self) -> dict:
        """The card as Discord's embed JSON, sent as-is by the webhook publisher."""
        if self.image_url:
            embed = {
                "title": self.title,
                "description": self.summary or self.subtitle,
                "color": self.colour,
                "image": {"url": self.image_url},
            }
        else:
            embed = {
                "title": self.title,
                "description": "\n".join([self.subtitle, "", *self.lines]),
                "color": self.colour,
                "footer": {"text": self.footer},
            }
        if self.url:
            embed["url"] = self.url
        return embed


def event_url(race_id: str) -> str:
    return f"https://zwiftpower.com/events.php?zid={race_id}"


def ordinal(n: int) -> str:
    return ORDINALS.get(n, f"{n}th")


def format_gap(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    seconds = round(seconds)
    sign = "+" if seconds >= 0 else "-"
    seconds = abs(seconds)
    return f"{sign}{seconds // 60}:{seconds % 60:02d}"


def _score_line(result: RaceResult) -> str:
    """Points in phase 1; vELO in phase 2, as soon as a result carries one."""
    if result.velo_rated is False:
        return "unrated"
    if result.velo_delta is not None and result.velo_after is not None:
        arrow = "▲" if result.velo_delta >= 0 else "▼"
        return f"vELO {arrow} {result.velo_delta:+.0f} → {result.velo_after:.0f}"
    if result.zp_points:
        return f"{result.zp_points:+.0f} pts"
    return ""


def _placing(result: RaceResult) -> str:
    position = result.position_cat or result.position_overall
    if result.status is Status.DQ:
        return "DQ"
    if position is None:
        return "finished"
    field_size = result.field_size_cat or result.field_size_overall
    return f"P{position} / {field_size}" if field_size else f"P{position}"


def _subtitle(result: RaceResult) -> str:
    bits = []
    if result.category:
        bits.append(f"Cat {result.category}")
    if result.race_type:
        bits.append(result.race_type)
    if result.distance_km:
        bits.append(f"{result.distance_km:.1f} km")
    if result.started_at:
        bits.append(result.started_at.strftime("%-d %b"))
    return " · ".join(bits)


def _power_lines(result: RaceResult) -> list[str]:
    lines = []
    primary = []
    if result.avg_power:
        primary.append(f"{result.avg_power} W")
    if result.wkg:
        primary.append(f"{result.wkg:.1f} W/kg")
    if result.np:
        primary.append(f"NP {result.np}")
    if primary:
        lines.append("    " + " · ".join(primary))

    peaks = [
        (f"20m {result.peak_20m} W", result.peak_20m),
        (f"5m {result.peak_5m} W", result.peak_5m),
        (f"1m {result.peak_1m} W", result.peak_1m),
    ]
    shown = [text for text, value in peaks if value]
    if shown:
        lines.append("    " + "  ·  ".join(shown))
    return lines


def _title(result: RaceResult) -> str:
    title = result.event_title or f"Race {result.race_id}"
    if result.route:
        return f"{title} — {result.route}"
    return title


def _footer(result: RaceResult) -> str:
    """Review state, any flags, and the race id `/recheck` and `/race` take."""
    parts = [STATUS_FOOTERS.get(result.status, "")]
    shown = [f for f in result.flags if f is not Flag.DISQUALIFIED]
    extra = [FLAG_LABELS[f] for f in shown if f in FLAG_LABELS]
    if result.status is Status.DQ and result.extra_flags:
        extra.append(result.extra_flags[0])
    if extra:
        parts.append(", ".join(extra))
    parts.append(f"race {result.race_id}")
    return " · ".join(part for part in parts if part)


def render_card(
    stored: StoredResult,
    *,
    others: list[StoredResult] | None = None,
    pbs: list[str] | None = None,
    milestones: list[str] | None = None,
    rivalries: list[str] | None = None,
    field: list[str] | None = None,
    segments: list[str] | None = None,
) -> Card:
    """Build the card for one member's finish."""
    result = stored.result
    lines: list[str] = []

    score = _score_line(result)
    placing = _placing(result)
    lines.append(f"    {placing:<24}{score}".rstrip())

    gap = format_gap(result.gap_to_winner_s)
    if gap and result.status is not Status.DQ:
        lines.append(f"    {gap} to winner")

    power = _power_lines(result)
    if power:
        lines.append("")
        lines.extend(power)

    if field:
        lines.append("")
        lines.extend(f"    📊 {line}" for line in field)

    if pbs:
        lines.append("")
        lines.append("    🔥 PB  " + "  ·  ".join(pbs))

    if segments:
        lines.append("")
        lines.extend(f"    {line if line.startswith('👑') else '⛰️ ' + line}"
                     for line in segments)

    if milestones:
        lines.append("")
        lines.append("    🏅 " + "  ·  ".join(milestones))

    beat = beat_line(result, others or [])
    if beat or rivalries:
        lines.append("")
    if beat:
        lines.append(f"    {beat}")
    for line in rivalries or []:
        lines.append(f"    ⚔️ {line}")

    bits = [stored.member.display_name, placing]
    if result.wkg:
        bits.append(f"{result.wkg:.1f} W/kg")
    if pbs:
        bits.append(f"🔥 {len(pbs)} PB{'s' if len(pbs) > 1 else ''}")
    if milestones:
        bits.append(f"🏅 {milestones[0]}")
    bits.append(STATUS_FOOTERS.get(result.status, ""))
    return Card(
        title=_title(result),
        subtitle=_subtitle(result),
        lines=lines,
        footer=_footer(result),
        colour=COLOURS.get(result.status, 0x9AA0A6),
        url=event_url(result.race_id),
        summary=" · ".join(b for b in bits if b),
    )


def group_order(results: list[StoredResult]) -> list[StoredResult]:
    """Members in one race, first to last. Finish time is the fair comparison
    across categories; a DQ goes to the bottom."""

    def key(stored: StoredResult) -> tuple[int, float, int]:
        result = stored.result
        return (
            result.status is Status.DQ,
            result.finish_time_s if result.finish_time_s else float("inf"),
            position(result) or 10_000,
        )

    return sorted(results, key=key)


def group_lines(results: list[StoredResult]) -> list[str]:
    ordered = group_order(results)
    leader = next(
        (s.result.finish_time_s for s in ordered if s.result.status is not Status.DQ), None
    )
    lines = []
    for index, stored in enumerate(ordered, start=1):
        result = stored.result
        name = stored.member.display_name[:14]
        if result.status is Status.DQ:
            lines.append(f"    {index}. {name:<15}DQ")
            continue
        cat = f"Cat {result.category} " if result.category else ""
        field = result.field_size_cat or result.field_size_overall
        place = position(result)
        placing = f"P{place}/{field}" if place and field else (f"P{place}" if place else "")
        behind = ""
        if index > 1 and leader and result.finish_time_s:
            behind = f"  +{_clock(result.finish_time_s - leader)}"
        lines.append(f"    {index}. {name:<15}{cat}{placing}{behind}".rstrip())
    return lines


def render_group_card(results: list[StoredResult]) -> Card:
    """One card for a race several members rode, in the order they finished."""
    first = group_order(results)[0]
    result, leader_name = first.result, first.member.display_name
    return Card(
        title=f"👥 {_title(result)}",
        subtitle=_subtitle(result),
        lines=group_lines(results),
        footer=f"{len(results)} members · race {result.race_id}",
        colour=0x5865F2,
        url=event_url(result.race_id),
        summary=f"{len(results)} members raced · first home: {leader_name}",
    )


@dataclass(slots=True)
class DigestRow:
    name: str
    races: int
    points: float
    best: int | None
    category: str = ""
    """The category of the best finish."""


def render_digest(
    week_start: datetime,
    week_end: datetime,
    rows: list[DigestRow],
    *,
    wins: list[str],
    podiums: list[str],
    pbs: list[str],
    group_races: int,
    mixed: bool = False,
) -> Card:
    """The Monday recap of the week before. `mixed`: the week's races came from
    more than one category, so each best finish says which."""
    total = sum(row.races for row in rows)
    summary = f"    {_plural(total, 'race')} by {_plural(len(rows), 'rider')}"
    if group_races:
        summary += f" · {group_races} raced together"
    lines = [summary, ""]
    for row in sorted(rows, key=lambda r: (-r.races, -r.points)):
        bits = [_plural(row.races, "race")]
        if row.best:
            bits.append("best " + labels.place(row.best, row.category, mixed, sep=" Cat "))
        if row.points:
            bits.append(f"{row.points:+.0f} pts")
        lines.append(f"    {row.name[:14]:<15}" + " · ".join(bits))
    highlights = (("🏆", "Wins", wins), ("🥉", "Podiums", podiums), ("🔥", "PBs", pbs))
    for icon, label, items in highlights:
        if items:
            lines += ["", f"    {icon} {label}: " + "; ".join(items)]
    return Card(
        title=f"📅 Week {week_start:%V} recap",
        subtitle=f"{week_start:%-d %b} – {week_end:%-d %b}",
        lines=lines,
        footer="ZRacing Reports · weekly",
        colour=0x2B2D31,
    )


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _clock(seconds: float) -> str:
    seconds = round(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"
