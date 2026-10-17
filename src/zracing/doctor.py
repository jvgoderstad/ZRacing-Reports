"""`zracing doctor` — is everything set up?

One pass over every moving part, each line saying what is wrong and what to do
about it, so setup is "run doctor, fix the first FAIL, repeat" rather than
reading logs. It only reads: nothing is posted, written or registered.

    Settings        every variable the poller and setup need
    Supabase        the key is the secret one, and the tables exist
    Season          which one is running
    Webhooks        both URLs resolve to a real webhook
    Discord         bot token, guild membership, and the Vercel endpoint —
                    including whether Vercel holds the right public key
    ZwiftPower      with --zwift-id: login works, and what it sees

Runs locally against `.env`, or in Actions as the first step of `setup.yml`.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import httpx

from zracing.config import Config, utcnow
from zracing.seasons import current_season

TABLES = ("members", "races", "results", "poller_state")

OK, WARN, FAIL, SKIP = "OK", "WARN", "FAIL", "SKIP"


@dataclass(slots=True)
class Report:
    lines: list[tuple[str, str, str]] = field(default_factory=list)
    failed: bool = False
    _out: Callable[[str], None] = print

    def section(self, name: str) -> None:
        self._out(f"\n{name}")

    def add(self, level: str, message: str, fix: str = "") -> None:
        self.failed |= level == FAIL
        self._out(f"  {level:<5} {message}")
        if fix and level in (FAIL, WARN):
            self._out(f"        → {fix}")


def run(config: Config, zwift_id: int | None = None, out: Callable[[str], None] = print) -> bool:
    """Run every check. True when nothing failed."""
    report = Report(_out=out)
    _settings(config, report)
    _supabase(config, report)
    _season(config, report)
    _webhooks(config, report)
    _discord(config, report)
    _zwiftpower(config, zwift_id, report)
    out("")
    out("All good." if not report.failed else "Fix the first FAIL above and run again.")
    return not report.failed


# -- settings -----------------------------------------------------------------

REQUIRED = {
    "ZWIFTPOWER_USERNAME": "a separate ZwiftPower account, not the one you race on",
    "ZWIFTPOWER_PASSWORD": "",
    "SUPABASE_URL": "Supabase → Project Settings → API",
    "SUPABASE_KEY": "Supabase → Project Settings → API Keys → secret / service_role",
    "RESULTS_WEBHOOK_URL": "results channel → Edit Channel → Integrations → Webhooks",
    "DISCORD_BOT_TOKEN": "developer portal → Bot → Reset Token",
    "DISCORD_GUILD_ID": "Discord → right-click the server → Copy Server ID",
}


def _settings(config: Config, report: Report) -> None:
    report.section("Settings")
    missing = config.missing(*REQUIRED)
    for name in missing:
        report.add(FAIL, f"{name} is not set", REQUIRED[name] or "")
    if not missing:
        report.add(OK, "all required settings present")
    if not config.alerts_webhook_url:
        report.add(
            WARN,
            "ALERTS_WEBHOOK_URL is not set — alerts will go to the results channel",
            "optional; a webhook in a private channel keeps alerts out of the results",
        )


# -- supabase -----------------------------------------------------------------


def key_role(key: str) -> str:
    """Which Supabase key this is: 'secret', 'publishable', or 'unknown'."""
    if key.startswith("sb_secret_"):
        return "secret"
    if key.startswith("sb_publishable_"):
        return "publishable"
    parts = key.split(".")
    if len(parts) == 3:  # legacy JWT keys carry their role
        try:
            claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
        except ValueError:
            return "unknown"
        return {"service_role": "secret", "anon": "publishable"}.get(claims.get("role"), "unknown")
    return "unknown"


def _supabase(config: Config, report: Report) -> None:
    report.section("Supabase")
    if config.missing("supabase_url", "supabase_key"):
        report.add(SKIP, "not configured")
        return

    role = key_role(config.supabase_key)
    if role == "publishable":
        report.add(
            FAIL,
            "SUPABASE_KEY is the publishable/anon key — RLS blocks it from every table",
            "use the secret (service_role) key instead",
        )
        return
    if role == "unknown":
        report.add(WARN, "could not tell which kind of key SUPABASE_KEY is")

    try:
        from supabase import create_client

        db = create_client(config.supabase_url, config.supabase_key)
    except Exception as exc:
        report.add(FAIL, f"cannot create a client: {exc}", "check SUPABASE_URL")
        return

    missing = []
    for table in TABLES:
        try:
            db.table(table).select("*").limit(1).execute()
        except Exception as exc:
            missing.append(table)
            report.add(FAIL, f"table `{table}`: {_short(exc)}")
    if missing:
        report.add(
            FAIL,
            "schema incomplete",
            "paste db/schema.sql into Supabase → SQL Editor and run it (safe to re-run)",
        )
        return
    report.add(OK, f"connected, all {len(TABLES)} tables present")

    members = db.table("members").select("display_name").execute().data or []
    if members:
        names = ", ".join(sorted(m["display_name"] for m in members))
        report.add(OK, f"{len(members)} linked: {names}")
    else:
        report.add(WARN, "nobody is linked yet", "each member runs /link <zwift-id> in Discord")


# -- season -------------------------------------------------------------------


def _season(config: Config, report: Report) -> None:
    report.section("Season")
    season = current_season(config)
    if season is None:
        report.add(WARN, f"Season 1 starts {config.season_start:%d %b %Y}", "or set SEASON_START")
        return
    report.add(
        OK,
        f"{season.name}: {season.starts_at:%d %b} → {season.ends_at:%d %b}, "
        f"{season.days_remaining} days left",
    )


# -- webhooks -----------------------------------------------------------------


def _webhooks(config: Config, report: Report) -> None:
    report.section("Webhooks")
    for name, url in (
        ("RESULTS_WEBHOOK_URL", config.results_webhook_url),
        ("ALERTS_WEBHOOK_URL", config.alerts_webhook_url),
    ):
        if not url:
            report.add(SKIP, f"{name} not set")
            continue
        try:
            response = httpx.get(url, timeout=15.0)  # GET reads the webhook, posts nothing
        except httpx.HTTPError as exc:
            report.add(FAIL, f"{name}: {_short(exc)}")
            continue
        if response.status_code != 200:
            report.add(
                FAIL,
                f"{name}: Discord says {response.status_code}",
                "the webhook was deleted or the URL is mistyped — copy it again",
            )
            continue
        hook = response.json()
        report.add(OK, f"{name}: “{hook.get('name')}” in channel {hook.get('channel_id')}")


# -- discord ------------------------------------------------------------------


def _discord(config: Config, report: Report) -> None:
    from zracing.discord_app import DiscordError, _call, application

    report.section("Discord")
    if not config.discord_bot_token:
        report.add(SKIP, "DISCORD_BOT_TOKEN not set")
        return
    try:
        app = application(config.discord_bot_token)
    except (DiscordError, httpx.HTTPError) as exc:
        report.add(FAIL, f"bot token rejected: {_short(exc)}", "reset the token in the portal")
        return
    report.add(OK, f"application “{app.get('name')}” ({app['id']})")

    if config.discord_guild_id:
        try:
            guild = _call("GET", f"/guilds/{config.discord_guild_id}", config.discord_bot_token)
            report.add(OK, f"bot is in “{guild.get('name')}”")
        except (DiscordError, httpx.HTTPError):
            report.add(
                FAIL,
                f"bot is not in guild {config.discord_guild_id}",
                "invite it: portal → OAuth2 → URL Generator → scopes `bot` and "
                "`applications.commands`",
            )

    endpoint = app.get("interactions_endpoint_url")
    if not endpoint:
        report.add(
            WARN,
            "no Interactions Endpoint URL — slash commands will not work",
            "deploy to Vercel, then run the setup workflow with interactions_url set",
        )
        return
    try:
        status = httpx.get(endpoint, timeout=15.0).json()
    except (httpx.HTTPError, ValueError) as exc:
        report.add(FAIL, f"{endpoint}: {_short(exc)}", "is the Vercel deployment live?")
        return
    if status.get("public_key") != app.get("verify_key"):
        report.add(
            FAIL,
            "Vercel's DISCORD_PUBLIC_KEY does not match this application",
            f"set it to {app.get('verify_key')} in Vercel and redeploy",
        )
    missing = status.get("missing") or []
    if missing:
        report.add(
            FAIL,
            f"Vercel: {'; '.join(missing)}",
            "Vercel → project → Settings → Environment Variables, then redeploy",
        )
    if status.get("public_key") == app.get("verify_key") and not missing:
        report.add(OK, f"interactions endpoint configured: {endpoint}")


# -- zwiftpower ---------------------------------------------------------------


def _zwiftpower(config: Config, zwift_id: int | None, report: Report) -> None:
    report.section("ZwiftPower")
    if config.missing("zwiftpower_username", "zwiftpower_password"):
        report.add(SKIP, "credentials not set")
        return
    if zwift_id is None:
        report.add(SKIP, "login not tested", "pass --zwift-id <id> to log in and fetch a rider")
        return

    try:
        from zracing import keyring_env
        from zracing.providers import mapping
        from zracing.providers.zwiftpower import _fetch_profile

        keyring_env.install()
    except ImportError as exc:
        report.add(FAIL, f"poller dependencies missing: {exc}", "pip install '.[poller]'")
        return

    try:
        payload = _fetch_profile(zwift_id)
    except Exception as exc:
        report.add(FAIL, f"login or fetch failed: {type(exc).__name__}: {_short(exc)}")
        return
    rows = payload.get("data") or []
    if not rows:
        report.add(
            FAIL,
            f"logged in, but rider {zwift_id} has no ZwiftPower results",
            "check the id — it is the number in the rider's ZwiftPower profile URL",
        )
        return
    report.add(OK, f"logged in, {len(rows)} races for {zwift_id}; most recent:")
    cutoff = utcnow() - timedelta(hours=config.backfill_window_hours)
    # ZwiftPower's race log is not in date order, so sort before taking the top.
    detections = [
        detection
        for row in rows
        if (detection := mapping.detection_from_profile_row(row, zwift_id)) is not None
    ]
    detections.sort(key=lambda d: d.started_at or datetime.min.replace(tzinfo=UTC), reverse=True)
    for detection in detections[:5]:
        when = f"{detection.started_at:%Y-%m-%d}" if detection.started_at else "?"
        age = ""
        if detection.started_at and detection.started_at > cutoff:
            age = "  ← inside the backfill window, would be carded"
        report.add("", f"  {detection.race_id:>8}  {when}  {detection.event_title[:44]}{age}")


def _short(exc: object) -> str:
    return str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__
