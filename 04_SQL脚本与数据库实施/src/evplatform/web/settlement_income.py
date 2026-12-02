"""Per-order frozen rate; compatible with databases before supplement migration."""
from sqlalchemy import text


def detail_source(session):
    installed=session.execute(text("SELECT OBJECT_ID('dbo.v_SettlementOrderIncome','V')")).scalar_one()
    if installed is not None:return 'dbo.v_SettlementOrderIncome'
    return '(SELECT d.*,s.platform_rate FROM dbo.SettlementDetail d JOIN dbo.SettlementStatement s ON s.settlement_id=d.settlement_id)'
