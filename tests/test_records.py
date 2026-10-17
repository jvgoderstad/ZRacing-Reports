from datetime import timedelta

from tests.conftest import RACE_START, make_stored
from zracing.models import Flag, Status
from zracing.ratings.records import new_pbs, records


def test_records_keep_the_best_of_each(members):
    results = [
        make_stored(members[0], race_id="1", peak_5m=330, position_cat=7),
        make_stored(members[0], race_id="2", peak_5m=348, position_cat=1),
        make_stored(members[0], race_id="3", peak_5m=360, position_cat=2,
                    status=Status.DQ, flags=(Flag.DISQUALIFIED,)),
    ]
    record = records(members[0], results)
    assert record.races == 2 and record.wins == 1 and record.podiums == 1
    assert record.power["5m"].value == 348
    assert record.best_finish.value == 1


def test_flagged_power_never_counts(members):
    results = [make_stored(members[0], peak_1m=900, flags=(Flag.POWER_ANOMALY,))]
    assert "1m" not in records(members[0], results).power


def test_a_pb_needs_an_earlier_race_to_beat(members):
    first = make_stored(members[0], race_id="1", peak_5m=348)
    assert new_pbs(first, [first]) == []


def test_a_pb_beats_only_earlier_races(members):
    earlier = make_stored(members[0], race_id="1", peak_5m=331, peak_1m=600,
                          started_at=RACE_START - timedelta(days=3))
    later = make_stored(members[0], race_id="3", peak_5m=400,
                        started_at=RACE_START + timedelta(days=3))
    now = make_stored(members[0], race_id="2", peak_5m=348, peak_1m=512)
    assert new_pbs(now, [earlier, now, later]) == ["5m 348 W (was 331 W)"]


def test_other_riders_do_not_count(members):
    theirs = make_stored(members[1], zwift_id=1002, race_id="1", peak_5m=500,
                         started_at=RACE_START - timedelta(days=3))
    mine_before = make_stored(members[0], race_id="0", peak_5m=300,
                              started_at=RACE_START - timedelta(days=4))
    now = make_stored(members[0], race_id="2", peak_5m=348)
    assert new_pbs(now, [theirs, mine_before, now]) == ["5m 348 W (was 300 W)"]
