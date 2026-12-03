from decimal import Decimal as D
import pytest
from evplatform.web.coupon_checkout_routes import discount_for

@pytest.fixture(autouse=True)
def guard_test_db(): pass

@pytest.mark.parametrize('service,adjustment,face,threshold,expected',[
    ('1.00','2.00','5.00','0.00','3.00'),
    ('1.00','0.00','0.50','0.00','0.50'),
    ('1.00','5.00','3.00','1.00','3.00'),
    ('0.00','1.00','5.00','0.00','1.00'),
])
def test_service_and_minimum_adjustment_cap(service,adjustment,face,threshold,expected):
    assert discount_for(*map(D,(service,adjustment,face,threshold)))==D(expected)

def test_minimum_adjustment_does_not_help_meet_service_threshold():
    with pytest.raises(ValueError,match='门槛'):discount_for(D('.99'),D('100'),D('5'),D('1'))

def test_zero_discount_preserves_coupon_by_refusing_redemption():
    with pytest.raises(ValueError,match='无可抵扣'):discount_for(D('0'),D('0'),D('5'),D('0'))

@pytest.mark.parametrize('bad',[D('-1'),D('NaN'),D('Infinity'),None,'1.00'])
def test_invalid_financial_sources_do_not_become_a_discount(bad):
    with pytest.raises(ValueError,match='来源'):discount_for(bad,D('0'),D('5'),D('0'))
