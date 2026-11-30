from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session


ROLE_SUBJECTS = {
    "R01": "STAFF", "R02": "STAFF", "R03": "STAFF",
    "R04": "PERSONAL", "R05": "ENTERPRISE",
}


@dataclass(frozen=True)
class PermissionGrant:
    permission_code: str
    permission_name: str
    module_code: str
    action_code: str
    data_scope: str


@dataclass(frozen=True)
class AccountContext:
    account_id: int
    username: str
    role_id: int
    role_code: str
    role_name: str
    subject_type: str
    display_name: str
    staff_id: str | None
    user_id: str | None
    enterprise_id: str | None
    permissions: tuple[PermissionGrant, ...]

    @property
    def portal(self) -> str:
        return {"STAFF": "staff", "PERSONAL": "personal", "ENTERPRISE": "enterprise"}[self.subject_type]

    @property
    def route_prefix(self) -> str:
        return {"R01": "admin", "R02": "engineer", "R03": "service", "R04": "driver", "R05": "enterprise"}[self.role_code]

    def has_permission(self, permission_code: str) -> bool:
        return any(grant.permission_code == permission_code for grant in self.permissions)

    def scope_for(self, permission_code: str) -> str | None:
        return next(
            (grant.data_scope for grant in self.permissions if grant.permission_code == permission_code),
            None,
        )


def load_account_context(session: Session, account_id: int) -> AccountContext | None:
    account = session.execute(
        text("""
            SELECT a.account_id, a.username, a.role_id,
                   r.role_code, r.role_name, r.subject_type,
                   COALESCE(CASE r.subject_type
                       WHEN 'STAFF' THEN f.staff_name
                       WHEN 'PERSONAL' THEN u.real_name
                       WHEN 'ENTERPRISE' THEN e.enterprise_name
                   END, a.username) AS display_name,
                   CASE WHEN f.employment_status = 'ACTIVE' THEN f.staff_id END AS staff_id,
                   CASE WHEN u.status = 'ACTIVE' THEN u.user_id END AS user_id,
                   CASE WHEN e.status = 'ACTIVE' THEN e.enterprise_id END AS enterprise_id
            FROM dbo.SysAccount AS a
            JOIN dbo.SysRole AS r ON r.role_id = a.role_id AND r.status = 1
            LEFT JOIN dbo.StaffProfile AS f ON f.account_id = a.account_id
            LEFT JOIN dbo.UserProfile AS u ON u.account_id = a.account_id
            LEFT JOIN dbo.EnterpriseProfile AS e ON e.account_id = a.account_id
            WHERE a.account_id = :account_id AND a.status = 1
              AND (a.locked_until IS NULL OR a.locked_until <= SYSDATETIME())
        """),
        {"account_id": account_id},
    ).mappings().one_or_none()
    if account is None:
        return None
    subject = account["subject_type"]
    if ROLE_SUBJECTS.get(account["role_code"]) != subject:
        return None

    grants = session.execute(
        text("""
            SELECT p.permission_code, p.permission_name, p.module_code, p.action_code, rp.data_scope
            FROM dbo.RolePermission AS rp
            JOIN dbo.SysPermission AS p
              ON p.permission_id = rp.permission_id AND p.status = 1
            WHERE rp.role_id = :role_id AND rp.status = 1
            ORDER BY p.permission_code
        """),
        {"role_id": account["role_id"]},
    ).mappings().all()
    return AccountContext(
        account_id=int(account["account_id"]),
        username=account["username"],
        role_id=int(account["role_id"]),
        role_code=account["role_code"],
        role_name=account["role_name"],
        subject_type=account["subject_type"],
        display_name=account["display_name"],
        staff_id=account["staff_id"] if subject == "STAFF" else None,
        user_id=account["user_id"] if subject == "PERSONAL" else None,
        enterprise_id=account["enterprise_id"] if subject == "ENTERPRISE" else None,
        permissions=tuple(PermissionGrant(**dict(grant)) for grant in grants),
    )
