"""Following the members from the bot's Zwift account.

ZwiftPower marks, on its list of upcoming events, how many of the riders the
logged-in account follows in Zwift have signed up for each. With the bot's
account following every member, that turns "which races are the members
riding?" into one request instead of one per event.

ZwiftPower logs in with Zwift's own accounts, so the ZwiftPower username and
password are the Zwift ones. Zwift publishes no API: these are the endpoints
the Companion app uses, and may change without notice. Nothing here is fatal
to a poll cycle.

A member whose profile asks to approve followers has to accept the request
once in the Companion app; until then the follow is pending and their sign-ups
stay invisible.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

log = logging.getLogger(__name__)

TOKEN_URL = "https://secure.zwift.com/auth/realms/zwift/protocol/openid-connect/token"
API = "https://us-or-rly101.zwift.com/api"
CLIENT_ID = "Zwift_Mobile_Link"
TIMEOUT = httpx.Timeout(20.0)


class ZwiftError(RuntimeError):
    """Zwift refused a login or a request."""


class ZwiftClient:
    def __init__(self, username: str, password: str,
                 transport: httpx.BaseTransport | None = None) -> None:
        self._username = username
        self._password = password
        self._client = httpx.Client(timeout=TIMEOUT, transport=transport,
                                    headers={"Accept": "application/json"})
        self._me: int | None = None

    def __enter__(self) -> ZwiftClient:
        return self

    def __exit__(self, *_: object) -> None:
        self._client.close()

    def login(self) -> int:
        """Log in and return the account's own Zwift id."""
        response = self._client.post(TOKEN_URL, data={
            "client_id": CLIENT_ID, "grant_type": "password",
            "username": self._username, "password": self._password,
        })
        if response.status_code != 200:
            raise ZwiftError(f"login refused: {response.status_code}")
        token = response.json().get("access_token")
        if not token:
            raise ZwiftError("login returned no token")
        self._client.headers["Authorization"] = f"Bearer {token}"
        self._me = int(self._get("/profiles/me")["id"])
        return self._me

    def followees(self) -> dict[int, str]:
        """Everyone the account follows, by Zwift id, with the follow's status:
        "IS_FOLLOWING", or "REQUESTS_TO_FOLLOW" while it waits for approval."""
        found: dict[int, str] = {}
        start = 0
        while True:
            page = self._get(f"/profiles/{self._id()}/followees?start={start}&limit=200")
            rows = page if isinstance(page, list) else []
            for row in rows:
                if isinstance(row, dict) and row.get("followeeId"):
                    found[int(row["followeeId"])] = str(row.get("status") or "")
            if len(rows) < 200:
                return found
            start += len(rows)

    def follow(self, zwift_id: int) -> str:
        """Follow a rider; returns the follow's status."""
        me = self._id()
        response = self._client.post(f"{API}/profiles/{me}/following/{zwift_id}",
                                     json={"followeeId": zwift_id, "followerId": me})
        if response.status_code >= 400:
            raise ZwiftError(f"follow {zwift_id} refused: {response.status_code}")
        try:
            body = response.json()
        except ValueError:
            body = {}
        return str(body.get("status") or "IS_FOLLOWING") if isinstance(body, dict) else ""

    def event(self, event_id: str) -> dict[str, Any]:
        """One event as Zwift serves it to this account, followee counts included."""
        body = self._get(f"/events/{event_id}")
        return body if isinstance(body, dict) else {}

    def search(self, start_ms: int, end_ms: int, limit: int = 200) -> list[dict[str, Any]]:
        """Events starting in a window, as the Companion app's event list asks."""
        response = self._client.post(f"{API}/events/search?use_subgroup_time=true&limit={limit}",
                                     json={"eventStartsAfter": start_ms,
                                           "eventStartsBefore": end_ms})
        if response.status_code >= 400:
            raise ZwiftError(f"event search: {response.status_code}")
        body = response.json()
        return body if isinstance(body, list) else []

    def _id(self) -> int:
        if self._me is None:
            raise ZwiftError("not logged in")
        return self._me

    def _get(self, path: str) -> Any:
        response = self._client.get(f"{API}{path}")
        if response.status_code >= 400:
            raise ZwiftError(f"GET {path.split('?')[0]}: {response.status_code}")
        return response.json()


def follow_all(username: str, password: str, zwift_ids: list[int],
               transport: httpx.BaseTransport | None = None) -> dict[int, str]:
    """Make sure the account follows each rider. Returns each one's follow
    status; a rider left out could not be followed this time."""
    with ZwiftClient(username, password, transport=transport) as client:
        me = client.login()
        following = client.followees()
        statuses: dict[int, str] = {}
        for zwift_id in zwift_ids:
            if zwift_id == me:
                continue
            if zwift_id in following:
                statuses[zwift_id] = following[zwift_id]
                continue
            try:
                statuses[zwift_id] = client.follow(zwift_id)
            except (ZwiftError, httpx.HTTPError) as exc:
                log.warning("could not follow %s: %s", zwift_id, exc)
        return statuses
