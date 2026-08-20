"""The six commands, with no Discord library in sight.

Two front ends call these: the gateway client (`bot/commands.py`) and the
serverless interactions endpoint (`api/interactions.py`). Keeping the logic here
means the two can't drift, and means the commands are testable without either.

Everything is synchronous — the store is — so the gateway side wraps calls in a
thread and the serverless side just calls them.
"""

from __future__ import annotations

from dataclasses import dataclass

from zracing.bot import views
from zracing.config import Config, utcnow
from zracing.models import Member
from zracing.ratings.standings import head_to_head, profile_summary, standings
from zracing.storage.base import Store


@dataclass(slots=True)
class Reply:
    content: str
    ephemeral: bool = False


class Commands:
    def __init__(self, store: Store, config: Config) -> None:
        self.store = store
        self.config = config

    # -- /link ----------------------------------------------------------------

    def link(self, discord_id: int, display_name: str, zwift_id: int) -> Reply:
        existing = self.store.get_member_by_zwift_id(zwift_id)
        if existing and existing.discord_id != discord_id:
            return Reply(
                f"Zwift id {zwift_id} is already linked to {existing.display_name}.",
                ephemeral=True,
            )
        self.store.link_member(
            Member(
                discord_id=discord_id,
                zwift_id=zwift_id,
                display_name=display_name,
                linked_at=utcnow(),
            )
        )
        return Reply(
            f"Linked **{display_name}** to Zwift id `{zwift_id}`. Races show up within "
            "20 minutes of finishing — as long as ZwiftPower has you registered and linked.",
            ephemeral=True,
        )

    # -- /profile -------------------------------------------------------------

    def profile(self, discord_id: int, display_name: str) -> Reply:
        member = self.store.get_member_by_discord_id(discord_id)
        if member is None:
            return Reply(f"{display_name} has not linked a Zwift id yet — `/link`.", ephemeral=True)
        summary = profile_summary(
            member,
            self.store.list_members(),
            self.store.all_results(),
            self.store.current_season(),
            self.config,
        )
        return Reply(views.profile_text(summary))

    # -- /h2h -----------------------------------------------------------------

    def h2h(self, discord_id: int, other_discord_id: int) -> Reply:
        mine = self.store.get_member_by_discord_id(discord_id)
        theirs = self.store.get_member_by_discord_id(other_discord_id)
        if mine is None or theirs is None:
            return Reply("Both riders need to be linked first — `/link`.", ephemeral=True)
        if mine.zwift_id == theirs.zwift_id:
            return Reply("You are, reliably, exactly as fast as yourself.", ephemeral=True)
        record = head_to_head(mine, theirs, self.store.all_results())
        return Reply(views.h2h_text(record))

    # -- /standings -----------------------------------------------------------

    def standings(self) -> Reply:
        season = self.store.current_season()
        table = standings(
            self.store.list_members(), self.store.all_results(), season, self.config
        )
        return Reply(views.standings_table(table, season))

    # -- /season --------------------------------------------------------------

    def season(self) -> Reply:
        season = self.store.current_season()
        results = self.store.all_results()
        counted = [s for s in results if season is None or season.contains(s.result.started_at)]
        return Reply(views.season_text(season, len(counted)))

    # -- /recheck -------------------------------------------------------------

    def request_recheck(self, discord_id: int, race_id: str) -> Reply:
        """Queue a forced re-poll.

        The serverless deployment has no process standing by to do the fetch, so
        the command marks the result and the next cycle picks it up. Honest about
        the wait rather than pretending the work happened.
        """
        member = self.store.get_member_by_discord_id(discord_id)
        if member is None:
            return Reply("Link a Zwift id first — `/link`.", ephemeral=True)
        if not self.store.mark_due(race_id, member.zwift_id):
            return Reply(f"No stored result for race `{race_id}`.", ephemeral=True)
        return Reply(
            f"Race `{race_id}` queued for a re-check. The card updates in place "
            f"within {self.config.poll_interval_minutes} minutes if anything moved.",
            ephemeral=True,
        )
