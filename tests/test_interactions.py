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


def test_standings_and_season_answer_publicly(commands):
    handlers, _ = commands
    for name in ("standings", "season"):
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
    assert "`/standings` —" in body
