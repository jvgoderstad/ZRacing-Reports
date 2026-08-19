"""Gateway connection and the Discord side of publishing.

Single guild, hand-linked members, no onboarding flow. The bot needs exactly
three things from Discord: post a card, edit a card, shout in a private channel
when the poller has gone quiet.
"""

from __future__ import annotations

import logging

import discord
from discord import app_commands

from zracing.bot.cards import Card
from zracing.config import Config

log = logging.getLogger(__name__)


class DiscordPublisher:
    """Posts and patches cards. One message per race per member, forever."""

    def __init__(self, client: discord.Client, config: Config) -> None:
        self._client = client
        self._config = config

    async def _channel(self, channel_id: int) -> discord.abc.Messageable | None:
        if not channel_id:
            return None
        channel = self._client.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self._client.fetch_channel(channel_id)
            except discord.HTTPException:
                log.exception("cannot reach channel %s", channel_id)
                return None
        return channel  # type: ignore[return-value]

    async def post_card(self, card: Card) -> int | None:
        channel = await self._channel(self._config.results_channel_id)
        if channel is None:
            return None
        message = await channel.send(embed=card.to_embed())
        return message.id

    async def edit_card(self, message_id: int, card: Card) -> None:
        """PATCH the existing message. Never post a second card for a race."""
        channel = await self._channel(self._config.results_channel_id)
        if channel is None:
            return
        try:
            message = await channel.fetch_message(message_id)  # type: ignore[union-attr]
        except discord.NotFound:
            log.warning("card %s is gone; not reposting", message_id)
            return
        await message.edit(embed=card.to_embed())

    async def alert(self, message: str) -> None:
        channel = await self._channel(
            self._config.alerts_channel_id or self._config.results_channel_id
        )
        if channel is not None:
            await channel.send(f"🛠 {message}")


class ZRacingClient(discord.Client):
    def __init__(self, config: Config) -> None:
        intents = discord.Intents.default()
        super().__init__(intents=intents)
        self.config = config
        self.tree = app_commands.CommandTree(self)
        self._on_ready_hooks: list = []

    def add_ready_hook(self, hook) -> None:
        """Run once the gateway is up — the scheduler starts from here."""
        self._on_ready_hooks.append(hook)

    async def setup_hook(self) -> None:
        guild = discord.Object(id=self.config.discord_guild_id)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)

    async def on_ready(self) -> None:
        log.info("connected as %s", self.user)
        for hook in self._on_ready_hooks:
            await hook()
