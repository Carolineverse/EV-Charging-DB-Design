"""Approved additive refund reconciliation scenarios; default is full rollback."""
import argparse
import json
import os
from datetime import datetime,timedelta
from decimal import Decimal as D
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.billing import price_order
from evplatform.device_service import add_sample,confirmed_meter_energy,lock_order
from evplatform.payments import record_payment,request_refund,complete_refund
from evplatform.services import log_operation
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows,assert_original_rows

BATCH='REFUND_SETTLEMENT_V1'
CASES=(
    dict(code='PARTIAL',station='RFS_ST01',name='西红门冷链园充电站',version=82612021001,electricity='1.00',service='0.40',minimum='0',discount='0',paid='14.00',refund='2.00',income='13.20',assessment='1.60',expected='11.60',
         basis='验收核对单RFS-PARTIAL-01：本次退还服务费2.00元，原服务费分成运营商80%、平台20%，双方核定运营商承担2.00×80%＝1.60元，平台承担0.40元。'),
    dict(code='COUPON',station='RFS_ST02',name='马驹桥配送中心充电站',version=82612021002,electricity='0.20',service='0.10',minimum='5',discount='3',paid='2.00',refund='2.00',income='4.40',assessment='4.40',expected='0.00',
         basis='验收核对单RFS-COUPON-01：电费2.00＋服务费1.00＋最低补差2.00－平台优惠3.00＝实付2.00元；原平台费(1.00＋2.00)×20%＝0.60，运营商收益4.40。约定本次整单撤销且平台补贴同时撤销，原运营商收益全部冲回4.40元。')
)


def run(apply=False):
    os.environ.update(EV_SETTLEMENT_GENERATION_ENABLED='1',EV_SETTLEMENT_REFUNDS_ENABLED='1')
    engine=create_engine_from_env()
    with engine.connect() as c:
        tx=c.begin()
        try:
            assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
            assert c.execute(text("DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=:batch,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=0; SELECT @r"),{'batch':BATCH}).scalar_one()>=0
            prior=c.execute(text("SELECT after_data FROM dbo.OperationLog WHERE object_type='AcceptanceFixture' AND object_id=:batch AND action_code='CREATE'"),{'batch':BATCH}).scalar_one_or_none()
            if prior:
                print('ALREADY EXISTS: preserved all user progress; no duplicate data or reset')
                print('REPORT '+prior);return
            before=original_rows(c)
            accounts=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03')")).all())
            assert not c.execute(text("SELECT operator_id FROM dbo.Operator WHERE operator_id='RFS_OP01'")).first(),'Untracked fixture ID collision'
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            records=[]
            with TestClient(app,raise_server_exceptions=False) as client:
                admin={'Authorization':'Bearer '+app.state.token_service.create(accounts['demo_admin_r01'])[0]}
                service={'Authorization':'Bearer '+app.state.token_service.create(accounts['demo_settlement_r03'])[0]}
                def call(method,url,who,**kw):
                    r=client.request(method,url,headers=who,**kw);assert r.status_code==200,r.text
                    return r.json()
                c.execute(text("INSERT dbo.Operator(operator_id,operator_name) VALUES('RFS_OP01',N'青禾能源城南配送片区（验收）')"))
                for i,case in enumerate(CASES,1):
                    with Session(bind=c,join_transaction_mode='create_savepoint') as s:
                        assert not s.execute(text('SELECT rule_version_id FROM dbo.BillingRuleVersion WHERE rule_version_id=:v'),{'v':case['version']}).first(),'Fixture version ID collision'
                        start=datetime(2026,11,12,10);end=start+timedelta(minutes=20)
                        args={**case,'pile':f'RFS_P0{i}','gun':f'RFS_G0{i}','actor':accounts['demo_admin_r01'],'start':start,'end':end}
                        s.execute(text('''INSERT dbo.ChargingStation(station_id,station_name,address,longitude,latitude,operator_id,total_spaces,
                            business_hours,parking_fee_standard,workorder_notice_account_id)
                            VALUES(:station,:name,N'虚构验收场站，仅用于退款结算核对',116.4,39.9,'RFS_OP01',1,N'全天',N'免费',:actor)'''),args)
                        s.execute(text('''INSERT dbo.ChargingPile(pile_id,station_id,device_model,rated_power_kw,communication_protocol,commissioned_date,warranty_end_date,status)
                            VALUES(:pile,:station,N'30kW直流一体机',30,'LOCAL','20260101','20280101','IDLE')'''),args)
                        s.execute(text('''INSERT dbo.ChargingGun(gun_id,pile_id,gun_sequence,gun_type,interface_standard,max_output_power_kw,status)
                            VALUES(:gun,:pile,1,'DC_FAST',N'GB/T',30,'IDLE')'''),args)
                        s.execute(text('''INSERT dbo.BillingRuleVersion(rule_version_id,station_id,free_minutes,minimum_amount,effective_from)
                            VALUES(:version,:station,0,:minimum,'20261101')'''),args)
                        for left,right in [('00:00','12:00'),('12:00','00:00')]:
                            s.execute(text('''INSERT dbo.BillingRule(rule_version_id,period_type,period_start_time,period_end_time,electricity_price,service_price)
                                VALUES(:version,N'平',:left,:right,:electricity,:service)'''),{**args,'left':left,'right':right})
                        oid=s.execute(text('''INSERT dbo.ChargingOrder(order_type,user_id,gun_id,opening_station_id,start_time,end_time,device_released_at,energy_kwh,status,startup_rule_version_id)
                            OUTPUT inserted.order_id VALUES('PERSONAL','B_DEMO_USER01',:gun,:station,:start,:end,:end,10,'PENDING_PAYMENT',:version)'''),args).scalar_one()
                        order={'order_id':oid,'gun_id':args['gun']}
                        for minute,value,kind in [(0,'1000','START'),(10,'1005','PERIODIC'),(20,'1010','END')]:
                            add_sample(s,order,start+timedelta(minutes=minute),D(value),kind)
                        raw=s.execute(text('SELECT * FROM dbo.ChargingMeterSample WHERE order_id=:id ORDER BY collected_at'),{'id':oid}).mappings().all()
                        assert confirmed_meter_energy(lock_order(s,oid),raw)==D('10')
                        s.execute(text('''INSERT dbo.OrderFeeDetail(order_id,billing_rule_id,segment_start,segment_end,segment_energy_kwh,free_service_fee)
                            SELECT :oid,billing_rule_id,:start,:end,10,0 FROM dbo.BillingRule
                            WHERE rule_version_id=:version AND period_start_time='00:00' '''),{**args,'oid':oid})
                        priced=price_order(s,order_id=oid,discount_amount=D(case['discount']))
                        assert priced.payable_amount==D(case['paid'])
                        payment=record_payment(s,order_id=oid,pay_channel='OTHER',transaction_no=BATCH+'_'+case['code'],pay_amount=priced.payable_amount)
                        s.execute(text("INSERT dbo.OperatorSettlementRate(station_id,platform_rate,effective_from,status) VALUES(:station,.2,'20261101','ACTIVE')"),args)
                        now=s.execute(text('SELECT SYSDATETIME()')).scalar_one();s.commit()
                    query={'station_id':case['station'],'period_month':'202611'}
                    call('POST','/api/admin/settlement-assignments',admin,json={**query,'account_id':accounts['demo_settlement_r03'],'start':(now-timedelta(minutes=1)).isoformat()})
                    preview=call('GET','/api/settlement-generation/preview',service,params=query)
                    generated=call('POST','/api/settlement-generation/generate',service,json={**query,'preview_hash':preview['preview_hash'],'request_id':str(uuid4())})
                    sid=int(generated['settlement_id'])
                    with Session(bind=c,join_transaction_mode='create_savepoint') as s:
                        s.begin();refund=request_refund(s,payment_id=payment.payment_id,refund_no=BATCH+'_'+case['code'],refund_amount=D(case['refund']),reason='独立验收核对单：'+case['code'])
                        complete_refund(s,refund_id=refund.refund_id,final_status='SUCCESS');s.commit()
                    info=call('GET',f'/api/settlement-refunds/{refund.refund_id}',service)
                    assert info['can_register'] and info['income']==case['income'] and not info['history']
                    assert D(info['registration_limit'])>=D(case['assessment']) and info['summary']['payable_amount']==case['income']
                    records.append({**case,'settlement_id':sid,'order_id':oid,'refund_id':refund.refund_id,'payment_id':payment.payment_id})
                report={'batch':BATCH,'notice':'虚构验收凭据及OTHER内部支付退款事实，不涉及外部通道或钱包资金','cases':records}
                with Session(bind=c,join_transaction_mode='create_savepoint') as s:
                    log_operation(s,'D','AcceptanceFixture',BATCH,'CREATE',actor_account_id=accounts['demo_admin_r01'],after_data=json.dumps(report,ensure_ascii=False));s.commit()
                additions=assert_original_rows(c,before,allowed_extra=('RefundRecord',))
                assert additions.get('RefundRecord')==2 and additions.get('SettlementStatement')==2 and additions.get('ChargingOrder')==2
                assert not additions.get('ReconciliationDifference'), 'Assessments must be left for the user'
                assert additions.get('BillingRuleVersion')==2
            if apply:
                tx.commit()
                with engine.connect() as independent:
                    stored=independent.execute(text("SELECT after_data FROM dbo.OperationLog WHERE object_type='AcceptanceFixture' AND object_id=:batch AND action_code='CREATE'"),{'batch':BATCH}).scalar_one()
                    assert json.loads(stored)==report
                    assert_original_rows(independent,before,allowed_extra=('RefundRecord',))
                print('COMMITTED; verified independent connection; all original rows unchanged')
            else:
                tx.rollback();assert assert_original_rows(c,before)=={}
                print('DRY RUN PASSED; all additions rolled back; original rows unchanged')
            print('ADDITIONS '+json.dumps(additions,ensure_ascii=False));print('REPORT '+json.dumps(report,ensure_ascii=False))
        finally:
            if tx.is_active:tx.rollback()
    engine.dispose()

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--apply',action='store_true');run(p.parse_args().apply)
