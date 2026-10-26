"""The slash commands, with no Discord library in sight.

The interactions endpoint (`api/interactions.py` -> `zracing.interactions`)
calls these. Keeping them free of HTTP and Discord payloads is what makes them
testable on their own. Everything is synchronous, because the store is.
"""

from __future__ import annotations

from dataclasses import dataclass

from zracing.bot import views
from zracing.bot.cards import event_url
from zracing.config import Config, utcnow
from zracing.models import Member
from zracing.ratings.form import form
from zracing.ratings.leaderboard import METRICS, leaderboard
from zracing.ratings.population import load as load_population
from zracing.ratings.records import position, records
from zracing.ratings.standings import head_to_head, profile_summary, standings
from zracing.ratings.style import style
from zracing.ratings.window import windowed
from zracing.render.service import image_url, version
from zracing.series import by_series
from zracing.series import find as find_series
from zracing.storage.base import Store

MAX_CHOICES = 25
"""Discord's limit on autocomplete suggestions."""


@dataclass(slots=True)
class Reply:
    content: str
    ephemeral: bool = False
    embeds: list[dict] | None = None


ACCENT = 0xFC6719


def _image_reply(fallback: str, url: str | None, title: str, link: str | None = None) -> Reply:
    """The image when there is a public URL to serve it from, else the text."""
    if url is None:
        return Reply(fallback)
    embed: dict = {"title": title, "color": ACCENT, "image": {"url": url}}
    if link:
        embed["url"] = link
    return Reply("", embeds=[embed])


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

    def _recent(self):
        """The results the history replies count: the stats window."""
        return windowed(self.store, self.config.stats_window_days)

    # -- /profile and /records ------------------------------------------------

    def profile(self, discord_id: int, display_name: str) -> Reply:
        member = self.store.get_member_by_discord_id(discord_id)
        if member is None:
            return Reply(f"{display_name} has not linked a Zwift id yet — `/link`.", ephemeral=True)
        history = self._recent()
        text = views.profile_text(profile_summary(member, history))
        # The power radar ranks the member against the population, which moves
        # with every race stored, so its build time is part of the version.
        pop = load_population(self.store)
        radar = style(member, self.store.list_members(), history, pop)
        shown = [(d.name, round(d.wkg, 3), round(d.group_wkg, 3)) for d in radar.durations]
        url = image_url(self.config, "profile",
                        version(text, shown, radar.label, pop and pop.computed_at),
                        rider=member.zwift_id)
        return _image_reply(text, url, f"{member.display_name} — race history")

    def records(self, discord_id: int, display_name: str) -> Reply:
        member = self.store.get_member_by_discord_id(discord_id)
        if member is None:
            return Reply(f"{display_name} has not linked a Zwift id yet — `/link`.", ephemeral=True)
        text = views.records_text(records(member, self._recent()))
        url = image_url(self.config, "records", version(text), rider=member.zwift_id)
        return _image_reply(text, url, f"{member.display_name} — records")

    # -- /h2h -----------------------------------------------------------------

    def h2h(self, discord_id: int, other_discord_id: int) -> Reply:
        mine = self.store.get_member_by_discord_id(discord_id)
        theirs = self.store.get_member_by_discord_id(other_discord_id)
        if mine is None or theirs is None:
            return Reply("Both riders need to be linked first — `/link`.", ephemeral=True)
        if mine.zwift_id == theirs.zwift_id:
            return Reply("You are, reliably, exactly as fast as yourself.", ephemeral=True)
        history = self._recent()
        record = head_to_head(mine, theirs, history)
        text = views.h2h_text(record)
        # The image also compares both riders' whole history, so any new or
        # revised result for either of them is a new image.
        riders = (mine.zwift_id, theirs.zwift_id)
        seen = sorted((s.race_id, s.result.zwift_id, str(s.result.status), position(s.result))
                      for s in history if s.result.zwift_id in riders)
        url = image_url(self.config, "h2h", version(text, seen), a=riders[0], b=riders[1])
        return _image_reply(text, url, f"{mine.display_name} vs {theirs.display_name}")

    # -- /standings ----------------------------------------------------------

    def standings(self, series: str | None = None) -> Reply:
        """One series' table, or with no series named, every series and its leader."""
        members = self.store.list_members()
        groups = by_series(self._recent())
        if not series:
            overview = [(name, standings(members, results)) for name, results in groups.items()]
            text = views.series_overview(overview)
            if not overview:
                return Reply(text)
            shown = [(name, len({s.race_id for s in groups[name]}),
                      [(s.member.zwift_id, s.zp_points) for s in table[:3]])
                     for name, table in overview]
            url = image_url(self.config, "series", version(text, shown))
            return _image_reply(text, url, "Series standings")
        matches = find_series(series, groups)
        if not matches:
            return Reply(f"No series matching “{series}”. Try `/standings` on its own.", True)
        if len(matches) > 1:
            listed = "\n".join(f"• {name}" for name in matches[:15])
            return Reply(f"“{series}” matches several series:\n{listed}", ephemeral=True)
        name = matches[0]
        text = views.standings_table(standings(members, groups[name]), name)
        url = image_url(self.config, "standings", version(text), series=name)
        return _image_reply(text, url, name)

    # -- /leaderboard and /form -----------------------------------------------

    def leaderboard(self, metric: str | None = None) -> Reply:
        key = metric if metric in METRICS else "20m"
        entries = leaderboard(self.store.list_members(), self._recent(), key)
        text = views.leaderboard_text(key, entries)
        shown = [(e.member.zwift_id, round(e.value, 3), e.detail) for e in entries]
        url = image_url(self.config, "leaderboard", version(text, shown), metric=key)
        return _image_reply(text, url, f"Leaderboard — {METRICS[key].label}")

    def form(self, discord_id: int, display_name: str) -> Reply:
        member = self.store.get_member_by_discord_id(discord_id)
        if member is None:
            return Reply(f"{display_name} has not linked a Zwift id yet — `/link`.", ephemeral=True)
        now = utcnow()
        data = form(member, self._recent(), now)
        text = views.form_text(data)
        # The 30-day split moves with the date, so the day is part of the version.
        seen = [(r.race_id, r.wkg, r.position_cat) for r in data.races]
        url = image_url(self.config, "form", version(text, seen, now.date()),
                        rider=member.zwift_id)
        return _image_reply(text, url, f"{member.display_name} — form")

    def style(self, discord_id: int, display_name: str) -> Reply:
        member = self.store.get_member_by_discord_id(discord_id)
        if member is None:
            return Reply(f"{display_name} has not linked a Zwift id yet — `/link`.", ephemeral=True)
        pop = load_population(self.store)
        data = style(member, self.store.list_members(), self._recent(), pop)
        text = views.style_text(data)
        # Everyone's bests move this card, not only the member's own.
        shown = [(d.name, round(d.wkg, 3), round(d.group_wkg, 3), d.rank, d.of)
                 for d in data.durations]
        url = image_url(self.config, "style",
                        version(text, shown, data.riders, pop and pop.computed_at),
                        rider=member.zwift_id)
        return _image_reply(text, url, f"{member.display_name} — rider style")

    # -- /race ----------------------------------------------------------------

    def race(self, query: str) -> Reply:
        """Every member in one race, by race id or part of its name."""
        query = query.strip()
        results = self.store.results_for_race(query) if query.isdigit() else []
        if not results:
            wanted = query.casefold()
            named = [
                s for s in self._recent()  # newest first
                if wanted and wanted in (s.result.event_title or "").casefold()
            ]
            if named:
                results = self.store.results_for_race(named[0].race_id)
        if not results:
            return Reply(f"No member has a stored result for “{query}”.", ephemeral=True)
        text = views.race_text(results)
        race_id = results[0].race_id
        url = image_url(self.config, "group", version(text), race=race_id)
        title = results[0].result.event_title or f"Race {race_id}"
        return _image_reply(text, url, title, event_url(race_id))

    # -- /status --------------------------------------------------------------

    def status(self) -> Reply:
        from zracing.poller import HEARTBEAT_KEY, WATCHDOG_KEY

        return Reply(views.status_text(
            heartbeat=self.store.get_state(HEARTBEAT_KEY),
            watchdog=self.store.get_state(WATCHDOG_KEY),
            population=load_population(self.store),
            members=len(self.store.list_members()),
            now=utcnow(),
            interval_minutes=self.config.poll_interval_minutes,
        ), ephemeral=True)

    # -- /upcoming --------------------------------------------------------------

    def upcoming(self) -> Reply:
        from zracing.signups import STATE_KEY

        return Reply(views.upcoming_text(self.store.get_state(STATE_KEY),
                                         self.store.list_members(), utcnow()))

    # -- /help ----------------------------------------------------------------

    def help(self) -> Reply:
        from zracing.discord_app import COMMANDS

        return Reply(
            views.help_text(COMMANDS, self.config.poll_interval_minutes), ephemeral=True
        )

    # -- /segments -------------------------------------------------------------

    def segment(self, query: str) -> Reply:
        """The members' fastest times on one KOM or sprint, all time."""
        from zracing.ratings.segments import board

        segments = self.store.segments()
        query = query.strip()
        if query.isdigit() and int(query) in segments:
            segment = segments[int(query)]
        else:
            wanted = query.casefold()
            found = sorted((s for s in segments.values() if wanted in s.name.casefold()),
                           key=lambda s: (s.name.casefold() != wanted, s.name))
            if not found:
                return Reply(f"No segment matching **{query}** — start typing and pick one "
                             "from the list.", ephemeral=True)
            segment = found[0]
        rows = board(segment.id, self.store.efforts(segment_ids=[segment.id]),
                     self.store.list_members())
        text = views.segment_text(segment, rows)
        shown = [(r.member.zwift_id, r.effort.seconds, r.effort.race_id) for r in rows]
        url = image_url(self.config, "segment", version(text, shown), id=segment.id)
        return _image_reply(text, url, f"{segment.name} — {segment.kind or 'segment'} board")

    def segment_choices(self, query: str) -> list[tuple[str, str]]:
        """(label, segment id) pairs for /segments, KOMs and sprints by name."""
        wanted = query.casefold().strip()
        found = sorted((s for s in self.store.segments().values()
                        if not wanted or wanted in s.name.casefold()),
                       key=lambda s: s.name.casefold())
        return [(f"{s.name} · {s.kind}" if s.kind else s.name, str(s.id))
                for s in found[:MAX_CHOICES]]

    # -- autocomplete ---------------------------------------------------------

    def series_choices(self, query: str) -> list[tuple[str, str]]:
        """(label, value) pairs for the series option, latest series first."""
        names = list(by_series(self._recent()))
        if query:
            names = find_series(query, names)
        return [(name[:100], name[:100]) for name in names[:MAX_CHOICES]]

    def race_choices(self, query: str, discord_id: int | None = None) -> list[tuple[str, str]]:
        """(label, race id) pairs, newest first; only the invoker's races when
        `discord_id` is given, which is what `/recheck` wants."""
        results = self._recent()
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
            f"Race `{race_id}` queued for a re-check. The card is redrawn in place "
            f"within {self.config.poll_interval_minutes} minutes.",
            ephemeral=True,
        )
