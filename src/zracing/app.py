"""The `zracing` command.

    GitHub Actions   zracing poll        one poll cycle, every 30 minutes
    Vercel           api/interactions.py the slash commands
    Supabase         state
    Discord webhook  how cards get posted and patched

    zracing doctor [--zwift-id ID]     check every part of the setup
    zracing register [--endpoint URL]  register the slash commands (and set the
                                       interactions endpoint URL)
    zracing poll                       run one poll cycle, then exit
    zracing refresh [--days 90]        re-fetch stored races to fill in newer fields
    zracing import-history [--days 0]  store every past race on ZwiftPower, no cards
    zracing import-field [--days 90]   store everyone's power in stored races: the
                                       population /style ranks against
    zracing import-segments [--days 0] store the members' KOM and sprint times
                                       for stored races and group rides
    zracing dry-run ZWIFT_ID...        poll these riders and print the cards;
                                       needs ZwiftPower credentials and nothing else

Settings come from the environment; a `.env` file in the working directory is
read too, so local runs need no exporting.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

from zracing.bot.cards import Card
from zracing.config import Config, utcnow

log = logging.getLogger("zracing")


def load_dotenv(path: Path = Path(".env")) -> None:
    """Read KEY=value lines into the environment, without overriding it."""
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip("'\"")
        if value:
            os.environ.setdefault(key.strip(), value)


class ConsolePublisher:
    """Stands in for Discord during `zracing dry-run`."""

    def __init__(self) -> None:
        self._next_id = 0

    async def post_card(self, card: Card) -> int:
        print("\n" + card.as_text() + "\n")
        self._next_id += 1
        return self._next_id

    async def edit_card(self, message_id: int, card: Card) -> None:
        print(f"\n[edit {message_id}]\n{card.as_text()}\n")

    async def alert(self, message: str) -> None:
        print(f"[alert] {message}")


def _require(config: Config, *names: str) -> None:
    missing = config.missing(*names)
    if missing:
        raise SystemExit(
            f"missing configuration: {', '.join(missing)} — run `zracing doctor` for details"
        )


# -- commands -----------------------------------------------------------------


async def poll(config: Config) -> int:
    """One poll cycle, then exit.

    Nothing is held open between cycles, so everything the poller needs is
    rebuilt here: state comes from Supabase, and the message ids that make
    revision work were written there by previous runs.
    """
    from zracing import keyring_env
    from zracing.bot.webhook import WebhookPublisher
    from zracing.poller import Poller
    from zracing.providers.zwiftpower import ZwiftPowerProvider
    from zracing.storage.supabase_store import SupabaseStore

    _require(
        config, "results_webhook_url", "supabase_url", "supabase_key",
        "zwiftpower_username", "zwiftpower_password",
    )
    keyring_env.install()
    store = SupabaseStore.connect(config.supabase_url, config.supabase_key)
    publisher = WebhookPublisher(config.results_webhook_url, config.alerts_webhook_url)
    poller = Poller(ZwiftPowerProvider(config), store, publisher, config)

    await poller.run_cycle()
    # Handled errors are reported to the alerts channel by the poller's own
    # watchdog; failing the workflow run on top of that would just cry wolf.
    return 0


async def import_history(config: Config, days: int, budget_minutes: float,
                         field: bool = False, segments: bool = False) -> int:
    """Store members' past races (all of them with days=0). No cards are posted.
    With `field`, store everyone's power in races already stored instead."""
    from zracing import keyring_env
    from zracing.bot.webhook import WebhookPublisher
    from zracing.poller import Poller
    from zracing.providers.zwiftpower import ZwiftPowerProvider
    from zracing.storage.supabase_store import SupabaseStore

    _require(
        config, "results_webhook_url", "supabase_url", "supabase_key",
        "zwiftpower_username", "zwiftpower_password",
    )
    keyring_env.install()
    store = SupabaseStore.connect(config.supabase_url, config.supabase_key)
    publisher = WebhookPublisher(config.results_webhook_url, config.alerts_webhook_url)
    poller = Poller(ZwiftPowerProvider(config), store, publisher, config)
    budget = budget_minutes * 60 if budget_minutes else None
    if field:
        count = await poller.import_field(days, budget)
        print(f"stored the field of {count} races")
        return 0
    if segments:
        count = await poller.import_segments(days, budget)
        print(f"stored {count} segment times")
        return 0
    count = await poller.import_history(days, budget)
    print(f"imported {count} past results")
    return 0


async def refresh(config: Config, days: int) -> int:
    """Backfill new result fields on races already stored. No cards change."""
    from zracing import keyring_env
    from zracing.bot.webhook import WebhookPublisher
    from zracing.poller import Poller
    from zracing.providers.zwiftpower import ZwiftPowerProvider
    from zracing.storage.supabase_store import SupabaseStore

    _require(
        config, "results_webhook_url", "supabase_url", "supabase_key",
        "zwiftpower_username", "zwiftpower_password",
    )
    keyring_env.install()
    store = SupabaseStore.connect(config.supabase_url, config.supabase_key)
    publisher = WebhookPublisher(config.results_webhook_url, config.alerts_webhook_url)
    count = await Poller(ZwiftPowerProvider(config), store, publisher, config).refresh(days)
    print(f"refreshed {count} stored results")
    return 0


async def dry_run(config: Config, zwift_ids: list[int]) -> int:
    from zracing import keyring_env
    from zracing.models import Member
    from zracing.poller import Poller
    from zracing.providers.zwiftpower import ZwiftPowerProvider
    from zracing.storage.memory import MemoryStore

    _require(config, "zwiftpower_username", "zwiftpower_password")
    keyring_env.install()
    store = MemoryStore(
        members=[
            Member(discord_id=index, zwift_id=zwift_id, display_name=f"rider-{zwift_id}")
            for index, zwift_id in enumerate(zwift_ids, start=1)
        ]
    )
    poller = Poller(ZwiftPowerProvider(config), store, ConsolePublisher(), config)
    report = await poller.run_cycle()
    print(
        f"\n{report.detections} detections, {report.posted} cards, "
        f"{report.imported} past races imported, {report.errors} errors\n"
    )
    return 0


def register(config: Config, endpoint: str | None) -> int:
    from zracing import discord_app

    _require(config, "discord_bot_token", "discord_guild_id")
    names = discord_app.register_commands(config.discord_bot_token, config.discord_guild_id)
    print(f"OK    registered {len(names)} commands: {', '.join(names)}")
    if endpoint:
        discord_app.set_interactions_endpoint(config.discord_bot_token, endpoint)
        print(f"OK    interactions endpoint set to {endpoint}")
    return 0


def doctor(config: Config, zwift_id: int | None, event_search: str = "") -> int:
    from zracing import doctor as checks

    print(f"zracing doctor — {utcnow():%Y-%m-%d %H:%M} UTC")
    return 0 if checks.run(config, zwift_id, event_search=event_search) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="zracing", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--verbose", "-v", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    p = sub.add_parser("doctor", help="check every part of the setup")
    p.add_argument("--zwift-id", type=int, help="also log in to ZwiftPower and fetch this rider")
    p.add_argument("--event-search", default="",
                   help="with --zwift-id: find the rider on upcoming events with this in the title")

    p = sub.add_parser("register", help="register the slash commands with Discord")
    p.add_argument("--endpoint", help="also set the Interactions Endpoint URL to this")

    sub.add_parser("poll", help="run one poll cycle against Supabase, posting via webhook")

    p = sub.add_parser("refresh", help="re-fetch stored races to fill in newer data fields")
    p.add_argument("--days", type=int, default=90)

    p = sub.add_parser("import-history", help="store every past race, without cards")
    p.add_argument("--days", type=int, default=0, help="how far back; 0 is everything")
    p.add_argument("--budget-minutes", type=float, default=0,
                   help="stop cleanly after this long; re-run to continue")

    p = sub.add_parser("import-field", help="store everyone's power in stored races")
    p.add_argument("--days", type=int, default=90, help="how far back; 0 is everything")
    p.add_argument("--budget-minutes", type=float, default=0,
                   help="stop cleanly after this long; re-run to continue")

    p = sub.add_parser("import-segments", help="store the members' KOM and sprint times")
    p.add_argument("--days", type=int, default=0, help="how far back; 0 is everything")
    p.add_argument("--budget-minutes", type=float, default=0,
                   help="stop cleanly after this long; re-run to continue")

    p = sub.add_parser("dry-run", help="poll riders once and print the cards")
    p.add_argument("zwift_ids", nargs="+", type=int, metavar="ZWIFT_ID")

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    if not args.verbose:
        logging.getLogger("httpx").setLevel(logging.WARNING)
    load_dotenv()
    config = Config.from_env()

    if args.command == "doctor":
        return doctor(config, args.zwift_id, args.event_search)
    if args.command == "register":
        return register(config, args.endpoint)
    if args.command == "poll":
        return asyncio.run(poll(config))
    if args.command == "refresh":
        return asyncio.run(refresh(config, args.days))
    if args.command == "import-history":
        return asyncio.run(import_history(config, args.days, args.budget_minutes))
    if args.command == "import-field":
        return asyncio.run(import_history(config, args.days, args.budget_minutes, field=True))
    if args.command == "import-segments":
        return asyncio.run(import_history(config, args.days, args.budget_minutes,
                                          segments=True))
    return asyncio.run(dry_run(config, args.zwift_ids))


if __name__ == "__main__":
    raise SystemExit(main())
