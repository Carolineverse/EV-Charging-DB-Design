from sqlalchemy import text
from sqlalchemy.orm import Session

from evplatform.enterprise import EnterpriseOrderPage


def get_member_wallet(session: Session, *, user_id: str) -> dict | None:
    wallet = session.execute(
        text("""
            SELECT CAST(wallet_balance AS varchar(30)) AS wallet_balance,
                   wallet_status, wallet_updated_at
            FROM dbo.v_A2MemberWalletSummary
            WHERE user_id = :user_id
        """),
        {"user_id": user_id},
    ).mappings().one_or_none()
    return dict(wallet) if wallet is not None else None


def list_enterprise_bills_page(
    session: Session, *, enterprise_id: str, page: int, size: int,
) -> EnterpriseOrderPage:
    params = {"enterprise_id": enterprise_id}
    total = session.execute(
        text("SELECT COUNT(*) FROM dbo.EnterpriseSettlement WHERE enterprise_id = :enterprise_id"),
        params,
    ).scalar_one()
    rows = session.execute(
        text("""
            SELECT enterprise_settlement_id, billing_period_start, total_order_count,
                   total_energy_kwh, total_amount,
                   CASE WHEN paid_at IS NOT NULL THEN 'PAID'
                        WHEN confirmed_at IS NOT NULL THEN 'CONFIRMED'
                        ELSE 'GENERATED' END AS settlement_state
            FROM dbo.EnterpriseSettlement
            WHERE enterprise_id = :enterprise_id
            ORDER BY billing_period_start DESC, enterprise_settlement_id DESC
            OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY
        """),
        {**params, "offset": (page - 1) * size, "size": size},
    ).mappings().all()
    return EnterpriseOrderPage(items=[dict(row) for row in rows], page=page, size=size, total=int(total))
