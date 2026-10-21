"""The ZwiftPower payload shapes, in the awkward forms they actually arrive in."""

from __future__ import annotations

from zracing.models import Flag, Status
from zracing.providers import mapping

PROFILE_ROW = {
    "DT_RowId": "4488123",
    "zid": "4488123",
    "zwid": 1001,
    "event_title": "ZHR Morning Race",
    "event_date": 1755585000,
    "pos": 11,
    "position_in_cat": 4,
    "div": 20,
    "avg_power": [268, 0],
}

RESULT_ROW = {
    "zwid": 1001,
    "name": "Jorgen",
    "pos": 11,
    "position_in_cat": 4,
    "category": "B",
    "time": [3012.4, 0],
    "gap": [12.0, 0],
    "avg_power": [268, 0],
    "avg_wkg": [3.6, 0],
    "np": [281, 0],
    "w1200": [291, 0],
    "w300": [348, 0],
    "w60": [512, 0],
    "w5": [980, 0],
    "w15": [760, 0],
    "w30": [610, 0],
    "w120": [420, 0],
    "avg_hr": [162, 0],
    "max_hr": [181, 0],
    "pts": 18,
    "hrm": True,
    "zada": 0,
    "upg": 0,
    "weight": [74.5, 0],
    "flag": "no",
}


def test_unwraps_value_flag_pairs():
    assert mapping.as_int([268, 0]) == 268
    assert mapping.as_float(["3.6", 1]) == 3.6
    assert mapping.as_int("1,200") == 1200
    assert mapping.as_int("") is None
    assert mapping.as_int(None) is None


def test_detection_reads_event_id_not_rider_id():
    detection = mapping.detection_from_profile_row(PROFILE_ROW, zwift_id=1001)
    assert detection is not None
    assert detection.race_id == "4488123"
    assert detection.zwift_id == 1001
    assert detection.category == "B"
    assert detection.started_at is not None
    assert detection.event_title == "ZHR Morning Race"


def test_detection_without_event_id_is_dropped():
    assert mapping.detection_from_profile_row({"zwid": 1001}, zwift_id=1001) is None


def test_result_row_maps_to_card_fields():
    result = mapping.result_from_result_row(
        RESULT_ROW, race_id="4488123", zwift_id=1001, field_size_cat=41, field_size_overall=98
    )
    assert (result.position_cat, result.position_overall) == (4, 11)
    assert result.field_size_cat == 41
    assert (result.avg_power, result.wkg, result.np) == (268, 3.6, 281)
    assert (result.peak_20m, result.peak_5m, result.peak_1m) == (291, 348, 512)
    assert result.zp_points == 18.0
    assert result.flags == ()
    assert result.status is Status.PROVISIONAL


def test_missing_hr_is_a_flag():
    row = RESULT_ROW | {"hrm": False}
    flags, _ = mapping.read_flags(row)
    assert flags == (Flag.NO_HR,)


def test_highlighted_power_is_an_anomaly():
    row = RESULT_ROW | {"avg_power": [420, 1]}
    flags, _ = mapping.read_flags(row)
    assert Flag.POWER_ANOMALY in flags


def test_nationality_is_not_a_sanction():
    """`flag` in a results row is the rider's country, not a penalty."""
    flags, _ = mapping.read_flags(RESULT_ROW | {"flag": "gb"})
    assert flags == ()


def test_dq_note_disqualifies_and_unknown_notes_do_not():
    flags, extra = mapping.read_flags(RESULT_ROW | {"note": "DQ: sandbagging"})
    assert Flag.DISQUALIFIED in flags
    assert extra == ()

    flags, extra = mapping.read_flags(RESULT_ROW | {"note": "Late join"})
    assert Flag.UNRANKED in flags

    flags, extra = mapping.read_flags(RESULT_ROW | {"note": "something new from zwiftpower"})
    assert flags == ()
    assert extra == ("something new from zwiftpower",)


def test_wkg_is_derived_when_absent():
    row = {k: v for k, v in RESULT_ROW.items() if k != "avg_wkg"}
    result = mapping.result_from_result_row(row, race_id="1", zwift_id=1001)
    assert result.wkg == 3.6


def test_finds_rider_and_counts_the_field():
    rows = [RESULT_ROW, RESULT_ROW | {"zwid": 2002, "category": "C"}]
    assert mapping.find_rider_row(rows, 1001) is RESULT_ROW
    assert mapping.find_rider_row(rows, 9999) is None
    assert mapping.field_sizes(rows, "B") == (2, 1)


def test_result_row_maps_the_whole_power_curve_hr_and_weight():
    result = mapping.result_from_result_row(RESULT_ROW, race_id="4488123", zwift_id=1001)
    curve = (result.peak_5s, result.peak_15s, result.peak_30s, result.peak_1m)
    assert curve == (980, 760, 610, 512)
    assert (result.peak_2m, result.peak_5m, result.peak_20m) == (420, 348, 291)
    assert (result.avg_hr, result.max_hr) == (162, 181)
    assert result.weight_kg == 74.5


def test_zero_heart_rate_means_none():
    row = {**RESULT_ROW, "avg_hr": [0, 0], "max_hr": [0, 0]}
    result = mapping.result_from_result_row(row, race_id="1", zwift_id=1001)
    assert result.avg_hr is None and result.max_hr is None


def test_any_riders_power_curve_counts_for_the_population():
    power = mapping.field_power_from_row(RESULT_ROW | {"zwid": 7777}, race_id="9", started_at=None)
    assert power is not None
    assert (power.zwift_id, power.race_id, power.weight_kg) == (7777, "9", 74.5)
    assert (power.peak_5s, power.peak_2m, power.peak_20m) == (980, 420, 291)
    assert power.category == "B"


def test_no_weight_no_power_or_a_flagged_file_never_counts():
    for row in (RESULT_ROW | {"weight": [0, 0]}, RESULT_ROW | {"w1200": [0, 0]},
                RESULT_ROW | {"w300": [900, 1]}, RESULT_ROW | {"zwid": None}):
        assert mapping.field_power_from_row(row, race_id="9", started_at=None) is None


def test_a_flat_short_curve_is_not_power_yet():
    """Before ZwiftPower processes a race it repeats one number from 5s to 2m."""
    flat = RESULT_ROW | {key: [259, 0] for key in ("w5", "w15", "w30", "w60", "w120")}
    result = mapping.result_from_result_row(flat, race_id="1", zwift_id=1001)
    curve = (result.peak_5s, result.peak_15s, result.peak_30s, result.peak_1m, result.peak_2m)
    assert curve == (None,) * 5
    assert (result.peak_5m, result.peak_20m) == (348, 291)

    field = mapping.field_power_from_row(flat, race_id="1", started_at=None)
    assert (field.peak_5s, field.peak_2m, field.peak_20m) == (None, None, 291)


def test_a_coarse_curve_with_a_different_2m_is_not_power_either():
    """Race 5736552: 303 W from 5s to 1m, 301 W for 2m."""
    coarse = RESULT_ROW | {"w5": [303, 0], "w15": [303, 0], "w30": [303, 0],
                           "w60": [303, 0], "w120": [301, 0]}
    result = mapping.result_from_result_row(coarse, race_id="1", zwift_id=1001)
    assert (result.peak_5s, result.peak_1m, result.peak_2m) == (None, None, None)
    assert result.peak_5m == 348


def test_a_partly_equal_short_curve_is_kept():
    row = RESULT_ROW | {"w5": [512, 0], "w15": [512, 0]}
    result = mapping.result_from_result_row(row, race_id="1", zwift_id=1001)
    assert (result.peak_5s, result.peak_15s, result.peak_2m) == (512, 512, 420)
