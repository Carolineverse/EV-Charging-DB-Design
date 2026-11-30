from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class NotificationPage:
    items: list[dict]
    page: int
    size: int
    total: int


def list_own_notifications_page(
    session: Session,
    *,
    account_id: int,
    page: int = 1,
    size: int = 20,
) -> NotificationPage:
    if page < 1:
        raise ValueError("page must be >= 1.")
    if size < 1 or size > 100:
        raise ValueError("size must be between 1 and 100.")
    params = {"account_id": account_id, "offset": (page - 1) * size, "size": size}
    total = session.execute(
        text("SELECT COUNT(*) FROM dbo.NotificationLog WHERE recipient_account_id = :account_id"),
        params,
    ).scalar_one()
    rows = session.execute(
        text("""
            SELECT notification_id, business_type, business_id, event_code, content,
                   delivery_status, sent_at, created_at
            FROM dbo.NotificationLog
            WHERE recipient_account_id = :account_id
            ORDER BY notification_id DESC
            OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY
        """),
        params,
    ).mappings().all()
    return NotificationPage(items=[dict(row) for row in rows], page=page, size=size, total=int(total))
