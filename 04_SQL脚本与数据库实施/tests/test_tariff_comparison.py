from datetime import time
from decimal import Decimal as D
import pytest
from evplatform.tariff_comparison import UnitRate,compare_rates

@pytest.fixture(autouse=True)
def guard_test_db():pass

def rate(a,b,e='1',s='0.3',end_of_day=False):
    return UnitRate(time(a),time(b),D(e),D(s),end_of_day)

def test_union_of_boundaries_preserves_prices_and_signed_delta():
    rows=compare_rates((rate(0,8),rate(8,0,'2')),(rate(0,12,'1.5'),rate(12,0,'1')))
    assert [(r['start'],r['end']) for r in rows]==[('00:00:00','08:00:00'),('08:00:00','12:00:00'),('12:00:00','24:00:00')]
    assert [D(r['delta']) for r in rows]==[D('.5'),D('-.5'),D('-1')]

def test_missing_or_overlapping_old_price_is_never_invented():
    rows=compare_rates((rate(0,8),),(rate(0,0,end_of_day=True),))
    assert rows[1]['old'] is None and rows[1]['delta'] is None and rows[1]['issue']
    rows=compare_rates((rate(0,0,end_of_day=True),rate(0,8)),(rate(0,0,end_of_day=True),))
    assert rows[0]['old'] is None and '重叠' in rows[0]['issue']

def test_overnight_windows_and_four_decimal_exactness():
    rows=compare_rates((rate(22,6,'0.1234'),rate(6,22,'0.5')),(rate(0,0,'0.1235',end_of_day=True),))
    assert D(rows[0]['delta'])==D('0.0001')
    assert rows[-1]['end']=='24:00:00'

def test_invalid_proposed_coverage_is_rejected():
    with pytest.raises(ValueError):compare_rates((),(rate(0,8),))
