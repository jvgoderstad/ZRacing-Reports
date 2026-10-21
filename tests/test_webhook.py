"""The webhook transport: post, and — the load-bearing half — edit."""

from __future__ import annotations

import httpx
import pytest

from tests.conftest import make_stored
from zracing.bot.cards import render_card
from zracing.bot.webhook import WebhookPublisher

URL = "https://discord.com/api/webhooks/123/token"


class Recorder:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.responses.pop(0) if self.responses else httpx.Response(204)


@pytest.fixture
def transport(monkeypatch):
    recorder = Recorder()
    original = httpx.AsyncClient.__init__

    def patched(self, *args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(recorder.handler)
        original(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", patched)
    return recorder


def card(members):
    return render_card(make_stored(members[0]))


async def test_posting_returns_the_message_id(transport, members):
    transport.responses.append(httpx.Response(200, json={"id": "999888777"}))
    message_id = await WebhookPublisher(URL).post_card(card(members))

    assert message_id == 999888777
    request = transport.requests[0]
    assert request.method == "POST"
    # Without wait=true Discord answers 204 with no body, and the id is lost —
    # which would cost the card its ability to be edited later.
    assert request.url.params["wait"] == "true"
    assert b"ZHR Morning Race" in request.content


async def test_editing_patches_the_same_message(transport, members):
    await WebhookPublisher(URL).edit_card(999888777, card(members))
    request = transport.requests[0]
    assert request.method == "PATCH"
    assert str(request.url).endswith("/messages/999888777")


async def test_a_deleted_card_is_not_reposted(transport, members):
    transport.responses.append(httpx.Response(404, json={"message": "Unknown Message"}))
    await WebhookPublisher(URL).edit_card(999888777, card(members))
    assert len(transport.requests) == 1


async def test_a_failed_post_returns_none_rather_than_raising(transport, members):
    transport.responses.append(httpx.Response(429, json={"retry_after": 3}))
    assert await WebhookPublisher(URL).post_card(card(members)) is None


async def test_alerts_go_to_their_own_webhook(transport):
    alerts = "https://discord.com/api/webhooks/456/othertoken"
    await WebhookPublisher(URL, alerts).alert("poller is down")
    assert str(transport.requests[0].url).startswith(alerts)


async def test_alerts_fall_back_to_the_results_webhook(transport):
    await WebhookPublisher(URL).alert("poller is down")
    assert str(transport.requests[0].url).startswith(URL)


def test_a_publisher_without_a_url_is_a_configuration_error():
    with pytest.raises(ValueError):
        WebhookPublisher("")


async def test_it_satisfies_the_publisher_protocol(transport, members, config):
    """The poller must not be able to tell which transport it has."""
    from zracing.poller import Poller
    from zracing.providers.zwiftpower import ZwiftPowerProvider
    from zracing.storage.memory import MemoryStore

    transport.responses.append(httpx.Response(200, json={"id": "1"}))
    poller = Poller(
        ZwiftPowerProvider(config, profile_fetcher=lambda z: {"data": []}, sleep=lambda s: None),
        MemoryStore(members=members),
        WebhookPublisher(URL),
        config,
    )
    report = await poller.run_cycle()
    assert report.errors == 0


IMAGE = "https://example.vercel.app/api/image?kind=result&race=1&rider=1001&v=abc"


async def test_the_image_is_fetched_before_the_card_goes_out(transport, members):
    """Discord gives up on a slow image for good; a warm one is instant."""
    with_image = card(members)
    with_image.image_url = IMAGE
    transport.responses += [httpx.Response(200, content=b"png"),
                            httpx.Response(200, json={"id": "1"})]
    assert await WebhookPublisher(URL).post_card(with_image) == 1
    assert [(r.method, str(r.url)) for r in transport.requests][0] == ("GET", IMAGE)
    assert transport.requests[1].method == "POST"


async def test_a_failing_image_is_tried_twice_and_the_card_still_goes_out(transport, members):
    with_image = card(members)
    with_image.image_url = IMAGE
    transport.responses += [httpx.Response(500), httpx.Response(500)]
    await WebhookPublisher(URL).edit_card(7, with_image)
    assert [r.method for r in transport.requests] == ["GET", "GET", "PATCH"]
