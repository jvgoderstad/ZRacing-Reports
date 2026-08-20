"""The card.

Readable on a phone. Two power lines maximum; everything else lives behind
`/profile`. Rendering is pure — a `Card` is built from stored state and only
turned into a `discord.Embed` at the edge, which is what lets the layout be
tested without a gateway connection.

Phase 2 swaps one field: the points figure becomes `vELO ▲ +18 → 1547`. Same
layout, same code path, one branch in `_score_line`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from zracing.models import Flag, RaceResult, Status, StoredResult
from zracing.ratings.standings import ProfileSummary, beat_line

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

    def as_text(self) -> str:
        """Plain-text rendering — used by `--dry-run` and by the tests."""
        body = "\n".join(line for line in self.lines if line is not None)
        return f"🏁  {self.title}\n    {self.subtitle}\n\n{body}\n    {self.footer}"

    def to_embed_dict(self) -> dict:
        """The card as Discord's wire format.

        Both front ends post the same JSON: the gateway client wraps it in a
        `discord.Embed`, the webhook publisher sends it straight over REST.
        """
        return {
            "title": self.title,
            "description": "\n".join([self.subtitle, "", *self.lines]),
            "color": self.colour,
            "footer": {"text": self.footer},
        }

    def to_embed(self):  # pragma: no cover - thin adapter over discord.py
        import discord

        return discord.Embed.from_dict(self.to_embed_dict())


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
    footer = STATUS_FOOTERS.get(result.status, "")
    shown = [f for f in result.flags if f is not Flag.DISQUALIFIED]
    extra = [FLAG_LABELS[f] for f in shown if f in FLAG_LABELS]
    if result.status is Status.DQ and result.extra_flags:
        extra.append(result.extra_flags[0])
    return f"{footer} · {', '.join(extra)}" if extra else footer


def render_card(
    stored: StoredResult,
    *,
    others: list[StoredResult] | None = None,
    summary: ProfileSummary | None = None,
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

    context: list[str] = []
    beat = beat_line(result, others or [])
    if beat:
        context.append(beat)
    if summary and summary.rank:
        races = summary.standing.races
        context.append(f"Season: {ordinal(summary.rank)}, {races} race{'' if races == 1 else 's'}")
    if context:
        lines.append("")
        lines.append("    " + "  ·  ".join(context))

    return Card(
        title=_title(result),
        subtitle=_subtitle(result),
        lines=lines,
        footer=_footer(result),
        colour=COLOURS.get(result.status, 0x9AA0A6),
    )
