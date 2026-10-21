"""ZwiftPower's JSON, in our shapes.

Pure functions, no I/O — which is what makes the ZwiftPower path testable
without credentials. Two payloads matter:

  profile row  (cache3/profile/<zwift_id>_all.json -> "data"[])
      one entry per race the rider has finished. Carries the event title and
      date, which the per-race payload does not.

  result row   (cache3/results/<race_id>_view.json -> "data"[])
      one entry per rider in a race. Carries points, power, and the review
      markers.

Two ZwiftPower conventions to know about:

  * Numeric fields arrive as `[value, highlight]` pairs, where a non-zero
    second element is ZwiftPower's own "look at this" marker on that number.
  * `zid` is the *event* id and `zwid` is the *rider* id. `zpdatafetch` aliases
    both onto one attribute, so we read event ids off the raw dict rather than
    off its typed objects.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from zracing import labels, routes
from zracing.models import (
    FieldPower,
    Flag,
    RaceDetection,
    RaceResult,
    SegmentEffort,
    Signup,
    Status,
    Upcoming,
)

# Review markers, in the order they should be reported. `flag` is deliberately
# absent: in ZwiftPower's results payload that key is the rider's nationality,
# not a sanction.
_FLAG_KEYS: dict[str, Flag] = {
    "zada": Flag.POWER_ANOMALY,
    "upg": Flag.UPGRADE,
}

_DQ_MARKERS = ("dq", "disqualif", "removed")
_UNRANKED_MARKERS = ("unranked", "sweep", "pace partner", "not ranked", "late join")


def unwrap(value: Any) -> Any:
    """Take the value out of ZwiftPower's `[value, highlight]` pairs."""
    if isinstance(value, list):
        return value[0] if value else None
    return value


def highlighted(value: Any) -> bool:
    """True when ZwiftPower marked this particular number as suspect."""
    return isinstance(value, list) and len(value) > 1 and bool(value[1])


def as_int(value: Any) -> int | None:
    value = unwrap(value)
    if value in (None, "", "-"):
        return None
    try:
        return int(float(str(value).replace(",", "")))
    except (TypeError, ValueError):
        return None


def as_float(value: Any) -> float | None:
    value = unwrap(value)
    if value in (None, "", "-"):
        return None
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def as_time(value: Any) -> datetime | None:
    """Accept a unix timestamp or an ISO-8601 string; return an aware datetime."""
    value = unwrap(value)
    if value in (None, "", 0, "0"):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=UTC)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        as_number = as_float(value)
        if as_number is None:
            return None
        return datetime.fromtimestamp(as_number, tz=UTC)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def category_letter(row: dict[str, Any]) -> str:
    """Read the rider's category, from either the letter or the 5/10/20/30/40 code."""
    letter = unwrap(row.get("category")) or unwrap(row.get("pen"))
    if isinstance(letter, str) and letter.strip() and letter.strip().upper() != "0":
        return letter.strip().upper()[:2]
    code = as_int(row.get("div"))
    if code:
        return {5: "A+", 10: "A", 20: "B", 30: "C", 40: "D", 50: "E"}.get(code, "")
    return ""


def _notes(row: dict[str, Any]) -> str:
    parts = [row.get("note"), row.get("info"), row.get("info_notes"), row.get("label")]
    return " ".join(str(unwrap(p)) for p in parts if unwrap(p)).lower()


def read_flags(row: dict[str, Any]) -> tuple[tuple[Flag, ...], tuple[str, ...]]:
    """Derive review flags from a result row.

    Returns the flags we recognise plus any free-text marker ZwiftPower
    attached, which the card shows verbatim. Unknown markers must never be
    guessed into a sanction — a card calling someone disqualified over a note
    nobody understands is worse than a missed flag.
    """
    flags: list[Flag] = []
    extra: list[str] = []

    if "hrm" in row and not bool(unwrap(row.get("hrm"))):
        flags.append(Flag.NO_HR)

    for key, flag in _FLAG_KEYS.items():
        if as_int(row.get(key)):
            flags.append(flag)

    # A highlighted power number is ZwiftPower saying the file looks wrong.
    if any(highlighted(row.get(key)) for key in ("avg_power", "np", "wkg", "w1200", "w300")):
        if Flag.POWER_ANOMALY not in flags:
            flags.append(Flag.POWER_ANOMALY)

    note = _notes(row)
    if any(marker in note for marker in _DQ_MARKERS):
        flags.append(Flag.DISQUALIFIED)
    elif any(marker in note for marker in _UNRANKED_MARKERS):
        flags.append(Flag.UNRANKED)
    elif note:
        extra.append(note[:120])

    return tuple(dict.fromkeys(flags)), tuple(extra)


def status_for(flags: tuple[Flag, ...], is_final: bool) -> Status:
    if Flag.DISQUALIFIED in flags:
        return Status.DQ
    if any(flag in flags for flag in (Flag.POWER_ANOMALY, Flag.UPGRADE)):
        return Status.FLAGGED
    return Status.FINAL if is_final else Status.PROVISIONAL


def detection_from_profile_row(row: dict[str, Any], zwift_id: int) -> RaceDetection | None:
    """Turn one row of a rider's profile race log into a detection."""
    race_id = as_int(row.get("zid")) or as_int(row.get("DT_RowId"))
    if not race_id:
        return None
    return RaceDetection(
        race_id=str(race_id),
        zwift_id=zwift_id,
        event_title=str(unwrap(row.get("event_title")) or "").strip(),
        started_at=as_time(row.get("event_date")),
        category=category_letter(row),
        route=route.label if (route := routes.lookup(unwrap(row.get("rt")))) else None,
        distance_km=as_float(row.get("distance")) or None,
        race_type=labels.race_type(unwrap(row.get("f_t")),
                                   str(unwrap(row.get("event_title")) or "")),
    )


def result_from_result_row(
    row: dict[str, Any],
    *,
    race_id: str,
    zwift_id: int,
    field_size_overall: int | None = None,
    field_size_cat: int | None = None,
    event: dict[str, Any] | None = None,
    detection: RaceDetection | None = None,
    is_final: bool = False,
) -> RaceResult:
    """Turn one rider's row in a race result into a `RaceResult`."""
    event = event or {}
    flags, extra = read_flags(row)
    weight = as_float(row.get("weight"))
    avg_power = as_int(row.get("avg_power"))
    wkg = as_float(row.get("avg_wkg"))
    if wkg is None and avg_power and weight:
        wkg = round(avg_power / weight, 2)

    started_at = as_time(event.get("event_date")) or (detection.started_at if detection else None)
    title = str(unwrap(event.get("event_name")) or "").strip()
    if not title and detection:
        title = detection.event_title

    return RaceResult(
        race_id=race_id,
        zwift_id=zwift_id,
        event_title=title,
        route=str(unwrap(event.get("route")) or "").strip() or None,
        distance_km=as_float(event.get("distance")),
        started_at=started_at,
        category=category_letter(row) or (detection.category if detection else ""),
        position_cat=as_int(row.get("position_in_cat")),
        position_overall=as_int(row.get("pos")),
        field_size_cat=field_size_cat,
        field_size_overall=field_size_overall,
        finish_time_s=as_float(row.get("time")),
        gap_to_winner_s=as_float(row.get("gap")),
        avg_power=avg_power,
        wkg=wkg,
        np=as_int(row.get("np")),
        peak_20m=as_int(row.get("w1200")),
        peak_5m=as_int(row.get("w300")),
        **short_peaks(row),
        avg_hr=as_int(row.get("avg_hr")) or None,
        max_hr=as_int(row.get("max_hr")) or None,
        weight_kg=weight,
        zp_points=as_float(row.get("pts")),
        flags=flags,
        extra_flags=extra,
        status=status_for(flags, is_final),
        is_final=is_final,
    )


def field_power_from_row(
    row: dict[str, Any], *, race_id: str, started_at: datetime | None
) -> FieldPower | None:
    """Any rider's power curve from a result row, or None when it cannot count:
    no rider id, no weight, no 20-minute power, or a file ZwiftPower flagged."""
    zwift_id = as_int(row.get("zwid"))
    weight = as_float(row.get("weight"))
    peak_20m = as_int(row.get("w1200"))
    if not zwift_id or not weight or weight <= 0 or not peak_20m:
        return None
    if Flag.POWER_ANOMALY in read_flags(row)[0]:
        return None
    return FieldPower(
        race_id=race_id,
        zwift_id=zwift_id,
        started_at=started_at,
        weight_kg=weight,
        **short_peaks(row),
        peak_5m=as_int(row.get("w300")) or None,
        peak_20m=peak_20m,
        category=category_letter(row),
        position=as_int(row.get("position_in_cat")) or None,
    )


def efforts_from_sprint_rows(
    rows: list[dict[str, Any]], *, race_id: str, started_at: datetime | None,
    title: str, zwift_ids: set[int],
) -> list[SegmentEffort]:
    """The members' segment times in one event. ZwiftPower's sprint results
    key each rider's `msec`, `watts` and `wkg` by segment id; `msec` holds
    seconds, whatever its name says."""
    efforts = []
    for row in rows:
        zwift_id = as_int(row.get("zwid"))
        if zwift_id not in zwift_ids:
            continue
        watts, wkg = row.get("watts") or {}, row.get("wkg") or {}
        for key, seconds in (row.get("msec") or {}).items():
            segment_id, time = as_int(key), as_float(seconds)
            if not segment_id or not time or time <= 0:
                continue
            efforts.append(SegmentEffort(
                race_id=race_id, zwift_id=zwift_id, segment_id=segment_id, seconds=time,
                watts=as_int(watts.get(key)) or None, wkg=as_float(wkg.get(key)) or None,
                started_at=started_at, event_title=title,
            ))
    return efforts


def segment_names(payload: dict[str, Any]) -> dict[int, str]:
    """Segment id to name, from one category's primes: each segment is listed
    once per lap, under the same id and name."""
    names = {}
    for seg in payload.get("data") or []:
        if isinstance(seg, dict) and (sid := as_int(seg.get("sprint_id"))) and seg.get("name"):
            names[sid] = str(seg["name"]).strip()
    return names


SHORT_PEAKS = {"peak_5s": "w5", "peak_15s": "w15", "peak_30s": "w30", "peak_1m": "w60",
               "peak_2m": "w120"}


def short_peaks(row: dict[str, Any]) -> dict[str, int | None]:
    """The 5s to 2m peaks, or none of them when they come from a coarse file:
    until ZwiftPower has processed a race it repeats one number from 5s up to
    1m or 2m (for every rider in it), and a few riders' files stay that way.
    No real ride holds the same power for 5 seconds as for 30."""
    peaks = {name: as_int(row.get(key)) or None for name, key in SHORT_PEAKS.items()}
    short = [peaks["peak_5s"], peaks["peak_15s"], peaks["peak_30s"]]
    if all(short) and len(set(short)) == 1:
        return dict.fromkeys(peaks)
    return peaks


def upcoming_from_row(row: dict[str, Any]) -> Upcoming | None:
    """One event on ZwiftPower's upcoming list (cache3/lists/0_zwift_event_list_3)."""
    event_id = as_int(row.get("zid")) or as_int(row.get("DT_RowId"))
    start = as_time(row.get("tm"))
    if not event_id or start is None:
        return None
    title = str(unwrap(row.get("t")) or "").strip()
    tags = str(unwrap(row.get("f_t")) or "")
    race_type = labels.race_type(tags, title)
    is_race = (any(t in tags.split() for t in ("TYPE_RACE", "TYPE_TIME_TRIAL",
                                                 "TYPE_TEAM_TIME_TRIAL"))
               and "TYPE_RUN" not in tags.split() and race_type != labels.GROUP_RIDE)
    route = routes.lookup(unwrap(row.get("rt")))
    friends = as_int(row.get("friends")) or len(row.get("f_list") or []) or 0
    return Upcoming(event_id=str(event_id), title=title, start=start,
                    route=route.label if route else None, laps=as_int(row.get("laps")) or 0,
                    race_type=race_type, is_race=is_race, friends=friends)


def _cp(value: Any) -> float | None:
    """A sign-up's power figure: `[rank, value, percent]`, or a bare value."""
    if isinstance(value, list):
        value = value[1] if len(value) > 1 else None
    return as_float(value) or None


def signup_from_row(row: dict[str, Any]) -> Signup | None:
    """One rider on an event's sign-up list (cache3/results/<id>_signups.json)."""
    zwift_id = as_int(row.get("zwid"))
    if not zwift_id:
        return None
    return Signup(zwift_id=zwift_id, category=category_letter(row),
                  wkg_20m=_cp(row.get("cp_1200_wkg")), wkg_5m=_cp(row.get("cp_300_wkg")),
                  wkg_1m=_cp(row.get("cp_60_wkg")), wkg_15s=_cp(row.get("cp_15_wkg")))


def find_rider_row(rows: list[dict[str, Any]], zwift_id: int) -> dict[str, Any] | None:
    for row in rows:
        if as_int(row.get("zwid")) == zwift_id:
            return row
    return None


def field_sizes(rows: list[dict[str, Any]], category: str) -> tuple[int, int]:
    overall = len(rows)
    if not category:
        return overall, overall
    in_cat = sum(1 for row in rows if category_letter(row) == category)
    return overall, in_cat or overall
