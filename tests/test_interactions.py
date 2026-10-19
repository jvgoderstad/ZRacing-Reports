"""The HTTP interactions path, including the bit that keeps strangers out."""

from __future__ import annotations

import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from tests.conftest import make_stored
from zracing.bot.handlers import Commands
from zracing.interactions import (
    CHANNEL_MESSAGE_WITH_SOURCE,
    EPHEMERAL,
    PONG,
    Unauthorized,
    dispatch,
    verify,
)
from zracing.storage.memory import MemoryStore


@pytest.fixture
def keypair():
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    return private, public


@pytest.fixture
def commands(members, config):
    store = MemoryStore(members=members)
    store.save_result(make_stored(members[0]))
    return Commands(store, config), store


def signed(private, timestamp: str, body: bytes) -> str:
    return private.sign(timestamp.encode() + body).hex()


def interaction(name: str, options=None, user_id=1, **extra):
    payload = {
        "type": 2,
        "data": {"name": name, "options": options or []},
        "member": {"user": {"id": str(user_id), "username": "jorgen"}},
    }
    payload.update(extra)
    return payload


def text(response) -> str:
    return response["data"]["content"]


# -- verification -------------------------------------------------------------


def test_a_genuine_discord_request_verifies(keypair):
    private, public = keypair
    body = b'{"type":1}'
    verify(public, signed(private, "1700000000", body), "1700000000", body)


def test_a_forged_signature_is_rejected(keypair):
    _, public = keypair
    other = Ed25519PrivateKey.generate()
    body = b'{"type":1}'
    with pytest.raises(Unauthorized):
        verify(public, signed(other, "1700000000", body), "1700000000", body)


def test_a_tampered_body_is_rejected(keypair):
    """Sign one payload, send another — the classic replay-with-edits."""
    private, public = keypair
    signature = signed(private, "1700000000", b'{"type":1}')
    with pytest.raises(Unauthorized):
        verify(public, signature, "1700000000", b'{"type":2,"data":{"name":"link"}}')


def test_a_reused_timestamp_is_rejected(keypair):
    private, public = keypair
    body = b'{"type":1}'
    signature = signed(private, "1700000000", body)
    with pytest.raises(Unauthorized):
        verify(public, signature, "1700009999", body)


@pytest.mark.parametrize(
    "public_key,signature,timestamp",
    [("", "aa", "1"), ("aa", "", "1"), ("aa", "bb", ""), ("zz", "zz", "1")],
)
def test_missing_or_malformed_signature_material_is_rejected(public_key, signature, timestamp):
    with pytest.raises(Unauthorized):
        verify(public_key, signature, timestamp, b"{}")


# -- dispatch -----------------------------------------------------------------


def test_ping_gets_pong(commands):
    handlers, _ = commands
    assert dispatch({"type": 1}, handlers) == {"type": PONG}


def test_link_writes_the_member(commands):
    handlers, store = commands
    response = dispatch(
        interaction("link", [{"name": "zwift_id", "value": 5005}], user_id=99), handlers
    )
    assert response["type"] == CHANNEL_MESSAGE_WITH_SOURCE
    assert response["data"]["flags"] == EPHEMERAL
    assert store.get_member_by_discord_id(99).zwift_id == 5005


def test_link_refuses_to_steal_someone_elses_rider(commands):
    handlers, _ = commands
    response = dispatch(
        interaction("link", [{"name": "zwift_id", "value": 1001}], user_id=99), handlers
    )
    assert "already linked to jorgen" in text(response)


def test_profile_defaults_to_the_caller(commands):
    handlers, _ = commands
    assert "jorgen" in text(dispatch(interaction("profile", user_id=1), handlers))


def test_profile_of_another_member_uses_the_resolved_name(commands):
    handlers, _ = commands
    payload = interaction(
        "profile",
        [{"name": "member", "value": "2"}],
        resolved_users={"2": {"username": "sondre"}},
    )
    payload["data"]["resolved"] = {"users": {"2": {"username": "sondre"}}}
    assert "sondre" in text(dispatch(payload, handlers))


def test_standings_profile_and_records_answer_publicly(commands):
    handlers, _ = commands
    for name in ("standings", "profile", "records"):
        response = dispatch(interaction(name), handlers)
        assert "flags" not in response["data"]


def test_h2h_against_yourself_is_handled(commands):
    handlers, _ = commands
    response = dispatch(interaction("h2h", [{"name": "member", "value": "1"}], user_id=1), handlers)
    assert "as fast as yourself" in text(response)


def test_recheck_queues_work_for_the_next_cycle(commands):
    handlers, store = commands
    response = dispatch(
        interaction("recheck", [{"name": "race", "value": "4488123"}], user_id=1), handlers
    )
    assert "queued" in text(response)
    assert store.get_result("4488123", 1001).recheck_requested is True


def test_recheck_of_an_unknown_race_says_so(commands):
    handlers, _ = commands
    response = dispatch(
        interaction("recheck", [{"name": "race", "value": "9999999"}], user_id=1), handlers
    )
    assert "No stored result" in text(response)


def test_mentions_are_never_expanded(commands):
    """A card or reply must not be able to ping the channel."""
    handlers, _ = commands
    response = dispatch(interaction("standings"), handlers)
    assert response["data"]["allowed_mentions"] == {"parse": []}


def test_an_unknown_command_does_not_explode(commands):
    handlers, _ = commands
    assert "Unknown command" in text(dispatch(interaction("nonsense"), handlers))


def test_a_failing_command_answers_instead_of_hanging(commands, config):
    class Broken(Commands):
        def standings(self):
            raise RuntimeError("supabase is down")

    handlers = Broken(MemoryStore(), config)
    response = dispatch(interaction("standings"), handlers)
    assert response["type"] == CHANNEL_MESSAGE_WITH_SOURCE
    assert response["data"]["flags"] == EPHEMERAL


def test_the_payload_is_json_serialisable(commands):
    """Whatever comes back has to survive json.dumps in the Vercel handler."""
    handlers, _ = commands
    json.dumps(dispatch(interaction("standings"), handlers))


# -- the GET status report ----------------------------------------------------


def test_a_real_public_key_is_echoed_for_doctor():
    from zracing.interactions import public_key_status

    assert public_key_status("AB" * 32) == ("ab" * 32, None)


def test_a_bot_token_in_the_public_key_field_is_never_echoed():
    from zracing.interactions import public_key_status

    shown, problem = public_key_status("MTU2MDkyOTg3MDAyMjk2NzMyNg.GxxxxX.not-a-real-token")
    assert shown == ""
    assert "not a public key" in problem


# -- linking someone else -----------------------------------------------------


def link_for(target: int, permissions: str, zwift_id: int = 5005):
    payload = interaction(
        "link",
        [{"name": "zwift_id", "value": zwift_id}, {"name": "member", "value": str(target)}],
        user_id=1,
    )
    payload["member"]["permissions"] = permissions
    payload["data"]["resolved"] = {
        "users": {str(target): {"username": "sondre_u", "global_name": "Sondre"}},
        "members": {str(target): {"nick": "Sondre B"}},
    }
    return payload


def test_a_manager_can_link_another_member(commands):
    handlers, store = commands
    response = dispatch(link_for(77, permissions=str(1 << 5)), handlers)
    assert "Linked **Sondre B**" in text(response)
    assert store.get_member_by_discord_id(77).zwift_id == 5005
    assert store.get_member_by_discord_id(1).zwift_id == 1001  # the manager's own link is untouched


def test_an_admin_can_link_another_member(commands):
    handlers, store = commands
    dispatch(link_for(77, permissions=str(1 << 3)), handlers)
    assert store.get_member_by_discord_id(77) is not None


def test_a_regular_member_cannot_link_someone_else(commands):
    handlers, store = commands
    response = dispatch(link_for(77, permissions="0"), handlers)
    assert "Manage Server" in text(response)
    assert response["data"]["flags"] == EPHEMERAL
    assert store.get_member_by_discord_id(77) is None


def test_naming_yourself_as_member_needs_no_permission(commands):
    handlers, store = commands
    dispatch(link_for(1, permissions="0", zwift_id=6006), handlers)
    assert store.get_member_by_discord_id(1).zwift_id == 6006


# -- /help --------------------------------------------------------------------


def test_help_lists_every_registered_command_privately(commands):
    from zracing.discord_app import COMMANDS

    handlers, _ = commands
    response = dispatch(interaction("help"), handlers)
    body = text(response)
    for command in COMMANDS:
        assert f"`/{command['name']}" in body
    assert response["data"]["flags"] == EPHEMERAL


def test_help_shows_required_and_optional_options(commands):
    handlers, _ = commands
    body = text(dispatch(interaction("help"), handlers))
    assert "`/link <zwift_id> [member]`" in body
    assert "`/h2h <member>`" in body
    assert "`/standings [series]`" in body
    assert "`/help` —" in body


# -- series standings, records, race, autocomplete --------------------------------


def series_store(commands, members):
    handlers, store = commands
    store.save_result(make_stored(members[0], race_id="10", zp_points=40.0,
                                  event_title="NCF eCUP 26/27 - Sesong 1 - Runde 1 - Sc - H"))
    store.save_result(make_stored(members[1], race_id="10", zwift_id=1002, zp_points=55.0,
                                  position_cat=2,
                                  event_title="NCF eCUP 26/27 - Sesong 1 - Runde 1 - Sc - H"))
    return handlers


def test_standings_without_a_series_lists_every_series(commands, members):
    handlers = series_store(commands, members)
    body = text(dispatch(interaction("standings"), handlers))
    assert "**NCF eCUP 26/27 - Sesong 1**" in body
    assert "leader sondre 55 pts" in body


def test_standings_for_one_series(commands, members):
    handlers = series_store(commands, members)
    payload = interaction("standings", [{"name": "series", "value": "ncf"}])
    body = text(dispatch(payload, handlers))
    assert body.index("sondre") < body.index("jorgen")
    assert "ZHR Morning Race" not in body


def test_unknown_series_is_said_privately(commands, members):
    handlers = series_store(commands, members)
    response = dispatch(interaction("standings", [{"name": "series", "value": "tour"}]), handlers)
    assert "No series matching" in text(response)
    assert response["data"]["flags"] == EPHEMERAL


def test_records_for_yourself(commands):
    handlers, _ = commands
    body = text(dispatch(interaction("records"), handlers))
    assert "jorgen — records" in body and "5m" in body


def test_race_by_id_and_by_name(commands, members):
    handlers = series_store(commands, members)
    by_id = text(dispatch(interaction("race", [{"name": "race", "value": "10"}]), handlers))
    by_name = text(dispatch(interaction("race", [{"name": "race", "value": "ecup"}]), handlers))
    assert by_id == by_name
    # Same finish time, so the better placing (sondre, P2) goes first.
    assert by_id.index("sondre") < by_id.index("jorgen")
    assert "zwiftpower.com/events.php?zid=10" in by_id


def autocomplete_payload(name, option, value, user_id=1):
    return {
        "type": 4,
        "data": {"name": name, "options": [{"name": option, "value": value, "focused": True}]},
        "member": {"user": {"id": str(user_id), "username": "jorgen"}},
    }


def test_series_autocomplete(commands, members):
    handlers = series_store(commands, members)
    response = dispatch(autocomplete_payload("standings", "series", "ncf"), handlers)
    assert response["type"] == 8
    assert response["data"]["choices"] == [
        {"name": "NCF eCUP 26/27 - Sesong 1", "value": "NCF eCUP 26/27 - Sesong 1"}
    ]


def test_recheck_autocomplete_offers_only_your_races(commands, members):
    handlers, store = commands
    store.save_result(make_stored(members[1], race_id="77", zwift_id=1002,
                                  event_title="Sondre Only"))
    choices = dispatch(autocomplete_payload("recheck", "race", ""), handlers)["data"]["choices"]
    assert [c["value"] for c in choices] == ["4488123"]


def test_recheck_accepts_a_typed_name(commands):
    handlers, store = commands
    response = dispatch(interaction("recheck", [{"name": "race", "value": "morning"}]), handlers)
    assert "queued" in text(response)
    assert store.get_result("4488123", 1001).recheck_requested


# -- image replies ----------------------------------------------------------------


@pytest.fixture
def imaged(members):
    from zracing.config import Config

    store = MemoryStore(members=members)
    store.save_result(make_stored(members[0]))
    return Commands(store, Config(public_url="https://z.example", stats_window_days=0)), store


def test_profile_replies_with_an_image_when_there_is_a_public_url(imaged):
    handlers, _ = imaged
    data = dispatch(interaction("profile"), handlers)["data"]
    assert data["content"] == ""
    embed = data["embeds"][0]
    assert embed["title"] == "jorgen — race history"
    assert embed["image"]["url"].startswith("https://z.example/api/image?kind=profile&rider=1001&v=")


def test_the_image_url_changes_when_the_data_does(imaged, members):
    handlers, store = imaged
    first = dispatch(interaction("records"), handlers)["data"]["embeds"][0]["image"]["url"]
    store.save_result(make_stored(members[0], race_id="2", peak_5m=400))
    second = dispatch(interaction("records"), handlers)["data"]["embeds"][0]["image"]["url"]
    assert first != second


def test_race_image_links_to_zwiftpower(imaged):
    handlers, _ = imaged
    embed = dispatch(interaction("race", [{"name": "race", "value": "4488123"}]), handlers)[
        "data"]["embeds"][0]
    assert "kind=group&race=4488123" in embed["image"]["url"]
    assert embed["url"] == "https://zwiftpower.com/events.php?zid=4488123"


def test_h2h_replies_with_an_image_that_tracks_both_riders(imaged, members):
    handlers, store = imaged
    store.save_result(make_stored(members[1], zwift_id=1002, finish_time_s=3016.0))

    def url():
        response = dispatch(interaction("h2h", [{"name": "member", "value": "2"}]), handlers)
        embed = response["data"]["embeds"][0]
        assert embed["title"] == "jorgen vs sondre"
        return embed["image"]["url"]

    first = url()
    assert "kind=h2h&a=1001&b=1002&v=" in first
    store.save_result(make_stored(members[1], race_id="9", zwift_id=1002))  # not shared
    assert url() != first


def test_standings_overview_replies_with_an_image(imaged):
    handlers, _ = imaged
    embed = dispatch(interaction("standings"), handlers)["data"]["embeds"][0]
    assert embed["title"] == "Series standings"
    assert embed["image"]["url"].startswith("https://z.example/api/image?kind=series&v=")


def test_leaderboard_and_form_reply_with_images(imaged):
    handlers, _ = imaged
    board = dispatch(interaction("leaderboard", [{"name": "metric", "value": "wkg"}]), handlers)
    embed = board["data"]["embeds"][0]
    assert embed["title"] == "Leaderboard — Average race W/kg"
    assert "kind=leaderboard&metric=wkg&v=" in embed["image"]["url"]
    default = dispatch(interaction("leaderboard"), handlers)["data"]["embeds"][0]
    assert "metric=20m" in default["image"]["url"]
    form = dispatch(interaction("form"), handlers)["data"]["embeds"][0]
    assert form["title"] == "jorgen — form"
    assert "kind=form&rider=1001&v=" in form["image"]["url"]


def test_form_needs_a_link(commands):
    handlers, _ = commands
    response = dispatch(interaction("form", user_id=99), handlers)
    assert "has not linked" in text(response)


def test_style_replies_with_an_image(imaged):
    handlers, _ = imaged
    embed = dispatch(interaction("style"), handlers)["data"]["embeds"][0]
    assert embed["title"] == "jorgen — rider style"
    assert "kind=style&rider=1001&v=" in embed["image"]["url"]


def test_profile_image_url_moves_when_another_members_power_does(imaged, members):
    handlers, store = imaged
    first = dispatch(interaction("profile"), handlers)["data"]["embeds"][0]["image"]["url"]
    store.save_result(make_stored(members[1], race_id="7", zwift_id=1002, peak_5s=1500))
    second = dispatch(interaction("profile"), handlers)["data"]["embeds"][0]["image"]["url"]
    assert first != second


def test_status_reads_the_last_poll_privately(commands):
    from datetime import timedelta

    from zracing.config import utcnow

    handlers, store = commands
    store.set_state("heartbeat", {"at": (utcnow() - timedelta(minutes=12)).isoformat(),
                                  "posted": 2, "errors": 0})
    response = dispatch(interaction("status"), handlers)
    body = text(response)
    assert "🟢 Polling on schedule · last poll 12 min ago" in body
    assert "Last cycle: 2 posted" in body
    assert "Style ranks: not built yet" in body
    assert response["data"]["flags"] == EPHEMERAL


def test_segments_reply_with_the_board_and_autocomplete_by_name(imaged):
    from zracing.models import Segment, SegmentEffort

    handlers, store = imaged
    store.save_segments([Segment(38, "Titans Grove Forward", "KOM"),
                         Segment(34, "Fuego Flats Short", "Sprint")])
    store.save_efforts([SegmentEffort("1", 1001, 38, 255.17, wkg=4.9, event_title="ZRL")])
    embed = dispatch(interaction("segments", options=[{"name": "segment", "value": "38"}]),
                     handlers)["data"]["embeds"][0]
    assert embed["title"] == "Titans Grove Forward — KOM board"
    assert "kind=segment&id=38&v=" in embed["image"]["url"]
    by_name = dispatch(interaction("segments", options=[
        {"name": "segment", "value": "titans"}]), handlers)["data"]["embeds"][0]
    assert by_name["title"] == "Titans Grove Forward — KOM board"
    missing = dispatch(interaction("segments", options=[{"name": "segment", "value": "alpe"}]),
                       handlers)
    assert "No segment matching" in text(missing)
    assert handlers.segment_choices("fuego") == [("Fuego Flats Short · Sprint", "34")]
