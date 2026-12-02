"""Independent invoice acceptance bill. Default rollback; --apply needs approval."""
import argparse
import json
import os
from datetime import datetime, timedelta
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.billing import price_order
from evplatform.device_service import price_completed
from evplatform.payments import record_payment
from evplatform.services import log_operation
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows, assert_original_rows
from verify_v4_pricing import fixture

BATCH = 'INVOICE_ACCEPTANCE_V1'


def run(apply=False):
    os.environ.update(EV_SETTLEMENT_GENERATION_ENABLED='1', EV_SETTLEMENT_CONFIRMATION_ENABLED='1', EV_SETTLEMENT_INVOICES_ENABLED='1')
    engine = create_engine_from_env()
    with engine.connect() as c:
        tx = c.begin()
        try:
            assert c.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'
            assert c.execute(text("DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=:key,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=0; SELECT @r"), {'key': BATCH}).scalar_one() >= 0
            prior = c.execute(text("SELECT after_data FROM dbo.OperationLog WHERE object_type='AcceptanceFixture' AND object_id=:batch AND action_code='CREATE'"), {'batch': BATCH}).scalar_one_or_none()
            if prior:
                print('ALREADY EXISTS: user progress preserved')
                print('REPORT '+prior)
                return
            before = original_rows(c)
            accounts = dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03')")).all())
            with Session(bind=c, join_transaction_mode='create_savepoint') as s:
                order = fixture(s, start=datetime(2026, 11, 10, 10), free=0, minimum='0')
                station = s.execute(text('SELECT opening_station_id FROM dbo.ChargingOrder WHERE order_id=:id'), {'id': order}).scalar_one()
                s.execute(text("UPDATE dbo.ChargingStation SET station_name=N'大兴空港配送园充电站',address=N'虚构票据验收场站，不代表真实运营设施' WHERE station_id=:id"), {'id': station})
                s.execute(text("UPDATE o SET operator_name=N'青禾能源空港片区运营中心（验收）' FROM dbo.Operator o JOIN dbo.ChargingStation st ON st.operator_id=o.operator_id WHERE st.station_id=:id"), {'id': station})
                s.execute(text('''UPDATE r SET electricity_price=1,service_price=.4 FROM dbo.BillingRule r JOIN dbo.BillingRuleVersion v ON v.rule_version_id=r.rule_version_id WHERE v.station_id=:id'''), {'id': station})
                s.execute(text('UPDATE dbo.BillingRuleVersion SET minimum_amount=0,free_minutes=0 WHERE station_id=:id'), {'id': station})
                s.execute(text("INSERT dbo.OperatorSettlementRate(station_id,platform_rate,effective_from,status) VALUES(:id,.2,'20260101','ACTIVE')"), {'id': station})
                price_completed(s, order)
                priced = price_order(s, order_id=order)
                payment = record_payment(s, order_id=order, pay_channel='OTHER', transaction_no=BATCH+'-'+uuid4().hex, pay_amount=priced.payable_amount)
                s.commit()
            app = create_app(session_factory=lambda: Session(bind=c, join_transaction_mode='create_savepoint'))
            with TestClient(app, raise_server_exceptions=False) as client:
                admin = {'Authorization': 'Bearer '+app.state.token_service.create(accounts['demo_admin_r01'])[0]}
                service = {'Authorization': 'Bearer '+app.state.token_service.create(accounts['demo_settlement_r03'])[0]}
                def call(method, url, who, **kw):
                    r = client.request(method, url, headers=who, **kw)
                    assert r.status_code == 200, r.text
                    return r.json()
                now = c.execute(text('SELECT SYSDATETIME()')).scalar_one()
                scope = {'station_id': station, 'period_month': '202611'}
                call('POST', '/api/admin/settlement-assignments', admin, json={**scope, 'account_id': accounts['demo_settlement_r03'], 'start': (now-timedelta(minutes=1)).isoformat()})
                preview = call('GET', '/api/settlement-generation/preview', service, params=scope)
                sid = call('POST', '/api/settlement-generation/generate', service, json={**scope, 'preview_hash': preview['preview_hash'], 'request_id': str(uuid4())})['settlement_id']
                confirmation = call('GET', f'/api/settlements/{sid}/confirmation', admin)
                call('POST', f'/api/settlements/{sid}/confirmation', admin, json={'review_hash': confirmation['review_hash'], 'evidence': '独立票据验收账单核对单：电费10元、服务费4元、平台费0.80元，应结13.20元', 'request_id': str(uuid4())})
                result = call('GET', f'/api/settlement-invoices/{sid}', service)
                assert result['can_register_blue'] and result['invoice_balance'] == '13.20' and not result['items']
            report = {'batch': BATCH, 'station_id': station, 'station_name': '大兴空港配送园充电站', 'order_id': order,
                      'payment_id': payment.payment_id, 'settlement_id': sid, 'period_month': '202611', 'payable_amount': '13.20',
                      'blue_amounts': ['4.00', '9.20'], 'red_amount': '-4.00', 'expected_after_red_balance': '4.00',
                      'notice': '虚构验收订单及OTHER内部支付；没有预先登记蓝票、红冲或票据审批，不涉及真实税务渠道'}
            with Session(bind=c, join_transaction_mode='create_savepoint') as s:
                log_operation(s, 'D', 'AcceptanceFixture', BATCH, 'CREATE', actor_account_id=accounts['demo_admin_r01'], after_data=json.dumps(report, ensure_ascii=False))
                s.commit()
            added = assert_original_rows(c, before)
            assert added.get('SettlementStatement') == 1 and added.get('ChargingOrder') == 1
            assert not added.get('SettlementInvoice') and not added.get('RefundRecord')
            if apply:
                tx.commit()
                with engine.connect() as independent:
                    assert_original_rows(independent, before)
                    saved = independent.execute(text("SELECT after_data FROM dbo.OperationLog WHERE object_type='AcceptanceFixture' AND object_id=:batch AND action_code='CREATE'"), {'batch': BATCH}).scalar_one()
                    assert json.loads(saved) == report
                print('COMMITTED; original rows unchanged; no invoice registration performed')
            else:
                tx.rollback()
                assert assert_original_rows(c, before) == {}
                print('DRY RUN PASSED; every addition rolled back')
            print('REPORT '+json.dumps(report, ensure_ascii=False))
        finally:
            if tx.is_active:
                tx.rollback()
    engine.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    run(parser.parse_args().apply)
