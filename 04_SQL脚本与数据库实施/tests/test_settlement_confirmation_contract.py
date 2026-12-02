from uuid import uuid4
from decimal import Decimal as D
import pytest
from pydantic import ValidationError
from evplatform.web.settlement_confirmation_routes import Confirmation, fingerprint, base_income


@pytest.fixture(autouse=True)
def guard_test_db():
    pass


def test_confirmation_requires_evidence_and_full_hash():
    good={'evidence':' 核对单A及双方意见 ', 'review_hash':'a'*64, 'request_id':uuid4()}
    assert Confirmation(**good).evidence=='核对单A及双方意见'
    for change in ({'evidence':' '},{'evidence':'x'*501},{'review_hash':'a'*63},{'review_hash':'z'*64},{'request_id':'bad'}):
        with pytest.raises(ValidationError): Confirmation(**{**good,**change})


def test_review_hash_is_order_independent_but_changes_with_evidence():
    assert fingerprint({'order':1,'amount':'2.00'})==fingerprint({'amount':'2.00','order':1})
    assert fingerprint({'amount':'2.00'})!=fingerprint({'amount':'2.01'})


def test_refund_limit_matches_sql_rounding_at_half_cent():
    row={'electricity_base':D('0'), 'service_base':D('1'), 'minimum_adjustment':D('0')}
    assert base_income(row,D('.005'))==D('.99')
