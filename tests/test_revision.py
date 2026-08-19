"""The behaviour the brief calls the easiest to get wrong."""

from __future__ import annotations

from datetime import timedelta

from tests.conftest import RACE_START, make_result, make_stored
from zracing.models import Flag, Status
from zracing.revision import apply_revision, card_changed, is_due, next_check_at


def test_recheck_schedule_is_2h_8h_24h(config, members):
    stored = make_stored(members[0], discord_message_id=99)
    for expected_hours, count in ((2, 0), (8, 1), (24, 2)):
        at_count = make_stored(members[0], recheck_count=count, discord_message_id=99)
        assert next_check_at(at_count, config) == RACE_START + timedelta(hours=expected_hours)
    assert is_due(stored, config, now=RACE_START + timedelta(hours=1)) is False
    assert is_due(stored, config, now=RACE_START + timedelta(hours=3)) is True


def test_final_results_are_not_rechecked(config, members):
    stored = make_stored(members[0], is_final=True)
    assert next_check_at(stored, config) is None
    assert is_due(stored, config, now=RACE_START + timedelta(days=3)) is False


def test_position_moving_up_edits_the_card(config, members):
    stored = make_stored(members[0], discord_message_id=99)
    fresh = make_result(position_cat=3, gap_to_winner_s=8.0)
    updated, changed = apply_revision(stored, fresh, config, now=RACE_START + timedelta(hours=2))
    assert changed is True
    assert updated.result.position_cat == 3
    assert updated.recheck_count == 1
    assert updated.discord_message_id == 99  # same message, patched


def test_an_unchanged_recheck_does_not_touch_the_card(config, members):
    stored = make_stored(members[0], discord_message_id=99)
    _, changed = apply_revision(stored, make_result(), config, now=RACE_START + timedelta(hours=2))
    assert changed is False


def test_disappearing_from_the_field_is_a_dq(config, members):
    stored = make_stored(members[0], discord_message_id=99)
    updated, changed = apply_revision(stored, None, config, now=RACE_START + timedelta(hours=2))
    assert changed is True
    assert updated.result.status is Status.DQ
    assert Flag.DISQUALIFIED in updated.result.flags


def test_a_dq_is_final_once_it_holds(config, members):
    stored = make_stored(members[0], discord_message_id=99)
    after_first, _ = apply_revision(stored, None, config, now=RACE_START + timedelta(hours=2))
    assert after_first.result.is_final is False
    after_second, _ = apply_revision(
        after_first, None, config, now=RACE_START + timedelta(hours=8)
    )
    assert after_second.result.is_final is True


def test_everything_is_final_at_24h(config, members):
    stored = make_stored(members[0], recheck_count=2, discord_message_id=99)
    updated, _ = apply_revision(
        stored, make_result(), config, now=RACE_START + timedelta(hours=24)
    )
    assert updated.result.is_final is True
    assert updated.result.status is Status.FINAL


def test_flags_cleared_on_review_disappear_from_the_card(config, members):
    stored = make_stored(members[0], flags=(Flag.NO_HR,), discord_message_id=99)
    updated, changed = apply_revision(
        stored, make_result(flags=()), config, now=RACE_START + timedelta(hours=2)
    )
    assert changed is True
    assert updated.result.flags == ()


def test_card_changed_ignores_bookkeeping():
    before = make_result()
    assert card_changed(before, make_result()) is False
    assert card_changed(before, make_result(zp_points=22.0)) is True
