"""`zracing doctor` — is everything set up?

One pass over every moving part, each line saying what is wrong and what to do
about it, so setup is "run doctor, fix the first FAIL, repeat" rather than
reading logs. It only reads: nothing is posted, written or registered.

    Settings        every variable the poller and setup need
    Supabase        the key is the secret one, and the tables exist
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

TABLES = ("members", "races", "results", "poller_state", "field_powers", "segments",
          "segment_efforts")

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
    _fields(report, rows[0], detections[0].race_id if detections else None)
    _formats(report, rows)
    for kind in ("", "Group ride"):
        latest = next((d for d in detections if (d.race_type or "") == kind), None)
        if latest:
            _segments(report, latest.race_id, kind or "race")
    _signups(report, {zwift_id})


EVENT_LISTS = ("https://zwiftpower.com/cache3/lists/0_zwift_event_list_3.json",)
ZWIFT_UPCOMING = "https://us-or-rly101.zwift.com/api/public/events/upcoming"


def _signups(report: Report, zwift_ids: set[int]) -> None:
    """Where upcoming events and their sign-ups can be read: ZwiftPower's event
    lists, Zwift's public feed, and one event's sign-up rows (shape only)."""
    import time

    from zracing.providers.mapping import as_int
    from zracing.providers.zwiftpower import _fetch_json

    upcoming: list[str] = []
    for url in EVENT_LISTS:
        try:
            payload = _fetch_json(url)
        except Exception as exc:
            report.add(WARN, f"event list {url.rsplit('/', 1)[-1]}: {_short(exc)}")
            continue
        rows = payload.get("data") or []
        report.add("", f"  event list {url.rsplit('/', 1)[-1]}: {len(rows)} events, "
                       f"keys {', '.join(sorted(payload))}")
        if rows and isinstance(rows[0], dict):
            report.add("", f"  event row: {_sketch(rows[0])[:400]}")
            report.add("", f"  event row fields: {', '.join(sorted(rows[0]))}")
            report.add("", f"  zwifters: {_sketch(payload.get('zwifters'))[:300]}")
            times = sorted(as_int(r.get("tm")) or 0 for r in rows)
            report.add("", f"  starts: {times[0]} .. {times[-1]} (now {int(time.time())})")
            friendly = [r for r in rows if as_int(r.get("friends")) or r.get("f_list")
                        or as_int(r.get("tent")) or r.get("tent_list")]
            report.add("", f"  events with friends signed up: {len(friendly)}")
            for r in friendly[:4]:
                report.add("", f"    {r.get('zid')} tm={r.get('tm')} friends={r.get('friends')} "
                               f"f_list={_sketch(r.get('f_list'))[:160]} "
                               f"tent={r.get('tent')} tent_list={_sketch(r.get('tent_list'))[:80]}")
            for key in ("f_t", "signups", "cats", "eid", "rid", "f", "fin", "recur"):
                report.add("", f"  {key}: {[r.get(key) for r in rows[:4]]}"[:200])
            upcoming += [str(r.get("zid") or r.get("DT_RowId") or "") for r in rows[:3]]
    try:
        import httpx

        events = httpx.get(ZWIFT_UPCOMING, headers={"Accept": "application/json"},
                           timeout=20).json()
        if isinstance(events, list):
            report.add("", f"  zwift upcoming: {len(events)} events; first: "
                           f"{_sketch(events[0])[:400] if events else '-'}")
            if events and isinstance(events[0], dict):
                report.add("", f"  zwift event fields: {', '.join(sorted(events[0]))}")
                starts = sorted(str(e.get("eventStart", "")) for e in events)
                report.add("", f"  zwift upcoming span: {starts[0]} .. {starts[-1]}")
                upcoming += [str(e.get("id")) for e in events[:3]]
        else:
            report.add("", f"  zwift upcoming: {_sketch(events)[:300]}")
    except Exception as exc:
        report.add(WARN, f"zwift upcoming: {_short(exc)}")

    for event_id in [e for e in dict.fromkeys(upcoming) if e][:3]:
        try:
            payload = _fetch_json(f"https://zwiftpower.com/cache3/results/{event_id}_signups.json")
        except Exception as exc:
            report.add(WARN, f"signups {event_id}: {_short(exc)}")
            continue
        rows = payload.get("data") or []
        mine = sum(1 for r in rows if isinstance(r, dict) and r.get("zwid") in zwift_ids)
        report.add("", f"  signups {event_id}: {len(rows)} riders ({mine} of the given rider), "
                       f"keys {', '.join(sorted(payload))}")
        if rows and isinstance(rows[0], dict):
            report.add("", f"  signup row fields: {', '.join(sorted(rows[0]))}")
            report.add("", f"  signup row: {_sketch(rows[0])[:400]}")


ROUTE_HINTS = ("route", "world", "map", "course", "laps", "distance", "rt", "f_t", "title")


def _fields(report: Report, profile_row: dict, race_id: str | None) -> None:
    """Which fields ZwiftPower sends, by name, with values only for the ones
    that might name the course: what to read when a card is missing something."""
    def hints(data: dict) -> str:
        found = {k: v for k, v in data.items() if k != "data" and not isinstance(v, (dict, list))
                 and any(h in k.lower() for h in ROUTE_HINTS)}
        found |= {k: v[0] for k, v in data.items() if isinstance(v, list) and v
                  and not isinstance(v[0], (dict, list))
                  and any(h in k.lower() for h in ROUTE_HINTS)}
        return ", ".join(f"{k}={str(v)[:40]!r}" for k, v in sorted(found.items())) or "none"

    report.add("", f"  profile row fields: {', '.join(sorted(profile_row))}")
    report.add("", f"  profile row course hints: {hints(profile_row)}")
    if race_id is None:
        return
    from zracing.providers.zwiftpower import _fetch_result_payload

    try:
        payload = _fetch_result_payload(int(race_id))
    except Exception as exc:
        report.add(WARN, f"race {race_id} fetch failed: {_short(exc)}")
        return
    rows = payload.get("data") or []
    report.add("", f"  race {race_id} top-level fields: {', '.join(sorted(payload))}")
    report.add("", f"  race {race_id} course hints: {hints(payload)}")
    if rows and isinstance(rows[0], dict):
        report.add("", f"  race row fields: {', '.join(sorted(rows[0]))}")
        report.add("", f"  race row course hints: {hints(rows[0])}")


def _segments(report: Report, race_id: str, kind: str) -> None:
    """The shape of an event's segment data (KOMs and sprints): a sample
    rider's segment fields and the named primes, never a whole payload."""
    from zracing.providers.zwiftpower import _fetch_json

    api = "https://zwiftpower.com/api3.php?do="
    try:
        rows = _fetch_json(f"{api}event_sprints&zid={race_id}").get("data") or []
    except Exception as exc:
        report.add(WARN, f"sprints for {kind} {race_id}: {_short(exc)}")
        rows = []
    report.add("", f"  {kind} {race_id} sprints: {len(rows)} riders")
    if rows and isinstance(rows[0], dict):
        row = rows[0]
        report.add("", f"  sprint row fields: {', '.join(sorted(row))}")
        for key in ("msec", "watts", "wkg"):
            report.add("", f"  sprint row {key}: {_sketch(row.get(key))[:300]}")
    category = str(rows[0].get("category") or "A") if rows else "A"
    for prime_type in ("msec", "elapsed"):
        url = f"{api}event_primes&zid={race_id}&category={category}&prime_type={prime_type}"
        try:
            payload = _fetch_json(url)
        except Exception as exc:
            report.add(WARN, f"primes {prime_type} for {kind} {race_id}: {_short(exc)}")
            continue
        segments = [(seg.get("sprint_id"), seg.get("lap"), seg.get("name"))
                     for seg in payload.get("data") or [] if isinstance(seg, dict)]
        report.add("", f"  primes {category}/{prime_type}: {segments}"[:600])


PRIVATE = {"name", "tname", "age", "weight", "height", "w"}
"""Rider details a payload sketch never prints."""


def _sketch(value: object, depth: int = 0) -> str:
    """A payload's shape: dict keys (a few), list lengths, sample leaves."""
    if isinstance(value, dict):
        if depth >= 4:
            return "{…}"
        items = list(value.items())
        shown = ", ".join(f"{k}: {'…' if k in PRIVATE else _sketch(v, depth + 1)}"
                          for k, v in items[:6])
        return "{" + shown + (f", … +{len(items) - 6}" if len(items) > 6 else "") + "}"
    if isinstance(value, list):
        if not value:
            return "[]"
        return f"[{len(value)}× {_sketch(value[0], depth + 1)}]"
    return repr(value)[:30]


def _formats(report: Report, rows: list[dict]) -> None:
    """Every race format tag (`f_t`) in the rider's log, with an example event:
    what decides how a race is labelled."""
    seen: dict[str, list] = {}
    for row in rows:
        tag = " ".join(sorted(set(str(row.get("f_t") or "").split()))) or "(none)"
        seen.setdefault(tag, []).append(str(row.get("event_title") or "")[:40])
    for tag, titles in sorted(seen.items(), key=lambda kv: -len(kv[1])):
        report.add("", f"  format {tag}: {len(titles)} races, e.g. {titles[0]!r}")


def _short(exc: object) -> str:
    return str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__
