"""Populate a coherent fictional Beijing charging network in EV_WEB_TEST."""
import argparse
import json
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session

from evplatform.db import create_engine_from_env
from evplatform.payments import record_payment

LOCATIONS = [
    ("望京科技园", "朝阳区望京东路青禾科技园地下停车场", 116.480, 40.004),
    ("中关村软件园", "海淀区东北旺路青禾软件园南侧停车场",116.294,40.044),
    ("亦庄产业园", "经济技术开发区荣华南路景行产业园东区",116.507,39.792),
    ("丰台总部基地", "丰台区南四环西路远川商务中心地面停车场",116.293,39.825),
    ("通州运河商务区", "通州区通胡大街云岸商务中心地下二层",116.685,39.915),
    ("西二旗通勤中心", "海淀区后厂村路星桥办公园停车场",116.311,40.061),
    ("上地信息园", "海淀区上地西路景行信息园停车场",116.302,40.034),
    ("五道口社区", "海淀区成府路悦邻社区公共停车区",116.338,39.994),
    ("清河购物中心", "海淀区清河中街悦邻购物中心地下停车场",116.338,40.031),
    ("学院路科创园", "海淀区学院路青禾科创园西门停车场",116.352,39.990),
    ("奥体中心北区", "朝阳区北辰东路云岸运动中心停车场",116.403,40.006),
    ("太阳宫商务中心", "朝阳区太阳宫中路远川商务中心停车场",116.447,39.973),
    ("东坝社区服务站", "朝阳区东坝中路悦邻社区停车场",116.548,39.974),
    ("四惠交通枢纽", "朝阳区建国路景行交通服务中心停车场",116.497,39.908),
    ("金盏物流园", "朝阳区金盏路远川物流园车队停车区",116.577,40.000),
    ("大兴新城", "大兴区兴华大街云岸生活中心停车场",116.339,39.732),
    ("黄村商业街", "大兴区黄村东大街悦邻商业广场停车场",116.343,39.727),
    ("顺义空港园区", "顺义区天竺镇景行空港园区地面停车场",116.581,40.071),
    ("后沙峪社区", "顺义区安富街悦邻社区公共停车场",116.550,40.112),
    ("昌平回龙观", "昌平区回龙观东大街青禾生活广场停车场",116.340,40.079),
    ("沙河高教园", "昌平区南丰路云岸科创中心停车场",116.281,40.158),
    ("石景山科技园", "石景山区实兴大街景行科技园停车场",116.194,39.928),
    ("丽泽商务区", "丰台区丽泽路远川商务大厦地下停车场",116.320,39.869),
    ("房山长阳", "房山区长阳路悦邻生活中心停车场",116.217,39.766),
    ("门头沟新城", "门头沟区新城东街云岸商务园停车场",116.108,39.900),
]
PEOPLE = "林远 周宁 陈晨 李悦 王磊 赵欣 刘洋 孙佳 吴航 郑敏 徐川 何静 高原 马宁 罗璇 梁宇 宋雨 唐帆 许诺 韩松 冯蕾 曹阳 杜若 彭程 邓琳".split()
COMPANIES = "京北城市配送 远川商务出行 云岸园区服务 景行冷链物流 悦邻社区配送 星桥通勤服务 青禾绿色物流 北辰设备巡检 岚山文旅接驳 城际医疗配送".split()


def run(apply=False):
    engine = create_engine_from_env()
    with engine.begin() as connection:
        if connection.execute(text("SELECT DB_NAME()")).scalar_one() != "EV_WEB_TEST":
            raise RuntimeError("Only the approved EV_WEB_TEST database is supported")
        before = {r[0]:r[1] for r in connection.execute(text("""
            SELECT t.name, SUM(p.rows) FROM sys.tables t JOIN sys.partitions p ON p.object_id=t.object_id
            WHERE p.index_id IN (0,1) GROUP BY t.name
        """))}
        stations = connection.execute(text("SELECT station_id FROM dbo.ChargingStation ORDER BY station_id")).scalars().all()
        for i, station in enumerate(stations):
            name,address,lon,lat=LOCATIONS[i % len(LOCATIONS)]
            connection.execute(text("""
                UPDATE dbo.ChargingStation SET station_name=:name,address=:address,longitude=:lon,latitude=:lat,
                total_spaces=:spaces,business_hours=:hours,parking_fee_standard=:parking WHERE station_id=:id
            """),dict(id=station,name=name+"充电站",address=address,lon=lon,lat=lat,spaces=8+(i%5)*4,
                      hours="00:00–24:00" if i%4 else "06:00–23:00",
                      parking="充电首两小时免停车费，超时每小时5元" if i%3 else "停车每小时3元，充电首小时免费"))
        for table,key,name_column in (("StaffProfile","staff_id","staff_name"),("UserProfile","user_id","real_name")):
            ids=connection.execute(text(f"SELECT {key} FROM dbo.{table} ORDER BY {key}")).scalars().all()
            for i,identifier in enumerate(ids):
                connection.execute(text(f"UPDATE dbo.{table} SET {name_column}=:name WHERE {key}=:id"),
                                   dict(name=PEOPLE[i%len(PEOPLE)],id=identifier))
        enterprises=connection.execute(text("SELECT enterprise_id FROM dbo.EnterpriseProfile ORDER BY enterprise_id")).scalars().all()
        for i,identifier in enumerate(enterprises):
            connection.execute(text("""
                UPDATE dbo.EnterpriseProfile SET enterprise_name=:name,contact_name=:contact WHERE enterprise_id=:id
            """),dict(name=COMPANIES[i%10]+("有限公司" if i<10 else f"第{i//10+1}事业部"),contact=PEOPLE[i%25],id=identifier))
        operators=connection.execute(text("SELECT operator_id FROM dbo.Operator ORDER BY operator_id")).scalars().all()
        for i,identifier in enumerate(operators):
            connection.execute(text("UPDATE dbo.Operator SET operator_name=:name WHERE operator_id=:id"),
                               dict(name=f"{['青禾能源','景行充电','云岸新能源'][i%3]}北京{LOCATIONS[i%25][0]}运营中心",id=identifier))
        connection.execute(text("""
            UPDATE dbo.Vehicle SET vehicle_model=CASE ABS(CHECKSUM(vehicle_id))%5
              WHEN 0 THEN N'城市配送纯电厢式车' WHEN 1 THEN N'紧凑型纯电轿车'
              WHEN 2 THEN N'中型纯电SUV' WHEN 3 THEN N'商务通勤纯电MPV' ELSE N'社区配送微型货车' END;
            UPDATE dbo.DeviceAssetCase SET details=N'完成接地连续性、急停回路及枪锁测试，核对铭牌功率与平台档案。',
                decision=CASE WHEN decision IS NOT NULL THEN N'现场验收通过，已留存绝缘与接地测试记录。' END;
            UPDATE dbo.Alarm SET alarm_description=CASE alarm_code
              WHEN 'AL001' THEN N'连续心跳缺失，平台已标记通信异常，请检查网关与供电。'
              WHEN 'AL002' THEN N'输出电流超出设备保护阈值，需核对车辆握手及功率模块。'
              WHEN 'AL003' THEN N'枪端温度达到保护阈值，请检查接插件接触与散热。'
              ELSE N'设备上报保护事件，请结合告警代码及采样记录进行现场核验。' END;
            UPDATE dbo.WorkOrder SET result=CASE WHEN status IN ('COMPLETED','PENDING_REVIEW')
              THEN N'检查充电模块、接插件和通信网关，完成复测，维修结果已提交复核。' ELSE result END;
            UPDATE dbo.CustomerFeedback SET content=CASE feedback_type
              WHEN 'REVIEW' THEN N'进站指引清晰，充电过程稳定，希望增加夜间照明。'
              WHEN 'COMPLAINT' THEN N'充电车位被燃油车占用，请协助联系物业加强车位管理。'
              ELSE N'插枪后屏幕提示连接异常，重新插拔后仍未启动，请安排检查。' END;
            UPDATE n SET content=CONCAT(N'您有一项',CASE business_type WHEN 'WORKORDER' THEN N'维修工单' ELSE N'设备告警' END,
              N'待关注，请进入对应业务查看详情。') FROM dbo.NotificationLog n;
            UPDATE p SET promotion_name=CONCAT(N'秋季绿色出行服务费优惠 ',RIGHT(promotion_id,2)),
              redemption_rule=N'在适用场站与有效期内使用，优惠额度以券面金额和订单核价结果为准。' FROM dbo.Promotion p;
            UPDATE a SET request_details=CASE application_type WHEN 'CORPORATE'
              THEN N'车队每月集中结算充电费用，请开通对公月结并提供逐车订单明细。'
              ELSE N'配送车辆主要在夜间补能，申请合作场站专属服务价格。' END FROM dbo.EnterpriseServiceApplication a;
            UPDATE dbo.PersonalInvoiceApplication SET invoice_title=N'个人充电服务电子发票';
            UPDATE i SET invoice_title=o.operator_name FROM dbo.SettlementInvoice i
              JOIN dbo.SettlementStatement s ON s.settlement_id=i.settlement_id
              JOIN dbo.ChargingStation st ON st.station_id=s.station_id JOIN dbo.Operator o ON o.operator_id=st.operator_id;
            UPDATE dbo.RefundRecord SET reason=N'订单异常停止，按核实后的可退金额退回原支付渠道。';
            UPDATE dbo.ReconciliationDifference SET resolution=CASE WHEN resolution IS NOT NULL
              THEN N'已逐项核对订单电量、核价明细及支付流水，双方确认处理结论。' END,
              operator_evidence=CASE WHEN operator_evidence IS NOT NULL THEN N'运营方提供本账期订单核对清单及差异确认记录。' END;
            UPDATE dbo.SettlementCarryoverAdjustment SET assessment_evidence=N'原账期已锁定，退款根据原支付凭据核实后计入后续账期。';
            UPDATE dbo.SettlementReviewCase SET resolution=CASE WHEN resolution IS NOT NULL THEN N'已核对原订单、账期锁定时间及退款凭据，按复核结论处理。' END;
            UPDATE dbo.WalletTransaction SET remark=CASE WHEN transaction_type='RECHARGE' THEN N'车主账户充值'
              WHEN transaction_type='CHARGE_PAYMENT' THEN N'充电订单账户扣款' ELSE N'充电业务账户资金变动' END;
            IF NOT EXISTS(SELECT 1 FROM dbo.UserWallet WHERE user_id='B_DEMO_USER01')
            BEGIN
                INSERT dbo.UserWallet(user_id,balance) VALUES('B_DEMO_USER01',200);
                INSERT dbo.WalletTransaction(transaction_no,user_id,transaction_type,amount,balance_before,remark,transaction_at)
                VALUES('QH-SCENE-WALLET-001','B_DEMO_USER01','RECHARGE',200,0,N'车主首次充值','2026-11-01T08:00:00');
            END;
        """))
        users=connection.execute(text("SELECT user_id FROM dbo.UserProfile ORDER BY user_id")).scalars().all()
        for i in range(240):
            key=f"QH-SCENE-PAY-{i:04d}"
            if connection.execute(text("SELECT 1 FROM dbo.PaymentRecord WHERE transaction_no=:key"),dict(key=key)).first():
                continue
            slot=i%4
            rule=connection.execute(text("""
                SELECT TOP(1) r.billing_rule_id,r.rule_version_id,p.station_id,g.gun_id,
                r.electricity_price,r.service_price
                FROM dbo.BillingRule r JOIN dbo.BillingRuleVersion v ON v.rule_version_id=r.rule_version_id
                JOIN dbo.ChargingPile p ON p.station_id=v.station_id
                JOIN dbo.ChargingGun g ON g.pile_id=p.pile_id
                WHERE v.rule_version_id=:version AND r.period_start_time='00:00:00'
            """),dict(version=920260201+slot*100)).mappings().one()
            start=datetime(2026,11,1)+timedelta(days=i//8,hours=7+(i%8)*2)
            end=start+timedelta(minutes=35+i%25)
            if connection.execute(text("""
                SELECT 1 FROM dbo.ChargingOrder WHERE gun_id=:gun AND start_time=:start
                AND user_id=:user AND startup_rule_version_id=:version
            """),dict(gun=rule["gun_id"],start=start,user=users[i%len(users)],version=rule["rule_version_id"])).first():
                continue
            energy=Decimal(12+(i*7)%39)+Decimal(i%10)/10
            amount=(energy*rule["electricity_price"]).quantize(Decimal(".01"))+(energy*rule["service_price"]).quantize(Decimal(".01"))
            order_id=connection.execute(text("""
                INSERT dbo.ChargingOrder(order_type,user_id,gun_id,opening_station_id,start_time,end_time,
                    energy_kwh,status,gross_amount,minimum_adjustment,discount_amount,created_at,
                    startup_rule_version_id,priced_at,device_released_at)
                OUTPUT inserted.order_id
                VALUES('PERSONAL',:user,:gun,:station,:start,:end,:energy,'PENDING_PAYMENT',:amount,0,0,:created,
                    :version,:priced,:released)
            """),dict(user=users[i%len(users)],gun=rule["gun_id"],station=rule["station_id"],start=start,end=end,energy=energy,
                      amount=amount,created=start-timedelta(seconds=5),version=rule["rule_version_id"],
                      priced=end+timedelta(seconds=3),released=end+timedelta(seconds=2))).scalar_one()
            connection.execute(text("""
                INSERT dbo.OrderFeeDetail(order_id,billing_rule_id,segment_start,segment_end,segment_energy_kwh,free_service_fee)
                VALUES(:id,:rule,:start,:end,:energy,0)
            """),dict(id=order_id,rule=rule["billing_rule_id"],start=start,end=end,energy=energy))
            # Keep several unpaid sessions for the service/payment demonstration.
            if i%12:
                with Session(bind=connection,join_transaction_mode="create_savepoint") as session:
                    with session.begin():
                        record_payment(session,order_id=order_id,pay_channel="WECHAT" if i%2 else "ALIPAY",
                                       transaction_no=key,pay_amount=amount,pay_time=end+timedelta(minutes=1))
        assert connection.execute(text("SELECT COUNT(*) FROM dbo.ChargingStation WHERE station_name LIKE N'%合成%' OR address=N'虚构地址'")).scalar_one()==0
        assert connection.execute(text("""
            SELECT COUNT(*) FROM dbo.ChargingOrder o
            WHERE o.order_id IN (SELECT order_id FROM dbo.PaymentRecord WHERE transaction_no LIKE 'QH-SCENE-PAY-%')
              AND ABS(o.gross_amount-(SELECT SUM(ROUND(d.segment_energy_kwh*r.electricity_price,2)+ROUND(d.segment_energy_kwh*r.service_price,2)-d.free_service_fee)
              FROM dbo.OrderFeeDetail d JOIN dbo.BillingRule r ON r.billing_rule_id=d.billing_rule_id WHERE d.order_id=o.order_id))>0.01
        """)).scalar_one()==0
        print(json.dumps({"stations":len(stations),"enterprises":len(enterprises),"source_tables":len(before),
                          "scenario_payments":connection.execute(text("SELECT COUNT(*) FROM dbo.PaymentRecord WHERE transaction_no LIKE 'QH-SCENE-PAY-%'")).scalar_one(),
                          "mode":"applied" if apply else "preview"},ensure_ascii=False))
        if not apply:
            raise RuntimeError("Preview rolled back. Use --apply to save the approved test data.")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--apply",action="store_true")
    run(parser.parse_args().apply)
