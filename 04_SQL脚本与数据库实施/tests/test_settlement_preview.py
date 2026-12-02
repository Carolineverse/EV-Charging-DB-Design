from datetime import date
import pytest
from fastapi import HTTPException
from evplatform.web.settlement_preview_routes import month_bounds

@pytest.fixture(autouse=True)
def guard_test_db():pass

def test_calendar_year_and_leap_month_boundaries():
    assert month_bounds('202612')==(date(2026,12,1),date(2027,1,1))
    assert month_bounds('202402')==(date(2024,2,1),date(2024,3,1))

@pytest.mark.parametrize('value',['202600','202613','２０２６１２','000001','999912','2026-1'])
def test_invalid_months_are_rejected_before_query(value):
    with pytest.raises(HTTPException) as e:month_bounds(value)
    assert e.value.status_code==422
