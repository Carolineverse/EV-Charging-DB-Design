"""V4 device/SQL acceptance; all fixture writes (and optional trial DDL) roll back.

Default tests the reviewed procedure inside a rollback transaction. --installed
tests the already installed definition. No original orders/rates are updated.
Run only while the project's local device worker is paused.
"""
import argparse
import hashlib
import re
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from evplatform.billing import DiscountInvalid, PricingRuleMismatch, price_order
from evplatform.db import create_engine_from_env
from evplatform.device_service import DeviceDataError, add_sample, price_completed, process_order
from evplatform.charging import enqueue
from evplatform.orders import open_personal_order
from evplatform.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]
BASE_HASH = '5D5152D70705E5FEBD3726DFA88A9B19ADE652276B720D4193A8F3A061926DC2'
BODY = (ROOT / 'docs/review/usp_PriceChargingOrder_V4_过程正文_待审阅.sql').read_text(encoding='utf-8').strip().removesuffix('GO').rstrip()
PROCEDURE_HASH = "SELECT CONVERT(varchar(64),HASHBYTES('SHA2_256',OBJECT_DEFINITION(OBJECT_ID('dbo.usp_PriceChargingOrder'))),2)"
PROTECTED = ('ChargingOrder', 'OrderFeeDetail', 'BillingRuleVersion', 'BillingRule', 'ChargingMeterSample',
             'DeviceReport', 'OperationLog', 'UserWallet', 'PaymentRecord', 'RefundRecord',
             'Operator', 'ChargingStation', 'ChargingPile', 'ChargingGun', 'OrderCommand', 'DeviceStatusHistory', 'WalletTransaction')
VIEWS = {
    'v_BOrderFeeSegments': 'B9DFAB0487AF663F0B3545D0D84873A658B39C538B9339A14067163218B02494',
    'v_OrderSettlementSource': '81482177A30832B34AE8A1716F9C29C6C51DD254430F1EB0E03401E76EB80F25',
}


def view_body(name):
    return (ROOT / f'docs/review/{name}_V4_待审阅.sql').read_text(encoding='utf-8').strip().removesuffix('GO').rstrip()


def definition_hash(c, name):
    return c.execute(text("SELECT CONVERT(varchar(64),HASHBYTES('SHA2_256',OBJECT_DEFINITION(OBJECT_ID(:name))),2)"), {'name':'dbo.'+name}).scalar_one()


def body_hash(c, body):
    return c.execute(text("SELECT CONVERT(varchar(64),HASHBYTES('SHA2_256',CAST(:body AS nvarchar(max))),2)"), {'body':body}).scalar_one()


def definition_matches(c, name, body):
    actual = c.execute(text('SELECT OBJECT_DEFINITION(OBJECT_ID(:name))'),{'name':'dbo.'+name}).scalar_one()
    def normalize(value):
        # SQL Server canonicalizes CREATE OR ALTER to CREATE in persisted metadata;
        # sqlcmd also preserves CRLF. All other characters must match exactly.
        return re.sub(r'^CREATE\s+(?:OR\s+ALTER\s+)?(PROCEDURE|VIEW) ',r'CREATE \1 ',value.replace('\r\n','\n'),count=1)
    return normalize(actual) == normalize(body)


def view_rows(c, name):
    rows = c.execute(text(f'SELECT * FROM dbo.{name} ORDER BY order_id' + (',order_fee_detail_id' if name == 'v_BOrderFeeSegments' else ''))).all()
    # This existing view computes SYSDATETIME() for each query; it is not a
    # persisted order timestamp. Compare every business field, excluding only it.
    return [dict((k,v) for k,v in row._mapping.items() if k != 'eligibility_checked_at') for row in rows]


def snapshot(connection):
    # All pre-existing rows, including monetary/time fields, must survive unchanged.
    return {table: hashlib.sha256(repr(sorted(map(tuple, connection.execute(text(f'SELECT * FROM dbo.{table}')).all()), key=repr)).encode()).hexdigest()
            for table in PROTECTED}


def fixture(session, *, start=datetime(2026, 12, 1, 22, 50), duration=20,
            cut=10, free=15, minimum='10', energy='10.000', gap=False, overlap=False):
    token = uuid4().hex[:15]
    args = dict(operator='O'+token, station='S'+token, pile='P'+token, gun='G'+token)
    actor = session.execute(text("SELECT account_id FROM dbo.SysAccount WHERE username='demo_admin_r01'")).scalar_one()
    session.execute(text("INSERT dbo.Operator(operator_id,operator_name) VALUES(:operator,N'分段计费回滚验收运营商')"), args)
    session.execute(text("""INSERT dbo.ChargingStation(station_id,station_name,address,longitude,latitude,operator_id,
        total_spaces,business_hours,parking_fee_standard,workorder_notice_account_id)
        VALUES(:station,N'分段计费回滚验收站',N'隔离验收地址',116.4,39.9,:operator,1,N'全天',N'无',:actor)"""), {**args, 'actor': actor})
    session.execute(text("""INSERT dbo.ChargingPile(pile_id,station_id,device_model,rated_power_kw,communication_protocol,
        commissioned_date,warranty_end_date,status) VALUES(:pile,:station,N'验收设备',30,N'LOCAL','20260101','20280101','IDLE')"""), args)
    session.execute(text("""INSERT dbo.ChargingGun(gun_id,pile_id,gun_sequence,gun_type,interface_standard,max_output_power_kw,status)
        VALUES(:gun,:pile,1,'DC_FAST',N'GB/T',30,'IDLE')"""), args)
    end = start+timedelta(minutes=duration)
    boundary = start+timedelta(minutes=cut)
    # Explicit isolated fixture IDs, never a published production price allocator.
    versions = [uuid4().int % (2**61)+1, uuid4().int % (2**61)+1]
    for index, version_id in enumerate(versions):
        begin = start-timedelta(days=1) if index == 0 else boundary+timedelta(minutes=1 if gap else -1 if overlap else 0)
        until = boundary if index == 0 else None
        session.execute(text("""INSERT dbo.BillingRuleVersion(rule_version_id,station_id,effective_from,effective_to,free_minutes,minimum_amount)
            VALUES(:v,:station,:begin,:until,:free,:minimum)"""), dict(v=version_id, station=args['station'], begin=begin, until=until,
            free=free if index == 0 else 0, minimum=D(minimum) if index == 0 else D('99')))
        for period, left, right in [('谷','00:00','12:00'), ('峰','12:00','00:00')]:
            session.execute(text("""INSERT dbo.BillingRule(rule_version_id,period_type,period_start_time,period_end_time,electricity_price,service_price)
                VALUES(:v,:period,:left,:right,:e,:s)"""), dict(v=version_id, period=period,left=left,right=right,
                e=D('1') if index == 0 else D('2'),s=D('0.3') if index == 0 else D('0.4')))
    order_id = session.execute(text("""INSERT dbo.ChargingOrder(order_type,user_id,gun_id,opening_station_id,
        start_time,end_time,device_released_at,energy_kwh,status,startup_rule_version_id)
        OUTPUT INSERTED.order_id VALUES('PERSONAL','B_DEMO_USER01',:gun,:station,:start,:end,:end,:energy,'PENDING_PAYMENT',:v)"""),
        dict(**args,start=start,end=end,energy=D(energy),v=versions[0])).scalar_one()
    order = dict(order_id=order_id,gun_id=args['gun'])
    add_sample(session,order,start,D('100'),'START')
    # Raw readings deliberately do not coincide with price/free boundaries.
    if duration > 0:
        add_sample(session,order,start+(end-start)/3,D('100')+D(energy)/3,'PERIODIC')
    add_sample(session,order,end,D('100')+D(energy),'END')
    return order_id


def amounts(session, order_id):
    return session.execute(text('SELECT gross_amount,minimum_adjustment,priced_at FROM dbo.ChargingOrder WHERE order_id=:id'), {'id':order_id}).one()


def verify(installed=False, with_views=False):
    engine = create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'
        initial_hash = c.execute(text(PROCEDURE_HASH)).scalar_one()
        initial_view_hashes = {name:definition_hash(c,name) for name in VIEWS}
        previous_views = {name:view_rows(c,name) for name in VIEWS}
        before = snapshot(c)
        c.rollback()
        outer = c.begin()
        try:
            if not installed:
                assert initial_hash == BASE_HASH, 'Procedure baseline changed; do not replace automatically'
                c.exec_driver_sql(BODY)
            else:
                assert definition_matches(c,'usp_PriceChargingOrder',BODY), 'Installed definition differs from reviewed body'
            if with_views:
                for name, baseline in VIEWS.items():
                    if installed:
                        assert definition_matches(c,name,view_body(name))
                    else:
                        assert initial_view_hashes[name] == baseline, 'View baseline changed: '+name
                        c.exec_driver_sql(view_body(name))
                for name in VIEWS:
                    now = view_rows(c,name)
                    if now != previous_views[name]:
                        prior_by_id = {tuple(r[k] for k in ('order_id','order_fee_detail_id') if k in r):r for r in previous_views[name]}
                        reported = 0
                        for row in now:
                            key = tuple(row[k] for k in ('order_id','order_fee_detail_id') if k in row)
                            prior = prior_by_id.get(key, {})
                            changed = {k:(prior.get(k),v) for k,v in row.items() if prior.get(k) != v}
                            if changed and reported < 5:
                                print('BLOCK existing result difference:',name,key,changed)
                                reported += 1
                    assert now == previous_views[name], 'Existing view results changed: '+name
                print('PASS all existing rows of both views unchanged, including enterprise orders')
            with Session(bind=c,join_transaction_mode='create_savepoint') as s:
                # Cross-version and free boundary, with no physical samples at either boundary.
                oid = fixture(s)
                raw_count = s.execute(text('SELECT COUNT(*) FROM dbo.ChargingMeterSample WHERE order_id=:id'),{'id':oid}).scalar_one()
                price_completed(s,oid)
                assert amounts(s,oid).gross_amount == D('16')
                segments = s.execute(text('SELECT segment_energy_kwh,free_service_fee FROM dbo.OrderFeeDetail WHERE order_id=:id ORDER BY segment_start'),{'id':oid}).all()
                assert segments == [(D('5'),D('1.5')),(D('2.5'),D('1')),(D('2.5'),D('0'))]
                assert s.execute(text('SELECT COUNT(*) FROM dbo.ChargingMeterSample WHERE order_id=:id'),{'id':oid}).scalar_one() == raw_count
                first = amounts(s,oid)
                if with_views:
                    assert s.execute(text('SELECT MIN(CONVERT(int,rule_version_matches)) FROM dbo.v_BOrderFeeSegments WHERE order_id=:id'),{'id':oid}).scalar_one() == 1
                    result = s.execute(text('SELECT eligibility_reason FROM dbo.v_OrderSettlementSource WHERE order_id=:id'),{'id':oid}).scalar_one()
                    assert result == 'NOT_SETTLED', result
                app = create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
                accounts = dict(s.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('B_DEMO_USER01','BLK_USER_01')")).all())
                with TestClient(app) as client:
                    token,_ = app.state.token_service.create(accounts['B_DEMO_USER01'])
                    response = client.get(f'/api/orders/{oid}',headers={'Authorization':'Bearer '+token})
                    assert response.status_code == 200, response.text
                    detail = response.json()
                    assert D(detail['order']['gross_amount']) == 16 and len(detail['segments']) == 3
                    assert sum(D(row['electricity_amount'])+D(row['service_amount_after_free']) for row in detail['segments']) == 16
                    token,_ = app.state.token_service.create(accounts['BLK_USER_01'])
                    assert client.get(f'/api/orders/{oid}',headers={'Authorization':'Bearer '+token}).status_code == 404
                print('PASS actual owner detail API: 3 segments / 16 yuan; other owner denied')
                price_completed(s,oid)
                assert price_order(s,order_id=oid).is_idempotent
                assert amounts(s,oid) == first
                print('PASS cross-version/free boundary: E15 + S1 = 16; immutable raw samples; idempotent SQL/device retry')
                for kwargs, expected in [
                    (dict(start=datetime(2026,12,1,23,50)),D('16')),
                    (dict(energy='0.001',free=0,minimum='1'),D('1')),
                    (dict(energy='0.000'),D('0')),
                    (dict(duration=0,energy='0.000'),D('0')),
                ]:
                    oid = fixture(s,**kwargs)
                    price_completed(s,oid)
                    assert amounts(s,oid).gross_amount == expected, (kwargs, amounts(s,oid))
                print('PASS midnight, 0.001 kWh conserved/minimum, zero-energy, zero-duration')
                for bad in ('gap','overlap','session','mismatch','existing'):
                    oid = fixture(s,**({bad:True} if bad in ('gap','overlap') else {}))
                    if bad == 'session':
                        s.execute(text("UPDATE dbo.ChargingMeterSample SET device_session_no='OTHER' WHERE order_id=:id AND sample_type='PERIODIC'"),{'id':oid})
                    if bad == 'mismatch':
                        s.execute(text('UPDATE dbo.ChargingOrder SET energy_kwh=9 WHERE order_id=:id'),{'id':oid})
                    if bad == 'existing':
                        s.execute(text("""INSERT dbo.OrderFeeDetail(order_id,billing_rule_id,segment_start,segment_end,segment_energy_kwh)
                            SELECT o.order_id,r.billing_rule_id,o.start_time,o.end_time,10 FROM dbo.ChargingOrder o
                            JOIN dbo.BillingRule r ON r.rule_version_id=o.startup_rule_version_id
                            WHERE o.order_id=:id AND r.period_start_time='12:00'"""),{'id':oid})
                    try:
                        price_completed(s,oid)
                    except DeviceDataError:
                        pass
                    else:
                        raise AssertionError('Expected rejection: '+bad)
                    assert amounts(s,oid).priced_at is None
                print('PASS gap/overlap, foreign session, meter mismatch, conflicting existing detail all block pricing')
                for bad in ('gap','overlap'):
                    oid = fixture(s,**{bad:True})
                    for index in (0,1):
                        s.execute(text("""INSERT dbo.OrderFeeDetail(order_id,billing_rule_id,segment_start,segment_end,segment_energy_kwh)
                            SELECT o.order_id,r.billing_rule_id,DATEADD(minute,:left,o.start_time),DATEADD(minute,:right,o.start_time),5
                            FROM dbo.ChargingOrder o JOIN dbo.BillingRuleVersion v ON v.station_id=o.opening_station_id
                            JOIN dbo.BillingRule r ON r.rule_version_id=v.rule_version_id
                            WHERE o.order_id=:id AND r.period_start_time='12:00'
                              AND ((:idx=0 AND v.rule_version_id=o.startup_rule_version_id)
                                OR (:idx=1 AND v.rule_version_id<>o.startup_rule_version_id))"""),
                            {'id':oid,'left':10*index,'right':10*(index+1),'idx':index})
                    try:
                        price_order(s,order_id=oid)
                    except PricingRuleMismatch:
                        pass
                    else:
                        raise AssertionError('SQL accepted invalid version: '+bad)
                print('PASS direct SQL independently rejects version gaps/overlaps')
                oid = fixture(s,free=0,minimum='0')
                price_completed(s,oid)
                # A new unfinalized order may not use a coupon against electricity.
                s.execute(text('UPDATE dbo.ChargingOrder SET priced_at=NULL,gross_amount=0 WHERE order_id=:id'),{'id':oid})
                try:
                    price_order(s,order_id=oid,discount_amount=D('3.51'))
                except DiscountInvalid:
                    pass
                else:
                    raise AssertionError('Electricity coupon accepted')
                assert price_order(s,order_id=oid,discount_amount=D('3.50')).payable_amount == D('15')
                print('PASS SQL coupon capped at service/minimum; no electricity deduction')
                # Full asynchronous command path, confined to a newly inserted gun/order.
                source = fixture(s)
                template = s.execute(text('SELECT * FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':source}).mappings().one()
                oid = open_personal_order(s,user_id='B_DEMO_USER01',gun_id=template['gun_id'])
                s.execute(text('UPDATE dbo.ChargingOrder SET startup_rule_version_id=:version WHERE order_id=:id'),
                          {'id':oid,'version':template['startup_rule_version_id']})
                begin, end = template['start_time'], template['end_time']
                enqueue(s,oid,'START',begin-timedelta(seconds=2))
                process_order(s,oid,begin-timedelta(seconds=1))
                process_order(s,oid,begin)
                for minute in (7,17):
                    process_order(s,oid,begin+timedelta(minutes=minute))
                enqueue(s,oid,'STOP',end-timedelta(seconds=2))
                process_order(s,oid,end-timedelta(seconds=1))
                process_order(s,oid,end)
                assert amounts(s,oid).priced_at is None
                price_completed(s,oid)
                assert amounts(s,oid).gross_amount == D('16')
                assert s.execute(text("SELECT COUNT(*) FROM dbo.OrderCommand WHERE order_id=:id AND status='CONFIRMED'"),{'id':oid}).scalar_one() == 2
                assert s.execute(text('SELECT COUNT(*) FROM dbo.ChargingMeterSample WHERE order_id=:id'),{'id':oid}).scalar_one() == 5
                assert s.execute(text('SELECT COUNT(*) FROM dbo.ChargingMeterSample WHERE order_id=:id AND collected_at IN (:cut,:free)'),
                                 {'id':oid,'cut':begin+timedelta(minutes=10),'free':begin+timedelta(minutes=15)}).scalar_one() == 0
                print('PASS START/SENT/ACK -> periodic evidence -> STOP/SENT/ACK -> cross-version pricing; no fabricated boundary reports')
                s.commit()
        finally:
            outer.rollback()
        assert c.execute(text(PROCEDURE_HASH)).scalar_one() == initial_hash, 'Trial DDL rollback failed'
        assert {name:definition_hash(c,name) for name in VIEWS} == initial_view_hashes
        assert snapshot(c) == before, 'Protected pre-existing rows changed; inspect before continuing'
        print('PASS rollback verified: procedure restored, all protected rows unchanged; identity gaps may remain')
    engine.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--installed',action='store_true')
    parser.add_argument('--with-views',action='store_true',help='Requires approval for the two additional view changes')
    args = parser.parse_args()
    verify(args.installed,args.with_views)
