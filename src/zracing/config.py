"""Runtime configuration, read from the environment.

Every field has a default that lets the test suite and `zracing dry-run` work
without a single secret set. What each command actually needs is checked where
it runs — `zracing doctor` reports all of it in one place.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, fields
from datetime import UTC, datetime, timedelta


def utcnow() -> datetime:
    return datetime.now(UTC)


def _env(name: str) -> str | None:
    raw = os.environ.get(name)
    return raw.strip() if raw and raw.strip() else None


def _parse(raw: str, default: object) -> object:
    """Read one env value as the type of its default."""
    if isinstance(default, bool):
        return raw.lower() in {"1", "true", "yes", "on"}
    if isinstance(default, int):
        return int(raw)
    if isinstance(default, float):
        return float(raw)
    if isinstance(default, datetime):
        parsed = datetime.fromisoformat(raw)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    if isinstance(default, tuple):
        return tuple(float(part) for part in raw.split(",") if part.strip())
    return raw


@dataclass(slots=True)
class Config:
    """One field per environment variable: `results_webhook_url` <- RESULTS_WEBHOOK_URL."""

    # --- Discord -------------------------------------------------------------
    results_webhook_url: str = ""
    alerts_webhook_url: str = ""
    """Optional. Without it, alerts go to the results channel."""
    discord_public_key: str = ""
    """Read by the interactions endpoint on Vercel."""
    discord_bot_token: str = ""
    discord_guild_id: str = ""
    """Both only used by `zracing register` and `zracing doctor`."""

    public_url: str = "https://z-racing-reports.vercel.app"
    """Where the Vercel deployment lives. Cards and command replies embed images
    from `<public_url>/api/image`; empty falls back to text-only cards."""

    # --- storage -------------------------------------------------------------
    supabase_url: str = ""
    supabase_key: str = ""
    """The service role (secret) key. The publishable key is blocked by RLS."""

    # --- ZwiftPower ----------------------------------------------------------
    zwiftpower_username: str = ""
    zwiftpower_password: str = ""

    # --- polling -------------------------------------------------------------
    poll_interval_minutes: int = 60
    """Only used in messages; the cron in poll.yml is what actually schedules."""
    request_delay_s: float = 2.0
    """Pause between ZwiftPower requests. It is a free service with no published
    rate limit, which is not permission — requests go out one at a time."""
    max_backoff_s: float = 900.0
    backfill_window_hours: int = 48
    """How far back a race may be and still get a card. Stops a fresh link from
    dumping a rider's whole history into the channel."""
    history_days: int = 90
    """How far back a newly linked member's races are imported — stored for
    profiles, records, series tables and PBs, but never carded. 0 turns it off."""
    stats_window_days: int = 90
    """Profile, records, head-to-head and series tables count only races this
    recent, and say so on the card. 0 counts everything stored."""

    # --- revision ------------------------------------------------------------
    recheck_offsets_hours: tuple[float, ...] = (2.0, 8.0, 24.0)
    final_after_hours: float = 24.0

    # --- weekly digest -------------------------------------------------------
    digest_weekday: int = 0
    """When the weekly summary posts: 0 is Monday. Set DIGEST_WEEKDAY=-1 to turn
    it off."""
    digest_hour: int = 7
    """UTC hour from which the poll cycle posts it — the first cycle after."""
    monthly_awards: bool = True
    """Post last month's awards on the 1st, from DIGEST_HOUR."""

    # --- sign-ups ------------------------------------------------------------
    preview_hours: float = 1.0
    """A race some members signed up for gets a preview this long before it
    starts (with hourly polls, somewhere in the last hour), and a "who's in?"
    nudge as soon as a sign-up is seen before that. 0 turns both off."""
    zwift_follow: bool = True
    """Have the bot's Zwift account follow every member: ZwiftPower shows which
    events the riders an account follows signed up for, which is how sign-ups
    are found without reading every event's list."""

    @classmethod
    def from_env(cls) -> Config:
        values = {}
        for f in fields(cls):
            raw = _env(f.name.upper())
            if raw is not None:
                values[f.name] = _parse(raw, f.default)
        return cls(**values)

    @property
    def recheck_offsets(self) -> tuple[timedelta, ...]:
        return tuple(timedelta(hours=h) for h in self.recheck_offsets_hours)

    @property
    def final_after(self) -> timedelta:
        return timedelta(hours=self.final_after_hours)

    def missing(self, *names: str) -> list[str]:
        """The env var names, of those given, that are not set."""
        return [name.upper() for name in names if not getattr(self, name.lower())]
