"""Standalone September acceptance scenario. Default rollback, --apply requires approval.

Adds only unbilled priced orders, a missing quota and an explicit month assignment.
Does not generate a bill, confirm money or settle any order.
"""
import argparse
import json
import os
from datetime import date, timedelta
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.services import log_operation
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows, assert_original_rows
from verify_enterprise_receivable_flow import make_orders

BATCH = 'ENTERPRISE_RECEIVABLE_20261202_SEPT'


def run(apply=False, browser=False):
    assert not (apply and browser), 'Browser acceptance is rollback only'
    os.environ['EV_ENTERPRISE_BILL_ASSIGNMENTS_ENABLED']='1'
    os.environ['EV_ENTERPRISE_MONTHLY_GENERATION_ENABLED']='1'
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        previous=c.execute(text("SELECT after_data FROM dbo.OperationLog WHERE action_code='WEB_ENT_RECEIVABLE_FIXTURE' AND object_id=:id"),{'id':BATCH}).scalar_one_or_none()
        if previous:
            print('Existing scenario; no changes:',previous)
            return
        before=original_rows(c)
        accounts=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03')")).all())
        enterprise='B_DEMO_ENT01';month='202609'
        assert not c.execute(text("SELECT 1 FROM dbo.EnterpriseSettlement WHERE enterprise_id=:e AND billing_period_start='20260901' UNION ALL SELECT 1 FROM dbo.ServiceCaseAssignment WHERE case_type='ENTERPRISE_BILL' AND case_id=:case"),{'e':enterprise,'case':enterprise+'|'+month}).first(),'September bill or assignment exists; refusing overwrite'
        assert not c.execute(text("SELECT 1 FROM dbo.ChargingOrder o JOIN dbo.EnterpriseCardBinding b ON b.binding_id=o.binding_id JOIN dbo.EnterpriseCard card ON card.enterprise_card_id=b.enterprise_card_id WHERE card.enterprise_id=:e AND (o.end_time>='20260901' AND o.end_time<'20261001' OR o.end_time IS NULL AND o.start_time>='20260901' AND o.start_time<'20261001')"),{'e':enterprise}).first(),'September already contains orders; refusing to mix scenarios'
        source=c.execute(text("SELECT o.order_id,b.fleet_member_id FROM dbo.ChargingOrder o JOIN dbo.EnterpriseCardBinding b ON b.binding_id=o.binding_id JOIN dbo.EnterpriseCard card ON card.enterprise_card_id=b.enterprise_card_id WHERE o.order_id=4 AND card.enterprise_id=:e"),{'e':enterprise}).mappings().one()
        now=c.execute(text('SELECT SYSDATETIME()')).scalar_one()
        c.rollback();tx=c.begin()
        try:
            ids=make_orders(c,source,month)
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            if browser:
                # Browser boot requests run concurrently; a rollback fixture owns
                # one connection, so serialize its HTTP requests (not the real API).
                import asyncio
                class SerializedFixture:
                    def __init__(self,app):self.app=app;self.mutex=asyncio.Lock()
                    async def __call__(self,scope,receive,send):
                        if scope['type']=='http':
                            async with self.mutex:await self.app(scope,receive,send)
                        else:await self.app(scope,receive,send)
                app.add_middleware(SerializedFixture)
            with TestClient(app) as client:
                def h(name):return {'Authorization':'Bearer '+app.state.token_service.create(accounts[name])[0]}
                r=client.post('/api/admin/enterprise-bill-assignments',headers=h('demo_admin_r01'),json={'enterprise_id':enterprise,'period_month':month,
                    'account_id':str(accounts['demo_settlement_r03']),'start':(now-timedelta(minutes=1)).isoformat(),'end':None,'request_id':str(uuid4())})
                assert r.status_code==200,r.text
                check=client.get('/api/service/enterprise-monthly-preview/generation-check',headers=h('demo_settlement_r03'),params={'enterprise_id':enterprise,'period_month':month})
                assert check.status_code==200,check.text
                assert check.json()['can_generate'] and check.json()['total_amount']=='11.00',check.text
            if browser:
                # A real local HTTP server sharing this rollback-owned transaction.
                # It never commits the outer transaction. The regular 8015 API is untouched.
                import threading
                from pathlib import Path
                from time import sleep
                import uvicorn
                stop_file=Path(__file__).resolve().parents[1]/'.local'/'enterprise-generation-browser.stop'
                stop_file.unlink(missing_ok=True)
                server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=8016,log_level='warning'))
                def stop_when_requested():
                    while not stop_file.exists() and not server.should_exit:sleep(.25)
                    server.should_exit=True
                threading.Thread(target=stop_when_requested,daemon=True).start()
                print('ROLLBACK browser API ready on 127.0.0.1:8016',flush=True)
                server.run()
            result={'batch':BATCH,'enterprise_id':enterprise,'period_month':month,'order_ids':list(map(str,ids)),
                    'case_assignment_id':r.json()['case_assignment_id'],'bill_amount':'11.00','expected_receipts':['4.00','7.00'],
                    'evidence':'构造的业务验收情景，不代表真实计量或银行到账；未预先生成账单或登记收款'}
            with Session(bind=c,join_transaction_mode='create_savepoint') as session:
                log_operation(session,'A2','ACCEPTANCE',BATCH,'WEB_ENT_RECEIVABLE_FIXTURE',actor_account_id=accounts['demo_admin_r01'],after_data=json.dumps(result,ensure_ascii=False))
                session.commit()
            allowed={'EnterpriseQuota','ChargingOrder','OrderFeeDetail','ServiceCaseAssignment','OperationLog'}
            if browser:allowed|={'EnterpriseSettlement','EnterpriseSettlementDetail','EnterprisePaymentSubmission','EnterprisePaymentReview'}
            # Browser logins temporarily update the real account's last-login
            # fields inside this same outer transaction. Check all original rows
            # after rollback; never persist those incidental login changes.
            additions={} if browser else assert_original_rows(c,before,allowed_extra=allowed)
            assert set(additions)<=allowed
            if apply:tx.commit()
            else:tx.rollback()
            print(('APPLIED ' if apply else 'ROLLED BACK ')+json.dumps(result,ensure_ascii=False))
            print('New rows:',additions)
            if not apply:assert assert_original_rows(c,before)=={}
        finally:
            if tx.is_active:tx.rollback()
    engine.dispose()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');parser.add_argument('--browser',action='store_true');args=parser.parse_args()
    run(args.apply,args.browser)
