"""Posting cards through a Discord webhook.

There is no always-on process, so there is nothing to hold a gateway
connection. Webhooks cover exactly what the poller needs: post a message, and
later edit that same message by id.

That last part is what makes this viable at all. Revision handling depends on
patching one message for a day after the race, and a webhook can edit its own
messages indefinitely via
`PATCH /webhooks/{id}/{token}/messages/{message_id}`.

Before a card goes out, its image is fetched once here. Discord fetches an
embed image once, gives up quickly, and never tries that URL again: a cold
start on the image server (several seconds) cost a card its image. Fetched
here first, the server is warm and the image sits in Vercel's cache, which
the image endpoint allows for good.

This implements the poller's `Publisher` protocol; `zracing dry-run` swaps in
a console one.
"""

from __future__ import annotations

import logging

import httpx

from zracing.bot.cards import Card

log = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(15.0)
IMAGE_TIMEOUT = httpx.Timeout(30.0)
IMAGE_TRIES = 2


class WebhookPublisher:
    def __init__(self, results_url: str, alerts_url: str = "") -> None:
        if not results_url:
            raise ValueError("a results webhook url is required")
        self._results = results_url.rstrip("/")
        self._alerts = (alerts_url or results_url).rstrip("/")

    async def post_card(self, card: Card) -> int | None:
        """Post and return the message id, which the store keeps for editing."""
        await self._warm(card)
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
        await self._warm(card)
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

    async def _warm(self, card: Card) -> None:
        """Fetch the card's image so Discord's own fetch finds it ready.
        Never fatal: the card goes out either way."""
        if not card.image_url:
            return
        async with httpx.AsyncClient(timeout=IMAGE_TIMEOUT) as client:
            for _ in range(IMAGE_TRIES):
                try:
                    response = await client.get(card.image_url)
                except httpx.HTTPError as exc:
                    log.warning("image fetch failed: %s", exc)
                    continue
                if response.status_code == 200:
                    return
                log.warning("image fetch failed: %s", response.status_code)

    async def alert(self, message: str) -> None:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.post(self._alerts, json={"content": f"🛠 {message}"})
        if response.status_code >= 400:
            log.error("webhook alert failed: %s %s", response.status_code, response.text[:200])
