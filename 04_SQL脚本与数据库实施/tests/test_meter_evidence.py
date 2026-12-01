from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from evplatform.device_service import DeviceDataError, confirmed_meter_energy


@pytest.fixture(autouse=True)
def guard_test_db():
    pass


def evidence():
    start = datetime(2026, 12, 1, 22, 50)
    order = dict(order_id=1, start_time=start, end_time=start+timedelta(minutes=20), energy_kwh=Decimal('10.000'))
    samples = [dict(order_id=1, device_session_no='SESSION-1', validation_status='VALID',
                    sample_type=kind, collected_at=start+timedelta(minutes=minute), cumulative_kwh=Decimal(value))
               for kind, minute, value in [('START', 0, '100'), ('PERIODIC', 10, '104'), ('END', 20, '110')]]
    return order, samples


def test_confirmed_energy_uses_meter_difference_not_absolute_register():
    order, samples = evidence()
    before = deepcopy(samples)
    assert confirmed_meter_energy(order, samples) == Decimal('10.000')
    assert samples == before


@pytest.mark.parametrize('field,value', [('order_id', 2), ('device_session_no', 'OTHER'),
    ('validation_status', 'INVALID'), ('sample_type', 'START'), ('cumulative_kwh', Decimal('99')),
    ('cumulative_kwh', Decimal('NaN'))])
def test_invalid_interior_reading_rejects_whole_session(field, value):
    order, samples = evidence()
    samples[1][field] = value
    with pytest.raises(DeviceDataError):
        confirmed_meter_energy(order, samples)


def test_missing_start_end_or_order_energy_mismatch_blocks():
    order, samples = evidence()
    for incomplete in ([], samples[1:], samples[:-1]):
        with pytest.raises(DeviceDataError):
            confirmed_meter_energy(order, incomplete)
    order['energy_kwh'] = Decimal('9.999')
    with pytest.raises(DeviceDataError):
        confirmed_meter_energy(order, samples)


def test_timestamp_mismatch_or_inconsistent_same_time_blocks():
    order, samples = evidence()
    samples[1]['collected_at'] = samples[0]['collected_at']
    with pytest.raises(DeviceDataError):
        confirmed_meter_energy(order, samples)
    order, samples = evidence()
    samples[-1]['collected_at'] += timedelta(seconds=1)
    with pytest.raises(DeviceDataError):
        confirmed_meter_energy(order, samples)
