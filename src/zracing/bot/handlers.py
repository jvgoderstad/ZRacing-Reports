"""The slash commands, with no Discord library in sight.

The interactions endpoint (`api/interactions.py` -> `zracing.interactions`)
calls these. Keeping them free of HTTP and Discord payloads is what makes them
testable on their own. Everything is synchronous, because the store is.
"""

from __future__ import annotations

from dataclasses import dataclass

from zracing.bot import views
from zracing.config import Config, utcnow
from zracing.models import Member
from zracing.ratings.records import records
from zracing.ratings.standings import head_to_head, profile_summary, standings
from zracing.series import by_series
from zracing.series import find as find_series
from zracing.storage.base import Store

MAX_CHOICES = 25
"""Discord's limit on autocomplete suggestions."""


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
            f"{self.config.poll_interval_minutes} minutes or so of ZwiftPower publishing "
            "them — as long as ZwiftPower has you registered and linked.",
            ephemeral=True,
        )

    # -- /profile and /records ------------------------------------------------

    def profile(self, discord_id: int, display_name: str) -> Reply:
        member = self.store.get_member_by_discord_id(discord_id)
        if member is None:
            return Reply(f"{display_name} has not linked a Zwift id yet — `/link`.", ephemeral=True)
        return Reply(views.profile_text(profile_summary(member, self.store.all_results())))

    def records(self, discord_id: int, display_name: str) -> Reply:
        member = self.store.get_member_by_discord_id(discord_id)
        if member is None:
            return Reply(f"{display_name} has not linked a Zwift id yet — `/link`.", ephemeral=True)
        return Reply(views.records_text(records(member, self.store.all_results())))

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

    # -- /standings ----------------------------------------------------------

    def standings(self, series: str | None = None) -> Reply:
        """One series' table, or with no series named, every series and its leader."""
        members = self.store.list_members()
        groups = by_series(self.store.all_results())
        if not series:
            overview = [(name, standings(members, results)) for name, results in groups.items()]
            return Reply(views.series_overview(overview))
        matches = find_series(series, groups)
        if not matches:
            return Reply(f"No series matching “{series}”. Try `/standings` on its own.", True)
        if len(matches) > 1:
            listed = "\n".join(f"• {name}" for name in matches[:15])
            return Reply(f"“{series}” matches several series:\n{listed}", ephemeral=True)
        name = matches[0]
        return Reply(views.standings_table(standings(members, groups[name]), name))

    # -- /race ----------------------------------------------------------------

    def race(self, query: str) -> Reply:
        """Every member in one race, by race id or part of its name."""
        query = query.strip()
        results = self.store.results_for_race(query) if query.isdigit() else []
        if not results:
            wanted = query.casefold()
            named = [
                s for s in self.store.all_results()  # newest first
                if wanted and wanted in (s.result.event_title or "").casefold()
            ]
            if named:
                results = self.store.results_for_race(named[0].race_id)
        if not results:
            return Reply(f"No member has a stored result for “{query}”.", ephemeral=True)
        return Reply(views.race_text(results))

    # -- /help ----------------------------------------------------------------

    def help(self) -> Reply:
        from zracing.discord_app import COMMANDS

        return Reply(
            views.help_text(COMMANDS, self.config.poll_interval_minutes), ephemeral=True
        )

    # -- autocomplete ---------------------------------------------------------

    def series_choices(self, query: str) -> list[tuple[str, str]]:
        """(label, value) pairs for the series option, latest series first."""
        names = list(by_series(self.store.all_results()))
        if query:
            names = find_series(query, names)
        return [(name[:100], name[:100]) for name in names[:MAX_CHOICES]]

    def race_choices(self, query: str, discord_id: int | None = None) -> list[tuple[str, str]]:
        """(label, race id) pairs, newest first; only the invoker's races when
        `discord_id` is given, which is what `/recheck` wants."""
        results = self.store.all_results()
        if discord_id is not None:
            member = self.store.get_member_by_discord_id(discord_id)
            results = [s for s in results if member and s.result.zwift_id == member.zwift_id]
        wanted = query.casefold().strip()
        choices: dict[str, str] = {}
        for stored in results:
            result = stored.result
            label = (
                f"{result.started_at:%d %b} · " if result.started_at else ""
            ) + (result.event_title or f"Race {result.race_id}")
            if wanted and wanted not in label.casefold() and wanted not in result.race_id:
                continue
            choices.setdefault(result.race_id, label[:100])
            if len(choices) == MAX_CHOICES:
                break
        return [(label, race_id) for race_id, label in choices.items()]

    # -- /recheck -------------------------------------------------------------

    def request_recheck(self, discord_id: int, race_id: str) -> Reply:
        """Queue a forced re-poll.

        There is no process standing by to do the fetch inside Discord's three
        seconds, so the command marks the result and the next cycle picks it up.
        Honest about the wait rather than pretending the work happened.
        """
        member = self.store.get_member_by_discord_id(discord_id)
        if member is None:
            return Reply("Link a Zwift id first — `/link`.", ephemeral=True)
        race_id = race_id.strip()
        if not race_id.isdigit():
            # Typed a name without picking a suggestion: take the best match.
            matches = self.race_choices(race_id, discord_id=discord_id)
            race_id = matches[0][1] if matches else race_id
        if not self.store.mark_due(race_id, member.zwift_id):
            return Reply(f"No stored result for race `{race_id}`.", ephemeral=True)
        return Reply(
            f"Race `{race_id}` queued for a re-check. The card updates in place "
            f"within {self.config.poll_interval_minutes} minutes if anything moved.",
            ephemeral=True,
        )
