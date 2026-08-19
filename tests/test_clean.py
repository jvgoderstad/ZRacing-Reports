from __future__ import annotations

from dataclasses import replace

from tests.conftest import make_result
from zracing.models import Flag, Status
from zracing.ratings.clean import clean_delta, clean_from_history


def test_starts_at_five_and_rises_slowly(config):
    assert clean_from_history([], config) == 5.0
    ten_clean_races = [make_result(race_id=str(i)) for i in range(10)]
    assert clean_from_history(ten_clean_races, config) == 5.8


def test_a_dq_costs_far_more_than_a_race_earns(config):
    clean = clean_delta(make_result(status=Status.DQ, flags=(Flag.DISQUALIFIED,)), config)
    assert clean == -config.clean_penalty_dq
    assert abs(clean) > config.clean_gain * 15


def test_power_anomaly_and_upgrade_are_penalised(config):
    for flag in (Flag.POWER_ANOMALY, Flag.UPGRADE):
        assert clean_delta(make_result(flags=(flag,)), config) == -config.clean_penalty_flagged


def test_missing_hr_is_exempt_by_default(config):
    """A dead strap is not a moral failing — the brief's open question."""
    result = make_result(flags=(Flag.NO_HR,))
    assert clean_delta(result, config) == config.clean_gain

    strict = replace(config, clean_exempt_missing_hr=False)
    assert clean_delta(result, strict) < 0


def test_clean_is_recomputed_not_nudged(config):
    """A result revised into a DQ must land where a DQ lands, not 0.08 above it."""
    provisional = make_result()
    after_review = make_result(status=Status.DQ, flags=(Flag.DISQUALIFIED,))
    assert clean_from_history([provisional], config) == 5.08
    assert clean_from_history([after_review], config) == 3.5


def test_clean_is_clamped(config):
    hundred_dqs = [
        make_result(race_id=str(i), status=Status.DQ, flags=(Flag.DISQUALIFIED,))
        for i in range(100)
    ]
    assert clean_from_history(hundred_dqs, config) == config.clean_min

    many_clean = [make_result(race_id=str(i)) for i in range(500)]
    assert clean_from_history(many_clean, config) == config.clean_max


def test_a_disciplined_rider_can_outrank_a_sloppy_one(config):
    disciplined = [make_result(race_id=str(i), position_cat=12) for i in range(6)]
    sloppy = [make_result(race_id=str(i), position_cat=1) for i in range(5)]
    sloppy.append(make_result(race_id="dq", status=Status.DQ, flags=(Flag.DISQUALIFIED,)))
    assert clean_from_history(disciplined, config) > clean_from_history(sloppy, config)
