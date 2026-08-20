#!/usr/bin/env python3
"""Register the six slash commands with Discord.

The gateway client syncs its command tree on connect. With no gateway there is
nothing to do that, so this script PUTs the definitions directly. Run it once,
and again whenever a command's name, description or options change.

    DISCORD_APP_ID=... DISCORD_BOT_TOKEN=... DISCORD_GUILD_ID=... \
      python scripts/register_commands.py

Guild-scoped registration is deliberate: it takes effect immediately, where
global commands can take an hour to propagate. This is a single-guild bot.
"""

from __future__ import annotations

import json
import os
import sys

import httpx

STRING, INTEGER, USER = 3, 4, 6

COMMANDS = [
    {
        "name": "link",
        "description": "Map your Discord account to a Zwift rider id",
        "options": [
            {
                "name": "zwift_id",
                "description": "Your Zwift rider id — the number in your ZwiftPower profile URL",
                "type": INTEGER,
                "required": True,
            }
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
]


def main() -> int:
    app_id = os.environ.get("DISCORD_APP_ID", "")
    token = os.environ.get("DISCORD_BOT_TOKEN", "") or os.environ.get("DISCORD_TOKEN", "")
    guild_id = os.environ.get("DISCORD_GUILD_ID", "")

    missing = [
        name
        for name, value in (
            ("DISCORD_APP_ID", app_id),
            ("DISCORD_BOT_TOKEN", token),
            ("DISCORD_GUILD_ID", guild_id),
        )
        if not value
    ]
    if missing:
        print(f"missing {', '.join(missing)}", file=sys.stderr)
        return 2

    url = f"https://discord.com/api/v10/applications/{app_id}/guilds/{guild_id}/commands"
    response = httpx.put(
        url,
        headers={"Authorization": f"Bot {token}"},
        json=COMMANDS,
        timeout=30.0,
    )
    if response.status_code >= 400:
        print(f"FAIL  {response.status_code}: {response.text[:500]}", file=sys.stderr)
        return 1

    registered = [command["name"] for command in response.json()]
    print(f"OK    registered {len(registered)} commands: {', '.join(sorted(registered))}")
    print(json.dumps(response.json(), indent=2)[:400])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
