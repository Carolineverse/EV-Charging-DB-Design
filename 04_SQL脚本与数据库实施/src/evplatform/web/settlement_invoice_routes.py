"""Operator-to-platform invoice evidence. No tax-channel integration."""
import hashlib
import json
import os
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy import text

from evplatform.web.dependencies import current_account, get_session
from evplatform.web.service_access import values

router = APIRouter()
State = Literal['ALL', 'NEEDS_INVOICE', 'INVOICED', 'RED_PENDING', 'CHECK']


def reader(account=Depends(current_account)):
    code, scope = ('INVOICE_RED_APPROVE', 'ALL') if account.role_code == 'R01' else ('INVOICE_ISSUE', 'ASSIGNED')
    if account.role_code not in ('R01', 'R03') or account.staff_id is None or account.scope_for(code) != scope:
        raise HTTPException(403, '没有对应范围的运营商票据权限')
    return account


SOURCE = '''FROM dbo.SettlementStatement s
    JOIN dbo.v_SettlementLedger v ON v.settlement_id=s.settlement_id
    OUTER APPLY (SELECT COALESCE(SUM(CASE WHEN i.status IN (1,-1) THEN i.amount ELSE 0 END),0) effective_amount,
        COUNT(*) invoice_count,COUNT(CASE WHEN i.status=0 THEN 1 END) pending_red_count
        FROM dbo.SettlementInvoice i WHERE i.settlement_id=s.settlement_id) b
    WHERE (:all=1 OR s.assigned_account_id=:actor)
      AND (s.status IN (1,2) OR b.invoice_count>0)'''


def assessment(header, invoices):
    """Keep the signed ledger, including anomalies; never clamp a bad balance."""
    effective = sum((r['amount'] for r in invoices if r['status'] in (1, -1)), Decimal('0'))
    balance = header['payable_amount'] - effective
    issues = []
    originals = {r['invoice_id']: r for r in invoices}
    red_counts = {}
    for row in invoices:
        status, amount = row['status'], row['amount']
        if status not in (-1, 0, 1, 2, 3):
            issues.append('存在无法识别的票据状态')
        if status in (1, -1) and (not (row['invoice_no'] or '').strip() or row['issued_at'] is None):
            issues.append('已开票记录缺少票号或开具时间')
        if status == 1 and (amount <= 0 or row['original_invoice_id'] is not None):
            issues.append('蓝票金额或原票关联异常')
        if status in (0, -1) or row['original_invoice_id'] is not None:
            original = originals.get(row['original_invoice_id'])
            if original is None or original['status'] != 1 or original['amount'] <= 0 or amount != -original['amount']:
                issues.append('红冲记录与本账单原蓝票不匹配')
            if not (row['red_reason'] or '').strip():
                issues.append('红冲记录缺少原因')
        if status == -1:
            red_counts[row['original_invoice_id']] = red_counts.get(row['original_invoice_id'], 0) + 1
            if row['approved_by'] is None or row['approved_at'] is None or row['approved_by'] == row['created_by']:
                issues.append('红票缺少独立审批依据')
    if any(n > 1 for n in red_counts.values()):
        issues.append('同一蓝票存在重复有效红冲')
    if effective < 0 or balance < 0:
        issues.append('有效票据金额超出结算范围')
    if header['status'] not in (0, 1, 2, 3):
        issues.append('结算状态待核实')
    if header['status'] in (0, 3) and invoices:
        issues.append('未确认或已作废账单存在票据记录')
    if header['status'] == 2 and balance != 0:
        issues.append('已完成账单的票据净额未覆盖应结金额')
    if header['status'] == 1 and balance == 0:
        issues.append('票据已足额，账单仍待补票')
    return {'effective_amount': str(effective), 'invoice_balance': str(balance),
            'pending_red_count': sum(r['status'] == 0 for r in invoices), 'issues': list(dict.fromkeys(issues))}


@router.get('/settlement-invoices')
def listing(state: State = 'ALL', keyword: str = Query('', max_length=80),
            page: int = Query(1, ge=1, le=1000000), size: int = Query(20, ge=1, le=100),
            account=Depends(reader), session=Depends(get_session)):
    params = {'all': int(account.role_code == 'R01'), 'actor': account.account_id,
              'keyword': keyword.strip(), 'offset': (page-1)*size, 'size': size}
    # Literal substring matching: user '%' and '_' are not SQL wildcards.
    source = SOURCE + ''' AND (:keyword='' OR CHARINDEX(:keyword,v.station_name)>0
        OR CHARINDEX(:keyword,v.operator_name)>0 OR :keyword=CONVERT(varchar(50),s.settlement_id))'''
    predicates = {
        'ALL': '',
        'NEEDS_INVOICE': ' AND s.status=1 AND v.payable_amount>b.effective_amount',
        'INVOICED': ' AND s.status=2 AND v.payable_amount=b.effective_amount',
        'RED_PENDING': ' AND b.pending_red_count>0',
        'CHECK': ''' AND (b.effective_amount<0 OR b.effective_amount>v.payable_amount
            OR (s.status=2 AND b.effective_amount<>v.payable_amount)
            OR (s.status IN (0,3) AND b.invoice_count>0)
            OR (s.status=1 AND b.effective_amount=v.payable_amount))''',
    }
    source += predicates[state]
    total = session.execute(text('SELECT COUNT(*) '+source), params).scalar_one()
    rows = session.execute(text('''SELECT s.settlement_id,s.period_month,s.status,v.station_name,v.operator_name,
        v.payable_amount,b.effective_amount,v.payable_amount-b.effective_amount invoice_balance,
        b.invoice_count,b.pending_red_count '''+source+'''
        ORDER BY s.period_month DESC,s.settlement_id DESC OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY'''), params).mappings().all()
    return {'items': [values(r) for r in rows], 'total': total, 'page': page, 'size': size}


def enabled(session):
    return os.getenv('EV_SETTLEMENT_INVOICES_ENABLED') == '1' and session.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, default=str, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def context(session, settlement_id, account, write=False):
    args = {'id': settlement_id, 'all': int(account.role_code == 'R01'), 'actor': account.account_id}
    hint = 'UPDLOCK,HOLDLOCK' if write else 'HOLDLOCK'
    header = session.execute(text(f'''SELECT s.settlement_id,s.period_month,s.status,s.confirmed_at,s.assigned_account_id,v.station_name,
        v.operator_name,v.payable_amount FROM dbo.SettlementStatement s WITH({hint})
        JOIN dbo.v_SettlementLedger v ON v.settlement_id=s.settlement_id
        WHERE s.settlement_id=:id AND (:all=1 OR s.assigned_account_id=:actor)
          AND (s.status IN (1,2) OR EXISTS(SELECT 1 FROM dbo.SettlementInvoice i WHERE i.settlement_id=s.settlement_id))'''), args).mappings().one_or_none()
    if header is None:
        raise HTTPException(404, '结算单尚未确认、不存在或不在获派范围内')
    rows = session.execute(text(f'''SELECT i.* FROM dbo.SettlementInvoice i WITH({hint})
        WHERE i.settlement_id=:id ORDER BY i.created_at,i.invoice_id'''), args).mappings().all()
    info = assessment(header, rows)
    events = session.execute(text('''SELECT l.log_id,l.object_id,l.action_code,l.actor_account_id,l.occurred_at,l.after_data,a.username actor_name
        FROM dbo.OperationLog l LEFT JOIN dbo.SysAccount a ON a.account_id=l.actor_account_id
        WHERE l.module_code='D' AND l.object_type='INVOICE_WEB'
          AND JSON_VALUE(CASE WHEN ISJSON(l.after_data)=1 THEN l.after_data ELSE N'{}' END,'$.settlement_id')=CONVERT(varchar(50),:id)
        ORDER BY l.log_id'''), args).mappings().all()
    history = [{**values(r), 'data': json.loads(r['after_data'])} for r in events]
    for event in history:
        event.pop('after_data', None)
    latest = {str(r['object_id']): r for r in history}
    originals = {r['invoice_id']: r for r in rows}
    writable = enabled(session)
    managed = {r['invoice_id']: str(r['invoice_id']) in latest and
               fingerprint(latest[str(r['invoice_id'])]['data'].get('after', {}).get('invoice')) == fingerprint(values(r)) for r in rows}
    blockers = list(info['issues'])
    if any(not managed[r['invoice_id']] for r in rows):
        blockers.append('历史票据缺少本流程核验依据，仅供查询')
    if header['status'] not in (1, 2):
        blockers.append('账单未确认或已作废')
    staff = account.staff_id is not None
    can_write = writable and staff and not blockers
    items = []
    for row in rows:
        original = originals.get(row['original_invoice_id'])
        items.append({**values(row), 'verified_record': bool(managed[row['invoice_id']]),
            'can_request_red': bool(can_write and account.role_code == 'R03' and account.scope_for('INVOICE_RED_FLUSH') == 'ASSIGNED'
                and row['status'] == 1 and not any(r['original_invoice_id'] == row['invoice_id'] and r['status'] in (0, -1) for r in rows)),
            'can_review': bool(can_write and account.role_code == 'R01' and account.scope_for('INVOICE_RED_APPROVE') == 'ALL'
                and row['status'] == 0 and row['created_by'] != account.account_id and original and managed[original['invoice_id']])})
    return {'summary': values(header), **info, 'items': items, 'history': history,
            'server_time': session.execute(text('SELECT SYSDATETIME()')).scalar_one(),
            'context_hash': fingerprint({'header': dict(header), 'invoices': [dict(r) for r in rows], 'history': history, 'actor': account.account_id}),
            'write_blockers': blockers, 'writes_enabled': writable,
            'can_register_blue': bool(can_write and account.role_code == 'R03' and account.scope_for('INVOICE_ISSUE') == 'ASSIGNED'
                and header['status'] == 1 and Decimal(info['invoice_balance']) > 0)}


@router.get('/settlement-invoices/{settlement_id}')
def detail(settlement_id: int = Path(gt=0, lt=2**63), account=Depends(reader), session=Depends(get_session)):
    return context(session, settlement_id, account)
