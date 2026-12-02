from uuid import uuid4
from decimal import Decimal
import pytest
from pydantic import ValidationError
from evplatform.web.settlement_carryover_routes import Registration,Revision,Decision,Application
@pytest.fixture(autouse=True)
def guard_test_db():pass

def test_liability_has_exact_positive_amount_and_nonempty_evidence():
    good={'amount':'1.6','evidence':' 核定书 ','target_settlement_id':1,'context_hash':'a'*64,'request_id':uuid4()}
    assert Registration(**good).amount==Decimal('1.60')
    assert Registration(**good).evidence=='核定书'
    for change in ({'amount':'0'},{'amount':'-1'},{'amount':'1.001'},{'evidence':' '},{'target_settlement_id':0}):
        with pytest.raises(ValidationError):Registration(**{**good,**change})

def test_revision_and_approval_require_reason_and_confirmation():
    revision={'amount':'1','evidence':'新核定','context_hash':'b'*64,'request_id':uuid4(),'reason':' 补材料 '}
    assert Revision(**revision).reason=='补材料'
    with pytest.raises(ValidationError):Revision(**{**revision,'reason':' '})
    approval={'decision':'APPROVED','evidence':'确认书','opinion':'同意','context_hash':'c'*64}
    for change in ({'evidence':' '},{'opinion':' '},{'context_hash':'wrong'},{'decision':'APPLIED'}):
        with pytest.raises(ValidationError):Decision(**{**approval,**change})

def test_collection_uses_a_concrete_target_and_fact_fingerprint():
    good={'target_settlement_id':1,'context_hash':'d'*64,'request_id':uuid4()}
    assert Application(**good).target_settlement_id==1
    for change in ({'target_settlement_id':0},{'context_hash':''},{'request_id':'bad'}):
        with pytest.raises(ValidationError):Application(**{**good,**change})
