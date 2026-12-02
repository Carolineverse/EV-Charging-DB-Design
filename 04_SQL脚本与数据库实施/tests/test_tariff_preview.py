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

def test_full_day_24_label_normalizes_to_midnight():
    p=Period(start='00:00:00',end='24:00:00',electricity='1',service='0.3')
    assert p.end == time() and p.end_of_day
    assert not validate_coverage([p])
    assert Period.model_validate_json(p.model_dump_json()) == p

def test_balanced_gap_and_overlap_is_not_full_day():
    assert validate_coverage([period(0,12),period(11,23)])

@pytest.mark.parametrize('start,end,at',[
    ('2027-01-01','2026-12-31','2027-01-01T00:00:00'),
    ('2027-01-01',None,'2027-01-01T10:00:00'),
    ('2027-01-01','9999-12-31','2027-01-01T00:00:00'),
])
def test_invalid_date_range_or_nonmidnight_rejects(start,end,at):
    with pytest.raises(ValidationError):
        Draft(station_id='S',start_date=start,end_date=end,effective_from=at,
              free_minutes=0,minimum_amount='0',reason='日期检查',periods=[period(0,12)])

def test_same_day_range_is_valid():
    d=Draft(station_id='S',start_date='2027-01-01',end_date='2027-01-01',effective_from='2027-01-01T00:00:00',
            free_minutes=0,minimum_amount='0',reason='单日价格',periods=[period(0,12)])
    assert d.start_date == d.end_date
