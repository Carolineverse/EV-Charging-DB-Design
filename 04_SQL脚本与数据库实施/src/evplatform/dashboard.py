from sqlalchemy import text

from evplatform.membership_queries import get_member_wallet, list_enterprise_bills_page
from evplatform.notifications import list_own_notifications_page
from evplatform.operations_queries import list_pending_alarms_page, list_settlement_ledger_page
from evplatform.services import station_access_condition
from evplatform.stations import list_scoped_stations_page


def assigned_orders(session, account, *, page=1, size=20):
    if account.scope_for("ORDER_VIEW") != "ASSIGNED":
        from fastapi import HTTPException
        raise HTTPException(403, "没有获派订单查询权限")
    source = """
        FROM dbo.ChargingOrder o
        WHERE EXISTS (
            SELECT 1 FROM dbo.ServiceCaseAssignment a
            WHERE a.assigned_account_id = :id AND a.case_type = 'ORDER_EXCEPTION'
              AND a.case_id = CONVERT(varchar(50), o.order_id)
              AND a.effective_from <= SYSDATETIME()
              AND (a.effective_to IS NULL OR a.effective_to > SYSDATETIME())
        )
    """
    params = {"id": account.account_id, "offset": (page - 1) * size, "size": size}
    total = session.execute(text(f"SELECT COUNT(*) {source}"), params).scalar_one()
    rows = session.execute(text(f"""
        SELECT CONVERT(varchar(20), o.order_id) order_id, o.gun_id, o.status, o.created_at
        {source} ORDER BY o.created_at DESC, o.order_id DESC
        OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY
    """), params).mappings().all()
    return {"items": [dict(r) for r in rows], "total": total, "page": page, "size": size}


def build_dashboard(session, account):
    metrics, panels = [], []
    def metric(label, value, unit=""):
        metrics.append({"label": label, "value": str(value), "unit": unit})
    def panel(title, path, rows, columns):
        panels.append({"title": title, "path": f"/{account.route_prefix}/{path}", "items": rows, "columns": columns})

    if account.role_code in ("R01", "R02", "R03"):
        expected = "ALL" if account.role_code == "R01" else "ASSIGNED"
        if account.scope_for("DEVICE_VIEW") == expected:
            counts = session.execute(text(f"""
                SELECT COUNT(*) station_count, COALESCE(SUM(v.pile_count),0) pile_count,
                       COALESCE(SUM(v.gun_count),0) gun_count,
                       COALESCE(SUM(v.idle_gun_count),0) idle,
                       COALESCE(SUM(v.occupied_gun_count),0) occupied,
                       COALESCE(SUM(v.fault_gun_count),0) fault,
                       COALESCE(SUM(v.offline_gun_count),0) offline,
                       COALESCE(SUM(v.unknown_gun_count),0) unknown
                FROM dbo.v_A1StationDeviceOverview v
                JOIN dbo.ChargingStation s ON s.station_id=v.station_id
                WHERE {station_access_condition()}
            """), {"account_id": account.account_id, "permission_code": "DEVICE_VIEW"}).mappings().one()
            metric("负责场站" if account.role_code != "R01" else "运营场站", counts["station_count"], "座")
            metric("充电桩", counts["pile_count"], "台")
            metric("充电枪", counts["gun_count"], "把")
            metric("当前空闲", counts["idle"], "把")
            distribution = [{"name": name, "value": int(counts[key])} for key, name in
                            (("idle","空闲"),("occupied","占用"),("fault","故障"),("offline","离线"),("unknown","未知"))]
        else:
            distribution = []
        if account.scope_for("ALARM_VIEW") == expected:
            alarms = list_pending_alarms_page(session, account_id=account.account_id, page=1, size=5)
            panel("待处理告警", "alarms", alarms["items"], [
                {"key":"station_name","label":"场站"},{"key":"alarm_name","label":"告警"},{"key":"level_name","label":"等级"}])
        if account.role_code == "R03" and account.scope_for("ORDER_VIEW") == "ASSIGNED":
            orders = assigned_orders(session, account, size=5)
            panel("我获派的异常订单", "orders", orders["items"], [
                {"key":"order_id","label":"订单"},{"key":"gun_id","label":"充电枪"},{"key":"status","label":"状态"}])
    else:
        distribution = []
        if account.scope_for("STATION_VIEW") == "PUBLIC":
            stations = list_scoped_stations_page(session, account_id=account.account_id, page=1, size=5)
            metric("可查场站", stations.total, "座")
            panel("找充电站", "stations", stations.items, [
                {"key":"station_name","label":"场站"},{"key":"address","label":"地址"},{"key":"idle_gun_count","label":"空闲枪"}])
        if account.role_code == "R04" and account.user_id:
            if account.scope_for("BALANCE_VIEW") == "SELF":
                wallet = get_member_wallet(session, user_id=account.user_id)
                metric("钱包余额", wallet["wallet_balance"] if wallet and wallet["wallet_balance"] is not None else "—", "元")
            if account.scope_for("ORDER_VIEW") == "SELF":
                rows = session.execute(text("""
                    SELECT TOP(5) CONVERT(varchar(20),order_id) order_id, gun_id, status, created_at
                    FROM dbo.ChargingOrder WHERE user_id=:id AND order_type='PERSONAL'
                    ORDER BY created_at DESC, order_id DESC
                """), {"id":account.user_id}).mappings().all()
                panel("最近充电", "orders", [dict(r) for r in rows], [
                    {"key":"order_id","label":"订单"},{"key":"gun_id","label":"充电枪"},{"key":"status","label":"状态"}])
        if account.role_code == "R05" and account.enterprise_id:
            if account.scope_for("ENTERPRISE_CARD_MANAGE") == "ENTERPRISE":
                count = session.execute(text("SELECT COUNT(*) FROM dbo.EnterpriseCard WHERE enterprise_id=:id AND status='ACTIVE'"),
                                        {"id":account.enterprise_id}).scalar_one()
                metric("有效企业卡", count, "张")
            if account.scope_for("MONTHLY_BILL_VIEW") == "ENTERPRISE":
                bills = list_enterprise_bills_page(session, enterprise_id=account.enterprise_id, page=1, size=5)
                metric("月结账单", bills.total, "份")
                panel("企业月结", "monthly-bills", bills.items, [
                    {"key":"billing_period_start","label":"账期"},{"key":"total_energy_kwh","label":"电量 / kWh"},{"key":"total_amount","label":"账单 / 元"}])
    if account.scope_for("SETTLEMENT_VIEW") == ("ALL" if account.role_code == "R01" else "ASSIGNED"):
        ledger = list_settlement_ledger_page(session, page=1, size=5,
                                            account_id=None if account.role_code == "R01" else account.account_id)
        panel("结算处理", "settlements", ledger["items"], [
            {"key":"station_name","label":"场站"},{"key":"period_month","label":"账期"},{"key":"payable_amount","label":"应结 / 元"}])
    notices = []
    if account.scope_for("NOTIFICATION_VIEW") == "SELF":
        notices = list_own_notifications_page(session, account_id=account.account_id, page=1, size=4).items
    return {"metrics": metrics, "distribution": distribution, "panels": panels, "notifications": notices}
