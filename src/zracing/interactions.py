"""Discord HTTP interactions — slash commands with no gateway.

Discord will POST every slash command to a public HTTPS endpoint if you give it
one, which is how the slash commands work with no always-on process.

Two rules Discord enforces, and both are load-bearing:

  1. **Every request must be verified.** Discord signs each POST with Ed25519
     over `timestamp + body`. An endpoint that skips this lets anyone on the
     internet run `/link` as anybody. Unverified requests must get a 401, and
     Discord itself checks that during endpoint registration.
  2. **Reply within 3 seconds** or the interaction is dead. Every handler here
     is one or two Supabase reads, which is comfortably inside that — but it is
     the reason `/recheck` queues work for the next poll cycle instead of
     logging in to ZwiftPower and fetching.

Transport-agnostic on purpose: this module takes bytes and returns a dict, so it
is testable without a web framework and portable off Vercel if that ever matters.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from zracing.bot.handlers import Commands, Reply

log = logging.getLogger(__name__)

PING = 1
APPLICATION_COMMAND = 2
APPLICATION_COMMAND_AUTOCOMPLETE = 4

PONG = 1
CHANNEL_MESSAGE_WITH_SOURCE = 4
AUTOCOMPLETE_RESULT = 8

EPHEMERAL = 1 << 6

ADMINISTRATOR = 1 << 3
MANAGE_GUILD = 1 << 5


class Unauthorized(Exception):
    """The signature did not check out. Answer 401 and nothing else."""


def verify(public_key: str, signature: str, timestamp: str, body: bytes) -> None:
    """Raise `Unauthorized` unless Discord really signed this request."""
    if not (public_key and signature and timestamp):
        raise Unauthorized("missing signature material")
    try:
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key))
        key.verify(bytes.fromhex(signature), timestamp.encode() + body)
    except (InvalidSignature, ValueError) as exc:
        raise Unauthorized(str(exc)) from exc


def _option(data: dict[str, Any], name: str) -> Any:
    for option in data.get("options") or []:
        if option.get("name") == name:
            return option.get("value")
    return None


def _invoker(payload: dict[str, Any]) -> tuple[int, str]:
    """Who ran the command. In a guild that's `member.user`; in a DM, `user`."""
    user = (payload.get("member") or {}).get("user") or payload.get("user") or {}
    display = user.get("global_name") or user.get("username") or "someone"
    return int(user.get("id", 0)), display


def _resolved_name(payload: dict[str, Any], user_id: int) -> str:
    resolved = payload["data"].get("resolved") or {}
    member = (resolved.get("members") or {}).get(str(user_id)) or {}
    user = (resolved.get("users") or {}).get(str(user_id)) or {}
    return member.get("nick") or user.get("global_name") or user.get("username") or "that rider"


def _can_manage(payload: dict[str, Any]) -> bool:
    """Whether the invoker may act for other members: Manage Server or admin.

    Discord puts the invoker's resolved guild permissions on every guild
    interaction, so this needs no extra API call.
    """
    permissions = int((payload.get("member") or {}).get("permissions") or 0)
    return bool(permissions & (ADMINISTRATOR | MANAGE_GUILD))


def _message(reply: Reply) -> dict[str, Any]:
    data: dict[str, Any] = {"content": reply.content, "allowed_mentions": {"parse": []}}
    if reply.embeds:
        data["embeds"] = reply.embeds
    if reply.ephemeral:
        data["flags"] = EPHEMERAL
    return {"type": CHANNEL_MESSAGE_WITH_SOURCE, "data": data}


def public_key_status(public_key: str) -> tuple[str, str | None]:
    """What the endpoint may safely say about its DISCORD_PUBLIC_KEY.

    A real public key is 64 hex characters and is public by design, so it is
    echoed for `zracing doctor` to compare. Anything else is never echoed: the
    likeliest wrong value is the bot token pasted into the wrong field, and
    reflecting that from a public URL would leak it.
    """
    if not public_key:
        return "", None
    if re.fullmatch(r"[0-9a-fA-F]{64}", public_key):
        return public_key.lower(), None
    return "", "DISCORD_PUBLIC_KEY is not a public key (expected 64 hex characters)"


def misconfigured(payload: dict[str, Any], missing: list[str]) -> dict[str, Any]:
    """Answer a verified request when the deployment itself is not set up."""
    if payload.get("type") == PING:
        return {"type": PONG}
    return _message(
        Reply(f"The bot is not fully set up: Vercel is missing {', '.join(missing)}.", True)
    )


def autocomplete(payload: dict[str, Any], commands: Commands) -> dict[str, Any]:
    """Suggestions while someone types an option marked `autocomplete`.

    Discord sends these on every keystroke and expects an answer inside its
    three seconds like any other interaction; a failure here must answer with
    no suggestions rather than an error.
    """
    data = payload.get("data") or {}
    focused = next((o for o in data.get("options") or [] if o.get("focused")), {})
    query = str(focused.get("value") or "")
    user_id, _ = _invoker(payload)
    try:
        if data.get("name") == "standings":
            choices = commands.series_choices(query)
        elif data.get("name") == "race":
            choices = commands.race_choices(query)
        elif data.get("name") == "recheck":
            choices = commands.race_choices(query, discord_id=user_id)
        elif data.get("name") == "segments":
            choices = commands.segment_choices(query)
        else:
            choices = []
    except Exception:
        log.exception("autocomplete for %s failed", data.get("name"))
        choices = []
    return {
        "type": AUTOCOMPLETE_RESULT,
        "data": {"choices": [{"name": label, "value": value} for label, value in choices]},
    }


def dispatch(payload: dict[str, Any], commands: Commands) -> dict[str, Any]:
    """Turn one verified interaction into the JSON body Discord expects."""
    if payload.get("type") == PING:
        return {"type": PONG}

    if payload.get("type") == APPLICATION_COMMAND_AUTOCOMPLETE:
        return autocomplete(payload, commands)

    if payload.get("type") != APPLICATION_COMMAND:
        return _message(Reply("Not something this bot knows how to do.", ephemeral=True))

    data = payload.get("data") or {}
    name = data.get("name")
    user_id, display_name = _invoker(payload)

    try:
        if name == "link":
            zwift_id = int(_option(data, "zwift_id"))
            target = _option(data, "member")
            if target and int(target) != user_id:
                if not _can_manage(payload):
                    return _message(
                        Reply("Linking someone else needs the Manage Server permission.", True)
                    )
                return _message(
                    commands.link(int(target), _resolved_name(payload, int(target)), zwift_id)
                )
            return _message(commands.link(user_id, display_name, zwift_id))

        if name in ("profile", "records"):
            show = commands.profile if name == "profile" else commands.records
            target = _option(data, "member")
            if target:
                return _message(show(int(target), _resolved_name(payload, int(target))))
            return _message(show(user_id, display_name))

        if name in ("form", "style"):
            show = commands.form if name == "form" else commands.style
            target = _option(data, "member")
            if target:
                return _message(show(int(target), _resolved_name(payload, int(target))))
            return _message(show(user_id, display_name))

        if name == "leaderboard":
            return _message(commands.leaderboard(_option(data, "metric")))

        if name == "h2h":
            return _message(commands.h2h(user_id, int(_option(data, "member"))))

        if name == "standings":
            return _message(commands.standings(_option(data, "series")))

        if name == "race":
            return _message(commands.race(str(_option(data, "race"))))

        if name == "segments":
            return _message(commands.segment(str(_option(data, "segment") or "")))

        if name == "help":
            return _message(commands.help())

        if name == "status":
            return _message(commands.status())

        if name == "upcoming":
            return _message(commands.upcoming())

        if name == "recheck":
            return _message(commands.request_recheck(user_id, str(_option(data, "race"))))
    except Exception:
        log.exception("command %s failed", name)
        return _message(Reply("That broke. The logs know why.", ephemeral=True))

    return _message(Reply(f"Unknown command `{name}`.", ephemeral=True))
