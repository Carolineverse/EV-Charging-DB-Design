from sqlalchemy import text
from sqlalchemy.orm import Session

from evplatform.services import station_access_condition


def list_pending_alarms_page(session: Session, *, account_id: int, page: int, size: int) -> dict:
    params = {"account_id": account_id, "permission_code": "ALARM_VIEW"}
    source = f"""
        FROM dbo.v_PendingAlarm AS v
        JOIN dbo.ChargingPile AS p ON p.pile_id = v.pile_id
        JOIN dbo.ChargingStation AS s ON s.station_id = p.station_id
        WHERE {station_access_condition()}
    """
    total = session.execute(text(f"SELECT COUNT(*) {source}"), params).scalar_one()
    rows = session.execute(text(f"""
        SELECT CAST(v.alarm_id AS varchar(20)) AS alarm_id, s.station_name,
               v.pile_id, v.gun_id, v.alarm_code, v.alarm_name, v.level_name, v.occurred_at, v.status
        {source}
        ORDER BY v.occurred_at DESC, v.alarm_id DESC
        OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY
    """), {**params, "offset": (page - 1) * size, "size": size}).mappings().all()
    return {"items": [dict(row) for row in rows], "page": page, "size": size, "total": total}


def list_settlement_ledger_page(session: Session, *, page: int, size: int, account_id: int | None = None) -> dict:
    condition = "" if account_id is None else "WHERE EXISTS (SELECT 1 FROM dbo.SettlementStatement s WHERE s.settlement_id = v.settlement_id AND s.assigned_account_id = :account_id)"
    total = session.execute(text(f"SELECT COUNT(*) FROM dbo.v_SettlementLedger v {condition}"), {"account_id": account_id}).scalar_one()
    rows = session.execute(text(f"""
        SELECT CAST(v.settlement_id AS varchar(20)) AS settlement_id, v.station_name, v.operator_name,
               v.period_month, v.detail_count, CAST(v.payable_amount AS varchar(32)) AS payable_amount, v.status
        FROM dbo.v_SettlementLedger AS v
        {condition}
        ORDER BY v.period_month DESC, v.settlement_id DESC
        OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY
    """), {"offset": (page - 1) * size, "size": size, "account_id": account_id}).mappings().all()
    return {"items": [dict(row) for row in rows], "page": page, "size": size, "total": total}
