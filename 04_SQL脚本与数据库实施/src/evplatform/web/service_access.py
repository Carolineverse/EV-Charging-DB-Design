"""Order-scoped service case authorization and safe monetary serialization."""
from decimal import Decimal
from fastapi import Depends, HTTPException
from sqlalchemy import text
from evplatform.web.dependencies import require_permission


def staff_permission(code,scope,role):
    def authorized(account=Depends(require_permission(code,scope,roles=(role,)))):
        if account.staff_id is None:
            raise HTTPException(403,'仅有效在职员工可以处理业务事项')
        return account
    return authorized

CASE_SCOPE="""EXISTS(SELECT 1 FROM dbo.ServiceCaseAssignment a WHERE a.case_type=:case_type
    AND a.case_id=CONVERT(varchar(50),o.order_id) AND a.assigned_account_id=:account
    AND a.effective_from<=SYSDATETIME() AND (a.effective_to IS NULL OR a.effective_to>SYSDATETIME()))"""

def case_order(session,order_id,account,case_type,lock=False):
    hint='WITH (UPDLOCK,HOLDLOCK)' if lock else ''
    row=session.execute(text(f'SELECT o.* FROM dbo.ChargingOrder o {hint} WHERE o.order_id=:id AND {CASE_SCOPE}'),{'id':order_id,'account':account.account_id,'case_type':case_type}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'事项不存在、未分派给当前账号或分派已失效')
    return row

def values(row):
    return {k:str(v) if isinstance(v,Decimal) or k.endswith('_id') and isinstance(v,int) else v for k,v in row.items()}
