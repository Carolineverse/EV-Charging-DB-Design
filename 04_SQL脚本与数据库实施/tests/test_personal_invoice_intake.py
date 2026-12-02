from datetime import datetime, timedelta
from decimal import Decimal as D
from uuid import uuid4
import pytest
from pydantic import ValidationError
from evplatform.web.personal_invoice_routes import Apply, Assignment, Decision, payment_problem, verified_net, issuance_conflict


@pytest.fixture(autouse=True)
def guard_test_db():
    pass


NOW=datetime(2026,12,2,12)


def paid():
    return dict(order_type='PERSONAL',status='PAID',end_time=NOW-timedelta(hours=2),priced_at=NOW-timedelta(hours=1),
        settled_at=NOW-timedelta(minutes=30),payment_record_count=2,payment_amount=D('10'),paid_amount=D('10'),
        gross_amount=D('12'),discount_amount=D('2'),latest_pay_time=NOW-timedelta(minutes=30),invalid_refunds=0,
        processing_refund_amount=D(0),payment_refund_amount=D('3'),refund_amount=D('3'),successful_refund_amount=D('3'))


def test_paid_after_partial_refund_is_eligible_without_changing_history():
    row=paid()
    assert payment_problem(row,NOW) is None
    assert row['paid_amount']-row['refund_amount']==D(7)


def test_full_refund_displays_verified_zero_but_cannot_apply():
    row={**paid(),'refund_amount':D('10.00'),'payment_refund_amount':D('10.00'),'successful_refund_amount':D('10.00')}
    problem=payment_problem(row,NOW)
    assert problem and verified_net(row,problem)=='0.00'


def test_pending_application_with_issuance_evidence_requires_review():
    record=dict(status='PENDING',issued_at=None,invoice_number='EXISTING',invoice_code=None,invoice_file_url=None)
    assert issuance_conflict(record)
    assert not issuance_conflict({**record,'status':'ISSUED'})


@pytest.mark.parametrize('change',[dict(order_type='ENTERPRISE'),dict(status='PENDING_PAYMENT'),dict(settled_at=None),
    dict(payment_amount=D(9)),dict(payment_record_count=0),dict(processing_refund_amount=D(1)),dict(invalid_refunds=1),
    dict(successful_refund_amount=D(2)),dict(payment_refund_amount=D(2)),dict(latest_pay_time=NOW+timedelta(seconds=1)),
    dict(priced_at=NOW+timedelta(seconds=1)),dict(refund_amount=D(10),payment_refund_amount=D(10),successful_refund_amount=D(10))])
def test_unreconciled_financial_facts_block_intake(change):
    assert payment_problem({**paid(),**change},NOW)


def data():
    return dict(request_id=str(uuid4()),order_id='9007199254740993',eligibility_hash='a'*64,
        invoice_title=' 个人抬头 ',recipient_email=' owner@EXAMPLE.COM ')


def test_contact_normalization_and_large_order_ids():
    row=Apply(**data())
    assert row.invoice_title=='个人抬头' and row.recipient_email=='owner@example.com'
    assert row.order_id==9007199254740993


@pytest.mark.parametrize('change',[dict(recipient_email='bad'),dict(recipient_email='x\ny@example.com'),
    dict(recipient_email='a..b@example.com'),dict(invoice_title='  '),dict(invoice_amount='1'),dict(order_id=2**63)])
def test_amount_spoofing_and_invalid_contact_are_rejected(change):
    with pytest.raises(ValidationError):Apply(**{**data(),**change})


def test_timezone_and_fake_issuance_are_not_intake_actions():
    with pytest.raises(ValidationError):
        Assignment(request_id=uuid4(),application_hash='a'*64,account_id=1,start='2026-12-02T12:00:00+08:00')
    with pytest.raises(ValidationError):
        Decision(request_id=uuid4(),handling_hash='a'*64,decision='ISSUED')
