"""ZwiftPower, behind the provider interface.

All network access goes through `zpdatafetch`; there is no scraping code in this
repo and there should never be. What lives here is politeness and shape: one
request at a time, a pause between them, exponential backoff on failure, and a
short-lived cache so five members in the same race cost one request rather than
five.

ZwiftPower publishes no rate limits. That is not permission.
"""

from __future__ import annotations

import html
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any

from zracing.config import Config
from zracing.models import (
    FieldPower,
    Member,
    RaceDetection,
    RaceResult,
    SegmentEffort,
    Signup,
    Upcoming,
)
from zracing.providers import mapping

log = logging.getLogger(__name__)

RESULT_CACHE_TTL_S = 300.0


class ProviderError(RuntimeError):
    """A fetch failed after backoff. The caller decides whether that is fatal."""


@dataclass(slots=True)
class _CacheEntry:
    rows: list[dict[str, Any]]
    event: dict[str, Any]
    fetched_at: float


class ZwiftPowerProvider:
    """Phase 1's only provider, and phase 2's source of flags and power."""

    name = "zwiftpower"

    def __init__(
        self,
        config: Config | None = None,
        *,
        profile_fetcher: Callable[[int], dict[str, Any]] | None = None,
        result_fetcher: Callable[[int], dict[str, Any]] | None = None,
        sprints_fetcher: Callable[[int], dict[str, Any]] | None = None,
        primes_fetcher: Callable[[int, str], dict[str, Any]] | None = None,
        events_fetcher: Callable[[], dict[str, Any]] | None = None,
        signups_fetcher: Callable[[int], dict[str, Any]] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._config = config or Config()
        self._sleep = sleep
        self._profile_fetcher = profile_fetcher or _fetch_profile
        self._result_fetcher = result_fetcher or _fetch_result_payload
        self._sprints_fetcher = sprints_fetcher or _fetch_sprints
        self._primes_fetcher = primes_fetcher or _fetch_primes
        self._events_fetcher = events_fetcher or _fetch_upcoming
        self._signups_fetcher = signups_fetcher or _fetch_signups
        self._cache: dict[str, _CacheEntry] = {}
        self._last_request_at = 0.0
        self._consecutive_failures = 0

    # -- interface ------------------------------------------------------------

    def poll_members(self, members: list[Member]) -> list[RaceDetection]:
        detections: list[RaceDetection] = []
        for member in members:
            try:
                payload = self._request(partial(self._profile_fetcher, member.zwift_id))
            except ProviderError as exc:
                log.warning("profile fetch failed for %s: %s", member.display_name, exc)
                continue
            rows = payload.get("data") or []
            for row in rows:
                detection = mapping.detection_from_profile_row(row, member.zwift_id)
                if detection is not None:
                    detections.append(detection)
        return detections

    def fetch_result(self, race_id: str, member: Member) -> RaceResult | None:
        entry = self._result_rows(race_id)
        if entry is None:
            return None
        row = mapping.find_rider_row(entry.rows, member.zwift_id)
        if row is None:
            # The member was in this race and is not in the field any more.
            # The poller reads that as a removal.
            return None
        category = mapping.category_letter(row)
        overall, in_cat = mapping.field_sizes(entry.rows, category)
        return mapping.result_from_result_row(
            row,
            race_id=race_id,
            zwift_id=member.zwift_id,
            field_size_overall=overall,
            field_size_cat=in_cat,
            event=entry.event,
        )

    def fetch_efforts(self, race_id: str, started_at: datetime | None, title: str,
                      zwift_ids: set[int]) -> list[SegmentEffort]:
        """The members' KOM and sprint times in one event: one request."""
        try:
            payload = self._request(partial(self._sprints_fetcher, int(race_id)))
        except (ProviderError, ValueError) as exc:
            log.warning("segment fetch failed for race %s: %s", race_id, exc)
            return []
        rows = [row for row in (payload.get("data") or []) if isinstance(row, dict)]
        return mapping.efforts_from_sprint_rows(rows, race_id=str(race_id),
                                                started_at=started_at, title=title,
                                                zwift_ids=zwift_ids)

    def fetch_segment_names(self, race_id: str, category: str = "A") -> dict[int, str]:
        """Names for an event's segments: one request, for one category."""
        try:
            payload = self._request(partial(self._primes_fetcher, int(race_id),
                                            category or "A"))
        except (ProviderError, ValueError) as exc:
            log.warning("segment names failed for race %s: %s", race_id, exc)
            return {}
        return mapping.segment_names(payload)

    def fetch_field(self, race_id: str, started_at: datetime | None) -> list[FieldPower]:
        """Everyone's power curve in one race. Free right after `fetch_result`
        for the same race: both read the one cached payload."""
        entry = self._result_rows(race_id)
        if entry is None:
            return []
        powers = (mapping.field_power_from_row(row, race_id=race_id, started_at=started_at)
                  for row in entry.rows)
        return [p for p in powers if p is not None]

    def fetch_upcoming(self) -> list[Upcoming]:
        """Every event of the next few days, with how many riders the bot's
        account follows signed up for each: one request."""
        try:
            payload = self._request(self._events_fetcher)
        except ProviderError as exc:
            log.warning("upcoming events fetch failed: %s", exc)
            return []
        events = (mapping.upcoming_from_row(row) for row in payload.get("data") or []
                  if isinstance(row, dict))
        return [event for event in events if event is not None]

    def fetch_signups(self, event_id: str) -> list[Signup] | None:
        """Everyone signed up for one event: one request. None when it failed."""
        try:
            # Once, no backoff: a list ZwiftPower has not opened yet answers
            # 403 for hours, and four tries with a login each cost a minute.
            payload = self._request(partial(self._signups_fetcher, int(event_id)), optional=True)
        except (ProviderError, ValueError) as exc:
            log.warning("signups fetch failed for event %s: %s", event_id, exc)
            return None
        rows = (mapping.signup_from_row(row) for row in payload.get("data") or []
                if isinstance(row, dict))
        return [row for row in rows if row is not None]

    # -- internals ------------------------------------------------------------

    def invalidate(self, race_id: str) -> None:
        """Drop a cached race so the next fetch goes to the source.

        Re-checks call this: a cached copy of a result is exactly what a
        re-check is trying to get past.
        """
        self._cache.pop(str(race_id), None)

    def _result_rows(self, race_id: str) -> _CacheEntry | None:
        cached = self._cache.get(str(race_id))
        if cached and time.monotonic() - cached.fetched_at < RESULT_CACHE_TTL_S:
            return cached
        try:
            payload = self._request(partial(self._result_fetcher, int(race_id)))
        except (ProviderError, ValueError) as exc:
            log.warning("result fetch failed for race %s: %s", race_id, exc)
            return None
        rows = [row for row in (payload.get("data") or []) if isinstance(row, dict)]
        event = {key: value for key, value in payload.items() if key != "data"}
        entry = _CacheEntry(rows=rows, event=event, fetched_at=time.monotonic())
        self._cache[str(race_id)] = entry
        return entry

    def _request(self, call: Callable[[], dict[str, Any]],
                 optional: bool = False) -> dict[str, Any]:
        """One request, sequentially, with a pause in front and backoff behind.
        An `optional` one is tried once and its failure says nothing about
        ZwiftPower's health."""
        gap = self._config.request_delay_s - (time.monotonic() - self._last_request_at)
        if gap > 0:
            self._sleep(gap)

        delay = self._config.request_delay_s
        last_error: Exception | None = None
        for attempt in range(1 if optional else 4):
            try:
                payload = call()
            except Exception as exc:  # zpdatafetch raises its own hierarchy
                last_error = exc
                if optional:
                    break
                self._consecutive_failures += 1
                delay = min(delay * 2 or 2.0, self._config.max_backoff_s)
                log.info("zwiftpower request failed (attempt %d), backing off %.0fs: %s",
                         attempt + 1, delay, exc)
                self._sleep(delay)
                continue
            finally:
                self._last_request_at = time.monotonic()
            self._consecutive_failures = 0
            return payload if isinstance(payload, dict) else {}
        raise ProviderError(str(last_error))

    @property
    def healthy(self) -> bool:
        return self._consecutive_failures == 0


# -- zpdatafetch adapters -----------------------------------------------------
# Kept as module-level functions so tests can inject their own without touching
# the network, and so the library import stays lazy: `zpdatafetch` reads
# credentials at construction time, which must happen after the keyring shim is
# installed.
#
# We drive the library's `ZP` client directly rather than its `Cyclist` and
# `Result` fetchers. In sync mode those build a bare `ZP()` and call
# `fetch_json`, which creates an HTTP client but never logs in — true in 2.3.0
# and 2.4.4 alike — so ZwiftPower's CDN refuses every request with a 403
# ("Missing Key-Pair-Id"): the signed cookies it wants are set by the login.
# Logging in once and reusing the session also means one login per poll
# cycle instead of one per request.

_session: Any = None

HOME = "https://zwiftpower.com/"
LOGIN_PATH = "/app.php/user/oauth/login/oauthzpsso"
"""Where ZwiftPower's own Login link starts the Zwift sign-in since its
maintenance of 10 Dec 2026. zpdatafetch still starts at the old
`ucp.php?mode=login&login=external&oauth_service=oauthzpsso`, which now
signs in to Zwift and then lands back on the login page, logged out."""


def login_link(page: str) -> str:
    """The Login link on ZwiftPower's home page, or the known path when the
    page has none (an absolute URL either way)."""
    found = re.search(r'href="(/app\.php/user/oauth/login/[^"]+)"', page)
    path = html.unescape(found.group(1)) if found else LOGIN_PATH
    return HOME.rstrip("/") + path


def _zp() -> Any:
    """The process's logged-in ZwiftPower session, created on first use."""
    global _session
    if _session is None:
        from zpdatafetch import ZP

        session = ZP()
        session.init_client()
        try:
            home = session._client.get(HOME).text
        except Exception:  # the home page is only a hint; the path is known
            home = ""
        session.login_url(login_link(home))
        session.login()
        _session = session
    return _session


def _reset_session() -> None:
    """Forget the session, so the next request logs in again."""
    global _session
    if _session is not None:
        try:
            _session.close()
        except Exception:  # closing a broken session must not mask the real error
            pass
    _session = None


def _fetch_json(url: str, reset_on_error: bool = True) -> dict[str, Any]:
    try:
        text = _zp().fetch_json(url)
    except Exception:
        # Expired cookies and failed logins look the same from here; a fresh
        # session on the provider's retry costs one login and fixes the first.
        if reset_on_error:
            _reset_session()
        raise
    payload = json.loads(text) if text else {}
    return payload if isinstance(payload, dict) else {"data": payload}


def _fetch_profile(zwift_id: int) -> dict[str, Any]:
    """A rider's race log. Read raw on purpose: the library's profile parser
    aliases `zid` (the event) and `zwid` (the rider) onto one attribute, so
    event ids are not recoverable from its typed objects."""
    from zpdatafetch import Cyclist

    return _fetch_json(f"{Cyclist._url}{zwift_id}{Cyclist._url_end}")


def _fetch_result_payload(race_id: int) -> dict[str, Any]:
    from zpdatafetch import Result

    return _fetch_json(f"{Result._url}{race_id}{Result._url_end}")


API3 = "https://zwiftpower.com/api3.php?do="


def _fetch_sprints(race_id: int) -> dict[str, Any]:
    """Every rider's time, watts and W/kg on each segment of an event."""
    return _fetch_json(f"{API3}event_sprints&zid={race_id}")


def _fetch_upcoming() -> dict[str, Any]:
    """ZwiftPower's list of the next few days' events."""
    return _fetch_json("https://zwiftpower.com/cache3/lists/0_zwift_event_list_3.json")


def _fetch_signups(event_id: int) -> dict[str, Any]:
    # A 403 here is a list not opened yet, not an expired login: keep the session.
    return _fetch_json(f"https://zwiftpower.com/cache3/results/{event_id}_signups.json",
                       reset_on_error=False)


def _fetch_primes(race_id: int, category: str) -> dict[str, Any]:
    """One category's segment results, which carry the segments' names."""
    return _fetch_json(f"{API3}event_primes&zid={race_id}&category={category}&prime_type=msec")
