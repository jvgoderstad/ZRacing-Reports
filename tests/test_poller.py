"""Step 4 of the build order: no duplicates, no misses."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from tests.conftest import make_result
from zracing.bot.cards import Card
from zracing.config import Config, utcnow
from zracing.models import Flag, RaceDetection, Status, StoredResult
from zracing.poller import Poller
from zracing.storage.memory import MemoryStore


class FakeProvider:
    name = "zwiftpower"
    healthy = True

    def __init__(self, detections=None, results=None):
        self.detections = detections or []
        self.results = results or {}
        self.poll_calls = 0
        self.fetch_calls: list[tuple[str, int]] = []
        self.invalidated: list[str] = []

    def poll_members(self, members):
        self.poll_calls += 1
        return list(self.detections)

    def fetch_result(self, race_id, member):
        self.fetch_calls.append((race_id, member.zwift_id))
        return self.results.get((race_id, member.zwift_id))

    def invalidate(self, race_id):
        self.invalidated.append(race_id)


class FakePublisher:
    def __init__(self):
        self.posted: list[Card] = []
        self.edited: list[tuple[int, Card]] = []
        self.alerts: list[str] = []

    async def post_card(self, card):
        self.posted.append(card)
        return 1000 + len(self.posted)

    async def edit_card(self, message_id, card):
        self.edited.append((message_id, card))

    async def alert(self, message):
        self.alerts.append(message)


@pytest.fixture
def config():
    # The digest and monthly awards have their own tests; keep them out of the
    # cycles below, which run on today's date.
    return Config(digest_weekday=-1, monthly_awards=False)


@pytest.fixture
def store(members):
    return MemoryStore(members=members)


def detection(race_id="4488123", zwift_id=1001, started_at=None):
    return RaceDetection(
        race_id=race_id,
        zwift_id=zwift_id,
        event_title="ZHR Morning Race",
        started_at=started_at or utcnow() - timedelta(hours=1),
        category="B",
    )


def make_poller(store, config, detections=None, results=None):
    provider = FakeProvider(detections=detections, results=results)
    publisher = FakePublisher()
    return Poller(provider, store, publisher, config), provider, publisher


async def test_a_new_race_gets_one_card(store, config, members):
    started = utcnow() - timedelta(hours=1)
    poller, _, publisher = make_poller(
        store,
        config,
        detections=[detection(started_at=started)],
        results={("4488123", 1001): make_result(started_at=started)},
    )
    report = await poller.run_cycle()

    assert report.posted == 1
    assert len(publisher.posted) == 1
    assert store.get_result("4488123", 1001) is not None
    assert store.get_result("4488123", 1001).discord_message_id == 1001


async def test_the_same_race_is_never_carded_twice(store, config):
    started = utcnow() - timedelta(hours=1)
    poller, _, publisher = make_poller(
        store,
        config,
        detections=[detection(started_at=started)],
        results={("4488123", 1001): make_result(started_at=started)},
    )
    await poller.run_cycle()
    await poller.run_cycle()
    await poller.run_cycle()
    assert len(publisher.posted) == 1


async def test_old_races_are_not_backfilled_into_the_channel(store, config):
    """Linking a member should not dump their season into the channel."""
    ancient = utcnow() - timedelta(days=30)
    poller, _, publisher = make_poller(
        store,
        config,
        detections=[detection(started_at=ancient)],
        results={("4488123", 1001): make_result(started_at=ancient)},
    )
    report = await poller.run_cycle()
    assert report.posted == 0
    assert publisher.posted == []


async def test_a_detection_with_no_row_yet_is_retried_next_cycle(store, config):
    started = utcnow() - timedelta(minutes=30)
    poller, provider, publisher = make_poller(
        store, config, detections=[detection(started_at=started)], results={}
    )
    await poller.run_cycle()
    assert publisher.posted == []

    provider.results[("4488123", 1001)] = make_result(started_at=started)
    await poller.run_cycle()
    assert len(publisher.posted) == 1


async def test_a_revision_patches_the_existing_card(store, config, members):
    started = utcnow() - timedelta(hours=3)
    result = make_result(started_at=started)
    poller, provider, publisher = make_poller(
        store,
        config,
        detections=[detection(started_at=started)],
        results={("4488123", 1001): result},
    )
    await poller.run_cycle()

    provider.results[("4488123", 1001)] = replace(result, position_cat=3)
    report = await poller.run_cycle()

    assert report.edited == 1
    assert len(publisher.posted) == 1  # still one card
    assert publisher.edited[0][0] == 1001
    assert "P3" in publisher.edited[0][1].as_text()
    assert provider.invalidated == ["4488123"]


async def test_a_removal_becomes_a_dq_on_the_same_card(store, config):
    started = utcnow() - timedelta(hours=3)
    poller, provider, publisher = make_poller(
        store,
        config,
        detections=[detection(started_at=started)],
        results={("4488123", 1001): make_result(started_at=started)},
    )
    await poller.run_cycle()
    provider.results.clear()
    await poller.run_cycle()

    stored = store.get_result("4488123", 1001)
    assert stored.result.status is Status.DQ
    assert Flag.DISQUALIFIED in stored.result.flags
    assert len(publisher.posted) == 1
    assert "disqualified" in publisher.edited[-1][1].footer


async def test_final_results_stop_being_polled(store, config):
    started = utcnow() - timedelta(hours=30)
    poller, provider, _ = make_poller(
        store,
        config,
        detections=[detection(started_at=started)],
        results={("4488123", 1001): make_result(started_at=started)},
    )
    await poller.run_cycle()   # posts the card
    await poller.run_cycle()   # re-checks it, and 30h in that check marks it final
    assert store.get_result("4488123", 1001).result.is_final is True

    before = len(provider.fetch_calls)
    await poller.run_cycle()
    assert len(provider.fetch_calls) == before


async def test_two_dead_cycles_raise_the_alarm(store, config):
    poller, provider, publisher = make_poller(store, config, detections=[])
    provider.healthy = False

    await poller.run_cycle()
    assert publisher.alerts == []

    await poller.run_cycle()
    assert len(publisher.alerts) == 1
    assert "ZwiftPower" in publisher.alerts[0]

    await poller.run_cycle()
    assert len(publisher.alerts) == 1  # said once, not every cycle

    provider.healthy = True
    await poller.run_cycle()
    assert "recovered" in publisher.alerts[-1]


async def test_a_quiet_week_is_not_an_alarm(store, config):
    poller, _, publisher = make_poller(store, config, detections=[])
    await poller.run_cycle()
    await poller.run_cycle()
    await poller.run_cycle()
    assert publisher.alerts == []


async def test_the_watchdog_remembers_across_processes(store, config):
    """Every poll is a fresh process on Actions; the count has to live in the store."""
    for _ in range(2):
        poller, provider, publisher = make_poller(store, config, detections=[])
        provider.healthy = False
        await poller.run_cycle()
    assert len(publisher.alerts) == 1

    poller, provider, publisher = make_poller(store, config, detections=[])
    provider.healthy = False
    await poller.run_cycle()
    assert publisher.alerts == []  # a new process does not repeat the alarm

    poller, _, publisher = make_poller(store, config, detections=[])
    await poller.run_cycle()
    assert "recovered" in publisher.alerts[-1]
    assert store.get_state("watchdog") == {}


async def test_nothing_happens_without_linked_members(config):
    poller, provider, _ = make_poller(MemoryStore(), config)
    report = await poller.run_cycle()
    assert provider.poll_calls == 0
    assert report.posted == 0


async def test_detections_for_unlinked_riders_are_ignored(store, config):
    poller, _, publisher = make_poller(
        store,
        config,
        detections=[detection(zwift_id=9999)],
        results={("4488123", 9999): make_result(zwift_id=9999)},
    )
    report = await poller.run_cycle()
    assert report.posted == 0
    assert publisher.posted == []


async def test_a_card_that_failed_to_post_is_retried_not_duplicated(store, config):
    """A Discord outage must not cost the race its card, or earn it two."""
    started = utcnow() - timedelta(hours=3)
    poller, provider, publisher = make_poller(
        store,
        config,
        detections=[detection(started_at=started)],
        results={("4488123", 1001): make_result(started_at=started)},
    )

    async def refuse(card):
        return None

    original, publisher.post_card = publisher.post_card, refuse
    await poller.run_cycle()
    assert store.get_result("4488123", 1001).discord_message_id is None

    publisher.post_card = original
    await poller.run_cycle()
    stored = store.get_result("4488123", 1001)
    assert stored.discord_message_id is not None
    assert len(publisher.posted) == 1
    assert publisher.edited == []


async def test_both_members_in_one_race_get_the_beat_line(store, config):
    started = utcnow() - timedelta(hours=1)
    poller, _, publisher = make_poller(
        store,
        config,
        detections=[detection(started_at=started), detection(zwift_id=1002, started_at=started)],
        results={
            ("4488123", 1001): make_result(started_at=started, finish_time_s=3000.0),
            ("4488123", 1002): make_result(
                zwift_id=1002, started_at=started, finish_time_s=3004.0, position_cat=6
            ),
        },
    )
    await poller.run_cycle()
    member_cards = [card for card in publisher.posted if not card.title.startswith("👥")]
    assert len(member_cards) == 2
    assert "Beat @sondre by 4s" in member_cards[0].as_text()
    assert "Beat @" not in member_cards[1].as_text()


async def test_a_requested_recheck_beats_the_schedule_and_final(store, config):
    """/recheck has to mean something even on a finished, final result."""
    started = utcnow() - timedelta(days=3)
    result = make_result(started_at=started)
    poller, provider, publisher = make_poller(
        store,
        config,
        detections=[detection(started_at=started)],
        results={("4488123", 1001): result},
    )
    stored = store.save_result(
        StoredResult(
            result=replace(result, is_final=True, status=Status.FINAL),
            member=store.get_member_by_discord_id(1),
            discord_message_id=4242,
            last_checked_at=started,
        )
    )
    assert stored.result.is_final is True

    await poller.run_cycle()
    assert provider.fetch_calls == []  # final, nothing scheduled

    store.mark_due("4488123", 1001)
    provider.results[("4488123", 1001)] = replace(result, position_cat=2)
    await poller.run_cycle()

    assert provider.fetch_calls == [("4488123", 1001)]
    updated = store.get_result("4488123", 1001)
    assert updated.recheck_requested is False  # consumed, not left to loop forever
    assert "P2" in publisher.edited[-1][1].as_text()
    assert publisher.posted == []  # patched, never reposted


async def test_a_requested_recheck_redraws_the_card_even_when_nothing_moved(store, config):
    """/recheck mends a card whose image Discord failed to load: a new edit,
    under a new image URL."""
    from dataclasses import replace as swap

    config = swap(config, public_url="https://example.vercel.app")
    started = utcnow() - timedelta(hours=3)
    result = make_result(started_at=started)
    poller, _, publisher = make_poller(store, config, detections=[detection(started_at=started)],
                                       results={("4488123", 1001): result})
    await poller.run_cycle()
    first = publisher.posted[0].image_url

    store.mark_due("4488123", 1001)
    await poller.run_cycle()
    assert len(publisher.edited) == 1
    assert publisher.edited[0][1].image_url not in (None, first)


async def test_a_rechecked_race_keeps_its_place_in_the_standings(store, config, members):
    """End-to-end guard on the metadata bug: a patched card must still count."""
    from zracing.ratings.standings import standings

    started = utcnow() - timedelta(hours=3)
    posted = make_result(started_at=started, zp_points=18.0)
    # The re-check payload has no event metadata, exactly like the real one.
    revised = replace(
        posted,
        event_title="",
        route=None,
        distance_km=None,
        started_at=None,
        category="",
        position_cat=3,
    )
    poller, provider, publisher = make_poller(
        store,
        config,
        detections=[detection(started_at=started)],
        results={("4488123", 1001): posted},
    )
    await poller.run_cycle()
    provider.results[("4488123", 1001)] = revised
    await poller.run_cycle()

    stored = store.get_result("4488123", 1001)
    assert stored.result.started_at == started
    assert stored.result.event_title == "ZHR Morning Race"
    assert "ZHR Morning Race" in publisher.edited[-1][1].as_text()

    table = standings(members, store.all_results())
    jorgen = next(s for s in table if s.member.display_name == "jorgen")
    assert jorgen.races == 1
    assert jorgen.zp_points == 18.0


# -- group cards ----------------------------------------------------------------


def two_in_one_race(started, second_time=3004.0):
    return {
        ("4488123", 1001): make_result(started_at=started, finish_time_s=3000.0),
        ("4488123", 1002): make_result(
            zwift_id=1002, started_at=started, finish_time_s=second_time, position_cat=6
        ),
    }


async def test_a_shared_race_gets_one_group_card(store, config):
    started = utcnow() - timedelta(hours=1)
    poller, _, publisher = make_poller(
        store,
        config,
        detections=[detection(started_at=started), detection(zwift_id=1002, started_at=started)],
        results=two_in_one_race(started),
    )
    report = await poller.run_cycle()
    groups = [card for card in publisher.posted if card.title.startswith("👥")]
    assert len(groups) == 1 and report.group_cards == 1
    assert store.get_state("group:4488123")["message_id"] == 1003

    await poller.run_cycle()
    assert len([c for c in publisher.posted if c.title.startswith("👥")]) == 1


async def test_a_race_ridden_alone_gets_no_group_card(store, config):
    started = utcnow() - timedelta(hours=1)
    poller, _, publisher = make_poller(
        store, config,
        detections=[detection(started_at=started)],
        results={("4488123", 1001): make_result(started_at=started)},
    )
    await poller.run_cycle()
    assert not any(card.title.startswith("👥") for card in publisher.posted)


async def test_a_revision_patches_the_group_card_too(store, config):
    started = utcnow() - timedelta(hours=3)
    poller, provider, publisher = make_poller(
        store,
        config,
        detections=[detection(started_at=started), detection(zwift_id=1002, started_at=started)],
        results=two_in_one_race(started),
    )
    await poller.run_cycle()
    provider.results[("4488123", 1002)] = replace(
        provider.results[("4488123", 1002)], finish_time_s=2990.0
    )
    await poller.run_cycle()  # +2h re-check is due: sondre now beat jorgen

    group_edits = [(mid, card) for mid, card in publisher.edited if card.title.startswith("👥")]
    assert group_edits and group_edits[-1][0] == 1003
    text = group_edits[-1][1].as_text()
    assert text.index("sondre") < text.index("jorgen")


# -- personal bests -------------------------------------------------------------


async def test_a_new_best_is_flagged_on_the_card(store, config):
    earlier = utcnow() - timedelta(days=5)
    store.save_result(
        StoredResult(
            result=make_result(race_id="1", started_at=earlier, peak_5m=331, is_final=True),
            member=store.get_member_by_zwift_id(1001),
            discord_message_id=1,
        )
    )
    started = utcnow() - timedelta(hours=1)
    poller, _, publisher = make_poller(
        store, config,
        detections=[detection(started_at=started)],
        results={("4488123", 1001): make_result(started_at=started, peak_5m=348)},
    )
    await poller.run_cycle()
    assert "🔥 PB  5m 348 W (was 331 W)" in publisher.posted[0].as_text()


# -- weekly digest --------------------------------------------------------------


async def test_the_digest_posts_once_a_week(store, monkeypatch):
    from datetime import UTC, datetime

    import zracing.poller as poller_module

    monday = datetime(2026, 10, 19, 8, 0, tzinfo=UTC)
    monkeypatch.setattr(poller_module, "utcnow", lambda: monday)
    store.save_result(
        StoredResult(
            result=make_result(race_id="1", started_at=monday - timedelta(days=2), is_final=True),
            member=store.get_member_by_zwift_id(1001),
            discord_message_id=1,
        )
    )
    poller, _, publisher = make_poller(store, Config(), detections=[])
    await poller.run_cycle()
    await poller.run_cycle()
    digests = [card for card in publisher.posted if card.title.startswith("📅")]
    assert len(digests) == 1
    assert "Week 42 recap" in digests[0].title
    assert "1 race by 1 rider" in digests[0].as_text()
    assert store.get_state("digest") == {"week": "2026-W43"}


async def test_no_digest_before_the_hour(store, monkeypatch):
    from datetime import UTC, datetime

    import zracing.poller as poller_module

    monkeypatch.setattr(
        poller_module, "utcnow", lambda: datetime(2026, 10, 19, 6, 59, tzinfo=UTC)
    )
    poller, _, publisher = make_poller(store, Config(), detections=[])
    await poller.run_cycle()
    assert store.get_state("digest") == {}


# -- monthly awards -------------------------------------------------------------


async def test_monthly_awards_post_once_on_the_first(store, monkeypatch):
    from datetime import UTC, datetime

    import zracing.poller as poller_module

    first = datetime(2026, 11, 1, 8, 0, tzinfo=UTC)
    monkeypatch.setattr(poller_module, "utcnow", lambda: first)
    store.save_result(
        StoredResult(
            result=make_result(race_id="1", started_at=first - timedelta(days=5), is_final=True),
            member=store.get_member_by_zwift_id(1001),
            discord_message_id=1,
        )
    )
    poller, _, publisher = make_poller(store, Config(digest_weekday=-1), detections=[])
    await poller.run_cycle()
    await poller.run_cycle()
    awards = [card for card in publisher.posted if card.title.startswith("🏆")]
    assert len(awards) == 1
    assert awards[0].title == "🏆 October awards"
    assert "Most races: jorgen" in awards[0].as_text()
    assert store.get_state("monthly") == {"month": "2026-10"}


async def test_no_monthly_awards_on_other_days(store, monkeypatch):
    from datetime import UTC, datetime

    import zracing.poller as poller_module

    monkeypatch.setattr(poller_module, "utcnow", lambda: datetime(2026, 11, 2, 9, tzinfo=UTC))
    poller, _, publisher = make_poller(store, Config(digest_weekday=-1), detections=[])
    await poller.run_cycle()
    assert store.get_state("monthly") == {}


# -- history import -------------------------------------------------------------


def past(days):
    return utcnow() - timedelta(days=days)


async def test_a_new_members_recent_history_is_imported_without_cards(store, config):
    races = {("1", 1001): make_result(race_id="1", started_at=past(10)),
             ("2", 1001): make_result(race_id="2", started_at=past(60))}
    poller, provider, publisher = make_poller(
        store, config,
        detections=[detection(race_id="1", started_at=past(10)),
                    detection(race_id="2", started_at=past(60))],
        results=races,
    )
    report = await poller.run_cycle()

    assert report.imported == 2 and report.posted == 0
    assert publisher.posted == []
    imported = store.get_result("1", 1001)
    assert imported.result.is_final and imported.result.status is Status.FINAL
    assert imported.discord_message_id is None
    assert store.get_state("history:1001")["days"] == 90
    assert store.open_results() == []  # never re-checked


async def test_history_is_imported_once(store, config):
    poller, provider, _ = make_poller(
        store, config,
        detections=[detection(race_id="1", started_at=past(10))],
        results={("1", 1001): make_result(race_id="1", started_at=past(10))},
    )
    await poller.run_cycle()
    calls = len(provider.fetch_calls)
    await poller.run_cycle()
    assert len(provider.fetch_calls) == calls


async def test_races_older_than_the_history_window_are_skipped(store, config):
    poller, provider, _ = make_poller(
        store, config,
        detections=[detection(race_id="1", started_at=past(120))],
        results={("1", 1001): make_result(race_id="1", started_at=past(120))},
    )
    await poller.run_cycle()
    assert provider.fetch_calls == []
    assert store.get_result("1", 1001) is None


async def test_a_failed_import_is_retried(store, config):
    class Flaky(type(make_poller(store, config)[1])):
        fail = True

        def fetch_result(self, race_id, member):
            if self.fail:
                raise RuntimeError("zwiftpower hiccup")
            return super().fetch_result(race_id, member)

    provider = Flaky(
        detections=[detection(race_id="1", started_at=past(10))],
        results={("1", 1001): make_result(race_id="1", started_at=past(10))},
    )
    poller = Poller(provider, store, FakePublisher(), config)
    await poller.run_cycle()
    assert store.get_state("history:1001") == {}

    provider.fail = False
    await poller.run_cycle()
    assert store.get_result("1", 1001) is not None
    assert store.get_state("history:1001")


async def test_a_member_with_no_profile_this_cycle_is_not_marked_done(store, config):
    poller, _, _ = make_poller(store, config, detections=[])
    await poller.run_cycle()
    assert store.get_state("history:1001") == {}


async def test_import_can_be_turned_off(store):
    poller, provider, _ = make_poller(
        store, Config(history_days=0, digest_weekday=-1, monthly_awards=False),
        detections=[detection(race_id="1", started_at=past(10))],
        results={("1", 1001): make_result(race_id="1", started_at=past(10))},
    )
    await poller.run_cycle()
    assert provider.fetch_calls == []


# -- full history import -----------------------------------------------------------


async def test_import_history_stores_every_past_race_without_cards(store, config):
    old = [detection(race_id=str(i), started_at=past(400 + i)) for i in range(3)]
    recent = detection(race_id="new", started_at=utcnow() - timedelta(hours=1))
    results = {(d.race_id, 1001): make_result(race_id=d.race_id, started_at=d.started_at)
               for d in [*old, recent]}
    poller, provider, publisher = make_poller(store, config, detections=[*old, recent],
                                              results=results)
    assert await poller.import_history() == 3
    assert publisher.posted == []
    assert store.get_result("new", 1001) is None  # left to the poll cycle, which cards it
    assert all(store.get_result(str(i), 1001).result.is_final for i in range(3))
    assert store.get_state("history:1001")["days"] == "all"
    # A re-run fetches nothing it already has.
    provider.fetch_calls.clear()
    assert await poller.import_history() == 0
    assert provider.fetch_calls == []


async def test_import_history_honours_days_and_its_time_budget(store, config):
    old = [detection(race_id=str(i), started_at=past(10 + 100 * i)) for i in range(3)]
    results = {(d.race_id, 1001): make_result(race_id=d.race_id, started_at=d.started_at)
               for d in old}
    poller, _, _ = make_poller(store, config, detections=old, results=results)
    assert await poller.import_history(days=150) == 2  # 10 and 110 days ago
    assert await poller.import_history(budget_s=-1) == 0  # out of time at once
    assert store.get_state("history:1001")["days"] == 150  # not marked "all": unfinished


# -- refresh --------------------------------------------------------------------


async def test_refresh_fills_in_new_fields_and_keeps_review_state(store, config):
    old = replace(make_result(race_id="1", started_at=past(10), is_final=True,
                              status=Status.FINAL), peak_5s=None, avg_hr=None)
    store.save_result(StoredResult(result=old, member=store.get_member_by_zwift_id(1001),
                                   discord_message_id=77))
    fresh = make_result(race_id="1", started_at=None, event_title="", peak_5s=990, avg_hr=158)
    poller, provider, publisher = make_poller(store, config, results={("1", 1001): fresh})

    assert await poller.refresh(days=90) == 1
    stored = store.get_result("1", 1001)
    assert stored.result.peak_5s == 990 and stored.result.avg_hr == 158
    assert stored.result.is_final and stored.result.status is Status.FINAL
    assert stored.result.event_title == "ZHR Morning Race"  # fill-only fields survive
    assert stored.discord_message_id == 77
    assert publisher.posted == [] and publisher.edited == []

    assert await poller.refresh(days=90) == 0  # nothing stale left


class FieldProvider(FakeProvider):
    """A provider whose races carry a field of non-members too."""

    def __init__(self, *args, riders=30, **kwargs):
        super().__init__(*args, **kwargs)
        self.riders = riders
        self.field_calls: list[str] = []

    def fetch_field(self, race_id, started_at):
        from zracing.models import FieldPower

        self.field_calls.append(race_id)
        return [FieldPower(race_id, 5000 + i, started_at, 75.0, peak_5s=700 + 10 * i,
                           peak_20m=200 + 3 * i, category="B", position=self.riders - i)
                for i in range(self.riders)]


async def test_a_new_race_stores_its_field_and_rebuilds_the_population(store, config):
    from zracing.ratings.population import load

    started = utcnow() - timedelta(hours=1)
    provider = FieldProvider(detections=[detection(started_at=started)],
                             results={("4488123", 1001): make_result(started_at=started)})
    poller = Poller(provider, store, FakePublisher(), config)
    await poller.run_cycle()
    assert provider.field_calls == ["4488123"]
    assert len(store.field_since(started - timedelta(minutes=1))) == 30
    pop = load(store)
    assert pop.riders == 30 and pop.races == 1 and pop.usable

    # A quiet cycle in a fresh process leaves a fresh population alone.
    again = Poller(FieldProvider(), store, FakePublisher(), config)
    assert await again.rebuild_population() is None


async def test_a_recheck_stores_the_field_again(store, config, members):
    """ZwiftPower fills the short power in later; the re-check picks it up."""
    started = utcnow() - timedelta(hours=9)
    result = make_result(started_at=started)
    store.save_result(StoredResult(result=result, member=members[0], discord_message_id=7,
                                   posted_at=started, last_checked_at=started))
    provider = FieldProvider(results={("4488123", 1001): result})
    poller = Poller(provider, store, FakePublisher(), config)
    poller._field_saved.add("4488123")  # stored when the race came in
    await poller.recheck(store.get_result("4488123", 1001))
    assert provider.field_calls == ["4488123"]


async def test_import_field_fills_in_stored_races_once(store, config, members):
    for race_id in ("1", "2"):
        store.save_result(StoredResult(result=make_result(race_id=race_id, started_at=past(3)),
                                       member=members[0]))
    provider = FieldProvider()
    poller = Poller(provider, store, FakePublisher(), config)
    assert await poller.import_field(90) == 2
    assert sorted(provider.field_calls) == ["1", "2"]

    rerun = FieldProvider()
    assert await Poller(rerun, store, FakePublisher(), config).import_field(90) == 0
    assert rerun.field_calls == []


async def test_import_field_fetches_rows_from_before_categories_again(store, config, members):
    from zracing.models import FieldPower

    store.save_result(StoredResult(result=make_result(race_id="1", started_at=past(3)),
                                   member=members[0]))
    store.save_field([FieldPower("1", 7, past(3), 70.0, peak_20m=250)])  # no category
    provider = FieldProvider()
    assert await Poller(provider, store, FakePublisher(), config).import_field(90) == 1
    assert provider.field_calls == ["1"]


async def test_stored_races_get_their_route_from_the_profile_rows(store, config, members):
    old = make_result(race_id="1", started_at=past(30), route=None, is_final=True,
                      status=Status.FINAL)
    store.save_result(StoredResult(result=old, member=members[0], discord_message_id=7))
    named = replace(detection(race_id="1", started_at=past(30)), route="Croissant, France",
                    distance_km=22.0)
    poller, _, publisher = make_poller(store, config, detections=[named])
    await poller.run_cycle()
    assert store.get_result("1", 1001).result.route == "Croissant, France"
    assert publisher.posted == []


async def test_a_new_race_is_stored_with_its_route(store, config):
    started = utcnow() - timedelta(hours=1)
    named = replace(detection(started_at=started), route="Croissant, France")
    poller, _, _ = make_poller(store, config, detections=[named],
                               results={("4488123", 1001): make_result(started_at=started,
                                                                       route=None)})
    await poller.run_cycle()
    assert store.get_result("4488123", 1001).result.route == "Croissant, France"


async def test_each_cycle_leaves_a_heartbeat(store, config):
    poller, _, _ = make_poller(store, config)
    await poller.run_cycle()
    beat = store.get_state("heartbeat")
    assert beat["at"] and beat["errors"] == 0 and beat["posted"] == 0


async def test_a_new_card_says_what_it_took_in_its_category(store, config):
    started = utcnow() - timedelta(hours=1)
    provider = FieldProvider(detections=[detection(started_at=started)],
                             results={("4488123", 1001): make_result(started_at=started)})
    publisher = FakePublisher()
    await Poller(provider, store, publisher, config).run_cycle()
    lines = publisher.posted[0].lines
    assert any(line.strip().startswith("📊 Cat B winner") for line in lines)


async def test_stored_races_get_their_race_type_too(store, config, members):
    old = make_result(race_id="1", started_at=past(30), is_final=True, status=Status.FINAL)
    store.save_result(StoredResult(result=old, member=members[0], discord_message_id=7))
    typed = replace(detection(race_id="1", started_at=past(30)), race_type="Time trial")
    poller, _, _ = make_poller(store, config, detections=[typed])
    await poller.run_cycle()
    result = store.get_result("1", 1001).result
    assert result.race_type == "Time trial" and result.route == "Watopia Figure 8"


async def test_a_group_ride_stores_no_field_and_ranks_nothing(store, config):
    started = utcnow() - timedelta(hours=1)
    ride = replace(detection(started_at=started), race_type="Group ride")
    provider = FieldProvider(detections=[ride],
                             results={("4488123", 1001): make_result(started_at=started)})
    publisher = FakePublisher()
    report = await Poller(provider, store, publisher, config).run_cycle()
    assert provider.field_calls == []
    assert publisher.posted == [] and report.posted == 0  # stored, never carded
    stored = store.get_result("4488123", 1001)
    assert stored.result.race_type == "Group ride" and stored.result.is_final


async def test_an_uncarded_group_ride_is_not_carded_on_a_recheck(store, config, members):
    ride = make_result(started_at=past(1), race_type="Group ride")
    stored = store.save_result(StoredResult(result=ride, member=members[0]))
    poller, _, publisher = make_poller(store, config,
                                       results={("4488123", 1001): make_result()})
    await poller.recheck(stored)
    assert publisher.posted == []


async def test_field_rows_already_stored_for_a_group_ride_are_left_out(store, config, members):
    from zracing.models import FieldPower

    ride = make_result(race_id="9", started_at=past(3), race_type="Group ride")
    store.save_result(StoredResult(result=ride, member=members[0]))
    store.save_field([FieldPower("9", 5000 + i, past(3), 75.0, peak_20m=250, category="B",
                                 position=i + 1) for i in range(30)])
    built = await Poller(FieldProvider(), store, FakePublisher(), config).rebuild_population(
        force=True)
    assert built.riders == 0 and built.races == 0


class SegmentProvider(FakeProvider):
    """A provider with segment times and names."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.effort_calls: list[str] = []
        self.name_calls: list[tuple[str, str]] = []

    def fetch_efforts(self, race_id, started_at, title, zwift_ids):
        from zracing.models import SegmentEffort

        self.effort_calls.append(race_id)
        return [SegmentEffort(race_id, z, 38, 255.0 + i, started_at=started_at,
                              event_title=title) for i, z in enumerate(sorted(zwift_ids))]

    def fetch_segment_names(self, race_id, category="A"):
        self.name_calls.append((race_id, category))
        return {38: "Titans Grove Forward"}


async def test_a_new_event_stores_segment_times_and_names_a_segment_once(store, config):
    started = utcnow() - timedelta(hours=1)
    provider = SegmentProvider(detections=[detection(started_at=started)],
                               results={("4488123", 1001): make_result(started_at=started)})
    await Poller(provider, store, FakePublisher(), config).run_cycle()
    assert provider.effort_calls == ["4488123"]
    assert store.segments()[38].name == "Titans Grove Forward"
    assert store.segments()[38].kind == "KOM"
    assert {e.zwift_id for e in store.efforts(race_id="4488123")} == {1001, 1002}

    # A second event on the same segment needs no name lookup.
    again = SegmentProvider()
    poller = Poller(again, store, FakePublisher(), config)
    await poller._save_segments(make_result(race_id="77", started_at=started))
    assert again.effort_calls == ["77"] and again.name_calls == []


async def test_group_rides_count_for_segments_and_the_import_skips_done_events(
        store, config, members):
    ride = make_result(race_id="1", started_at=past(3), race_type="Group ride")
    race = make_result(race_id="2", started_at=past(2))
    for result in (ride, race):
        store.save_result(StoredResult(result=result, member=members[0]))
    provider = SegmentProvider()
    assert await Poller(provider, store, FakePublisher(), config).import_segments(0) == 4
    assert sorted(provider.effort_calls) == ["1", "2"]
    rerun = SegmentProvider()
    assert await Poller(rerun, store, FakePublisher(), config).import_segments(0) == 0
    assert rerun.effort_calls == []


async def test_the_segment_import_reclassifies_stored_segments(store, config):
    from zracing.models import Segment

    store.save_segments([Segment(5, "The Clyde Kicker", "Sprint"),
                         Segment(6, "Champs-Élysées Lap", "KOM")])
    await Poller(SegmentProvider(), store, FakePublisher(), config).import_segments(0)
    assert store.segments()[5].kind == "KOM" and store.segments()[6].kind == ""


async def test_teammates_in_a_fetched_race_are_carded_in_the_same_cycle(store, config):
    """Only one member's race list shows the race yet; the result page has both."""
    started = utcnow() - timedelta(hours=1)
    provider = FakeProvider(
        detections=[detection(started_at=started)],  # only 1001's list has it
        results={("4488123", 1001): make_result(started_at=started),
                 ("4488123", 1002): make_result(zwift_id=1002, started_at=started,
                                                position_cat=6)},
    )
    publisher = FakePublisher()
    report = await Poller(provider, store, publisher, config).run_cycle()
    assert report.posted == 2 and report.group_cards == 1  # two cards and a group card
    assert store.get_result("4488123", 1002) is not None

    # When 1002's own list catches up, nothing is carded twice.
    provider.detections = [detection(started_at=started),
                           detection(zwift_id=1002, started_at=started)]
    again = FakePublisher()
    await Poller(provider, store, again, config).run_cycle()
    assert again.posted == []


async def test_a_recheck_cards_teammates_whose_race_lists_lag(store, config, members):
    started = utcnow() - timedelta(hours=3)
    mine = make_result(started_at=started)
    store.save_result(StoredResult(result=mine, member=members[0], discord_message_id=7,
                                   posted_at=started))
    provider = FakeProvider(results={
        ("4488123", 1001): mine,
        ("4488123", 1002): make_result(zwift_id=1002, started_at=started, position_cat=6),
    })
    publisher = FakePublisher()
    await Poller(provider, store, publisher, config).run_cycle()
    assert store.get_result("4488123", 1002).discord_message_id is not None
    assert any("sondre" in card.summary for card in publisher.posted)
