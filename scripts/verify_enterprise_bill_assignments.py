"""Real SQL/API acceptance, transaction rollback only; never creates live assignments."""
import os
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows, assert_original_rows


def run():
    os.environ['EV_ENTERPRISE_BILL_ASSIGNMENTS_ENABLED'] = '1'
    engine = create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'
        before = original_rows(c)
        accounts = dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('B_DEMO_ENT01','B_DEMO_USER01','demo_admin_r01','demo_engineer_r02','demo_settlement_r03')")).all())
        eid = c.execute(text('SELECT enterprise_id FROM dbo.EnterpriseProfile WHERE account_id=:id'), {'id': accounts['B_DEMO_ENT01']}).scalar_one()
        other = c.execute(text("SELECT TOP(1) enterprise_id FROM dbo.EnterpriseProfile WHERE enterprise_id<>:e AND status='ACTIVE'"), {'e': eid}).scalar_one()
        now = c.execute(text('SELECT SYSDATETIME()')).scalar_one().replace(microsecond=0)
        # Find unassigned historical months; do not overwrite a user's live assignment.
        months = [f'{now.year-1}{m:02}' for m in range(1, 13)]
        source_month = c.execute(text('''SELECT TOP(1) CONVERT(char(6),o.end_time,112)
            FROM dbo.ChargingOrder o JOIN dbo.EnterpriseCardBinding b ON b.binding_id=o.binding_id
            JOIN dbo.EnterpriseCard card ON card.enterprise_card_id=b.enterprise_card_id
            WHERE card.enterprise_id=:e AND o.order_type='ENTERPRISE' AND o.end_time IS NOT NULL
            ORDER BY o.order_id'''), {'e': eid}).scalar_one()
        months.insert(0, source_month)
        occupied = set(c.execute(text("SELECT case_id FROM dbo.ServiceCaseAssignment WHERE case_type='ENTERPRISE_BILL'")).scalars())
        months = [m for m in months if eid+'|'+m not in occupied]
        assert len(months) >= 6, 'Need six unused historical months; no existing assignment will be changed'
        c.rollback()
        tx = c.begin()
        try:
            app = create_app(session_factory=lambda: Session(bind=c, join_transaction_mode='create_savepoint'))
            with TestClient(app, raise_server_exceptions=False) as client:
                def h(name):
                    return {'Authorization': 'Bearer '+app.state.token_service.create(accounts[name])[0]}
                admin, staff = h('demo_admin_r01'), h('demo_settlement_r03')
                path = '/api/admin/enterprise-bill-assignments'
                service = '/api/service/enterprise-monthly-preview'
                def payload(month, **kw):
                    return {'enterprise_id': eid, 'period_month': month, 'account_id': str(accounts['demo_settlement_r03']),
                            'start': (now-timedelta(minutes=1)).isoformat(), 'end': (now+timedelta(days=1)).isoformat(),
                            'request_id': str(uuid4()), **kw}
                def post(body, expected=200):
                    r = client.post(path, headers=admin, json=body)
                    assert r.status_code == expected, (r.status_code, r.text)
                    return r.json() if expected != 500 else None
                def get(month=months[0], enterprise=eid, expected=200):
                    r = client.get(service, headers=staff, params={'enterprise_id': enterprise, 'period_month': month})
                    assert r.status_code == expected, (r.status_code, r.text)
                    return r.json()
                get(expected=404)
                opts = client.get(path+'/options', headers=admin).json()
                assert opts['enabled'] and str(accounts['demo_settlement_r03']) in {s['account_id'] for s in opts['staff']}
                body = payload(months[0])
                saved = post(body)
                assert not saved['is_idempotent']
                assert post(body)['is_idempotent']
                post({**body, 'period_month': months[1]}, 409)
                post(payload(months[0]), 409)
                rows = client.get(path, headers=admin).json()['items']
                assert any(r['case_assignment_id'] == saved['case_assignment_id'] and r['state'] == 'ACTIVE' for r in rows)
                actual = get()
                own = client.get('/api/enterprise/monthly-preview', headers=h('B_DEMO_ENT01'), params={'period_month': months[0]}).json()
                assert actual['counts'] == own['counts'] and actual['review_amount'] == own['review_amount']
                assert actual['total'] > 0, 'Must exercise real enterprise order rows, not only an empty preview'
                assert actual['can_open_bill'] is False and actual['generation_enabled'] is False
                assert all(r['linked_bill_id'] is None for r in actual['items'])
                assert any(r['enterprise_id'] == eid and r['period_month'] == months[0] for r in client.get(service+'/options', headers=staff).json()['items'])
                get(months[1], expected=404)
                get(enterprise=other, expected=404)
                for name in ('demo_admin_r01', 'demo_engineer_r02', 'B_DEMO_USER01', 'B_DEMO_ENT01'):
                    assert client.get(service+'/options', headers=h(name)).status_code == 403
                for name in ('demo_settlement_r03', 'demo_engineer_r02', 'B_DEMO_USER01', 'B_DEMO_ENT01'):
                    assert client.post(path, headers=h(name), json=payload(months[1])).status_code == 403
                assert client.get(service+'/options').status_code == 401
                assert client.post(path, json=body).status_code == 401
                assert client.get('/api/v1/service/enterprise-monthly-preview/options', headers=staff).status_code == 200
                post(payload(months[1], account_id=accounts['demo_engineer_r02']), 409)
                post(payload(months[1], enterprise_id='NOT_FOUND'), 404)
                for change in ({'period_month': '202613'}, {'period_month': f'{now.year+1}01'},
                               {'start': now.isoformat()+'Z'}, {'end': (now-timedelta(days=1)).isoformat()}, {'unexpected': True}):
                    post(payload(months[1], **change), 422)
                os.environ['EV_ENTERPRISE_BILL_ASSIGNMENTS_ENABLED'] = '0'
                post(payload(months[1]), 503)
                os.environ['EV_ENTERPRISE_BILL_ASSIGNMENTS_ENABLED'] = '1'
                scheduled = post(payload(months[1], start=(now+timedelta(hours=1)).isoformat()))
                get(months[1], expected=404)
                # Only the newly inserted assignment is changed to exercise expiry/other owner.
                c.execute(text('UPDATE dbo.ServiceCaseAssignment SET effective_to=:end WHERE case_assignment_id=:id'), {'end': now-timedelta(seconds=1), 'id': saved['case_assignment_id']})
                get(expected=404)
                assert post(body)['is_idempotent'], 'Receipt retry remains safe after the assignment expires'
                c.execute(text('UPDATE dbo.ServiceCaseAssignment SET assigned_account_id=:actor WHERE case_assignment_id=:id'), {'actor': accounts['demo_admin_r01'], 'id': scheduled['case_assignment_id']})
                get(months[1], expected=404)
                no_end = post(payload(months[2], end=None))
                assert no_end['case_assignment_id'] and get(months[2])['can_open_bill'] is False
                bad = payload(months[3])
                with patch('evplatform.web.enterprise_bill_assignment_routes.log_operation', side_effect=RuntimeError('acceptance audit failure')):
                    post(bad, 500)
                assert c.execute(text("SELECT COUNT(*) FROM dbo.ServiceCaseAssignment WHERE case_type='ENTERPRISE_BILL' AND case_id=:key"), {'key': eid+'|'+months[3]}).scalar_one() == 0
                assert c.execute(text("SELECT COUNT(*) FROM dbo.OperationLog WHERE action_code='WEB_ENT_BILL_ASSIGN' AND JSON_VALUE(after_data,'$.request_id')=:id"), {'id': bad['request_id']}).scalar_one() == 0
                post(bad)
                with engine.connect() as blocker:
                    blocker.execute(text("EXEC sys.sp_getapplock @Resource=:resource,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=0"), {'resource': 'enterprise-bill-case:'+eid+'|'+months[4]})
                    post(payload(months[4]), 409)
                    blocker.rollback()
                post(payload(months[4]))
                print('PASS assignment and receipt retry; conflicting request/overlap; no expiry or owner bypass')
                print('PASS five roles; enterprise/month scope; eligible staff; future/invalid month; local times; gate; v1')
                print('PASS audit failure rolls back assignment and receipt; concurrent lock rejects; retries succeed; no formal generation')
        finally:
            if tx.is_active:
                tx.rollback()
        assert assert_original_rows(c, before) == {}
        print('PASS all new assignments/audit rows rolled back; every original row and schema unchanged')
    engine.dispose()


if __name__ == '__main__':
    run()
