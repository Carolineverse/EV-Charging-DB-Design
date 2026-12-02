from datetime import datetime, timedelta
from uuid import uuid4
import pytest
from pydantic import ValidationError
from evplatform.web.feedback_routes import Submission, Reply, Link, alarm_matches, recovery_problem, review_problem, history_problem


@pytest.fixture(autouse=True)
def guard_test_db():
    pass


NOW = datetime(2026, 12, 2, 12)


def test_review_after_end_does_not_require_payment():
    assert review_problem(dict(status='PENDING_PAYMENT', start_time=NOW-timedelta(hours=1), end_time=NOW), NOW) is None
    assert review_problem(dict(status='CHARGING', start_time=NOW-timedelta(hours=1), end_time=None), NOW)


@pytest.mark.parametrize('change', [dict(rating=0), dict(rating=6), dict(rating=True), dict(rating=2.5), dict(content='  '), dict(order_id=2**63), dict(user_id='other'), dict(reply_content='修好了')])
def test_review_payload_rejects_invalid_or_forged_fields(change):
    with pytest.raises(ValidationError):
        Submission(**{**dict(request_id=uuid4(), feedback_type='REVIEW', order_id=1, rating=5, content='满意'), **change})


def test_report_does_not_allow_rating_or_need_order():
    assert Submission(request_id=uuid4(), feedback_type='FAULT_REPORT', content='枪头破损').order_id is None
    with pytest.raises(ValidationError):
        Submission(request_id=uuid4(), feedback_type='FAULT_REPORT', rating=1, content='枪头破损')
    with pytest.raises(ValidationError):
        Submission(request_id=uuid4(), feedback_type='REVIEW', content='满意')


def test_pile_alarm_can_affect_specific_gun_but_other_gun_cannot():
    row=dict(station_id='S', pile_id='P', gun_id='G1')
    assert alarm_matches(row, dict(station_id='S', pile_id='P', gun_id=None))
    assert not alarm_matches(row, dict(station_id='S', pile_id='P', gun_id='G2'))
    assert not alarm_matches(row, dict(station_id='OTHER', pile_id='P', gun_id=None))


def recovery():
    alarm=dict(status='RECOVERED', occurred_at=NOW-timedelta(hours=2), recovered_at=NOW)
    work=dict(status='COMPLETED', decision='APPROVED', review_evidence='复测通过', device_recovery_evidence='负载测试正常',
        repaired_at=NOW-timedelta(minutes=20), reviewed_at=NOW-timedelta(minutes=10), submitter=10, reviewer_account_id=11)
    return alarm,work


def test_verified_independent_recovery_qualifies():
    assert recovery_problem(*recovery(), NOW) is None


@pytest.mark.parametrize('part,change', [('alarm',dict(status='PROCESSING')), ('alarm',dict(status='CLOSED_UNCONFIRMED')),
    ('alarm',dict(recovered_at=None)), ('alarm',dict(recovered_at=NOW+timedelta(seconds=1))), ('work',dict(submitter=11)),
    ('work',dict(device_recovery_evidence=' ')), ('work',dict(decision='RETURNED')), ('work',dict(reviewed_at=NOW+timedelta(seconds=1)))])
def test_status_alone_or_unreliable_evidence_never_qualifies(part,change):
    alarm,work=recovery()
    (alarm if part=='alarm' else work).update(change)
    assert recovery_problem(alarm,work,NOW)


def test_missing_work_order_and_whitespace_reply_are_rejected():
    assert recovery_problem(recovery()[0],None,NOW)
    with pytest.raises(ValidationError):Reply(request_id=uuid4(), feedback_hash='a'*64, evidence_hash='b'*64, reply_content='  ')
    with pytest.raises(ValidationError):Link(request_id=uuid4(), feedback_hash='a'*64, alarm_id=1, reason='  ')


def test_closed_legacy_record_is_flagged_without_guessing_time():
    row=dict(feedback_type='REVIEW', status='CLOSED', closed_at=None, reply_content=None, replied_at=None, assigned_staff_id=None)
    assert history_problem(row)=='历史记录缺少结束时间'
    assert row['closed_at'] is None
