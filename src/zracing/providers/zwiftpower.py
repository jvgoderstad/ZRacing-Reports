"""ZwiftPower, behind the provider interface.

All network access goes through `zpdatafetch`; there is no scraping code in this
repo and there should never be. What lives here is politeness and shape: one
request at a time, a pause between them, exponential backoff on failure, and a
short-lived cache so five members in the same race cost one request rather than
five.

ZwiftPower publishes no rate limits. That is not permission.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

from zracing.config import Config
from zracing.models import Member, RaceDetection, RaceResult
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
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._config = config or Config()
        self._sleep = sleep
        self._profile_fetcher = profile_fetcher or _fetch_profile
        self._result_fetcher = result_fetcher or _fetch_result_payload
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

    def _request(self, call: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """One request, sequentially, with a pause in front and backoff behind."""
        gap = self._config.request_delay_s - (time.monotonic() - self._last_request_at)
        if gap > 0:
            self._sleep(gap)

        delay = self._config.request_delay_s
        last_error: Exception | None = None
        for attempt in range(4):
            try:
                payload = call()
            except Exception as exc:  # zpdatafetch raises its own hierarchy
                last_error = exc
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


def _fetch_profile(zwift_id: int) -> dict[str, Any]:
    from zpdatafetch import Cyclist

    cyclist = Cyclist()
    cyclist.set_sync_mode(True)  # sequential by choice, see the module docstring
    cyclist.fetch(zwift_id)
    return _first_payload(cyclist.raw(), zwift_id)


def _fetch_result_payload(race_id: int) -> dict[str, Any]:
    from zpdatafetch import Result

    result = Result()
    result.set_sync_mode(True)
    result.fetch(race_id)
    return _first_payload(result.raw(), race_id)


def _first_payload(raw: dict[int, str], key: int) -> dict[str, Any]:
    """Parse `zpdatafetch`'s raw response strings.

    We read the raw JSON rather than the library's typed objects on purpose:
    its profile parser aliases both `zid` (the event) and `zwid` (the rider)
    onto one attribute, so event ids are not recoverable from the typed side.
    """
    text = raw.get(key) or raw.get(str(key))  # type: ignore[arg-type]
    if not text:
        return {}
    payload = json.loads(text)
    return payload if isinstance(payload, dict) else {"data": payload}
