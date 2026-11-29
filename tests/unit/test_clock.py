"""Clock charging rule (PROTOCOL §4)."""
import pytest

from harness.clock import ChargeResult, Clock


def test_initial_time_left():
    assert Clock(30.0, 0.5).time_left == 30.0


def test_charge_subtracts_allowance_and_adds_increment():
    c = Clock(10.0, 0.5)
    r = c.charge(2.25, 0.25)
    assert r == ChargeResult(charged=2.0, flagged=False, time_left_after=8.5)
    assert c.time_left == 8.5


def test_charge_equal_to_time_left_does_not_flag():
    c = Clock(10.0, 0.5)
    r = c.charge(10.5, 0.5)  # charged == 10.0 == time_left
    assert r.flagged is False
    assert r.charged == 10.0
    assert r.time_left_after == 0.5  # 10 - 10 + inc


def test_charge_just_over_time_left_flags_without_increment():
    c = Clock(10.0, 0.5)
    r = c.charge(10.0 + 1e-6, 0.0)
    assert r.flagged is True
    assert r.time_left_after == 0.0
    assert c.time_left == 0.0


def test_elapsed_below_allowance_charges_zero_but_adds_increment():
    c = Clock(5.0, 0.5)
    r = c.charge(0.01, 0.03)
    assert r.charged == 0.0
    assert r.time_left_after == 5.5


def test_negative_elapsed_is_clamped():
    c = Clock(5.0, 0.25)
    r = c.charge(-0.5, 0.0)
    assert r.charged == 0.0
    assert r.flagged is False
    assert r.time_left_after == 5.25


def test_increment_accumulates_over_moves():
    c = Clock(1.0, 0.5)
    c.charge(0.5, 0.0)   # 1.0 - 0.5 + 0.5 = 1.0
    c.charge(0.25, 0.0)  # 1.0 - 0.25 + 0.5 = 1.25
    assert c.time_left == 1.25


def test_increment_stored():
    assert Clock(30.0, 0.5).inc == 0.5


def test_charge_result_is_immutable():
    r = ChargeResult(1.0, False, 2.0)
    with pytest.raises(Exception):
        r.charged = 5.0
