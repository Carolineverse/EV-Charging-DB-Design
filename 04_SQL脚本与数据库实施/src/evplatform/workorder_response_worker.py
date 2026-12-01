"""Explicitly opt-in test-database response escalation worker. Not in launcher."""
import logging,os,time
from sqlalchemy import text,bindparam
from evplatform.db import SessionLocal
from evplatform.workorder_response import escalate
logger=logging.getLogger(__name__)
def poll_once(factory=SessionLocal):
    with factory() as session:
        if os.getenv('EV_WORKORDER_RESPONSE_ENABLED')!='1' or session.execute(text('SELECT DB_NAME()')).scalar_one()!='EV_WEB_TEST':
            raise RuntimeError('响应升级服务默认关闭，仅经批准在 EV_WEB_TEST 启用')
        scope=os.getenv('EV_WORKORDER_RESPONSE_IDS','')
        if not scope or any(not item.strip().isdigit() for item in scope.split(',')):
            raise RuntimeError('必须显式配置经批准的工单 ID 范围；不默认扫描历史工单')
        allowed=sorted({int(item.strip()) for item in scope.split(',')})
        if len(allowed)>100:raise RuntimeError('单次仅允许明确指定最多100个工单')
        query=text("SELECT work_order_id FROM dbo.WorkOrder WHERE work_order_id IN :ids AND status IN ('PENDING_ACCEPT','PENDING_ARRIVAL')").bindparams(bindparam('ids',expanding=True))
        ids=session.execute(query,{'ids':allowed}).scalars().all()
    for key in ids:
        try:
            with factory() as session:
                escalate(session,key);session.commit()
        except Exception:logger.exception('Response escalation failed for workorder %s',key)
def main():
    logging.basicConfig(level=logging.INFO)
    if os.getenv('EV_WORKORDER_RESPONSE_ENABLED')!='1':raise RuntimeError('服务尚未获准启用；未扫描任何工单')
    while True:
        poll_once();time.sleep(30)
if __name__=='__main__':main()
