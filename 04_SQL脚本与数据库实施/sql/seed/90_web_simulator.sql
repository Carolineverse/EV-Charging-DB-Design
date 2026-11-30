SET XACT_ABORT ON;
SET NOCOUNT ON;
IF DB_NAME() <> 'EV_WEB_TEST' THROW 52700, 'Simulator fixture requires EV_WEB_TEST.', 1;
BEGIN TRANSACTION;
IF NOT EXISTS(SELECT 1 FROM dbo.Operator WHERE operator_id='QH_SIM_OP')
    INSERT dbo.Operator(operator_id,operator_name) VALUES('QH_SIM_OP',N'青禾课程实验中心');
IF NOT EXISTS(SELECT 1 FROM dbo.ChargingStation WHERE station_id='QH_SIM_ST')
    INSERT dbo.ChargingStation(station_id,station_name,address,longitude,latitude,operator_id,total_spaces,business_hours,
        parking_fee_standard,workorder_notice_account_id)
    SELECT 'QH_SIM_ST',N'课程模拟充电体验站',N'软件设备实验环境',116.34,40.00,'QH_SIM_OP',2,N'全天',N'免停车费',account_id
    FROM dbo.SysAccount WHERE username='demo_admin_r01';
IF NOT EXISTS(SELECT 1 FROM dbo.ChargingPile WHERE pile_id='QH_SIM_PILE')
    INSERT dbo.ChargingPile(pile_id,station_id,device_model,rated_power_kw,communication_protocol,commissioned_date,warranty_end_date,status)
    VALUES('QH_SIM_PILE','QH_SIM_ST',N'课程模拟双枪直流桩',120,N'OCPP-1.6','20260101','20280101','IDLE');
INSERT dbo.ChargingGun(gun_id,pile_id,gun_sequence,gun_type,interface_standard,max_output_power_kw,status)
SELECT g.id,'QH_SIM_PILE',g.seq,'DC_FAST',N'GB/T',60,'IDLE'
FROM (VALUES('QH_SIM_GUN01',1),('QH_SIM_GUN02',2))g(id,seq)
WHERE NOT EXISTS(SELECT 1 FROM dbo.ChargingGun x WHERE x.gun_id=g.id);
IF NOT EXISTS(SELECT 1 FROM dbo.BillingRuleVersion WHERE rule_version_id=9261201001)
BEGIN
    INSERT dbo.BillingRuleVersion(rule_version_id,station_id,free_minutes,minimum_amount,effective_from,status)
    VALUES(9261201001,'QH_SIM_ST',0,1,'20260101','ACTIVE');
    INSERT dbo.BillingRule(rule_version_id,period_type,period_start_time,period_end_time,electricity_price,service_price)
    VALUES(9261201001,N'谷','00:00','08:00',0.45,0.30),
          (9261201001,N'平','08:00','18:00',0.90,0.30),
          (9261201001,N'峰','18:00','00:00',1.20,0.30);
END;
COMMIT;
