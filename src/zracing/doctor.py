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


def run(config: Config, zwift_id: int | None = None, out: Callable[[str], None] = print,
        event_search: str = "") -> bool:
    """Run every check. True when nothing failed."""
    report = Report(_out=out)
    _settings(config, report)
    _supabase(config, report)
    _webhooks(config, report)
    _discord(config, report)
    _zwiftpower(config, zwift_id, report, event_search)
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


def _zwiftpower(config: Config, zwift_id: int | None, report: Report,
                event_search: str = "") -> None:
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
        _login_trace(report, zwift_id)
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
    _signups(config, report)
    if event_search:
        _find_signup(config, report, zwift_id, event_search)


def _signups(config: Config, report: Report) -> None:
    """What the sign-up posts run on: the upcoming list, the races on it in a
    series the members raced lately, and which members the Zwift account follows."""
    from zracing.config import utcnow
    from zracing.providers import mapping
    from zracing.providers.zwiftpower import _fetch_upcoming
    from zracing.signups import candidates, series

    try:
        rows = _fetch_upcoming().get("data") or []
    except Exception as exc:
        report.add(WARN, f"upcoming events: {_short(exc)}")
        return
    events = [e for row in rows if isinstance(row, dict)
              and (e := mapping.upcoming_from_row(row)) is not None]
    races = [e for e in events if e.is_race]
    try:
        from zracing.storage.supabase_store import SupabaseStore

        store = SupabaseStore.connect(config.supabase_url, config.supabase_key)
        members = store.list_members()
        keys = series(store.all_results(), utcnow())
    except Exception as exc:
        report.add(WARN, f"sign-ups: store not read: {_short(exc)}")
        return
    picked = candidates(events, keys, (), utcnow(),
                        timedelta(hours=config.preview_hours + 1))
    report.add(OK if events else WARN,
               f"sign-ups: {len(events)} upcoming events, {len(races)} races, "
               f"{len(picked)} in the {len(keys)} series members raced lately")
    for event in picked[:6]:
        report.add("", f"  {event.event_id} {event.start:%a %H:%M} {event.title[:70]}")
    if not config.zwift_follow:
        return
    try:
        from zracing.providers.zwift import ZwiftClient

        with ZwiftClient(config.zwiftpower_username, config.zwiftpower_password) as client:
            client.login()
            following = client.followees()
    except Exception as exc:
        report.add(WARN, f"Zwift follows not checked: {_short(exc)}")
        return
    status = {m.display_name: following.get(m.zwift_id, "not followed") for m in members}
    done = sum(1 for s in status.values() if s == "IS_FOLLOWING")
    report.add(OK if done == len(members) else WARN,
               f"the Zwift account follows {done} of {len(members)} members",
               "" if done == len(members) else
               "pending ones accept the follow request in the Companion app")
    for name, state in status.items():
        if state != "IS_FOLLOWING":
            report.add("", f"  {name}: {state}")


SEARCH_LIMIT = 40


def _find_signup(config: Config, report: Report, zwift_id: int, search: str) -> None:
    """Upcoming events whose title contains `search`, and whether the rider is
    on their sign-up lists: what ZwiftPower says when a sign-up goes unseen."""
    import time

    from zracing.providers.zwiftpower import _fetch_json, _fetch_upcoming

    rows = [r for r in _fetch_upcoming().get("data") or []
            if isinstance(r, dict) and search.lower() in str(r.get("t") or "").lower()]
    report.add("", f"  events matching {search!r}: {len(rows)}"
                   + (f" (reading the first {SEARCH_LIMIT})" if len(rows) > SEARCH_LIMIT else ""))
    found = 0
    found_ids: list[str] = []
    for row in sorted(rows, key=lambda r: int(r.get("tm") or 0))[:SEARCH_LIMIT]:
        event_id = row.get("zid") or row.get("DT_RowId")
        try:
            signups = _fetch_json(
                f"https://zwiftpower.com/cache3/results/{event_id}_signups.json").get("data") or []
        except Exception as exc:
            report.add(WARN, f"signups {event_id}: {_short(exc)}")
            continue
        time.sleep(1)
        ids = {int(s.get("zwid") or 0) for s in signups if isinstance(s, dict)}
        if zwift_id not in ids:
            continue
        found += 1
        found_ids.append(str(event_id))
        report.add("", f"  {event_id} {str(row.get('t'))[:60]!r} tm={row.get('tm')} "
                       f"f_t={row.get('f_t')!r} friends={row.get('friends')} "
                       f"f_list={_sketch(row.get('f_list'))[:120]} tent={row.get('tent')} "
                       f"tent_list={_sketch(row.get('tent_list'))[:80]} "
                       f"signups={row.get('signups')!r} ({len(signups)} listed)")
    report.add(OK if found else WARN, f"rider {zwift_id} is signed up for {found} of them")
    if found_ids:
        _zwift_view(config, report, found_ids)


FOLLOWEE_KEYS = ("followeeSignedUpCount", "followeeEntrantCount", "followeeJoinedCount",
                 "totalSignedUpCount", "invisibleToNonParticipants")


def _zwift_view(config: Config, report: Report, event_ids: list[str]) -> None:
    """The same events as Zwift shows them to the bot's account, followee
    counts included: ZwiftPower's friends count does not follow them."""
    from zracing.providers.zwift import ZwiftClient

    try:
        with ZwiftClient(config.zwiftpower_username, config.zwiftpower_password) as client:
            client.login()
            for event_id in event_ids:
                event = client.event(event_id)
                counts = {k: event.get(k) for k in FOLLOWEE_KEYS}
                subgroups = [{k: g.get(k) for k in ("subgroupLabel", *FOLLOWEE_KEYS) if k in g}
                             for g in event.get("eventSubgroups") or [] if isinstance(g, dict)]
                report.add("", f"  zwift {event_id}: {counts} subgroups={subgroups}"[:700])
    except Exception as exc:
        report.add(WARN, f"zwift event view: {_short(exc)}")


PAGE_MESSAGES = (r'class="error"[^>]*>(.*?)<', r"<h2[^>]*>(.*?)</h2>",
                 r'class="message-content"[^>]*>(.*?)<', r'id="message"[^>]*>(.*?)</div>')
"""Where phpBB puts what went wrong on a page."""


def _login_trace(report: Report, zwift_id: int) -> None:
    """Why a ZwiftPower login failed: each hop of the login, by host and path
    only (codes and tokens stay out of the log), where it ended up, what that
    page says, and whether the session can read a profile regardless."""
    import re

    try:
        from zpdatafetch import ZP

        from zracing.providers.zwiftpower import HOME, login_link

        zp = ZP()
        zp.init_client()
        zp.login_url(login_link(zp._client.get(HOME).text))
        report.add("", f"  login starts at {zp.login_url().split('?')[0]}")
        try:
            zp.login()
        except Exception as exc:
            report.add("", f"  login: {type(exc).__name__}")
        response = getattr(zp, "login_response", None)
        client = getattr(zp, "_client", None)
        if response is not None:
            hops = [*getattr(response, "history", []), response]
            for hop in hops:
                url = hop.url
                report.add("", f"  hop {hop.status_code} {url.host}{url.path}")
            text = response.text or ""
            title = re.search(r"<title>(.*?)</title>", text, re.S | re.I)
            shown = title.group(1).strip() if title else "-"
            report.add("", f"  final page title: {shown[:120]}")
            for pattern in PAGE_MESSAGES:
                for found in re.findall(pattern, text, re.S | re.I)[:3]:
                    words = " ".join(re.sub(r"<[^>]+>", " ", found).split())
                    report.add("", f"  page says: {words[:160]}")
            report.add("", f"  login form on final page: {'yes' if '<form' in text else 'no'}")
        if client is not None:
            names = sorted(client.cookies.keys())
            user = next((client.cookies.get(n) for n in names if n.endswith("_u")), None)
            who = "anonymous (1)" if user in (None, "1") else "set"
            report.add("", f"  cookies: {', '.join(names)[:200]}; phpBB user id {who}")
            from zpdatafetch import Cyclist

            got = client.get(f"{Cyclist._url}{zwift_id}{Cyclist._url_end}")
            kind = "json" if got.text[:1] in "{[" else "not json"
            report.add("", f"  profile fetch anyway: {got.status_code}, {kind}, "
                           f"{len(got.text)} bytes")
    except Exception as exc:
        report.add(WARN, f"login trace failed: {type(exc).__name__}: {_short(exc)}")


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
