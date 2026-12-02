"""Explicitly approved, one read permission only; rehearse before apply."""
import argparse
import hashlib
import json
from sqlalchemy import text
from evplatform.db import create_engine_from_env
from apply_settlement_supplements import ROOT,execute_batch
from apply_supplement_returns import snapshot
from verify_coupon_wallet import verify

SCRIPT=ROOT/'docs/review/车主本人优惠券查看权限_待审批.sql'
RECEIPT=ROOT/'.local/coupon-view-rehearsal.json'


def verify_delta(c,before):
    after=snapshot(c)
    assert set(after)==set(before)
    columns,rows=after['SysPermission'];index=columns.index('permission_code')
    added=[row for row in rows if row[index]=='COUPON_VIEW_SELF'];assert len(added)==1
    permission=added[0][columns.index('permission_id')]
    grant_columns,grants=after['RolePermission'];pid=grant_columns.index('permission_id')
    new_grants=[row for row in grants if row[pid]==permission];assert len(new_grants)==1
    role=c.execute(text("SELECT role_id FROM dbo.SysRole WHERE role_code='R04'")).scalar_one()
    grant=new_grants[0]
    assert grant[grant_columns.index('role_id')]==role and grant[grant_columns.index('data_scope')]=='SELF' and grant[grant_columns.index('status')]==1
    after['SysPermission']=(columns,[row for row in rows if row!=added[0]])
    after['RolePermission']=(grant_columns,[row for row in grants if row!=grant])
    assert after==before,'Unexpected old data or schema change'


def run(mode):
    sql=SCRIPT.read_text(encoding='utf-8');engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        assert not c.execute(text("SELECT 1 FROM dbo.SysPermission WHERE permission_code='COUPON_VIEW_SELF'")).first(),'Already installed; inspect instead of repeating'
        before=snapshot(c)
        evidence={'script_sha256':hashlib.sha256(sql.encode()).hexdigest(),'data_sha256':hashlib.sha256(repr(before).encode()).hexdigest()}
        if mode=='plan':print('READ ONLY: one R04 SELF permission and grant; no new tables or coupon writes');return
        if mode=='apply':assert RECEIPT.exists() and json.loads(RECEIPT.read_text(encoding='utf-8'))==evidence,'Rehearse the same script and unchanged baseline first'
        c.rollback();transaction=c.begin()
        try:
            execute_batch(c,sql.replace('DECLARE @ExecuteApprovedMigration bit=0;','DECLARE @ExecuteApprovedMigration bit=1;'))
            verify_delta(c,before)
            if mode=='rehearse':verify(c);verify_delta(c,before)
            if mode=='apply':transaction.commit()
            else:
                transaction.rollback();assert snapshot(c)==before
                RECEIPT.write_text(json.dumps(evidence),encoding='utf-8')
            print('PASS '+mode+': exact permission/grant delta; original rows and schema preserved')
        except Exception:
            if transaction.is_active:transaction.rollback()
            assert snapshot(c)==before
            raise
        finally:
            if transaction.is_active:transaction.rollback()
    engine.dispose()


if __name__=='__main__':
    parser=argparse.ArgumentParser();group=parser.add_mutually_exclusive_group();group.add_argument('--rehearse',action='store_true');group.add_argument('--apply',action='store_true');args=parser.parse_args()
    run('apply' if args.apply else 'rehearse' if args.rehearse else 'plan')
