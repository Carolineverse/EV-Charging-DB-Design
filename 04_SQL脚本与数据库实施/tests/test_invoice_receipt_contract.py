from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4
import pytest
from pydantic import ValidationError
from evplatform.web.settlement_invoice_write_routes import BlueReceipt, RedApplication, RedDecision


@pytest.fixture(autouse=True)
def guard_test_db():
    pass


def common():
    return {'context_hash': 'a'*64, 'request_id': uuid4(), 'evidence': ' 核验单01 '}


def blue():
    return {**common(), 'invoice_no': 'TEST-001', 'invoice_title': '平台购方', 'tax_number': 'TESTTAX',
            'amount': '4', 'issued_at': datetime(2026, 11, 1, 10, 0, 0, 123456), 'verified': True}


def test_verified_receipt_preserves_cents_and_local_actual_time():
    row = BlueReceipt(**blue())
    assert row.amount == Decimal('4.00') and row.issued_at.microsecond == 123000
    assert row.evidence == '核验单01'


@pytest.mark.parametrize('change', [{'amount': '0'}, {'amount': '-1'}, {'amount': '1.001'}, {'verified': False},
    {'invoice_no': '中文票号'}, {'invoice_title': ' '}, {'invoice_title': '😀'*51}, {'evidence': ' '},
    {'issued_at': datetime(2026, 11, 1, tzinfo=timezone.utc)}, {'status': 1}])
def test_bad_blue_receipt_is_rejected(change):
    with pytest.raises(ValidationError):
        BlueReceipt(**{**blue(), **change})


def test_approval_needs_actual_red_receipt_rejection_does_not_claim_issuance():
    base = {**common(), 'decision': 'APPROVED', 'opinion': '核验通过'}
    with pytest.raises(ValidationError):
        RedDecision(**base)
    assert RedDecision(**{**base, 'invoice_no': 'RED-01', 'issued_at': datetime(2026, 11, 1), 'verified': True}).decision == 'APPROVED'
    assert RedDecision(**{**base, 'decision': 'REJECTED'}).invoice_no is None
    with pytest.raises(ValidationError):
        RedDecision(**{**base, 'decision': 'REJECTED', 'invoice_no': 'RED-01'})


def test_red_application_cannot_choose_amount_or_skip_reason():
    assert RedApplication(**{**common(), 'reason': ' 原票抬头有误 '}).reason == '原票抬头有误'
    for change in ({'reason': ' '}, {'amount': '-1'}):
        with pytest.raises(ValidationError):
            RedApplication(**{**common(), 'reason': '原票有误', **change})
