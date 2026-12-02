"""Enterprise monthly review: read permissions and fresh, rolled-back orders."""
from dataclasses import replace
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from evplatform.web.access import load_account_context
from evplatform.web.dependencies import current_account
from create_difference_acceptance_fixture import original_rows, assert_original_rows


def run():
    engine = create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'
        before = original_rows(c)
        accounts = dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('B_DEMO_ENT01','B_DEMO_USER01','demo_admin_r01','demo_engineer_r02','demo_settlement_r03')")).all())
        eid = c.execute(text('SELECT enterprise_id FROM dbo.EnterpriseProfile WHERE account_id=:id'), {'id': accounts['B_DEMO_ENT01']}).scalar_one()
        source = c.execute(text('''SELECT TOP(1) o.order_id,CONVERT(char(6),o.end_time,112) month
            FROM dbo.ChargingOrder o JOIN dbo.EnterpriseCardBinding b ON b.binding_id=o.binding_id
            JOIN dbo.EnterpriseCard card ON card.enterprise_card_id=b.enterprise_card_id
            WHERE card.enterprise_id=:e AND o.order_type='ENTERPRISE' AND o.end_time IS NOT NULL AND o.priced_at IS NOT NULL
            AND EXISTS(SELECT 1 FROM dbo.OrderFeeDetail fd WHERE fd.order_id=o.order_id)
            ORDER BY o.order_id'''), {'e': eid}).mappings().one()
        other = c.execute(text('''SELECT TOP(1) a.account_id FROM dbo.SysAccount a JOIN dbo.EnterpriseProfile e ON e.account_id=a.account_id
            WHERE e.enterprise_id<>:e AND e.status='ACTIVE' AND a.status=1 ORDER BY a.account_id'''), {'e': eid}).scalar_one()
        c.rollback()
        tx = c.begin()
        try:
            app = create_app(session_factory=lambda: Session(bind=c, join_transaction_mode='create_savepoint'))
            with TestClient(app, raise_server_exceptions=False) as client:
                def h(aid):
                    return {'Authorization': 'Bearer '+app.state.token_service.create(aid)[0]}
                own = h(accounts['B_DEMO_ENT01'])
                path = '/api/enterprise/monthly-preview'
                def get(category='ALL', **params):
                    response = client.get(path, headers=own, params={'period_month': source['month'], 'category': category, 'size': 100, **params})
                    assert response.status_code == 200, response.text
                    return response.json()
                baseline = get()
                ids = []
                for state in ('PENDING_PAYMENT', 'PAID', 'PENDING_PAYMENT', 'CHARGING', 'PENDING_PAYMENT'):
                    key = c.execute(text('''INSERT dbo.ChargingOrder(order_type,user_id,gun_id,binding_id,enterprise_quota_id,
                        start_time,end_time,energy_kwh,status,gross_amount,minimum_adjustment,discount_amount,paid_amount,refund_amount,
                        opening_station_id,settled_at,startup_rule_version_id,priced_at,device_released_at)
                        OUTPUT inserted.order_id SELECT order_type,user_id,gun_id,binding_id,enterprise_quota_id,start_time,end_time,
                        energy_kwh,:state,gross_amount,minimum_adjustment,discount_amount,0,0,opening_station_id,NULL,startup_rule_version_id,
                        priced_at,device_released_at FROM dbo.ChargingOrder WHERE order_id=:id'''), {'state': 'PENDING_PAYMENT', 'id': source['order_id']}).scalar_one()
                    c.execute(text('''INSERT dbo.OrderFeeDetail(order_id,billing_rule_id,segment_start,segment_end,segment_energy_kwh,free_service_fee)
                        SELECT :new,billing_rule_id,segment_start,segment_end,segment_energy_kwh,free_service_fee FROM dbo.OrderFeeDetail WHERE order_id=:old'''),
                        {'new': key, 'old': source['order_id']})
                    ids.append(key)
                c.execute(text("UPDATE dbo.ChargingOrder SET status='PAID',settled_at=end_time,paid_amount=gross_amount-discount_amount WHERE order_id=:id"), {'id': ids[1]})
                c.execute(text('UPDATE dbo.ChargingOrder SET priced_at=NULL WHERE order_id=:id'), {'id': ids[2]})
                c.execute(text("UPDATE dbo.ChargingOrder SET status='CHARGING',end_time=NULL,device_released_at=NULL,priced_at=NULL WHERE order_id=:id"), {'id': ids[3]})
                c.execute(text('UPDATE dbo.ChargingOrder SET energy_kwh=energy_kwh+1 WHERE order_id=:id'), {'id': ids[4]})
                result = get()
                own_rows = {int(r['order_id']): r for r in result['items']}
                assert own_rows[ids[0]]['category'] == 'UNBILLED', own_rows[ids[0]]
                assert own_rows[ids[1]]['reason_code'] == 'SETTLED_UNBILLED'
                assert own_rows[ids[2]]['reason_code'] == 'NOT_PRICED' and own_rows[ids[2]]['priced_amount'] is None
                assert own_rows[ids[3]]['category'] == 'ONGOING'
                assert own_rows[ids[4]]['reason_code'] == 'FEES'
                assert result['counts']['UNBILLED'] == baseline['counts']['UNBILLED']+1
                assert result['counts']['REVIEW'] == baseline['counts']['REVIEW']+3
                assert result['counts']['ONGOING'] == baseline['counts']['ONGOING']+1
                assert not result['generation_enabled']
                assert get('REVIEW', page=1, size=1)['total'] == result['counts']['REVIEW']
                assert len(get('REVIEW', page=1, size=1)['items']) == 1
                crossed = client.get(path, headers=h(other), params={'period_month': source['month'], 'enterprise_id': eid, 'size': 100}).json()
                assert not set(ids) & {int(r['order_id']) for r in crossed['items']}
                for name in ('demo_admin_r01','demo_engineer_r02','demo_settlement_r03','B_DEMO_USER01'):
                    assert client.get(path, headers=h(accounts[name]), params={'period_month': source['month']}).status_code == 403
                assert client.get(path, params={'period_month': source['month']}).status_code == 401
                assert client.post(path, headers=own, json={}).status_code == 405
                for query in ({'period_month': '202613'}, {'period_month': '999912'}, {'period_month': '2026-11'}, {'period_month': source['month'], 'category': 'HIDDEN'}, {'period_month': source['month'], 'size': 0}):
                    assert client.get(path, headers=own, params=query).status_code == 422
                assert client.get('/api/v1/enterprise/monthly-preview/options', headers=own).status_code == 200
                with Session(bind=c, join_transaction_mode='create_savepoint') as auth_session:
                    principal = load_account_context(auth_session, accounts['B_DEMO_ENT01'])
                app.dependency_overrides[current_account] = lambda: replace(principal, permissions=tuple(p for p in principal.permissions if p.permission_code!='FLEET_ORDER_VIEW'))
                assert client.get(path, params={'period_month': source['month']}).status_code == 403
                app.dependency_overrides.clear()
                print('PASS unbilled vs legacy paid, not priced, ongoing, mismatched fee, category pagination and total consistency')
                print('PASS five roles, cross-enterprise parameter spoofing, both permission requirements, invalid months, v1 and no writes')
        finally:
            if tx.is_active:
                tx.rollback()
        assert assert_original_rows(c, before) == {}
        print('PASS fresh test orders rolled back; all original rows unchanged')
    engine.dispose()


if __name__ == '__main__':
    run()
