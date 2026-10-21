"""Domain objects shared by every layer.

These types are the phase boundary. Providers produce them, the rating and
Discord layers consume them, and neither side knows which source filled them in.
The `velo_*` fields are part of the contract from day one and simply stay `None`
until a ZwiftRacing key exists.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum


class Status(StrEnum):
    """Where a result sits in ZwiftPower's review pipeline."""

    PROVISIONAL = "provisional"
    FINAL = "final"
    DQ = "dq"
    FLAGGED = "flagged"


class Flag(StrEnum):
    """ZwiftPower quality markers we care about.

    Kept deliberately small: these are the ones that change the card. Anything
    else ZwiftPower invents lands in `RaceResult.extra_flags` and is displayed
    as-is.
    """

    NO_HR = "no_hr"
    """Rider finished without a heart rate monitor."""

    POWER_ANOMALY = "power_anomaly"
    """ZwiftPower flagged the power file (zada / flag column)."""

    UPGRADE = "upgrade"
    """Rider was above their category — an upgrade enforcement."""

    DISQUALIFIED = "disqualified"
    """Removed from the results."""

    UNRANKED = "unranked"
    """Finished outside the ranked field (sweep, pace partner, late join)."""


@dataclass(frozen=True, slots=True)
class Member:
    """A hand-linked group member."""

    discord_id: int
    zwift_id: int
    display_name: str
    linked_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class RaceDetection:
    """A race a member appears to have finished, spotted by a provider.

    Detection is cheap and carries the event metadata the per-race endpoint does
    not return (name and date live on the rider's profile row, not on the race
    result payload), so the poller keeps it and hands it back on fetch.
    """

    race_id: str
    zwift_id: int
    event_title: str = ""
    started_at: datetime | None = None
    category: str = ""
    route: str | None = None
    distance_km: float | None = None
    race_type: str | None = None
    source: str = "zwiftpower"


@dataclass(frozen=True, slots=True)
class RaceResult:
    """One member's finish in one race — everything the card and ratings need."""

    race_id: str
    zwift_id: int

    # Event
    event_title: str = ""
    route: str | None = None
    distance_km: float | None = None
    race_type: str | None = None
    """"Group ride", "Time trial", "Crit"…; "" for a plain race (see labels.py)."""
    started_at: datetime | None = None
    category: str = ""

    # Placing
    position_cat: int | None = None
    position_overall: int | None = None
    field_size_cat: int | None = None
    field_size_overall: int | None = None
    finish_time_s: float | None = None
    gap_to_winner_s: float | None = None

    # Power
    avg_power: int | None = None
    wkg: float | None = None
    np: int | None = None
    peak_20m: int | None = None
    peak_5m: int | None = None
    peak_1m: int | None = None
    peak_5s: int | None = None
    peak_15s: int | None = None
    peak_30s: int | None = None
    peak_2m: int | None = None
    avg_hr: int | None = None
    max_hr: int | None = None
    weight_kg: float | None = None

    # Scoring
    zp_points: float | None = None
    velo_before: float | None = None
    velo_after: float | None = None
    velo_delta: float | None = None
    velo_rated: bool | None = None

    # Review state
    flags: tuple[Flag, ...] = ()
    extra_flags: tuple[str, ...] = ()
    status: Status = Status.PROVISIONAL
    is_final: bool = False

    source: str = "zwiftpower"

    def merged_with(self, other: RaceResult) -> RaceResult:
        """Overlay a fresher fetch from `other`'s source.

        Each source owns a set of fields and is authoritative over exactly
        those, including when it clears one — a flag that ZwiftPower dropped on
        review has to disappear from the card. Fields a source does not carry
        are left alone, which is what keeps phase 2 additive: ZwiftRacing has no
        power and no flags, so folding a rating onto a result must not blank
        them.
        """
        owned = SOURCE_FIELDS.get(other.source)
        if owned is None:
            updates = {
                name: getattr(other, name)
                for name in self.__slots__
                if getattr(other, name) not in (None, (), "")
            }
            updates["status"] = other.status
            updates["is_final"] = other.is_final
        else:
            updates = {}
            for name in owned:
                value = getattr(other, name)
                if name in FILL_ONLY_FIELDS and value in (None, "", ()):
                    continue
                updates[name] = value
        updates.pop("race_id", None)
        updates.pop("zwift_id", None)
        return replace(self, **updates)


FILL_ONLY_FIELDS = frozenset(
    {
        "event_title",
        "route",
        "distance_km",
        "race_type",
        "started_at",
        "category",
    }
)
"""Fields where an empty value means "this payload doesn't carry it", not "clear it".

The race's name, date and category live on the rider's *profile* row, which is
where detection sees them — ZwiftPower's per-race result payload has none of it.
Without this, the first re-check would blank the card's header and, because
the weekly digest is decided by `started_at`, quietly drop the race out of it.

Everything outside this set stays genuinely clearable: a flag that ZwiftPower
dropped on review has to disappear from the card.
"""


SOURCE_FIELDS: dict[str, tuple[str, ...]] = {
    # ZwiftPower owns the race, the placing, the power and the review state.
    "zwiftpower": (
        "event_title",
        "route",
        "distance_km",
        "race_type",
        "started_at",
        "category",
        "position_cat",
        "position_overall",
        "field_size_cat",
        "field_size_overall",
        "finish_time_s",
        "gap_to_winner_s",
        "avg_power",
        "wkg",
        "np",
        "peak_20m",
        "peak_5m",
        "peak_1m",
        "peak_5s",
        "peak_15s",
        "peak_30s",
        "peak_2m",
        "avg_hr",
        "max_hr",
        "weight_kg",
        "zp_points",
        "flags",
        "extra_flags",
        "status",
        "is_final",
    ),
    # ZwiftRacing supplies a rating and nothing else. Phase 2 adds a line to the
    # card; it does not take one away.
    "zwiftracing": (
        "velo_before",
        "velo_after",
        "velo_delta",
        "velo_rated",
    ),
}


@dataclass(frozen=True, slots=True)
class StoredResult:
    """A `RaceResult` plus the bookkeeping the poller and Discord layer own."""

    result: RaceResult
    member: Member
    discord_message_id: int | None = None
    posted_at: datetime | None = None
    last_checked_at: datetime | None = None
    recheck_count: int = 0
    recheck_requested: bool = False
    """Set by `/recheck`. There is no always-on process to act on the command
    directly, so the request is left here for the next poll cycle to pick up —
    and it overrides both the schedule and `is_final`, which is what "force" has
    to mean."""

    @property
    def race_id(self) -> str:
        return self.result.race_id


CURVE_FIELDS = ("peak_5s", "peak_15s", "peak_30s", "peak_1m", "peak_2m", "peak_5m", "peak_20m")


@dataclass(frozen=True, slots=True)
class Segment:
    """A Zwift segment: ZwiftPower's sprint id, the same in every event."""

    id: int
    name: str
    kind: str = ""
    """"KOM", "Sprint", or "" when neither (see segments.py)."""


@dataclass(frozen=True, slots=True)
class SegmentEffort:
    """One member's time on one segment in one event (race or group ride)."""

    race_id: str
    zwift_id: int
    segment_id: int
    seconds: float
    watts: int | None = None
    wkg: float | None = None
    started_at: datetime | None = None
    event_title: str = ""


@dataclass(frozen=True, slots=True)
class FieldPower:
    """One rider's power curve in one race: anyone in the field, member or not.

    The population the style percentiles are read against. Only riders with a
    weight and a 20-minute number are kept, and never a flagged power file."""

    race_id: str
    zwift_id: int
    started_at: datetime | None
    weight_kg: float
    peak_5s: int | None = None
    peak_15s: int | None = None
    peak_30s: int | None = None
    peak_1m: int | None = None
    peak_2m: int | None = None
    peak_5m: int | None = None
    peak_20m: int | None = None
    category: str | None = None
    """The rider's category in this race ("" for none); None on rows stored
    before categories were, which the field import fetches again."""
    position: int | None = None
    """Finishing place in the category."""


@dataclass(frozen=True, slots=True)
class Upcoming:
    """An event on ZwiftPower's list of the next few days'."""

    event_id: str
    title: str
    start: datetime
    route: str | None = None
    laps: int = 0
    race_type: str = ""
    """As `labels.race_type`: "Group ride", "Time trial", "Crit" or "" for a race."""
    is_race: bool = False
    """A race or a time trial; not a group ride, workout or run."""
    friends: int = 0
    """How many riders the logged-in account follows have signed up."""


@dataclass(frozen=True, slots=True)
class Signup:
    """One rider on an event's sign-up list, with ZwiftPower's power figures."""

    zwift_id: int
    category: str = ""
    wkg_20m: float | None = None
    wkg_5m: float | None = None
    wkg_1m: float | None = None
    wkg_15s: float | None = None


@dataclass(slots=True)
class HeadToHead:
    """Aggregated record between two members."""

    member_a: Member
    member_b: Member
    races_together: int = 0
    wins_a: int = 0
    wins_b: int = 0
    margins_s: list[float] = field(default_factory=list)
    shared: list[tuple[RaceResult, RaceResult]] = field(default_factory=list)
    """Every counted race both rode, (a's result, b's result), oldest first."""

    @property
    def average_margin_s(self) -> float | None:
        if not self.margins_s:
            return None
        return sum(self.margins_s) / len(self.margins_s)
