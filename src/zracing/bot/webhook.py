"""Posting cards through a Discord webhook.

There is no always-on process, so there is nothing to hold a gateway
connection. Webhooks cover exactly what the poller needs: post a message, and
later edit that same message by id.

That last part is what makes this viable at all. Revision handling depends on
patching one message for a day after the race, and a webhook can edit its own
messages indefinitely via
`PATCH /webhooks/{id}/{token}/messages/{message_id}`.

This implements the poller's `Publisher` protocol; `zracing dry-run` swaps in
a console one.
"""

from __future__ import annotations

import logging

import httpx

from zracing.bot.cards import Card

log = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(15.0)


class WebhookPublisher:
    def __init__(self, results_url: str, alerts_url: str = "") -> None:
        if not results_url:
            raise ValueError("a results webhook url is required")
        self._results = results_url.rstrip("/")
        self._alerts = (alerts_url or results_url).rstrip("/")

    async def post_card(self, card: Card) -> int | None:
        """Post and return the message id, which the store keeps for editing."""
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.post(
                self._results,
                params={"wait": "true"},  # without this Discord returns 204, no id
                json={"embeds": [card.to_embed_dict()]},
            )
        if response.status_code >= 400:
            log.error("webhook post failed: %s %s", response.status_code, response.text[:200])
            return None
        return int(response.json()["id"])

    async def edit_card(self, message_id: int, card: Card) -> None:
        """PATCH the existing message. Never a second card for the same race."""
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.patch(
                f"{self._results}/messages/{message_id}",
                json={"embeds": [card.to_embed_dict()]},
            )
        if response.status_code == 404:
            log.warning("card %s is gone; not reposting", message_id)
            return
        if response.status_code >= 400:
            log.error("webhook edit failed: %s %s", response.status_code, response.text[:200])

    async def alert(self, message: str) -> None:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.post(self._alerts, json={"content": f"🛠 {message}"})
        if response.status_code >= 400:
            log.error("webhook alert failed: %s %s", response.status_code, response.text[:200])
