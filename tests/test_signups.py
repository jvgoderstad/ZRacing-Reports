"""Races the members signed up for: the nudge, the preview, and the poll step."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest

from tests.conftest import make_stored
from zracing.config import Config, utcnow
from zracing.models import Segment, SegmentEffort, Signup, Upcoming
from zracing.poller import FOLLOW_KEY, Poller
from zracing.providers import mapping
from zracing.providers.zwift import API, TOKEN_URL, follow_all
from zracing.signups import (
    SegmentBest,
    candidates,
    field_line,
    nudge_card,
    preview_card,
    riders,
    route_segments,
    segment_text,
    series,
    series_key,
)
from zracing.storage.memory import MemoryStore


def event(hours=24.0, friends=1, event_id="900", **overrides) -> Upcoming:
    base = dict(event_id=event_id, title="ZRL Race 5", start=utcnow() + timedelta(hours=hours),
                route="Lady Liberty, New York", laps=2, is_race=True, friends=friends)
    return Upcoming(**(base | overrides))


def field(*extra: Signup) -> list[Signup]:
    others = [Signup(5000 + i, "C", wkg_20m=2.0 + i / 10) for i in range(12)]
    return [*others, *extra]


# -- mapping ------------------------------------------------------------------

def test_an_event_row_maps_to_an_upcoming_race():
    row = {"zid": "5722218", "tm": 1792583100, "t": "Stage 2 - Race - Tour of Watopia",
           "f_t": "TYPE_RACE ", "rt": "5103974", "laps": "2", "friends": 1, "f_list": []}
    up = mapping.upcoming_from_row(row)
    assert (up.event_id, up.is_race, up.friends, up.laps) == ("5722218", True, 1, 2)
    assert up.route == "Lady Liberty, New York"
    assert up.start.timestamp() == 1792583100


def test_runs_rides_and_workouts_are_not_races():
    for tags in ("TYPE_RUN", "TYPE_WORKOUT", "TYPE_RIDE", "TYPE_RACE TYPE_RUN"):
        row = {"zid": "1", "tm": 1792583100, "t": "x", "f_t": tags}
        assert mapping.upcoming_from_row(row).is_race is False, tags


def test_a_signup_row_reads_category_and_the_value_of_each_power_triple():
    row = {"zwid": 383447, "div": 30, "cp_1200_wkg": [412, "3.1", 55.0],
           "cp_300_wkg": [400, "3.6", 50], "cp_60_wkg": "", "cp_15_wkg": [0, "0", 0]}
    signup = mapping.signup_from_row(row)
    assert (signup.zwift_id, signup.category, signup.wkg_20m, signup.wkg_5m) == (
        383447, "C", 3.1, 3.6)
    assert signup.wkg_1m is None and signup.wkg_15s is None
    assert mapping.signup_from_row({"zwid": 1, "div": 5}).category == "A+"


# -- cards ---------------------------------------------------------------------

def test_the_field_line_ranks_a_member_in_their_category(members):
    me = Signup(1001, "C", wkg_20m=2.95)
    line = field_line(riders([me], members)[0], field(me, Signup(7, "B", wkg_20m=4.0)))
    assert line.startswith("**jorgen** · Cat C · 13 riders")
    assert "#3 of 13 on 90-day 20-min W/kg (3.0)" in line  # behind 3.1 and 3.0; the B rider aside


def test_the_nudge_names_who_is_in_and_links_to_zwift(members):
    signups = [Signup(1002, "B"), Signup(1001, "C"), Signup(42, "C")]
    card = nudge_card(event(), riders(signups, members))
    text = card.as_text()
    assert "Signed up: sondre (B), jorgen (C)" in text
    assert "Anyone joining?" in text and "Lady Liberty, New York · 2 laps" in text
    assert card.url == "https://www.zwift.com/events/view/900"
    assert "<t:" in card.subtitle  # Discord shows it in each reader's time zone


def test_the_preview_shows_the_field_and_the_route_segments(members):
    me = Signup(1001, "C", wkg_20m=2.5)
    card = preview_card(event(hours=0.5), riders([me], members), field(me),
                        [SegmentBest("KOM", "The Hill KOM", 61.2, "sondre")])
    text = card.as_text()
    assert "jorgen** · Cat C · 13 riders" in text and "The Hill KOM" in text


def test_route_segments_name_the_groups_best_on_the_routes_koms_and_sprints(members):
    store = MemoryStore(members=members)
    store.save_result(make_stored(members[0], race_id="1", route="Lady Liberty, New York"))
    store.save_result(make_stored(members[1], race_id="2", route="Somewhere else"))
    store.save_segments([Segment(134, "The Hill KOM", "KOM"), Segment(9, "Lap", "")])
    store.save_efforts([
        SegmentEffort("1", 1001, 134, 63.0), SegmentEffort("1", 1001, 9, 600.0),
        SegmentEffort("2", 1002, 134, 61.2),
    ])
    bests = route_segments(event().route, store, members)
    assert [segment_text(b) for b in bests] == ["⛰ The Hill KOM: group best 1:01.2 by sondre"]


# -- which races are read --------------------------------------------------------

ZRL = "Zwift Racing League 26/27: Fast & Fresh : Open Olive League Division 2 - Race {}"


def test_a_series_is_its_title_without_numbers():
    assert series_key(ZRL.format(4)) == series_key(ZRL.format(5))
    assert series_key(ZRL.format(4)) != series_key("NCF eCUP 26/27 - Sesong 1 - Runde 2")


def test_recent_races_make_the_series_and_group_rides_do_not(members):
    now = utcnow()
    history = [make_stored(members[0], event_title=ZRL.format(4),
                           started_at=now - timedelta(days=6)),
               make_stored(members[0], race_id="2", event_title="Old Series 1",
                           started_at=now - timedelta(days=90)),
               make_stored(members[0], race_id="3", event_title="Coffee Ride",
                           started_at=now - timedelta(days=2), race_type="Group ride")]
    assert series(history, now) == {series_key(ZRL.format(4))}


def test_candidates_are_known_followed_then_series_races():
    now = utcnow()
    keys = {series_key(ZRL.format(4))}
    events = [event(hours=30, friends=0, event_id="1", title=ZRL.format(5)),
              event(hours=10, friends=0, event_id="2", title="Some one-off race"),
              event(hours=20, friends=2, event_id="3", title="Followed race"),
              event(hours=5, friends=0, event_id="4", title="Already posted"),
              event(hours=8, friends=0, event_id="5", title=ZRL.format(5), is_race=False)]
    picked = candidates(events, keys, known={"4"}, now=now, soon=timedelta(hours=7))
    assert [e.event_id for e in picked] == ["4", "3", "1"]


def test_an_hourly_series_is_read_only_near_its_start_and_never_crowds_out_a_rare_one():
    """Tour of Watopia runs every hour; a ZRL round two days out must still be read."""
    now = utcnow()
    tour = "Stage 4 - Race - Tour of Watopia 2026"
    keys = {series_key(ZRL.format(4)), series_key(tour)}
    events = [event(hours=h + 0.5, friends=0, event_id=f"t{h}", title=tour) for h in range(40)]
    events.append(event(hours=50, friends=0, event_id="zrl", title=ZRL.format(5)))
    picked = [e.event_id for e in candidates(events, keys, (), now, soon=timedelta(hours=7))]
    assert picked == ["zrl", *(f"t{h}" for h in range(7))]


# -- poll step -------------------------------------------------------------------

class Provider:
    name = "zwiftpower"
    healthy = True

    def __init__(self, events, signups):
        self.events, self.signups = events, signups
        self.signup_calls: list[str] = []

    def poll_members(self, members):
        return []

    def fetch_upcoming(self):
        return self.events

    def fetch_signups(self, event_id):
        self.signup_calls.append(event_id)
        return self.signups.get(event_id, [])


class Publisher:
    def __init__(self):
        self.posted, self.edited = [], []

    async def post_card(self, card):
        self.posted.append(card)
        return 500 + len(self.posted)

    async def edit_card(self, message_id, card):
        self.edited.append((message_id, card))

    async def alert(self, message):
        pass


@pytest.fixture
def config():
    return Config(digest_weekday=-1, monthly_awards=False)


async def test_a_sign_up_is_nudged_once_and_edited_when_someone_joins(config, members):
    store = MemoryStore(members=members)
    provider = Provider([event(), event(event_id="901", friends=0)],
                        {"900": field(Signup(1001, "C"))})
    publisher = Publisher()
    poller = Poller(provider, store, publisher, config)
    await poller.run_cycle()
    assert [c.title for c in publisher.posted] == ["📣 ZRL Race 5"]
    assert provider.signup_calls == ["900"]  # no friends signed up for 901: not read

    await poller.run_cycle()
    assert len(publisher.posted) == 1 and publisher.edited == []

    provider.signups["900"] = field(Signup(1001, "C"), Signup(1002, "C"))
    await poller.run_cycle()
    assert publisher.edited[0][0] == 501 and "sondre" in publisher.edited[0][1].as_text()


async def test_the_preview_goes_out_inside_the_window_and_skips_the_nudge(config, members):
    store = MemoryStore(members=members)
    provider = Provider([event(hours=0.5)], {"900": field(Signup(1001, "C", wkg_20m=2.5))})
    publisher = Publisher()
    await Poller(provider, store, publisher, config).run_cycle()
    assert [c.title for c in publisher.posted] == ["🔜 ZRL Race 5"]
    assert "13 riders" in publisher.posted[0].as_text()


async def test_a_race_in_a_series_a_member_rode_is_read_without_friends(config, members):
    store = MemoryStore(members=members)
    store.save_result(make_stored(members[0], event_title=ZRL.format(4),
                                  started_at=utcnow() - timedelta(days=6)))
    provider = Provider([event(friends=0, title=ZRL.format(5)),
                         event(friends=0, event_id="901", title="Some one-off race")],
                        {"900": field(Signup(1001, "C"))})
    publisher = Publisher()
    await Poller(provider, store, publisher, config).run_cycle()
    assert provider.signup_calls == ["900"]
    assert [c.title for c in publisher.posted] == [f"📣 {ZRL.format(5)}"]


async def test_group_rides_and_started_races_get_nothing(config, members):
    store = MemoryStore(members=members)
    provider = Provider([event(is_race=False), event(hours=-1, event_id="902")],
                        {"900": [Signup(1001)], "902": [Signup(1001)]})
    publisher = Publisher()
    await Poller(provider, store, publisher, config).run_cycle()
    assert publisher.posted == [] and provider.signup_calls == []


async def test_members_are_followed_once_and_a_failure_waits_a_day(config, members):
    store = MemoryStore(members=members)
    calls = []

    def follower(ids):
        calls.append(ids)
        return {1001: "IS_FOLLOWING"}  # 1002 failed

    poller = Poller(Provider([], {}), store, Publisher(), config, follower=follower)
    await poller.run_cycle()
    await poller.run_cycle()
    assert calls == [[1001, 1002]]
    assert store.get_state(FOLLOW_KEY)["done"] == [1001]

    store.set_state(FOLLOW_KEY, {"done": [1001], "tried": (utcnow() - timedelta(days=2))
                                 .isoformat()})
    await poller.run_cycle()
    assert calls[-1] == [1002]


# -- Zwift client ------------------------------------------------------------------

def test_follow_all_follows_only_who_is_missing():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url)))
        url = str(request.url)
        if url == TOKEN_URL:
            return httpx.Response(200, json={"access_token": "t"})
        if url == f"{API}/profiles/me":
            return httpx.Response(200, json={"id": 77})
        if "/followees" in url:
            return httpx.Response(200, json=[{"followeeId": 1001, "status": "IS_FOLLOWING"}])
        if url.endswith("/following/1002"):
            return httpx.Response(200, json={"status": "REQUESTS_TO_FOLLOW"})
        return httpx.Response(404)

    statuses = follow_all("u", "p", [1001, 1002, 77], transport=httpx.MockTransport(handler))
    assert statuses == {1001: "IS_FOLLOWING", 1002: "REQUESTS_TO_FOLLOW"}
    assert ("POST", f"{API}/profiles/77/following/1002") in seen
    assert not any(url.endswith("/following/1001") for _, url in seen)


# -- /upcoming ---------------------------------------------------------------------

async def test_upcoming_lists_what_the_poll_saw(config, members):
    from zracing.bot.views import upcoming_text
    from zracing.signups import STATE_KEY

    store = MemoryStore(members=members)
    provider = Provider([event(title=ZRL.format(5), friends=1)],
                        {"900": field(Signup(1001, "C"), Signup(1002, "C"))})
    await Poller(provider, store, Publisher(), config).run_cycle()
    text = upcoming_text(store.get_state(STATE_KEY), members, utcnow())
    assert ZRL.format(5) in text and "jorgen (C), sondre (C)" in text
    assert "https://www.zwift.com/events/view/900" in text

    later = utcnow() + timedelta(days=5)
    assert "No member sign-ups" in upcoming_text(store.get_state(STATE_KEY), members, later)


async def test_the_preview_is_an_image_drawn_from_the_stored_sign_ups(config, members):
    from dataclasses import replace as swap

    from zracing.render.service import NotFound, render
    from zracing.signups import load_preview

    config = swap(config, public_url="https://example.vercel.app")
    store = MemoryStore(members=members)
    me, mate = Signup(1001, "C", wkg_20m=2.5), Signup(1002, "D", wkg_20m=2.2)
    provider = Provider([event(hours=0.5, title=ZRL.format(5))], {"900": field(me, mate)})
    publisher = Publisher()
    await Poller(provider, store, publisher, config).run_cycle()

    card = publisher.posted[0]
    assert card.image_url and "kind=preview" in card.image_url and "event=900" in card.image_url
    assert "<t:" in card.to_embed_dict()["description"]  # the time stays text

    preview = load_preview("900", store)
    assert [(g.category, g.riders, g.members) for g in preview.groups] == [
        ("C", 13, [("jorgen", 2.5)]), ("D", 1, [("sondre", 2.2)])]
    assert render("preview", {"event": "900"}, store)[:4] == b"\x89PNG"
    with pytest.raises(NotFound):
        render("preview", {"event": "nope"}, store)


async def test_a_refused_list_is_left_alone_for_hours(config, members):
    class Refusing(Provider):
        def fetch_signups(self, event_id):
            self.signup_calls.append(event_id)
            return None

    store = MemoryStore(members=members)
    provider = Refusing([event()], {})
    poller = Poller(provider, store, Publisher(), config)
    await poller.run_cycle()
    await poller.run_cycle()
    assert provider.signup_calls == ["900"]
