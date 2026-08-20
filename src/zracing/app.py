"""Wiring and entry point.

    Docker container
      ├─ discord.py     gateway connection, slash commands
      ├─ APScheduler    20-minute poll cycle
      ├─ zpdatafetch    data layer
      └─ Supabase       state

There is a second shape with no always-on process at all: `--once` runs exactly
one poll cycle and exits, posting through a Discord webhook instead of the
gateway. That is what the scheduled GitHub Actions workflow runs, with the six
slash commands served separately by `api/interactions.py`. Same poller, same
revision logic, same cards — only the scheduler and the transport differ.

`--dry-run` runs the poll cycle against an in-memory store and prints cards to
the terminal instead of Discord. It needs ZwiftPower credentials and a Zwift id
and nothing else, which makes it the fastest way to see whether the data layer
is behaving before any of the rest exists.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys

from zracing import keyring_env
from zracing.bot.cards import Card
from zracing.config import Config, utcnow
from zracing.models import Member, Season
from zracing.poller import Poller
from zracing.providers.zwiftpower import ZwiftPowerProvider
from zracing.storage.memory import MemoryStore

log = logging.getLogger("zracing")


class ConsolePublisher:
    """Stands in for Discord during `--dry-run`."""

    def __init__(self) -> None:
        self._next_id = 1

    async def post_card(self, card: Card) -> int:
        print("\n" + card.as_text() + "\n")
        self._next_id += 1
        return self._next_id

    async def edit_card(self, message_id: int, card: Card) -> None:
        print(f"\n[edit {message_id}]\n{card.as_text()}\n")

    async def alert(self, message: str) -> None:
        print(f"[alert] {message}")


def build_config() -> Config:
    keyring_env.install()
    return Config.from_env()


async def run_bot(config: Config) -> None:
    import discord  # imported here so --dry-run does not need the gateway library
    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    from zracing.bot import commands
    from zracing.bot.client import DiscordPublisher, ZRacingClient
    from zracing.storage.supabase_store import SupabaseStore

    missing = config.missing_required()
    if missing:
        raise SystemExit("missing configuration: " + ", ".join(missing))

    store = SupabaseStore.connect(config.supabase_url, config.supabase_key)
    provider = ZwiftPowerProvider(config)
    client = ZRacingClient(config)
    publisher = DiscordPublisher(client, config)
    poller = Poller(provider, store, publisher, config)
    commands.register(client.tree, store, poller, config)

    scheduler = AsyncIOScheduler(timezone="UTC")

    async def start_polling() -> None:
        if scheduler.running:
            return
        scheduler.add_job(
            _guarded(poller),
            "interval",
            minutes=config.poll_interval_minutes,
            next_run_time=utcnow(),
            max_instances=1,
            coalesce=True,
        )
        scheduler.start()
        log.info("polling every %d minutes", config.poll_interval_minutes)

    client.add_ready_hook(start_polling)

    async with client:
        try:
            await client.start(config.discord_token)
        except discord.LoginFailure as exc:
            raise SystemExit(f"Discord rejected the token: {exc}") from exc


def _guarded(poller: Poller):
    """A cycle that raises must not kill the scheduler's only job."""

    async def job() -> None:
        try:
            await poller.run_cycle()
        except Exception:
            log.exception("poll cycle failed")

    return job


async def run_once(config: Config) -> int:
    """One poll cycle, then exit. The serverless deployment's whole runtime.

    Nothing is held open between cycles, so everything the poller needs is
    rebuilt here: state comes from Supabase, and the message ids that make
    revision work were written there by previous runs.
    """
    from zracing.bot.webhook import WebhookPublisher
    from zracing.storage.supabase_store import SupabaseStore

    missing = config.missing_for_poll()
    if missing:
        raise SystemExit("missing configuration: " + ", ".join(missing))

    store = SupabaseStore.connect(config.supabase_url, config.supabase_key)
    publisher = WebhookPublisher(config.results_webhook_url, config.alerts_webhook_url)
    poller = Poller(ZwiftPowerProvider(config), store, publisher, config)

    report = await poller.run_cycle()
    log.info(
        "cycle complete: %d posted, %d edited, %d final, %d errors",
        report.posted, report.edited, report.finalised, report.errors,
    )
    # Handled errors are reported to the alerts channel by the poller's own
    # watchdog; failing the workflow run on top of that would just cry wolf.
    return 0


async def run_dry(config: Config, zwift_ids: list[int]) -> None:
    store = MemoryStore(
        members=[
            Member(discord_id=index, zwift_id=zwift_id, display_name=f"rider-{zwift_id}")
            for index, zwift_id in enumerate(zwift_ids, start=1)
        ],
        season=Season(
            id=1,
            name="Dry run",
            starts_at=utcnow().replace(month=1, day=1),
            ends_at=utcnow().replace(year=utcnow().year + 1, month=1, day=1),
        ),
    )
    poller = Poller(ZwiftPowerProvider(config), store, ConsolePublisher(), config)
    report = await poller.run_cycle()
    print(
        f"\n{report.detections} detections, {report.posted} cards, "
        f"{report.errors} errors\n"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="zracing", description=__doc__)
    parser.add_argument(
        "--dry-run",
        nargs="+",
        type=int,
        metavar="ZWIFT_ID",
        help="poll these Zwift ids once and print the cards instead of posting them",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="run a single poll cycle against Supabase, posting via webhook, then exit",
    )
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        stream=sys.stderr,
    )

    config = build_config()
    if args.dry_run:
        if not os.environ.get("ZWIFTPOWER_USERNAME"):
            print("set ZWIFTPOWER_USERNAME and ZWIFTPOWER_PASSWORD first", file=sys.stderr)
            return 2
        asyncio.run(run_dry(config, args.dry_run))
        return 0

    if args.once:
        return asyncio.run(run_once(config))

    asyncio.run(run_bot(config))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
