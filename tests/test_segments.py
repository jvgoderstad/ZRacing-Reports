"""KOM and sprint boards, from ZwiftPower's segment times."""

from __future__ import annotations

from datetime import timedelta

from tests.conftest import RACE_START
from zracing.models import Member, Segment, SegmentEffort
from zracing.providers import mapping
from zracing.ratings.segments import board, clock, kind_for, notes

SPRINT_ROWS = [
    {"zwid": 1001, "category": "B", "msec": {"34": 34.586, "38": 255.17},
     "watts": {"34": "549", "38": "346"}, "wkg": {"34": "7.7", "38": "4.9"}},
    {"zwid": 9999, "msec": {"34": 30.0}, "watts": {"34": "900"}, "wkg": {"34": "11"}},
]
PRIMES = {"data": [{"lap": 1, "name": "Fuego Flats Short", "id": 1, "sprint_id": 34},
                   {"lap": 2, "name": "Fuego Flats Short", "id": 2, "sprint_id": 34},
                   {"lap": 1, "name": "Titans Grove Forward", "id": 3, "sprint_id": 38}]}

A, B, C = Member(1, 1001, "jorgen"), Member(2, 1002, "sondre"), Member(3, 1003, "roger")


def effort(member, race, seconds, days=0, segment=38):
    return SegmentEffort(race, member.zwift_id, segment, seconds,
                         started_at=RACE_START + timedelta(days=days), event_title=f"Race {race}")


def test_only_the_members_times_are_kept_and_names_come_from_the_primes():
    efforts = mapping.efforts_from_sprint_rows(SPRINT_ROWS, race_id="5", started_at=None,
                                               title="ZRL", zwift_ids={1001})
    assert [(e.segment_id, e.seconds, e.watts, e.wkg) for e in efforts] == [
        (34, 34.586, 549, 7.7), (38, 255.17, 346, 4.9)]
    assert mapping.segment_names(PRIMES) == {34: "Fuego Flats Short", 38: "Titans Grove Forward"}


def test_kom_or_sprint_by_name_else_by_length():
    assert kind_for("Jarvis KOM") == "KOM" and kind_for("Watopia Sprint Reverse") == "Sprint"
    assert kind_for("Titans Grove Forward", [255.2, 240.0]) == "KOM"
    assert kind_for("Fuego Flats Short", [34.6]) == "Sprint"
    assert kind_for("Somewhere") == ""
    # zwift-data knows the climbs and laps whose names do not say.
    assert kind_for("The Clyde Kicker", [32.3]) == "KOM"
    assert kind_for("Champs-Élysées Lap", [554.8]) == ""
    assert kind_for("Champs Elysées Rev.", [600.0]) == ""
    assert clock(34.586) == "34.6s" and clock(255.17) == "4:15.2"


def test_the_board_keeps_each_members_best_fastest_first():
    efforts = [effort(A, "1", 260), effort(A, "2", 250, days=7), effort(B, "1", 255),
               effort(C, "1", 300, segment=34)]
    rows = board(38, efforts, [A, B, C])
    assert [(r.member.display_name, r.effort.seconds) for r in rows] == [
        ("jorgen", 250), ("sondre", 255)]
    assert [r.effort.seconds for r in board(38, efforts, [A, B], until=RACE_START)] == [255, 260]


def test_card_lines_for_a_record_a_top_three_time_and_a_pb():
    segs = {38: Segment(38, "Titans Grove Forward", "KOM")}
    old = [effort(B, "1", 255), effort(A, "1", 270), effort(C, "1", 262)]
    record = notes(1001, "2", RACE_START + timedelta(days=7),
                   [*old, effort(A, "2", 250, days=7)], segs, [A, B, C])
    assert record == ["👑 New group KOM on Titans Grove Forward: 4:10.0 (was sondre 4:15.0)"]
    second = notes(1001, "2", RACE_START + timedelta(days=7),
                   [*old, effort(A, "2", 258, days=7)], segs, [A, B, C])
    assert second == ["2nd-fastest of us on Titans Grove Forward: 4:18.0"]
    d = Member(4, 1004, "thomas")  # a fourth, faster member: the PB is no top three
    pb = notes(1001, "2", RACE_START + timedelta(days=7),
               [*old, effort(d, "1", 258), effort(A, "2", 265, days=7)], segs, [A, B, C, d])
    assert pb == ["PB on Titans Grove Forward: 4:25.0 (−5.0s)"]
    first = notes(1001, "1", RACE_START, [effort(A, "1", 270)], segs, [A, B, C])
    assert first == []  # nothing to beat yet


def test_no_record_when_a_teammate_was_faster_in_the_same_race():
    segs = {38: Segment(38, "The Hill KOM", "KOM")}
    old = [effort(B, "1", 71.9)]
    race = [effort(A, "2", 63.9, days=7), effort(C, "2", 61.6, days=7)]
    mine = notes(1001, "2", RACE_START + timedelta(days=7), [*old, *race], segs, [A, B, C])
    assert not any("New group" in line for line in mine)
    theirs = notes(1003, "2", RACE_START + timedelta(days=7), [*old, *race], segs, [A, B, C])
    assert theirs == ["👑 New group KOM on The Hill KOM: 1:01.6 (was sondre 1:11.9)"]
