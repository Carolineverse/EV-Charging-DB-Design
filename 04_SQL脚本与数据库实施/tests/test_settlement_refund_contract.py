from uuid import uuid4
from decimal import Decimal
import pytest
from pydantic import ValidationError
from evplatform.web.settlement_refund_routes import Registration, Decision

@pytest.fixture(autouse=True)
def guard_test_db(): pass

def test_refund_assessment_is_positive_exact_money_with_evidence():
    good={'amount':'0.5','assessment':' 核对单 ','context_hash':'a'*64,'request_id':uuid4()}
    assert Registration(**good).amount==Decimal('.50')
    assert Registration(**good).model_dump(mode='json')['amount']=='0.50'
    assert Registration(**good).assessment=='核对单'
    for change in ({'amount':'0'},{'amount':'-1'},{'amount':'1.001'},{'assessment':' '},{'context_hash':'wrong'}):
        with pytest.raises(ValidationError):Registration(**{**good,**change})

def test_decision_requires_independent_confirmation_text_and_snapshot():
    good={'decision':'APPROVED','evidence':'双方核对单','opinion':'同意','context_hash':'f'*64}
    assert Decision(**good).decision=='APPROVED'
    for change in ({'evidence':' '},{'opinion':' '},{'context_hash':''},{'decision':'SUCCESS'}):
        with pytest.raises(ValidationError):Decision(**{**good,**change})
