"""Read-only monitoring; scope is the current MONITORING_VIEW station grant."""
from fastapi import APIRouter,Depends,HTTPException,Query
from sqlalchemy import text
from evplatform.services import station_access_condition
from evplatform.web.dependencies import require_permission,get_session
from evplatform.web.service_access import values

router=APIRouter()
READER=require_permission('MONITORING_VIEW',roles=('R01','R02'))
SOURCE='FROM dbo.ChargingPile p JOIN dbo.ChargingStation s ON s.station_id=p.station_id WHERE '+station_access_condition()


def arguments(account):
    expected='ALL' if account.role_code=='R01' else 'ASSIGNED'
    if account.staff_id is None or account.scope_for('MONITORING_VIEW')!=expected:
        raise HTTPException(403,'没有对应场站范围的运行数据查看权限')
    return {'account_id':account.account_id,'permission_code':'MONITORING_VIEW'}


@router.get('/monitoring/options')
def options(account=Depends(READER),session=Depends(get_session)):
    rows=session.execute(text('SELECT p.pile_id,s.station_name '+SOURCE+' ORDER BY s.station_name,p.pile_id'),arguments(account)).mappings().all()
    return {'items':[dict(r) for r in rows]}


@router.get('/monitoring')
def readings(pile_id:str=Query(min_length=1,max_length=20),account=Depends(READER),session=Depends(get_session)):
    args={**arguments(account),'pile':pile_id}
    device=session.execute(text('SELECT p.pile_id,s.station_name '+SOURCE+' AND p.pile_id=:pile'),args).mappings().one_or_none()
    if device is None:raise HTTPException(404,'设备不存在或不在当前负责场站内')
    now=session.execute(text('SELECT SYSDATETIME()')).scalar_one()
    rows=session.execute(text('''SELECT TOP (50) monitoring_id,gun_id,collected_at,output_voltage,output_current,
        power,module_temperature,offline_duration_seconds,raw_fault_code FROM dbo.DeviceMonitoringData
        WHERE pile_id=:pile AND collected_at<=:now ORDER BY collected_at DESC,monitoring_id DESC'''),{'pile':pile_id,'now':now}).mappings().all()
    return {'device':dict(device),'server_time':now,'items':[values(r) for r in rows],'limit':50}
