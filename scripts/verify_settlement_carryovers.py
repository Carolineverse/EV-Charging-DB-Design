"""Cross-period refund recovery: full acceptance, all writes roll back."""
import os
import re
from datetime import datetime,timedelta
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.billing import price_order
from evplatform.device_service import add_sample,price_completed
from evplatform.payments import record_payment,request_refund,complete_refund
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows,assert_original_rows
from verify_v4_pricing import fixture


def build_scenario(c,client,app,accounts):
    """Fresh station: locked Aug13.20, Sep1.32, Nov6.60, post-lock refund2."""
    admin={'Authorization':'Bearer '+app.state.token_service.create(accounts['demo_admin_r01'])[0]}
    service={'Authorization':'Bearer '+app.state.token_service.create(accounts['demo_settlement_r03'])[0]}
    def call(method,url,headers,**kw):
        r=client.request(method,url,headers=headers,**kw);assert r.status_code==200,r.text;return r.json()
    with Session(bind=c,join_transaction_mode='create_savepoint') as s:
        oid=fixture(s,start=datetime(2026,8,10,10),free=0,minimum='0')
        base=s.execute(text('SELECT opening_station_id,gun_id FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':oid}).mappings().one()
        s.execute(text('''UPDATE r SET electricity_price=1,service_price=.4 FROM dbo.BillingRule r
            JOIN dbo.BillingRuleVersion v ON v.rule_version_id=r.rule_version_id WHERE v.station_id=:station'''),{'station':base['opening_station_id']})
        s.execute(text('UPDATE dbo.BillingRuleVersion SET minimum_amount=0,free_minutes=0 WHERE station_id=:station'),{'station':base['opening_station_id']})
        s.execute(text("INSERT dbo.OperatorSettlementRate(station_id,platform_rate,effective_from,status) VALUES(:station,.2,'20260101','ACTIVE')"),{'station':base['opening_station_id']})
        ids={'202608':oid}
        for month,energy,duration in [('202609','1',2),('202611','5',10)]:
            start=datetime.strptime(month+'10 10:00','%Y%m%d %H:%M');end=start+timedelta(minutes=duration)
            version=s.execute(text('''SELECT rule_version_id FROM dbo.BillingRuleVersion WHERE station_id=:station
                AND effective_from<=:start AND (effective_to IS NULL OR effective_to>=:end)'''),{'station':base['opening_station_id'],'start':start,'end':end}).scalar_one()
            new=s.execute(text('''INSERT dbo.ChargingOrder(order_type,user_id,gun_id,opening_station_id,start_time,end_time,device_released_at,energy_kwh,status,startup_rule_version_id)
                OUTPUT inserted.order_id VALUES('PERSONAL','B_DEMO_USER01',:gun,:station,:start,:end,:end,:energy,'PENDING_PAYMENT',:version)'''),
                {'gun':base['gun_id'],'station':base['opening_station_id'],'start':start,'end':end,'energy':D(energy),'version':version}).scalar_one()
            for at,reading,kind in [(start,D('100'),'START'),(start+(end-start)/2,D('100')+D(energy)/2,'PERIODIC'),(end,D('100')+D(energy),'END')]:
                add_sample(s,{'order_id':new,'gun_id':base['gun_id']},at,reading,kind)
            ids[month]=new
        payments={}
        for month,order in ids.items():
            price_completed(s,order);priced=price_order(s,order_id=order)
            payments[month]=record_payment(s,order_id=order,pay_channel='OTHER',transaction_no='CARRY-TEST-'+uuid4().hex,pay_amount=priced.payable_amount).payment_id
        now=s.execute(text('SELECT SYSDATETIME()')).scalar_one();s.commit()
    bills={}
    for month in ids:
        query={'station_id':base['opening_station_id'],'period_month':month}
        call('POST','/api/admin/settlement-assignments',admin,json={**query,'account_id':accounts['demo_settlement_r03'],'start':(now-timedelta(minutes=1)).isoformat()})
        preview=call('GET','/api/settlement-generation/preview',service,params=query)
        bills[month]=int(call('POST','/api/settlement-generation/generate',service,json={**query,'preview_hash':preview['preview_hash'],'request_id':str(uuid4())})['settlement_id'])
    origin=bills['202608'];p=call('GET',f'/api/settlements/{origin}/confirmation',admin)
    call('POST',f'/api/settlements/{origin}/confirmation',admin,json={'evidence':'独立跨期验收原账单核定','review_hash':p['review_hash'],'request_id':str(uuid4())})
    with Session(bind=c,join_transaction_mode='create_savepoint') as s:
        s.begin();refund=request_refund(s,payment_id=payments['202608'],refund_no='CARRY-TEST-'+uuid4().hex,refund_amount=D('2'),reason='独立跨期验收：退还服务费2元，核定运营商承担80%即1.60元')
        complete_refund(s,refund_id=refund.refund_id,final_status='SUCCESS');s.commit()
    return {'refund_id':refund.refund_id,'order_id':oid,'station_id':base['opening_station_id'],'bills':bills,'orders':ids,'payments':payments}


def run():
    os.environ.update(EV_SETTLEMENT_GENERATION_ENABLED='1',EV_SETTLEMENT_CONFIRMATION_ENABLED='1',EV_SETTLEMENT_REFUNDS_ENABLED='1',EV_SETTLEMENT_CARRYOVERS_ENABLED='1')
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        root=Path(__file__).resolve().parents[1]
        for name,path in [('usp_RegisterCarryover','d_register_carryover.sql'),('usp_ApproveCarryover','d_flows.sql'),('usp_ApplyCarryover','d_flows.sql')]:
            sql=(root/'04_SQL脚本与数据库实施/sql/routines'/path).read_text(encoding='utf-8')
            expected='CREATE PROCEDURE dbo.'+name+sql.split('CREATE PROCEDURE dbo.'+name,1)[1].split('\nGO',1)[0]
            actual=c.execute(text('SELECT OBJECT_DEFINITION(OBJECT_ID(:name))'),{'name':'dbo.'+name}).scalar_one()
            def normalize(v):
                v=v.replace('\r\n','\n');v=v[v.index('CREATE PROCEDURE'):]
                return ''.join(re.sub(r'--[^\n]*','',v).split())
            assert normalize(actual)==normalize(expected),'Inspect installed difference: '+name
        before=original_rows(c)
        accounts=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03','demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01')")).all())
        c.rollback();tx=c.begin()
        try:
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            with TestClient(app,raise_server_exceptions=False) as client:
                def h(name):return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
                admin,service=h('demo_admin_r01'),h('demo_settlement_r03')
                def call(method,url,who,**kw):
                    r=client.request(method,url,headers=who,**kw);assert r.status_code==200,f'{url}: {r.status_code} {r.text}';return r.json()
                def ctx(rid,who=None):return call('GET',f'/api/settlement-carryovers/refunds/{rid}',who or service)
                def balances(bills):return {month:c.execute(text('SELECT payable_amount FROM dbo.v_SettlementLedger WHERE settlement_id=:id'),{'id':sid}).scalar_one() for month,sid in bills.items()}
                def proposal(rid,target,amount='1.60'):return {'amount':amount,'evidence':'验收核定单：退服务费2元，运营商承担80%即1.60元','target_settlement_id':target,'context_hash':ctx(rid)['context_hash'],'request_id':str(uuid4())}
                def decision(rid,result='APPROVED'):return {'decision':result,'evidence':'运营商确认单及原费用核对','opinion':'核定承担额有据，按结论办理','context_hash':ctx(rid,admin)['context_hash']}
                def application(rid,target):return {'target_settlement_id':target,'context_hash':ctx(rid)['context_hash'],'request_id':str(uuid4())}
                a=build_scenario(c,client,app,accounts);rid=a['refund_id'];bills=a['bills'];initial=balances(bills)
                assert initial=={'202608':D('13.20'),'202609':D('1.32'),'202611':D('6.60')}
                assert ctx(rid)['can_register'] and ctx(rid)['context_hash']==ctx(rid)['context_hash']
                url=f'/api/settlement-carryovers/refunds/{rid}';body=proposal(rid,bills['202609'])
                assert client.get(url).status_code==401
                for name in ('demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01'):
                    assert client.get(url,headers=h(name)).status_code==403
                    assert client.post(url,headers=h(name),json=body).status_code==403
                assert client.post(url,headers=admin,json=body).status_code==403
                for change in ({'amount':'0'},{'amount':'1.001'},{'evidence':' '}):assert client.post(url,headers=service,json={**body,**change}).status_code==422
                assert client.post(url,headers=service,json={**body,'target_settlement_id':bills['202608']}).status_code==404
                assert client.post(url,headers=service,json={**body,'amount':'13.21'}).status_code==409
                assert client.post(url,headers=service,json={**body,'context_hash':'0'*64}).status_code==409
                with patch('evplatform.web.settlement_carryover_routes.log_operation',side_effect=RuntimeError('register audit failure')):
                    assert client.post(url,headers=service,json=body).status_code==500
                assert ctx(rid)['record'] is None
                cid=call('POST',url,service,json=body)['carryover_id']
                assert call('POST',url,service,json=body)['is_idempotent']
                assert client.post(url,headers=service,json={**body,'request_id':str(uuid4())}).status_code==409
                assert balances(bills)==initial
                durl=f'/api/settlement-carryovers/{cid}/decision';approve=decision(rid)
                with patch('evplatform.web.settlement_carryover_routes.log_operation',side_effect=RuntimeError('approval audit failure')):
                    assert client.post(durl,headers=admin,json=approve).status_code==500
                assert ctx(rid)['record']['status']=='PENDING'
                call('POST',durl,admin,json=approve);assert call('POST',durl,admin,json=approve)['is_idempotent']
                assert balances(bills)==initial and ctx(rid)['can_apply']
                aurl=f'/api/settlement-carryovers/{cid}/apply';small=application(rid,bills['202609'])
                r=client.post(aurl,headers=service,json=small);assert r.status_code==409 and '不足' in r.text,r.text
                assert ctx(rid)['record']['status']=='APPROVED' and balances(bills)==initial
                large=application(rid,bills['202611'])
                with patch('evplatform.web.settlement_carryover_routes.log_operation',side_effect=RuntimeError('apply audit failure')):
                    assert client.post(aurl,headers=service,json=large).status_code==500
                assert ctx(rid)['record']['target_period_month']=='202609' and ctx(rid)['record']['status']=='APPROVED' and balances(bills)==initial
                call('POST',aurl,service,json=large);assert call('POST',aurl,service,json=large)['is_idempotent']
                assert balances(bills)=={**initial,'202611':D('5.00')}
                info=ctx(rid);assert info['record']['status']=='APPLIED' and info['record']['target_period_month']=='202611'
                assert len([e for e in info['history'] if e['action_code']=='WEB_CARRY_DECIDE'])==1,'Changing execution month wrongly required another approval'
                assert c.execute(text('SELECT adjustment_amount FROM dbo.SettlementStatement WHERE settlement_id=:id'),{'id':bills['202611']}).scalar_one()==0
                assert client.post(aurl,headers=service,json={**large,'request_id':str(uuid4())}).status_code==409
                rev={'amount':'1.20','evidence':'新核定','reason':'更正承担依据','context_hash':info['context_hash'],'request_id':str(uuid4())}
                assert client.post(f'/api/settlement-carryovers/{cid}/revise',headers=service,json=rev).status_code==409
                print('PASS register/approve do not deduct, insufficient remains approved, another month applies without reapproval, exact once, plan/apply/audit atomically rollback and original bill unchanged')

                b=build_scenario(c,client,app,accounts);rid2=b['refund_id'];url2=f'/api/settlement-carryovers/refunds/{rid2}'
                cid2=call('POST',url2,service,json=proposal(rid2,b['bills']['202609']))['carryover_id']
                durl2=f'/api/settlement-carryovers/{cid2}/decision';old=decision(rid2)
                call('POST',durl2,admin,json=decision(rid2,'REJECTED'))
                old_history=ctx(rid2)['history']
                rev={'amount':'1.80','evidence':'补充核定单：双方确认承担90%×2=1.80元','reason':'补充双方承担约定','context_hash':ctx(rid2)['context_hash'],'request_id':str(uuid4())}
                rurl=f'/api/settlement-carryovers/{cid2}/revise'
                with patch('evplatform.web.settlement_carryover_routes.log_operation',side_effect=RuntimeError('revision audit failure')):
                    assert client.post(rurl,headers=service,json=rev).status_code==500
                assert ctx(rid2)['record']['status']=='REJECTED'
                call('POST',rurl,service,json=rev);assert call('POST',rurl,service,json=rev)['is_idempotent']
                assert ctx(rid2)['record']['status']=='PENDING' and ctx(rid2)['history'][:len(old_history)]==old_history
                assert client.post(durl2,headers=admin,json=old).status_code==409
                call('POST',durl2,admin,json=decision(rid2))
                rev2={**rev,'amount':'1.20','evidence':'双方新确认承担60%×2=1.20元','reason':'按最终确认修正','context_hash':ctx(rid2)['context_hash'],'request_id':str(uuid4())}
                call('POST',rurl,service,json=rev2)
                assert ctx(rid2)['record']['approved_by'] is None and not ctx(rid2)['can_apply']
                assert client.post(f'/api/settlement-carryovers/{cid2}/apply',headers=service,json=application(rid2,b['bills']['202611'])).status_code==409
                call('POST',durl2,admin,json=decision(rid2));assert ctx(rid2)['can_apply']
                c.execute(text('UPDATE dbo.RefundRecord SET reason=N\'核定来源发生变化\' WHERE refund_id=:id'),{'id':rid2})
                assert not ctx(rid2)['approval_current'] and not ctx(rid2)['can_apply']
                print('PASS rejection/revision history retained, amount/evidence changes require new approval, stale reviewer and changed approved basis rejected')

                other=next(int(v['account_id']) for v in call('GET','/api/admin/settlement-assignments/options',admin)['staff'] if int(v['account_id'])!=accounts['demo_settlement_r03'])
                other_h={'Authorization':'Bearer '+app.state.token_service.create(other)[0]}
                cse=build_scenario(c,client,app,accounts);rid3=cse['refund_id'];detailurl=f'/api/settlement-carryovers/refunds/{rid3}'
                assert client.get(detailurl,headers=other_h).status_code==404
                c.execute(text("INSERT dbo.SettlementReviewCase(order_id,period_month,reason_code,refund_id,assigned_account_id,status) VALUES(:oid,'202608','POST_LOCK_REFUND',:rid,:actor,'PENDING')"),{'oid':cse['order_id'],'rid':rid3,'actor':other})
                assert not ctx(rid3,other_h)['can_register']
                c.execute(text('UPDATE dbo.SettlementStatement SET assigned_account_id=:actor WHERE settlement_id=:id'),{'actor':other,'id':cse['bills']['202611']})
                oth=ctx(rid3,other_h);assert oth['can_register']
                cid3=call('POST',detailurl,other_h,json={'amount':'1.60','evidence':'该笔获派退款核对单','target_settlement_id':cse['bills']['202611'],'context_hash':oth['context_hash'],'request_id':str(uuid4())})['carryover_id']
                call('POST',f'/api/settlement-carryovers/{cid3}/decision',admin,json=decision(rid3))
                assert client.post(f'/api/settlement-carryovers/{cid3}/apply',headers=service,json=application(rid3,cse['bills']['202611'])).status_code==404
                call('POST',f'/api/settlement-carryovers/{cid3}/apply',other_h,json={'target_settlement_id':cse['bills']['202611'],'context_hash':ctx(rid3,other_h)['context_hash'],'request_id':str(uuid4())})
                with patch.dict(os.environ,{'EV_SETTLEMENT_CARRYOVERS_ENABLED':'0'}):
                    assert client.post(url2,headers=service,json=proposal(rid2,b['bills']['202611'])).status_code==503
                    assert not ctx(rid2)['can_apply']
                for value in ('NEW','PENDING','APPROVED','APPLIED','REJECTED','ALL'):assert call('GET','/api/settlement-carryovers',admin,params={'state':value})['total']>=0
                assert client.get('/api/settlement-carryovers',headers=admin,params={'state':'bad'}).status_code==422
                assert call('GET',f'/api/v1/settlement-carryovers/refunds/{rid3}',other_h)['record']['status']=='APPLIED'
                print('PASS source bill or exact refund-case scope, target assignee restriction, other roles denied, gate and v1 routes')
        finally:
            if tx.is_active:tx.rollback()
        assert assert_original_rows(c,before)=={},'Rollback incomplete or existing records changed'
        print('PASS all new scenarios and every operation rolled back; original rows in all tables unchanged')
    engine.dispose()

if __name__=='__main__':run()
