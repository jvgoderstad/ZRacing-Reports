"""Runtime configuration, read from the environment.

Everything has a default that lets the test suite and the phase-1 dry run work
without a single secret set. Only the four values under "required at runtime"
have to be present before the bot connects to anything.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return int(raw) if raw not in (None, "") else default


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    return float(raw) if raw not in (None, "") else default


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw in (None, ""):
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _durations(name: str, default: tuple[int, ...]) -> tuple[timedelta, ...]:
    raw = os.environ.get(name)
    hours = tuple(float(h) for h in raw.split(",")) if raw else default
    return tuple(timedelta(hours=h) for h in hours)


@dataclass(slots=True)
class Config:
    # --- required at runtime -------------------------------------------------
    discord_token: str = ""
    discord_guild_id: int = 0
    results_channel_id: int = 0
    alerts_channel_id: int = 0

    # --- webhook transport (serverless deployment) ---------------------------
    results_webhook_url: str = ""
    alerts_webhook_url: str = ""

    # --- storage -------------------------------------------------------------
    supabase_url: str = ""
    supabase_key: str = ""

    # --- polling -------------------------------------------------------------
    poll_interval_minutes: int = 20
    request_delay_s: float = 2.0
    """Pause between ZwiftPower requests. It is a free service with no published
    rate limit, which is not permission — requests go out one at a time."""
    max_backoff_s: float = 900.0
    backfill_window_hours: int = 48
    """On first sight of a member, how far back a race may be and still get a
    card. Stops a fresh link from dumping a season of history into the channel."""

    # --- revision ------------------------------------------------------------
    recheck_offsets: tuple[timedelta, ...] = field(
        default_factory=lambda: _durations("RECHECK_OFFSETS_HOURS", (2.0, 8.0, 24.0))
    )
    final_after: timedelta = timedelta(hours=24)

    # --- ratings -------------------------------------------------------------
    clean_start: float = 5.0
    clean_max: float = 10.0
    clean_min: float = 0.0
    clean_gain: float = 0.08
    """Per clean finish. Slow by design — a season should move it, a race shouldn't."""
    clean_penalty_flagged: float = 0.75
    clean_penalty_dq: float = 1.50
    clean_exempt_missing_hr: bool = True
    """The brief's open question. A dead strap is not a moral failing, so by
    default a missing-HR flag is shown on the card but does not touch Clean."""

    season_length: timedelta = timedelta(weeks=6)

    # --- phase 2 -------------------------------------------------------------
    zwiftracing_enabled: bool = False

    @classmethod
    def from_env(cls) -> Config:
        return cls(
            discord_token=os.environ.get("DISCORD_TOKEN", ""),
            discord_guild_id=_int("DISCORD_GUILD_ID", 0),
            results_channel_id=_int("RESULTS_CHANNEL_ID", 0),
            alerts_channel_id=_int("ALERTS_CHANNEL_ID", 0),
            results_webhook_url=os.environ.get("RESULTS_WEBHOOK_URL", ""),
            alerts_webhook_url=os.environ.get("ALERTS_WEBHOOK_URL", ""),
            supabase_url=os.environ.get("SUPABASE_URL", ""),
            supabase_key=os.environ.get("SUPABASE_KEY", ""),
            poll_interval_minutes=_int("POLL_INTERVAL_MINUTES", 20),
            request_delay_s=_float("REQUEST_DELAY_S", 2.0),
            max_backoff_s=_float("MAX_BACKOFF_S", 900.0),
            backfill_window_hours=_int("BACKFILL_WINDOW_HOURS", 48),
            recheck_offsets=_durations("RECHECK_OFFSETS_HOURS", (2.0, 8.0, 24.0)),
            final_after=timedelta(hours=_float("FINAL_AFTER_HOURS", 24.0)),
            clean_gain=_float("CLEAN_GAIN", 0.08),
            clean_penalty_flagged=_float("CLEAN_PENALTY_FLAGGED", 0.75),
            clean_penalty_dq=_float("CLEAN_PENALTY_DQ", 1.50),
            clean_exempt_missing_hr=_bool("CLEAN_EXEMPT_MISSING_HR", True),
            zwiftracing_enabled=_bool("ZWIFTRACING_ENABLED", False),
        )

    def missing_required(self) -> list[str]:
        required = {
            "DISCORD_TOKEN": self.discord_token,
            "DISCORD_GUILD_ID": self.discord_guild_id,
            "RESULTS_CHANNEL_ID": self.results_channel_id,
            "SUPABASE_URL": self.supabase_url,
            "SUPABASE_KEY": self.supabase_key,
            "ZWIFTPOWER_USERNAME": os.environ.get("ZWIFTPOWER_USERNAME", ""),
            "ZWIFTPOWER_PASSWORD": os.environ.get("ZWIFTPOWER_PASSWORD", ""),
        }
        return [name for name, value in required.items() if not value]

    def missing_for_poll(self) -> list[str]:
        """What one scheduled poll cycle needs. No Discord token, no gateway."""
        required = {
            "RESULTS_WEBHOOK_URL": self.results_webhook_url,
            "SUPABASE_URL": self.supabase_url,
            "SUPABASE_KEY": self.supabase_key,
            "ZWIFTPOWER_USERNAME": os.environ.get("ZWIFTPOWER_USERNAME", ""),
            "ZWIFTPOWER_PASSWORD": os.environ.get("ZWIFTPOWER_PASSWORD", ""),
        }
        return [name for name, value in required.items() if not value]


def utcnow() -> datetime:
    return datetime.now(UTC)
