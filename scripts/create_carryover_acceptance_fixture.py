"""Approved additive cross-period test case. Default rolls back, --apply commits."""
import argparse,json,os
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from evplatform.services import log_operation
from create_difference_acceptance_fixture import original_rows,assert_original_rows
from verify_settlement_carryovers import build_scenario
BATCH='CARRYOVER_ACCEPTANCE_V1'
def run(apply=False):
 os.environ.update(EV_SETTLEMENT_GENERATION_ENABLED='1',EV_SETTLEMENT_CONFIRMATION_ENABLED='1',EV_SETTLEMENT_CARRYOVERS_ENABLED='1')
 engine=create_engine_from_env()
 with engine.connect() as c:
  tx=c.begin()
  try:
   assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
   assert c.execute(text("DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=:batch,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=0; SELECT @r"),{'batch':BATCH}).scalar_one()>=0
   prior=c.execute(text("SELECT after_data FROM dbo.OperationLog WHERE object_type='AcceptanceFixture' AND object_id=:batch AND action_code='CREATE'"),{'batch':BATCH}).scalar_one_or_none()
   if prior:print('ALREADY EXISTS: user progress preserved');print('REPORT '+prior);return
   before=original_rows(c)
   accounts=dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03')")).all())
   app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
   with TestClient(app,raise_server_exceptions=False) as client:
    report=build_scenario(c,client,app,accounts)
    c.execute(text("UPDATE dbo.ChargingStation SET station_name=N'丰台南苑配送园充电站',address=N'虚构验收场站，跨期扣回流程专用' WHERE station_id=:id"),{'id':report['station_id']})
    c.execute(text("UPDATE o SET operator_name=N'青禾能源南城运营中心（验收）' FROM dbo.Operator o JOIN dbo.ChargingStation s ON s.operator_id=o.operator_id WHERE s.station_id=:id"),{'id':report['station_id']})
    headers={'Authorization':'Bearer '+app.state.token_service.create(accounts['demo_settlement_r03'])[0]}
    result=client.get(f"/api/settlement-carryovers/refunds/{report['refund_id']}",headers=headers)
    assert result.status_code==200,result.text
    info=result.json();assert info['can_register'] and info['record'] is None
    assert {t['period_month']:t['payable_amount'] for t in info['targets']}=={'202609':'1.32','202611':'6.60'}
    report.update(batch=BATCH,station_name='丰台南苑配送园充电站',amount='1.60',expected_target='5.00',
      evidence='验收核对单CARRY-01：原订单服务费4.00元，本次退还其中2.00元；原约定运营商分成80%，双方确认承担2.00×80%＝1.60元。',
      notice='虚构验收凭据及OTHER内部支付退款事实，不涉及钱包或外部渠道')
    with Session(bind=c,join_transaction_mode='create_savepoint') as s:
     log_operation(s,'D','AcceptanceFixture',BATCH,'CREATE',actor_account_id=accounts['demo_admin_r01'],after_data=json.dumps(report,ensure_ascii=False));s.commit()
    added=assert_original_rows(c,before,allowed_extra=('RefundRecord',))
    assert added.get('ChargingOrder')==3 and added.get('SettlementStatement')==3 and added.get('RefundRecord')==1
    assert not added.get('SettlementCarryoverAdjustment'),'Leave registration and approval to user'
   if apply:
    tx.commit()
    with engine.connect() as independent:
     stored=independent.execute(text("SELECT after_data FROM dbo.OperationLog WHERE object_type='AcceptanceFixture' AND object_id=:batch AND action_code='CREATE'"),{'batch':BATCH}).scalar_one()
     assert json.loads(stored)==report;assert_original_rows(independent,before,allowed_extra=('RefundRecord',))
    print('COMMITTED and independently verified; all original rows unchanged')
   else:tx.rollback();assert assert_original_rows(c,before)=={};print('DRY RUN PASSED; all additions rolled back')
   print('REPORT '+json.dumps(report,ensure_ascii=False))
  finally:
   if tx.is_active:tx.rollback()
 engine.dispose()
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--apply',action='store_true');run(p.parse_args().apply)
