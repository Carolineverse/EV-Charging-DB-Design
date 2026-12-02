"""Additive, repeat-safe settlement acceptance data; default is rollback only.

The paired operator reconciliation sheets are fictional acceptance evidence,
not physical meter reports, actual external payments, or proof of a live defect.
Original platform snapshots remain immutable. All business writes use the real
pricing, payment, assignment, generation and difference application paths.
"""
import argparse
import json
import os
from datetime import datetime, timedelta
from decimal import Decimal as D
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from evplatform.billing import price_order
from evplatform.db import create_engine_from_env
from evplatform.device_service import add_sample, price_completed
from evplatform.payments import record_payment
from evplatform.services import log_operation
from evplatform.web.app import create_app

BATCH = 'SDIFF_20261202_V1'
STATIONS = (
    ('SDIFF_ST01', '北辰配送园充电站'),
    ('SDIFF_ST02', '通州物流港充电站'),
    ('SDIFF_ST03', '亦庄科创园充电站'),
)
# Each case has its own station/month statement so approvals cannot affect
# another case's expected balance. Only H01/H02 are processed while seeding.
CASES = (
    dict(code='E01', station=0, month='202611', name='校准电量补差', type=1, amount='1.32', outcome='PENDING',
         basis='校准核对单：起读100.000、止读111.000，确认11.000kWh；平台归档10.000kWh。补1.000×(电价1.00＋服务费0.40×80%)＝1.32元。', expected='批准后14.52元'),
    dict(code='E02', station=0, month='202609', name='重复计量扣差', type=1, amount='-2.64', outcome='PENDING',
         basis='去重核对单：起读200.000、止读208.000，确认8.000kWh；平台归档10.000kWh。扣2.000×(电价1.00＋服务费0.40×80%)＝2.64元。', expected='批准后10.56元'),
    dict(code='P01', station=1, month='202611', name='电价少计补差', type=2, amount='2.00', outcome='PENDING',
         basis='双方价格核对单确认该历史订单电价1.20元/kWh；平台归档1.00。10.000×(1.20－1.00)＝2.00元，服务费及平台费不变。', expected='批准后15.20元'),
    dict(code='P02', station=1, month='202609', name='电价多计扣差', type=2, amount='-1.00', outcome='PENDING',
         basis='双方价格核对单确认该历史订单电价0.90元/kWh；平台归档1.00。10.000×(0.90－1.00)＝－1.00元，服务费及平台费不变。', expected='批准后12.20元'),
    dict(code='R01', station=2, month='202611', name='错误时段主张应驳回', type=2, amount='3.00', outcome='PENDING',
         basis='运营商初稿误用峰段1.30，主张10.000×0.30＝3.00元；附核对结论确认本单10:00至10:20适用平段1.00，与平台一致，实际应调0元。此为应驳回的反例，不能批准。', expected='驳回后仍13.20元'),
    dict(code='G01', station=2, month='202609', name='超额扣减必须拦截', type=1, amount='-15.84', outcome='PENDING',
         basis='初稿误扣12.000kWh，12.000×1.32＝15.84元，超过本单归档10.000kWh；复核单只支持扣1.000kWh即1.32元。本笔刻意保留错误申请额，应拦截负应结并驳回，不能当正确调账。', expected='尝试批准被拦截；驳回后仍13.20元'),
    dict(code='H01', station=0, month='202608', name='已批准历史及幂等', type=1, amount='0.66', outcome='APPROVED',
         basis='双方校准核对单确认起读300.000、止读310.500，即10.500kWh；平台归档10.000。补0.500×1.32＝0.66元。', expected='已计入，应结13.86元；不得重复计入'),
    dict(code='H02', station=1, month='202608', name='已驳回历史', type=2, amount='-2.00', outcome='REJECTED',
         basis='申请按0.80元电价扣10.000×0.20＝2.00元，但所附优惠单属另一场站；本站核定1.00元，与平台一致。', expected='已驳回，应结仍13.20元'),
    dict(code='N01', station=2, month='202608', name='空白登记入口验收', type=2, amount='-0.50', outcome='UNREGISTERED',
         basis='双方价格核对单确认电价0.95元/kWh，平台归档1.00；10.000×(0.95－1.00)＝－0.50元，服务费及平台费不变。', expected='先手动登记金额不变；批准后12.70元'),
)
VERIFIED = {
    # Corrected values in the fictional operator sheets; control cases R01/G01
    # intentionally request a different amount and must not be treated as valid.
    'E01': ('11', '1'), 'E02': ('8', '1'), 'P01': ('10', '1.2'), 'P02': ('10', '.9'),
    'R01': ('10', '1'), 'G01': ('9', '1'), 'H01': ('10.5', '1'), 'H02': ('10', '1'), 'N01': ('10', '.95'),
}


def original_rows(c):
    """Keep every pre-existing row/column, including permissions and money."""
    tables = c.execute(text("SELECT name FROM sys.tables WHERE is_ms_shipped=0 ORDER BY name")).scalars().all()
    result = {}
    for table in tables:
        assert table.replace('_', '').isalnum()
        pk = c.execute(text('''SELECT col.name FROM sys.tables t
          JOIN sys.indexes i ON i.object_id=t.object_id AND i.is_primary_key=1
          JOIN sys.index_columns ic ON ic.object_id=i.object_id AND ic.index_id=i.index_id
          JOIN sys.columns col ON col.object_id=ic.object_id AND col.column_id=ic.column_id
          WHERE t.name=:table ORDER BY ic.key_ordinal'''), {'table': table}).scalars().all()
        assert pk, 'Cannot protect table without primary key: ' + table
        rows = c.execute(text(f'SELECT * FROM dbo.[{table}]')).mappings().all()
        result[table] = (pk, {tuple(row[k] for k in pk): tuple(row.values()) for row in rows})
    return result


def assert_original_rows(c, before, *, allowed_extra=()):
    assert set(before) == set(c.execute(text('SELECT name FROM sys.tables WHERE is_ms_shipped=0')).scalars())
    additions = {}
    for table, (pk, rows) in before.items():
        now = {tuple(row[k] for k in pk): tuple(row.values()) for row in c.execute(text(f'SELECT * FROM dbo.[{table}]')).mappings()}
        assert all(key in now and now[key] == value for key, value in rows.items()), 'Original row changed: ' + table
        if len(now) != len(rows):
            additions[table] = len(now) - len(rows)
    allowed = {'Operator', 'ChargingStation', 'ChargingPile', 'ChargingGun', 'BillingRuleVersion', 'BillingRule',
               'OperatorSettlementRate', 'ChargingOrder', 'ChargingMeterSample', 'DeviceReport', 'OrderFeeDetail', 'PaymentRecord',
               'ServiceCaseAssignment', 'SettlementStatement', 'SettlementDetail', 'ReconciliationDifference', 'OperationLog'}
    allowed |= set(allowed_extra)
    assert set(additions) <= allowed, 'Unexpected additions: ' + repr(set(additions) - allowed)
    return additions


def make_infrastructure(s, actor):
    assert not s.execute(text("SELECT operator_id FROM dbo.Operator WHERE operator_id='SDIFF_OP01'")).first(), 'Untracked fixture collision'
    s.execute(text("INSERT dbo.Operator(operator_id,operator_name) VALUES('SDIFF_OP01',N'青禾能源京东片区运营中心（验收）')"))
    for index, (station, name) in enumerate(STATIONS):
        # Reserved fixture-only identifiers are checked, never overwritten.
        version = 82612020001 + index
        assert not s.execute(text('SELECT rule_version_id FROM dbo.BillingRuleVersion WHERE rule_version_id=:v'), {'v': version}).first(), 'Version ID collision'
        args = dict(st=station, name=name, actor=actor, pile=f'SDIFF_P0{index+1}', gun=f'SDIFF_G0{index+1}', v=version)
        s.execute(text('''INSERT dbo.ChargingStation(station_id,station_name,address,longitude,latitude,operator_id,
          total_spaces,business_hours,parking_fee_standard,workorder_notice_account_id)
          VALUES(:st,:name,N'虚构场站，仅用于独立测试库差异验收',116.4,39.9,'SDIFF_OP01',1,N'全天',N'免停车费',:actor)'''), args)
        s.execute(text('''INSERT dbo.ChargingPile(pile_id,station_id,device_model,rated_power_kw,communication_protocol,
          commissioned_date,warranty_end_date,status) VALUES(:pile,:st,N'30kW直流一体机',30,'LOCAL','20260101','20280101','IDLE')'''), args)
        s.execute(text('''INSERT dbo.ChargingGun(gun_id,pile_id,gun_sequence,gun_type,interface_standard,max_output_power_kw,status)
          VALUES(:gun,:pile,1,'DC_FAST',N'GB/T',30,'IDLE')'''), args)
        s.execute(text("""INSERT dbo.BillingRuleVersion(rule_version_id,station_id,effective_from,free_minutes,minimum_amount)
          VALUES(:v,:st,'20260801',0,0)"""), args)
        for left, right in [('00:00', '12:00'), ('12:00', '00:00')]:
            s.execute(text('''INSERT dbo.BillingRule(rule_version_id,period_type,period_start_time,period_end_time,electricity_price,service_price)
              VALUES(:v,N'平',:left,:right,1.00,0.40)'''), {**args, 'left': left, 'right': right})
        s.execute(text("""INSERT dbo.OperatorSettlementRate(station_id,platform_rate,effective_from,status)
          VALUES(:st,.20,'20260801','ACTIVE')"""), args)


def make_order(s, case):
    start = datetime.strptime(case['month']+'10 10:00', '%Y%m%d %H:%M')
    end = start + timedelta(minutes=20)
    index = case['station']
    args = dict(gun=f'SDIFF_G0{index+1}', st=STATIONS[index][0], v=82612020001+index, start=start, end=end)
    oid = s.execute(text('''INSERT dbo.ChargingOrder(order_type,user_id,gun_id,opening_station_id,
      start_time,end_time,device_released_at,energy_kwh,status,startup_rule_version_id)
      OUTPUT inserted.order_id VALUES('PERSONAL','B_DEMO_USER01',:gun,:st,:start,:end,:end,10,'PENDING_PAYMENT',:v)'''), args).scalar_one()
    order = {'order_id': oid, 'gun_id': args['gun']}
    for minutes, reading, kind in [(0,'1000','START'), (10,'1005','PERIODIC'), (20,'1010','END')]:
        add_sample(s, order, start+timedelta(minutes=minutes), D(reading), kind)
    price_completed(s, oid)
    priced = price_order(s, order_id=oid)
    assert priced.payable_amount == D('14.00')
    record_payment(s, order_id=oid, pay_channel='OTHER', transaction_no=BATCH+'_'+case['code'], pay_amount=priced.payable_amount)
    return oid


def run(apply=False):
    os.environ.update(EV_SETTLEMENT_GENERATION_ENABLED='1', EV_SETTLEMENT_DIFFERENCES_ENABLED='1')
    engine = create_engine_from_env()
    report = None
    with engine.connect() as c:
        tx = c.begin()
        try:
            assert c.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST', 'Test database only'
            assert c.execute(text("DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=:batch,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=0; SELECT @r"), {'batch': BATCH}).scalar_one() >= 0
            existing = c.execute(text("SELECT after_data FROM dbo.OperationLog WHERE object_type='AcceptanceFixture' AND object_id=:batch AND action_code='CREATE'"), {'batch': BATCH}).scalar_one_or_none()
            if existing:
                print('ALREADY EXISTS: preserved all user progress; no reset or duplicate creation')
                print(existing)
                return
            before = original_rows(c)
            accounts = dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03')")).all())
            now = c.execute(text('SELECT SYSDATETIME()')).scalar_one()
            assert now > datetime(2026,12,1), 'Acceptance periods must have ended'
            app = create_app(session_factory=lambda: Session(bind=c, join_transaction_mode='create_savepoint'))
            with TestClient(app, raise_server_exceptions=False) as client:
                def headers(name):
                    return {'Authorization': 'Bearer '+app.state.token_service.create(accounts[name])[0]}
                admin, service = headers('demo_admin_r01'), headers('demo_settlement_r03')

                def call(method, url, who, **kw):
                    r = client.request(method, url, headers=who, **kw)
                    assert r.status_code == 200, f'{url}: {r.status_code} {r.text}'
                    return r.json()

                with Session(bind=c, join_transaction_mode='create_savepoint') as s:
                    make_infrastructure(s, accounts['demo_admin_r01'])
                    s.commit()
                records = []
                for case in CASES:
                    with Session(bind=c, join_transaction_mode='create_savepoint') as s:
                        oid = make_order(s, case)
                        s.commit()
                    query = {'station_id': STATIONS[case['station']][0], 'period_month': case['month']}
                    call('POST', '/api/admin/settlement-assignments', admin, json={**query,
                         'account_id': accounts['demo_settlement_r03'], 'start': (now-timedelta(minutes=1)).isoformat()})
                    preview = call('GET', '/api/settlement-generation/preview', service, params=query)
                    generated = call('POST', '/api/settlement-generation/generate', service, json={**query,
                         'preview_hash': preview['preview_hash'], 'request_id': str(uuid4())})
                    sid = int(generated['settlement_id'])
                    base = c.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'), {'id': sid}).scalar_one()
                    assert base == D('13.20'), repr(base)
                    sheet = f"SD-{case['code']}-20261202"
                    reason = f"【独立验收 {case['code']}｜{case['name']}】核对单{sheet}（虚构验收凭据）。{case['basis']}平台收款14.00元，结算前基数14.00－平台费0.80＝13.20元。仅调运营商结算，不改车主实付、钱包或原计费明细。"
                    record = {**case, 'station_id': query['station_id'], 'station_name': STATIONS[case['station']][1],
                              'order_id': oid, 'settlement_id': sid, 'sheet': sheet, 'reason': reason, 'base': str(base),
                              'evidence': f"验收核对单{sheet}：{case['basis']}", 'difference_id': None}
                    energy, price = map(D, VERIFIED[case['code']])
                    net = (energy*(price+D('.40')*D('.80'))).quantize(D('.01'))
                    record.update(verified_energy=str(energy), verified_electricity_price=str(price),
                                  verified_net=str(net), verified_adjustment=str(net-base))
                    if case['code'] not in ('R01', 'G01', 'H02'):
                        assert net-base == D(case['amount']), 'Evidence arithmetic mismatch'
                    assert len(reason) <= 500 and len(record['evidence']) <= 500
                    if case['outcome'] != 'UNREGISTERED':
                        payload = {'settlement_id': sid, 'order_id': oid, 'difference_type': case['type'],
                                   'amount': case['amount'], 'reason': reason, 'request_id': str(uuid4())}
                        registered = call('POST', '/api/settlement-differences', service, json=payload)
                        did = int(registered['difference_id'])
                        record['difference_id'] = did
                        again = call('POST', '/api/settlement-differences', service, json=payload)
                        assert int(again['difference_id']) == did and again['is_idempotent']
                        info = call('GET', f'/api/settlement-differences/{did}', admin)
                        assert info['registration_reason'] == reason and D(info['summary']['payable_amount']) == base
                        if case['outcome'] in ('APPROVED', 'REJECTED'):
                            decision = {'decision': case['outcome'], 'evidence': record['evidence'],
                                        'opinion': '双方核对单金额一致，批准测试补差' if case['outcome']=='APPROVED' else '所附优惠单不属于本站，驳回测试申请',
                                        'expected_payable': str(base)}
                            call('POST', f'/api/settlement-differences/{did}/decision', admin, json=decision)
                            assert call('POST', f'/api/settlement-differences/{did}/decision', admin, json=decision)['is_idempotent']
                        elif case['code'] == 'G01':
                            blocked = client.post(f'/api/settlement-differences/{did}/decision', headers=admin,
                                json={'decision':'APPROVED','evidence':record['evidence'],'opinion':'负应结防护验收，应拒绝此错误扣减','expected_payable':str(base)})
                            assert blocked.status_code == 409 and '不能为负' in blocked.text, blocked.text
                            assert c.execute(text('SELECT status FROM dbo.ReconciliationDifference WHERE difference_id=:id'), {'id': did}).scalar_one() == 0
                    # Exercise the remaining correct cases and the rejection case
                    # in a savepoint, then leave them pending for manual acceptance.
                    if case['outcome'] == 'UNREGISTERED' or (case['outcome']=='PENDING' and case['code']!='G01'):
                        trial = c.begin_nested()
                        try:
                            trial_id = record['difference_id']
                            if trial_id is None:
                                registered = call('POST', '/api/settlement-differences', service, json={
                                    'settlement_id':sid,'order_id':oid,'difference_type':case['type'],
                                    'amount':case['amount'],'reason':reason,'request_id':str(uuid4())})
                                trial_id = int(registered['difference_id'])
                            rejected = case['code']=='R01'
                            decision = {'decision':'REJECTED' if rejected else 'APPROVED','evidence':record['evidence'],
                                        'opinion':'核对依据不支持申请额，驳回' if rejected else '按双方核对单确认测试差额',
                                        'expected_payable':str(base)}
                            call('POST', f'/api/settlement-differences/{trial_id}/decision', admin, json=decision)
                            assert call('POST', f'/api/settlement-differences/{trial_id}/decision', admin, json=decision)['is_idempotent']
                            actual = c.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'), {'id':sid}).scalar_one()
                            assert actual == (base if rejected else net)
                        finally:
                            trial.rollback()
                    final = c.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'), {'id':sid}).scalar_one()
                    assert final == base + (D(case['amount']) if case['outcome']=='APPROVED' else D('0'))
                    record['current_payable'] = str(final)
                    records.append(record)
                report = {'batch': BATCH, 'database':'EV_WEB_TEST', 'evidence_notice':'全部为虚构验收核对单；不是外部真实设备或付款证明', 'cases':records}
                with Session(bind=c, join_transaction_mode='create_savepoint') as s:
                    log_operation(s, 'D', 'AcceptanceFixture', BATCH, 'CREATE', actor_account_id=accounts['demo_admin_r01'],
                                  after_data=json.dumps(report, ensure_ascii=False))
                    s.commit()
                additions = assert_original_rows(c, before)
                assert additions['ChargingOrder']==9 and additions['SettlementStatement']==9 and additions['ReconciliationDifference']==8
                assert additions['BillingRuleVersion']==3 and additions['ServiceCaseAssignment']==9
                print(f'PASS all pre-existing rows in all {len(before)} tables unchanged; no wallets, grants, schema or old prices modified')
                print('PASS real pricing/payment/generation/registration, idempotent retries, approval/rejection, negative payable prevention')
                print('ADDITIONS '+json.dumps(additions, ensure_ascii=False))
            if apply:
                tx.commit()
                # Verify commit from a separate connection, not only the authoring transaction.
                with engine.connect() as independent:
                    stored = independent.execute(text("SELECT after_data FROM dbo.OperationLog WHERE object_type='AcceptanceFixture' AND object_id=:batch AND action_code='CREATE'"), {'batch':BATCH}).scalar_one()
                    assert json.loads(stored) == report
                    assert_original_rows(independent, before)
                print('COMMITTED and verified from independent connection')
            else:
                tx.rollback()
                assert assert_original_rows(c, before) == {}, 'Dry run did not fully roll back'
                print('DRY RUN PASSED; all additions rolled back')
            print('REPORT '+json.dumps(report, ensure_ascii=False))
        finally:
            if tx.is_active:
                tx.rollback()
    engine.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true', help='Commit the user-approved independent acceptance fixtures')
    run(parser.parse_args().apply)
