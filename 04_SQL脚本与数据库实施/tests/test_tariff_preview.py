from datetime import time
from decimal import Decimal
import pytest
from pydantic import ValidationError
from evplatform.web.tariff_routes import Period, Draft, validate_coverage

@pytest.fixture(autouse=True)
def guard_test_db():
    pass

def period(a,b):
    return Period(start=time(a),end=time(b),electricity=Decimal('0.8'),service=Decimal('0.3'))

def test_full_day_overnight_and_multiple_intervals():
    assert not validate_coverage([period(0,8),period(8,18),period(18,0)])
    assert not validate_coverage([period(22,6),period(6,22)])

@pytest.mark.parametrize('rows',[[period(0,8),period(9,0)],[period(0,9),period(8,0)],[period(0,0)]])
def test_invalid_coverage(rows):
    assert validate_coverage(rows)

@pytest.mark.parametrize('amount',['-0.1','0.12345','NaN','Infinity'])
def test_money_precision_and_finite_values(amount):
    with pytest.raises(ValidationError):
        Period(start='00:00:00',end='12:00:00',electricity=amount,service='0')

def test_reason_cannot_be_blank():
    with pytest.raises(ValidationError):
        Draft(station_id='S',effective_from='2027-01-01T00:00:00',free_minutes=0,minimum_amount='0',reason='   ',periods=[period(0,12)])
