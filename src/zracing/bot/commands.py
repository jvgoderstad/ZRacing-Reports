"""Slash commands.

| /link <zwift-id>    | map a Discord user to a Zwift rider |
| /profile [@member]  | season record, Clean, last 5 races  |
| /h2h @member        | head-to-head record                 |
| /standings          | season table                        |
| /season             | current season status               |
| /recheck <race>     | force a re-poll                     |

Every command reads through the same store and rating code the poller uses, so
nothing here can drift from what the cards say.
"""

from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands

from zracing.bot import views
from zracing.config import Config, utcnow
from zracing.models import Member
from zracing.poller import Poller
from zracing.ratings.standings import head_to_head, profile_summary, standings
from zracing.storage.base import Store

log = logging.getLogger(__name__)


def register(tree: app_commands.CommandTree, store: Store, poller: Poller, config: Config) -> None:
    @tree.command(name="link", description="Map your Discord account to a Zwift rider id")
    @app_commands.describe(
        zwift_id="Your Zwift rider id — the number in your ZwiftPower profile URL"
    )
    async def link(interaction: discord.Interaction, zwift_id: int) -> None:
        display_name = interaction.user.display_name
        existing = await asyncio.to_thread(store.get_member_by_zwift_id, zwift_id)
        if existing and existing.discord_id != interaction.user.id:
            await interaction.response.send_message(
                f"Zwift id {zwift_id} is already linked to {existing.display_name}.",
                ephemeral=True,
            )
            return
        member = Member(
            discord_id=interaction.user.id,
            zwift_id=zwift_id,
            display_name=display_name,
            linked_at=utcnow(),
        )
        await asyncio.to_thread(store.link_member, member)
        await interaction.response.send_message(
            f"Linked **{display_name}** to Zwift id `{zwift_id}`. "
            "Races show up within 20 minutes of finishing — "
            "as long as ZwiftPower has you registered and linked.",
            ephemeral=True,
        )

    @tree.command(name="profile", description="Season record, Clean, and last 5 races")
    @app_commands.describe(member="Whose profile to show — defaults to you")
    async def profile(interaction: discord.Interaction, member: discord.User | None = None) -> None:
        target = member or interaction.user
        linked = await asyncio.to_thread(store.get_member_by_discord_id, target.id)
        if linked is None:
            await interaction.response.send_message(
                f"{target.display_name} has not linked a Zwift id yet — `/link`.", ephemeral=True
            )
            return
        members = await asyncio.to_thread(store.list_members)
        results = await asyncio.to_thread(store.all_results)
        season = await asyncio.to_thread(store.current_season)
        summary = profile_summary(linked, members, results, season, config)
        await interaction.response.send_message(views.profile_text(summary))

    @tree.command(name="h2h", description="Head-to-head record against another member")
    async def h2h(interaction: discord.Interaction, member: discord.User) -> None:
        mine = await asyncio.to_thread(store.get_member_by_discord_id, interaction.user.id)
        theirs = await asyncio.to_thread(store.get_member_by_discord_id, member.id)
        if mine is None or theirs is None:
            await interaction.response.send_message(
                "Both riders need to be linked first — `/link`.", ephemeral=True
            )
            return
        results = await asyncio.to_thread(store.all_results)
        await interaction.response.send_message(views.h2h_text(head_to_head(mine, theirs, results)))

    @tree.command(name="standings", description="Season table")
    async def standings_command(interaction: discord.Interaction) -> None:
        members = await asyncio.to_thread(store.list_members)
        results = await asyncio.to_thread(store.all_results)
        season = await asyncio.to_thread(store.current_season)
        table = standings(members, results, season, config)
        await interaction.response.send_message(views.standings_table(table, season))

    @tree.command(name="season", description="Current season status")
    async def season_command(interaction: discord.Interaction) -> None:
        season = await asyncio.to_thread(store.current_season)
        results = await asyncio.to_thread(store.all_results)
        counted = [s for s in results if season is None or season.contains(s.result.started_at)]
        await interaction.response.send_message(views.season_text(season, len(counted)))

    @tree.command(name="recheck", description="Force a re-poll of one race")
    @app_commands.describe(race="ZwiftPower event id, as shown on the card")
    async def recheck(interaction: discord.Interaction, race: str) -> None:
        linked = await asyncio.to_thread(store.get_member_by_discord_id, interaction.user.id)
        if linked is None:
            await interaction.response.send_message(
                "Link a Zwift id first — `/link`.", ephemeral=True
            )
            return
        stored = await asyncio.to_thread(store.get_result, race, linked.zwift_id)
        if stored is None:
            await interaction.response.send_message(
                f"No stored result for race `{race}`.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        updated = await poller.recheck(stored)
        await interaction.followup.send(views.recheck_text(stored, updated), ephemeral=True)
