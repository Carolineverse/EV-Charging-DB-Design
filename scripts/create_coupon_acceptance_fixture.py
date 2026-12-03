"""Four explicitly approved coupons, via assigned/reviewed marketing APIs.

Default: rollback rehearsal. --apply: only append this independent batch.
Never replaces an existing batch or resets a user's used coupon.
"""
import argparse
import os
from datetime import timedelta
from uuid import uuid5,NAMESPACE_URL
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows,assert_original_rows

BATCH='COUPON_ACCEPTANCE_20261203_V1'
os.environ['EV_MARKETING_ENABLED']='1'


def request_id(label):return str(uuid5(NAMESPACE_URL,BATCH+':'+label))


def run(apply=False):
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        existing=c.execute(text("""SELECT after_data FROM dbo.OperationLog WHERE action_code='PROMOTION_TASK_CREATE'
            AND JSON_VALUE(after_data,'$.request_id')=:id"""),{'id':request_id('usable-task')}).scalar_one_or_none()
        assert existing is None,'This batch already exists. Do not reset or issue again; inspect its current progress.'
        before=original_rows(c)
        now=c.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(0))')).scalar_one()
        station=c.execute(text("SELECT TOP(1) station_id,station_name FROM dbo.ChargingStation WHERE status='OPERATING' AND station_id<>'QH_SIM_ST' ORDER BY CASE WHEN station_id='B_DEMO_ST01' THEN 0 ELSE 1 END,station_id")).one()
        cases=[('usable','体验站服务费优惠','QH_SIM_ST','0.00',0),
               ('threshold','服务费满10元优惠','QH_SIM_ST','10.00',0),
               ('station',station.station_name+'专享优惠',station.station_id,'0.00',0),
               ('future','明日起可用服务费优惠','QH_SIM_ST','0.00',1)]
        c.rollback();outer=c.begin()
        try:
            accounts=dict(c.execute(text('SELECT username,account_id FROM dbo.SysAccount')).all())
            app=create_app(session_factory=lambda:Session(bind=c,join_transaction_mode='create_savepoint'))
            manifest=[]
            with TestClient(app) as client:
                def call(path,body,who):
                    r=client.post('/api'+path,json=body,headers={'Authorization':'Bearer '+app.state.token_service.create(accounts[who])[0]})
                    assert r.status_code==200,(path,r.status_code,r.text)
                    return r.json()
                for code,name,station_id,threshold,delay in cases:
                    task=call('/admin/marketing/tasks',dict(request_id=request_id(code+'-task'),title=name,account_id=accounts['demo_settlement_r03']),'demo_admin_r01')
                    key=task['promotion_id'];base='/service/marketing/activities/'+key
                    from evplatform.web.marketing_routes import digest
                    draft=dict(promotion_name=name,face_value='3.00',min_spend=threshold,issue_start_at=(now-timedelta(minutes=1)).isoformat(),issue_end_at=(now+timedelta(days=2)).isoformat(),valid_start_at=(now+timedelta(days=delay)-timedelta(seconds=0 if delay else 1)).isoformat(),valid_end_at=(now+timedelta(days=7)).isoformat(),issue_quantity=1,station_ids=[station_id],member_level_scope='ALL',member_level_ids=[],redemption_rule='仅抵个人订单的服务费及最低补差，不抵电费；每单限一张，使用后不退券。')
                    saved=call(base+'/save',dict(request_id=request_id(code+'-save'),baseline_hash=digest(None),draft=draft),'demo_settlement_r03')
                    call(base+'/submit',dict(request_id=request_id(code+'-submit'),content_hash=saved['content_hash']),'demo_settlement_r03')
                    call('/admin/marketing/activities/'+key+'/review',dict(request_id=request_id(code+'-review'),submission_id=request_id(code+'-submit'),content_hash=saved['content_hash'],decision='APPROVED',opinion='独立验收场景：核对面额3元、发放总量1张、日期及适用场站，保留原活动和旧券。'),'demo_admin_r01')
                    coupon=call(base+'/issue',dict(request_id=request_id(code+'-issue'),content_hash=saved['content_hash'],username='B_DEMO_USER01'),'demo_settlement_r03')
                    manifest.append(dict(code=code,name=name,promotion_id=key,coupon_id=coupon['user_coupon_id'],station_id=station_id,threshold=threshold,start=draft['valid_start_at'],end=draft['valid_end_at']))
            additions=assert_original_rows(c,before,allowed_extra=('ServiceCaseAssignment','Promotion','PromotionStation','UserCoupon','OperationLog'))
            assert additions.get('UserCoupon')==4 and additions.get('Promotion')==4 and additions.get('PromotionStation')==4 and additions.get('ServiceCaseAssignment')==4,additions
            if apply:outer.commit()
            else:
                outer.rollback()
                assert_original_rows(c,before)
            import json
            print(json.dumps({'mode':'APPLIED' if apply else 'ROLLED BACK','cases':manifest,'added':additions},ensure_ascii=False,indent=2))
            print('PASS original rows, balances, orders, prices, schema and permissions preserved')
        finally:
            if outer.is_active:outer.rollback()
    engine.dispose()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');run(parser.parse_args().apply)
