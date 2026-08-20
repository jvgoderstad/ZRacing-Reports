"""Slash commands over the gateway.

| /link <zwift-id>    | map a Discord user to a Zwift rider |
| /profile [@member]  | season record, Clean, last 5 races  |
| /h2h @member        | head-to-head record                 |
| /standings          | season table                        |
| /season             | current season status               |
| /recheck <race>     | force a re-poll                     |

Thin by design: everything real lives in `bot/handlers.py`, shared with the
serverless interactions endpoint. The one difference is `/recheck` — with a
process already running there is no reason to defer the fetch to the next cycle,
so this front end does it immediately.
"""

from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands

from zracing.bot import views
from zracing.bot.handlers import Commands
from zracing.config import Config
from zracing.poller import Poller
from zracing.storage.base import Store

log = logging.getLogger(__name__)


def register(tree: app_commands.CommandTree, store: Store, poller: Poller, config: Config) -> None:
    handlers = Commands(store, config)

    async def respond(interaction: discord.Interaction, call, *args) -> None:
        reply = await asyncio.to_thread(call, *args)
        await interaction.response.send_message(reply.content, ephemeral=reply.ephemeral)

    @tree.command(name="link", description="Map your Discord account to a Zwift rider id")
    @app_commands.describe(
        zwift_id="Your Zwift rider id — the number in your ZwiftPower profile URL"
    )
    async def link(interaction: discord.Interaction, zwift_id: int) -> None:
        await respond(
            interaction, handlers.link, interaction.user.id, interaction.user.display_name, zwift_id
        )

    @tree.command(name="profile", description="Season record, Clean, and last 5 races")
    @app_commands.describe(member="Whose profile to show — defaults to you")
    async def profile(interaction: discord.Interaction, member: discord.User | None = None) -> None:
        target = member or interaction.user
        await respond(interaction, handlers.profile, target.id, target.display_name)

    @tree.command(name="h2h", description="Head-to-head record against another member")
    async def h2h(interaction: discord.Interaction, member: discord.User) -> None:
        await respond(interaction, handlers.h2h, interaction.user.id, member.id)

    @tree.command(name="standings", description="Season table")
    async def standings_command(interaction: discord.Interaction) -> None:
        await respond(interaction, handlers.standings)

    @tree.command(name="season", description="Current season status")
    async def season_command(interaction: discord.Interaction) -> None:
        await respond(interaction, handlers.season)

    @tree.command(name="recheck", description="Force a re-poll of one race")
    @app_commands.describe(race="ZwiftPower event id, as shown on the card")
    async def recheck(interaction: discord.Interaction, race: str) -> None:
        member = await asyncio.to_thread(store.get_member_by_discord_id, interaction.user.id)
        if member is None:
            await interaction.response.send_message(
                "Link a Zwift id first — `/link`.", ephemeral=True
            )
            return
        stored = await asyncio.to_thread(store.get_result, race, member.zwift_id)
        if stored is None:
            await interaction.response.send_message(
                f"No stored result for race `{race}`.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        updated = await poller.recheck(stored)
        await interaction.followup.send(views.recheck_text(stored, updated), ephemeral=True)
