"""Approved additive receipt acceptance bill. Preserve existing orders and paid bills."""
import argparse
from sqlalchemy import text
from evplatform.db import create_engine_from_env
BILL='FA_PAY_BILL01'
def run(apply=False):
 engine=create_engine_from_env()
 with engine.connect() as c:
  tx=c.begin()
  try:
   assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
   existing=c.execute(text('SELECT enterprise_settlement_id FROM dbo.EnterpriseSettlement WHERE enterprise_settlement_id=:id'),{'id':BILL}).first()
   if existing:
    assert c.execute(text("SELECT log_id FROM dbo.OperationLog WHERE object_type='AcceptanceFixture' AND object_id=:id"),{'id':BILL}).first(),'Unexpected ID collision'
    print('Fixture already exists; preserved without reset');return
   source=c.execute(text("""SELECT o.order_id,o.end_time,o.energy_kwh,o.gross_amount-o.discount_amount payable,b.fleet_member_id,b.vehicle_id,f.enterprise_id
    FROM dbo.ChargingOrder o JOIN dbo.EnterpriseCardBinding b ON b.binding_id=o.binding_id JOIN dbo.FleetMember f ON f.fleet_member_id=b.fleet_member_id
    WHERE b.fleet_member_id='FA_M05' AND o.status='PAID' AND f.enterprise_id='B_DEMO_ENT01'
    AND NOT EXISTS(SELECT 1 FROM dbo.EnterpriseSettlementDetail d WHERE d.order_id=o.order_id)""")).mappings().one()
   assert source['payable']==80 and source['end_time'] is not None
   args={**source,'id':BILL,'month':source['end_time'].date().replace(day=1)}
   assert not c.execute(text('SELECT enterprise_settlement_id FROM dbo.EnterpriseSettlement WHERE enterprise_id=:enterprise_id AND billing_period_start=:month'),args).first(),'Period already billed; inspect instead of overwriting'
   c.execute(text('''INSERT dbo.EnterpriseSettlement(enterprise_settlement_id,enterprise_id,billing_period_start,total_order_count,total_energy_kwh,total_amount)
    VALUES(:id,:enterprise_id,:month,1,:energy_kwh,:payable)'''),args)
   c.execute(text('INSERT dbo.EnterpriseSettlementDetail(enterprise_settlement_id,order_id,fleet_member_id,vehicle_id,payable_amount,energy_kwh) VALUES(:id,:order_id,:fleet_member_id,:vehicle_id,:payable,:energy_kwh)'),args)
   c.execute(text("""INSERT dbo.OperationLog(module_code,object_type,object_id,action_code,actor_type,actor_account_id,occurred_at,after_data)
    SELECT 'A2','AcceptanceFixture',:id,'CREATE','HUMAN',account_id,SYSDATETIME(),N'{"purpose":"user-approved 80 CNY enterprise receipt acceptance bill; no old data reset"}' FROM dbo.SysAccount WHERE username='demo_admin_r01'"""),args)
   if apply:tx.commit();print('COMMITTED new unconfirmed 80 CNY acceptance bill: '+BILL)
   else:tx.rollback();print('PASS dry run; all additions rolled back')
  finally:
   if tx.is_active:tx.rollback()
 engine.dispose()
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--apply',action='store_true');run(p.parse_args().apply)
