"""Approved additive maintenance fixture. EV_WEB_TEST only; never resets old rows."""
from sqlalchemy import text
from evplatform.db import create_engine_from_env
engine=create_engine_from_env()
with engine.begin() as c:
    assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
    prior=c.execute(text("SELECT station_id FROM dbo.ChargingStation WHERE station_id='QH_MAINT_ST'")).scalar_one_or_none()
    if prior:
        ids=c.execute(text("SELECT w.work_order_id,w.status FROM dbo.WorkOrder w JOIN dbo.Alarm a ON a.alarm_id=w.alarm_id WHERE a.pile_id='QH_MAINT_PILE'")).all()
        print('Fixture already exists; preserved without resetting:',ids)
    else:
        # Refuse collisions rather than reusing or overwriting unrelated records.
        for table,key,value in [('Operator','operator_id','QH_MAINT_OP'),('ChargingPile','pile_id','QH_MAINT_PILE'),('ChargingGun','gun_id','QH_MAINT_GUN01')]:
            assert c.execute(text(f'SELECT COUNT(*) FROM dbo.{table} WHERE {key}=:id'),{'id':value}).scalar_one()==0
        actor=c.execute(text("SELECT account_id FROM dbo.SysAccount WHERE username='demo_admin_r01' AND status=1")).scalar_one()
        staff=c.execute(text("SELECT f.staff_id FROM dbo.StaffProfile f JOIN dbo.SysAccount a ON a.account_id=f.account_id WHERE a.username='demo_engineer_r02' AND f.employment_status='ACTIVE' AND a.status=1")).scalar_one()
        policy=c.execute(text("SELECT d.default_level,p.accept_timeout_minutes FROM dbo.AlarmCodeDict d JOIN dbo.AlarmLevelPolicy p ON p.alarm_level=d.default_level WHERE d.alarm_code='AL008' AND d.status='ACTIVE' AND d.blocks_new_order=1")).one()
        c.execute(text("INSERT dbo.Operator(operator_id,operator_name) VALUES('QH_MAINT_OP',N'青禾园区能源服务有限公司')"))
        c.execute(text("""INSERT dbo.ChargingStation(station_id,station_name,address,longitude,latitude,operator_id,total_spaces,business_hours,parking_fee_standard,workorder_notice_account_id)
            VALUES('QH_MAINT_ST',N'青禾·望京商务园充电站',N'朝阳区望京东路商务园地下停车场',116.48,39.99,'QH_MAINT_OP',2,N'全天',N'按园区停车场公示标准收费',:actor)"""),{'actor':actor})
        c.execute(text("""INSERT dbo.ChargingPile(pile_id,station_id,device_model,rated_power_kw,communication_protocol,commissioned_date,warranty_end_date,status,reported_status)
            VALUES('QH_MAINT_PILE','QH_MAINT_ST',N'120kW 直流充电机',120,N'本地验收设施，未接物理设备','20260101','20280101','FAULT','FAULT')"""))
        c.execute(text("""INSERT dbo.ChargingGun(gun_id,pile_id,gun_sequence,gun_type,interface_standard,max_output_power_kw,status)
            VALUES('QH_MAINT_GUN01','QH_MAINT_PILE',1,'DC_FAST',N'GB/T',60,'FAULT')"""))
        c.execute(text("INSERT dbo.StaffStationAssignment(staff_id,station_id,effective_from) VALUES(:staff,'QH_MAINT_ST',SYSDATETIME())"),{'staff':staff})
        alarm=c.execute(text("""INSERT dbo.Alarm(pile_id,gun_id,alarm_code,alarm_level,alarm_description,alarm_source,occurred_at,status)
            OUTPUT inserted.alarm_id VALUES('QH_MAINT_PILE','QH_MAINT_GUN01','AL008',:level,N'充电枪绝缘检查异常，已暂停该枪服务；请检查枪线绝缘、接线端子与防水密封，并记录复测结果。','MANUAL_ENTRY',SYSDATETIME(),'PROCESSING')"""),{'level':policy.default_level}).scalar_one()
        order=c.execute(text("""INSERT dbo.WorkOrder(alarm_id,dispatcher_staff_id,engineer_staff_id,assigned_at,accept_deadline)
            OUTPUT inserted.work_order_id SELECT :alarm,f.staff_id,:engineer,SYSDATETIME(),DATEADD(minute,:minutes,SYSDATETIME())
            FROM dbo.StaffProfile f WHERE f.account_id=:actor"""),{'alarm':alarm,'engineer':staff,'minutes':policy.accept_timeout_minutes,'actor':actor}).scalar_one()
        c.execute(text("""INSERT dbo.OperationLog(module_code,object_type,object_id,action_code,actor_type,actor_account_id,occurred_at,after_data)
            VALUES('C','WorkOrder',:id,'ACCEPTANCE_FIXTURE_CREATE','SYSTEM',NULL,SYSDATETIME(),N'{"fixture":"QH_MAINT_ST","approval":"user-approved additive maintenance acceptance scenario"}')"""),{'id':str(order)})
        print('Created independent maintenance fixture; pending workorder:',order,'alarm:',alarm)
        print('Engineer: demo_engineer_r02; station: QH_MAINT_ST; no prior rows updated')
engine.dispose()
