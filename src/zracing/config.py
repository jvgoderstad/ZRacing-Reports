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

    # --- storage -------------------------------------------------------------
    supabase_url: str = ""
    supabase_key: str = ""
    """The service role (secret) key. The publishable key is blocked by RLS."""

    # --- ZwiftPower ----------------------------------------------------------
    zwiftpower_username: str = ""
    zwiftpower_password: str = ""

    # --- polling -------------------------------------------------------------
    poll_interval_minutes: int = 20
    """Only used in messages; the cron in poll.yml is what actually schedules."""
    request_delay_s: float = 2.0
    """Pause between ZwiftPower requests. It is a free service with no published
    rate limit, which is not permission — requests go out one at a time."""
    max_backoff_s: float = 900.0
    backfill_window_hours: int = 48
    """How far back a race may be and still get a card. Stops a fresh link from
    dumping a season of history into the channel."""

    # --- revision ------------------------------------------------------------
    recheck_offsets_hours: tuple[float, ...] = (2.0, 8.0, 24.0)
    final_after_hours: float = 24.0

    # --- seasons -------------------------------------------------------------
    season_start: datetime = datetime(2026, 8, 20, tzinfo=UTC)
    """Season 1 starts here; every later season follows on with no gap."""
    season_weeks: int = 6

    # --- ratings -------------------------------------------------------------
    clean_start: float = 5.0
    clean_max: float = 10.0
    clean_min: float = 0.0
    clean_gain: float = 0.08
    """Per clean finish. Slow by design — a season should move it, a race shouldn't."""
    clean_penalty_flagged: float = 0.75
    clean_penalty_dq: float = 1.50
    clean_exempt_missing_hr: bool = True
    """A dead strap is not a moral failing, so by default a missing-HR flag is
    shown on the card but does not touch Clean."""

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

    @property
    def season_length(self) -> timedelta:
        return timedelta(weeks=self.season_weeks)

    def missing(self, *names: str) -> list[str]:
        """The env var names, of those given, that are not set."""
        return [name.upper() for name in names if not getattr(self, name.lower())]
