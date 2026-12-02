from datetime import datetime
from decimal import Decimal
import pytest
from pydantic import ValidationError
from evplatform.web.tariff_review_routes import Decision,Submission,encoded

@pytest.fixture(autouse=True)
def guard_test_db():pass

def test_opinion_is_required_and_normalized():
    with pytest.raises(ValidationError):Decision(decision='APPROVED',opinion='  \n ')
    assert Decision(decision='REJECTED',opinion='  请修改价格  ').opinion=='请修改价格'

def test_submission_requires_both_versions_and_precise_hash():
    with pytest.raises(ValidationError):Submission(revision='0011')
    assert Submission(revision='0123456789ABCDEF',comparison_hash='a'*64)

def test_snapshot_encoding_is_stable_and_preserves_decimal():
    at=datetime(2026,12,2)
    assert encoded({'price':Decimal('0.1234'),'at':at})==encoded({'at':at,'price':Decimal('0.1234')})
    assert '"0.1234"' in encoded({'price':Decimal('0.1234')})
