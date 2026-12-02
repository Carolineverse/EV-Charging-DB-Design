from datetime import datetime
from decimal import Decimal as D
import pytest
from evplatform.web.settlement_invoice_routes import assessment


@pytest.fixture(autouse=True)
def guard_test_db():
    pass


def invoice(key, amount, status=1, original=None, **kw):
    return {'invoice_id': key, 'amount': D(amount), 'status': status, 'original_invoice_id': original,
            'invoice_no': str(key), 'issued_at': datetime(2026, 11, 1), 'red_reason': '整张红冲',
            'approved_by': 2, 'created_by': 1, 'approved_at': datetime(2026, 11, 2), **kw}


def test_partial_blue_and_pending_or_rejected_red_do_not_reduce_effective_amount():
    rows = [invoice(1, '6'), invoice(2, '-6', 0, 1), invoice(3, '-6', 3, 1)]
    result = assessment({'payable_amount': D('10'), 'status': 1}, rows)
    assert D(result['effective_amount']) == D('6')
    assert D(result['invoice_balance']) == D('4')
    assert result['pending_red_count'] == 1
    assert result['issues'] == []


def test_full_blue_and_successful_whole_red_restore_exact_balance_without_changing_original():
    blue = invoice(1, '10')
    before = dict(blue)
    header = {'payable_amount': D('10'), 'status': 1}
    result = assessment(header, [blue, invoice(2, '-10', -1, 1)])
    assert D(result['effective_amount']) == 0 and D(result['invoice_balance']) == 10
    assert not result['issues'] and blue == before and header['payable_amount'] == 10


def test_anomalies_keep_actual_negative_balance_and_do_not_claim_complete():
    result = assessment({'payable_amount': D('10'), 'status': 2}, [invoice(1, '11')])
    assert D(result['invoice_balance']) == -1
    assert len(result['issues']) == 2
    assert assessment({'payable_amount': D('0'), 'status': 2}, [])['issues'] == []


def test_cross_bill_original_missing_evidence_and_self_approval_are_flagged():
    rows = [invoice(2, '-4', -1, 999, approved_by=1, invoice_no=None, issued_at=None)]
    assert len(assessment({'payable_amount': D('10'), 'status': 1}, rows)['issues']) == 4


def test_duplicate_or_partial_red_cannot_look_valid():
    rows = [invoice(1, '6'), invoice(2, '-2', -1, 1), invoice(3, '-2', -1, 1)]
    result = assessment({'payable_amount': D('10'), 'status': 1}, rows)
    assert len(result['issues']) == 2
