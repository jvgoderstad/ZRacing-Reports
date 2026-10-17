"""The Discord application: command definitions and the setup calls.

With no gateway connection there is nothing to sync the command tree on
connect, so `zracing register` PUTs these definitions directly. Run it again
whenever a command's name, description or options change.

Guild-scoped registration is deliberate: it takes effect immediately, where
global commands can take an hour to propagate. This is a single-guild bot.

Everything here needs only the bot token: the application id and public key
are read back from Discord rather than configured by hand.
"""

from __future__ import annotations

from typing import Any

import httpx

API = "https://discord.com/api/v10"
TIMEOUT = 30.0

STRING, INTEGER, USER = 3, 4, 6

COMMANDS: list[dict[str, Any]] = [
    {
        "name": "link",
        "description": "Map a Discord account to a Zwift rider id",
        "options": [
            {
                "name": "zwift_id",
                "description": "The Zwift rider id — the number in the ZwiftPower profile URL",
                "type": INTEGER,
                "required": True,
            },
            {
                "name": "member",
                "description": "Link someone else instead of you (needs Manage Server)",
                "type": USER,
                "required": False,
            },
        ],
    },
    {
        "name": "profile",
        "description": "Season record, Clean, and last 5 races",
        "options": [
            {
                "name": "member",
                "description": "Whose profile to show — defaults to you",
                "type": USER,
                "required": False,
            }
        ],
    },
    {
        "name": "h2h",
        "description": "Head-to-head record against another member",
        "options": [
            {
                "name": "member",
                "description": "Who to compare against",
                "type": USER,
                "required": True,
            }
        ],
    },
    {"name": "standings", "description": "Season table"},
    {"name": "season", "description": "Current season status"},
    {
        "name": "recheck",
        "description": "Force a re-poll of one race",
        "options": [
            {
                "name": "race",
                "description": "ZwiftPower event id, as shown on the card",
                "type": STRING,
                "required": True,
            }
        ],
    },
    {"name": "help", "description": "What this bot does, and its commands"},
]


class DiscordError(RuntimeError):
    pass


def _call(method: str, path: str, token: str, **kwargs: Any) -> Any:
    response = httpx.request(
        method,
        f"{API}{path}",
        headers={"Authorization": f"Bot {token}"},
        timeout=TIMEOUT,
        **kwargs,
    )
    if response.status_code >= 400:
        raise DiscordError(f"{method} {path}: {response.status_code} {response.text[:300]}")
    return response.json() if response.content else None


def application(token: str) -> dict[str, Any]:
    """The bot's own application: `id`, `verify_key`, `interactions_endpoint_url`…"""
    return _call("GET", "/applications/@me", token)


def register_commands(token: str, guild_id: str) -> list[str]:
    app_id = application(token)["id"]
    registered = _call(
        "PUT", f"/applications/{app_id}/guilds/{guild_id}/commands", token, json=COMMANDS
    )
    return sorted(command["name"] for command in registered)


def set_interactions_endpoint(token: str, url: str) -> None:
    """Point Discord at the Vercel endpoint.

    Discord tests the URL before accepting it — a signed PING and a request
    with a bad signature that must get a 401 — so this fails unless the
    deployment is live and has the right DISCORD_PUBLIC_KEY.
    """
    _call("PATCH", "/applications/@me", token, json={"interactions_endpoint_url": url})
