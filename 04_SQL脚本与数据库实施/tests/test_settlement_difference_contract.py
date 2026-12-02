import pytest
from pydantic import ValidationError
from uuid import uuid4
from evplatform.web.settlement_difference_routes import Registration,Decision

@pytest.fixture(autouse=True)
def guard_test_db():pass

def test_registration_keeps_money_canonical_and_requires_reason():
    body=dict(settlement_id=1,order_id=1,difference_type=1,amount='1.2',reason=' 核对差额 ',request_id=uuid4())
    assert Registration(**body).model_dump(mode='json')['amount']=='1.20'
    assert Registration(**body).reason=='核对差额'
    for change in ({'amount':'0'},{'amount':'1.001'},{'difference_type':4},{'reason':' '}):
        with pytest.raises(ValidationError):Registration(**{**body,**change})

def test_review_requires_actual_evidence_and_result():
    body=dict(decision='APPROVED',evidence='双方确认单',opinion='按核对差额处理',expected_payable='10.00')
    for change in ({'evidence':' '},{'opinion':'\n'},{'decision':'OTHER'}):
        with pytest.raises(ValidationError):Decision(**{**body,**change})
