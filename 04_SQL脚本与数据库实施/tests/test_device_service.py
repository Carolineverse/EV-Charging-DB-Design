from datetime import datetime, time

import pytest

from evplatform.charging import progress_stage
from evplatform.device_service import DeviceDataError, interval_rule, sample_points


@pytest.fixture(autouse=True)
def guard_test_db():
    # These tests exercise pure state/time functions without opening a database.
    pass


def test_tariff_boundary_and_overnight_do_not_mix_readings():
    rules = [
        {"billing_rule_id": 1, "period_start_time": time(0), "period_end_time": time(8)},
        {"billing_rule_id": 2, "period_start_time": time(8), "period_end_time": time(18)},
        {"billing_rule_id": 3, "period_start_time": time(18), "period_end_time": time(0)},
    ]
    begin = datetime(2026, 11, 30, 7, 59)
    end = datetime(2026, 11, 30, 8, 2)
    points = sample_points(rules, begin, end)
    assert points == [datetime(2026, 11, 30, 8), end]
    assert interval_rule(rules, begin, points[0])["billing_rule_id"] == 1
    assert interval_rule(rules, points[0], end)["billing_rule_id"] == 2
    assert interval_rule(rules, datetime(2026, 11, 30, 23, 59), datetime(2026, 12, 1))["billing_rule_id"] == 3
    with pytest.raises(DeviceDataError):
        interval_rule(rules, begin, end)


def test_gap_and_overlap_are_rejected_before_billing():
    rule = {"period_start_time": time(8), "period_end_time": time(18)}
    with pytest.raises(DeviceDataError):
        interval_rule([], datetime(2026, 11, 30, 9), datetime(2026, 11, 30, 10))
    with pytest.raises(DeviceDataError):
        interval_rule([rule, rule], datetime(2026, 11, 30, 9), datetime(2026, 11, 30, 10))


def test_stop_ack_does_not_imply_pricing_or_payment():
    order = {"status": "CHARGING", "end_time": None, "device_released_at": None, "priced_at": None}
    assert progress_stage(order, [{"command_type": "STOP", "status": "SENT"}]) == "STOPPING"
    order.update(status="PENDING_PAYMENT", end_time=datetime.now(), device_released_at=datetime.now())
    assert progress_stage(order, [{"command_type": "STOP", "status": "CONFIRMED"}]) == "PRICING"
    order["priced_at"] = datetime.now()
    assert progress_stage(order, []) == "PAYABLE"
    order["status"] = "PAID"
    assert progress_stage(order, []) == "PAID"
