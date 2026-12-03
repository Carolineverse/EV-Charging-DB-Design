"""Real marketing API acceptance, always inside an outer rollback."""
import os
from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from apply_settlement_supplements import ROOT, execute_batch
from apply_supplement_returns import snapshot

SCRIPT = ROOT / 'docs/review/营销活动分派类型_待审批.sql'


def install(c):
    sql = SCRIPT.read_text(encoding='utf-8')
    assert sql.count('DECLARE @ExecuteApprovedMigration bit=0;') == 1
    execute_batch(c, sql.replace('DECLARE @ExecuteApprovedMigration bit=0;', 'DECLARE @ExecuteApprovedMigration bit=1;'))


def verify(c):
    savepoint = c.begin_nested()
    previous = os.environ.get('EV_MARKETING_ENABLED')
    os.environ['EV_MARKETING_ENABLED'] = '1'
    try:
        accounts = dict(c.execute(text('SELECT username,account_id FROM dbo.SysAccount')).all())
        now = c.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()
        station = c.execute(text("SELECT TOP(1) station_id FROM dbo.ChargingStation WHERE status='OPERATING' ORDER BY station_id")).scalar_one()
        level = c.execute(text('''SELECT l.member_level_id FROM dbo.UserMemberLevel l JOIN dbo.UserProfile u ON u.user_id=l.user_id
            WHERE u.account_id=:id'''), {'id': accounts['B_DEMO_USER01']}).scalar_one()
        app = create_app(session_factory=lambda: Session(bind=c, join_transaction_mode='create_savepoint'))
        with TestClient(app) as client:
            def call(method, path, body=None, expected=200, who='demo_settlement_r03'):
                headers = {'Authorization': 'Bearer '+app.state.token_service.create(accounts[who])[0]} if who else {}
                result = client.request(method, '/api'+path, json=body, headers=headers)
                assert result.status_code == expected, (path, result.status_code, result.text)
                return result.json()

            call('GET', '/marketing/tasks', expected=401, who=None)
            for name in ('demo_engineer_r02', 'B_DEMO_USER01', 'B_DEMO_ENT01'):
                call('GET', '/marketing/tasks', expected=403, who=name)
            bad_assignment = dict(request_id=str(uuid4()), title='园区夜间补能', account_id=accounts['demo_engineer_r02'])
            call('POST', '/admin/marketing/tasks', bad_assignment, 409, 'demo_admin_r01')
            assignment = {**bad_assignment, 'account_id': accounts['demo_settlement_r03'], 'request_id': str(uuid4())}
            task = call('POST', '/admin/marketing/tasks', assignment, who='demo_admin_r01'); key = task['promotion_id']
            assert call('POST', '/admin/marketing/tasks', assignment, who='demo_admin_r01')['is_idempotent']
            call('POST', '/admin/marketing/tasks', {**assignment, 'title': '冲突请求'}, 409, 'demo_admin_r01')
            assert c.execute(text("SELECT COUNT(*) FROM dbo.ServiceCaseAssignment WHERE case_type='PROMOTION' AND case_id=:id"), {'id': key}).scalar_one() == 1
            assert not c.execute(text('SELECT 1 FROM dbo.Promotion WHERE promotion_id=:id'), {'id': key}).first(), 'Assignment must not create a fake campaign'
            draft = dict(promotion_name='园区夜间服务费优惠', face_value='3.00', min_spend='5.00',
                         issue_start_at=(now-timedelta(hours=1)).isoformat(), issue_end_at=(now+timedelta(days=1)).isoformat(),
                         valid_start_at=(now-timedelta(hours=1)).isoformat(), valid_end_at=(now+timedelta(days=5)).isoformat(),
                         issue_quantity=2, station_ids=[station], member_level_scope='SPECIFIED', member_level_ids=[level],
                         redemption_rule='适用于指定场站个人订单服务费及最低补差，每单限一张。')
            base = f'/service/marketing/activities/{key}'
            def current(): return call('GET', f'/marketing/activities/{key}')
            initial = current(); assert initial['draft'] is None and initial['title'] == assignment['title']
            for changes in ({'station_ids': []}, {'member_level_ids': []}, {'issue_quantity': 1.5}, {'face_value': '1.001'}, {'promotion_name': '  '},
                            {'issue_end_at': draft['issue_start_at']}, {'valid_end_at': draft['valid_start_at']}, {'issue_end_at': (now+timedelta(days=6)).isoformat()}):
                call('POST', base+'/validate', {**draft, **changes}, 422)
            missing = call('POST', base+'/validate', {**draft, 'station_ids': ['MISSING']})
            assert not missing['valid'] and missing['issues']
            assert call('POST', base+'/validate', draft)['valid']
            save = dict(request_id=str(uuid4()), baseline_hash=initial['content_hash'], draft=draft)
            saved = call('POST', base+'/save', save); content_hash = saved['content_hash']
            assert call('POST', base+'/save', save)['is_idempotent']
            call('POST', base+'/save', {**save, 'request_id': str(uuid4())}, 409)
            submit = dict(request_id=str(uuid4()), content_hash=content_hash)
            call('POST', base+'/submit', submit); assert current()['pending_review']
            review = dict(request_id=str(uuid4()), submission_id=submit['request_id'], content_hash=content_hash, decision='APPROVED', opinion='已核对总量、时间、场站与会员范围')
            # Even saving identical content invalidates the earlier submission.
            call('POST', base+'/save', {**save, 'request_id': str(uuid4()), 'baseline_hash': content_hash})
            assert not current()['pending_review']
            call('POST', f'/admin/marketing/activities/{key}/review', review, 409, 'demo_admin_r01')
            submit = {**submit, 'request_id': str(uuid4())}; call('POST', base+'/submit', submit)
            review.update(request_id=str(uuid4()), submission_id=submit['request_id'])
            call('POST', f'/admin/marketing/activities/{key}/review', review, 403)
            approved = call('POST', f'/admin/marketing/activities/{key}/review', review, who='demo_admin_r01')
            assert approved['decision'] == 'APPROVED'
            verify_newcomer(c, call, accounts, assignment, draft)
            assert call('POST', f'/admin/marketing/activities/{key}/review', review, who='demo_admin_r01')['is_idempotent']
            issue = dict(request_id=str(uuid4()), content_hash=content_hash, username='B_DEMO_USER01')
            preview = call('POST', base+'/issue-preview', issue); assert preview['remaining'] == 2 and preview['already_received'] == 0
            first = call('POST', base+'/issue', issue)
            assert call('POST', base+'/issue', issue)['user_coupon_id'] == first['user_coupon_id']
            call('POST', base+'/issue', {**issue, 'username': 'missing'}, 409)
            # Intentionally issuing again is permitted by V4; repeat-clicking is not a new issuance.
            second_request = {**issue, 'request_id': str(uuid4())}
            assert call('POST', base+'/issue-preview', second_request)['already_received'] == 1
            second = call('POST', base+'/issue', second_request); assert second['user_coupon_id'] != first['user_coupon_id']
            call('POST', base+'/issue', {**issue, 'request_id': str(uuid4())}, 409)
            assert current()['issued_quantity'] == 2
            call('POST', base+'/save', {**save, 'request_id': str(uuid4()), 'baseline_hash': content_hash}, 409)
            status = dict(request_id=str(uuid4()), content_hash=content_hash, status='PAUSED', reason='本轮暂停继续发放')
            call('POST', base+'/status', status)
            wallet = call('GET', '/driver/coupons/'+first['user_coupon_id'], who='B_DEMO_USER01')
            assert wallet['coupon']['display_state'] == 'UNUSED' and wallet['coupon']['promotion_status'] == 'PAUSED'
            call('POST', base+'/issue', {**issue, 'request_id': str(uuid4())}, 409)
            call('POST', base+'/status', {**status, 'request_id': str(uuid4()), 'status': 'ENDED'})
            call('POST', base+'/status', {**status, 'request_id': str(uuid4()), 'status': 'ACTIVE'}, 409)
            assert c.execute(text("SELECT COUNT(*) FROM dbo.UserCoupon WHERE promotion_id=:id AND status='UNUSED'"), {'id': key}).scalar_one() == 2
            # Expired assignment hides even existing tasks and rechecks every write.
            changed = c.begin_nested()
            c.execute(text("UPDATE dbo.ServiceCaseAssignment SET effective_from=DATEADD(day,-2,:now),effective_to=DATEADD(day,-1,:now) WHERE case_type='PROMOTION' AND case_id=:id"), {'now': now, 'id': key})
            call('GET', f'/marketing/activities/{key}', expected=404)
            call('POST', base+'/issue', issue, 404)
            assert all(r['promotion_id'] != key for r in call('GET', '/marketing/tasks')['items'])
            changed.rollback()
            # A failed audit must roll back the assignment too.
            from evplatform.web import marketing_routes
            original = marketing_routes.log_operation
            def fail(*args, **kwargs): raise RuntimeError('Injected audit failure')
            marketing_routes.log_operation = fail
            try:
                failing = {**assignment, 'request_id': str(uuid4())}
                try: call('POST', '/admin/marketing/tasks', failing, who='demo_admin_r01')
                except RuntimeError: pass
                else: raise AssertionError('Audit failure was not raised')
                failed_key = 'PM'+__import__('hashlib').sha256(f"{accounts['demo_admin_r01']}:{failing['request_id']}".encode()).hexdigest()[:18]
                assert not c.execute(text("SELECT 1 FROM dbo.ServiceCaseAssignment WHERE case_type='PROMOTION' AND case_id=:id"), {'id': failed_key}).first()
            finally: marketing_routes.log_operation = original
            print('PASS marketing: assigned scope, review snapshot, duplicate retries, intentional second issue, total cap, frozen conditions, retained issued coupons, audit rollback')
    finally:
        if previous is None: os.environ.pop('EV_MARKETING_ENABLED', None)
        else: os.environ['EV_MARKETING_ENABLED'] = previous
        if savepoint.is_active: savepoint.rollback()


def verify_newcomer(c, call, accounts, assignment, draft):
    from unittest.mock import patch
    with patch.dict(os.environ, {"EV_NEWCOMER_ENABLED": "1"}):
        driver = 'B_DEMO_USER01'
        admin = 'demo_admin_r01'
        call('GET', '/admin/newcomer', expected=403, who=driver)
        call('POST', '/driver/newcomer/claim', expected=409, who=driver)
        if not c.execute(text("SELECT 1 FROM dbo.SysPermission WHERE permission_code='NEWCOMER_VERIFY'")).first():
            call('GET', '/admin/newcomer', expected=403, who=admin)
            sql = (ROOT / 'docs/review/新人资格核验权限_待审批.sql').read_text(encoding='utf-8')
            execute_batch(c, sql.replace('DECLARE @ExecuteApprovedMigration bit=0;', 'DECLARE @ExecuteApprovedMigration bit=1;'))
        user = c.execute(text("SELECT user_id FROM dbo.UserProfile WHERE account_id=:id"), {"id": accounts[driver]}).scalar_one()
        vehicle = "VT" + uuid4().hex[:18]
        c.execute(text("""
            INSERT dbo.Vehicle(vehicle_id,user_id,plate_ciphertext,plate_hash,vehicle_model,battery_capacity_kwh,max_charging_power_kw)
            VALUES(:vehicle,:user,0x0102,:hash,N'资格核验测试车辆',50,120)
        """), {"vehicle": vehicle, "user": user, "hash": uuid4().hex * 2})
        fields = dict(vehicle_id=vehicle, identity_ref='TEST-ID01', vehicle_ref='TEST-CAR01')
        call('POST', '/driver/newcomer', {**fields, 'vehicle_id': 'MISSING'}, 404, driver)
        application = call('POST', '/driver/newcomer', fields, who=driver)
        assert call('POST', '/driver/newcomer', fields, who=driver) == application
        assert any(row['submission_id'] == application['submission_id'] for row in call('GET', '/admin/newcomer', who=admin)['items'])
        decision = {**application, 'identity': 'APPROVED', 'vehicle': 'REJECTED', 'note': '车辆材料待补'}
        call('POST', '/admin/newcomer', decision, who=admin)
        call('POST', '/driver/newcomer/claim', expected=409, who=driver)
        application = call('POST', '/driver/newcomer', {**fields, 'vehicle_ref': 'TEST-CAR02'}, who=driver)
        call('POST', '/admin/newcomer', {**decision, **application, 'vehicle': 'APPROVED'}, who=admin)
        assert call('GET', '/driver/newcomer', who=driver)['eligible']
        created = []
        for index in range(2):
            task = call('POST', '/admin/marketing/tasks', {**assignment, 'request_id': str(uuid4())}, who=admin)
            key = task['promotion_id']
            base = f'/service/marketing/activities/{key}'
            initial = call('GET', f'/marketing/activities/{key}')
            saved = call('POST', base+'/save', dict(request_id=str(uuid4()), baseline_hash=initial['content_hash'],
                         draft={**draft, 'promotion_type': 'NEW_USER', 'promotion_name': f'新人试用券{index}'}))
            submitted = dict(request_id=str(uuid4()), content_hash=saved['content_hash'])
            call('POST', base+'/submit', submitted)
            call('POST', f'/admin/marketing/activities/{key}/review', dict(
                request_id=str(uuid4()), submission_id=submitted['request_id'], content_hash=saved['content_hash'],
                decision='APPROVED', opinion='验收新人券'), who=admin)
            call('POST', base+'/issue-preview', dict(request_id=str(uuid4()), content_hash=saved['content_hash'], username=driver), 409)
            created.append(key)
        coupons = call('POST', '/driver/newcomer/claim', who=driver)['received']
        assert len(coupons) == 2 and len(set(coupons)) == 2
        assert not call('POST', '/driver/newcomer/claim', who=driver)['received']
        for coupon, key in zip(coupons, sorted(created)):
            assert call('GET', '/driver/coupons/'+coupon, who=driver)['coupon']['promotion_id'] == key
        c.execute(text("UPDATE dbo.Vehicle SET status='INACTIVE' WHERE vehicle_id=:id"), {"id": vehicle})
        assert not call('GET', '/driver/newcomer', who=driver)['eligible']
        call('POST', '/driver/newcomer/claim', expected=409, who=driver)
        print('PASS newcomer: independent review, resubmission, multi-activity bundle, owner visibility, no duplicate')


def run():
    engine = create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'
        before = snapshot(c)
        old_constraint = c.execute(text("SELECT definition FROM sys.check_constraints WHERE name='CK_ServiceCaseAssignment_type'")).scalar_one()
        c.rollback(); outer = c.begin()
        try:
            if "'PROMOTION'" not in old_constraint: install(c)
            verify(c)
        finally:
            if outer.is_active: outer.rollback()
        assert snapshot(c) == before, 'Data or schema rows changed after rollback'
        assert c.execute(text("SELECT definition FROM sys.check_constraints WHERE name='CK_ServiceCaseAssignment_type'")).scalar_one() == old_constraint
        print('PASS outer rollback: all original rows and assignment constraint unchanged')
    engine.dispose()


if __name__ == '__main__': run()
