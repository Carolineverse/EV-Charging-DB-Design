"""Approved supplements: default rollback rehearsal; --apply requires passed acceptance."""
import argparse
from pathlib import Path
import re
from sqlalchemy import text
from evplatform.db import create_engine_from_env
from create_difference_acceptance_fixture import original_rows

ROOT=Path(__file__).resolve().parents[1]


def canonical(value):
    value=re.sub(r'--[^\n]*','',value.replace('\r\n','\n'))
    value=re.sub(r'CREATE\s+(?:OR\s+ALTER\s+)?','CREATE ',value,flags=re.I)
    return ''.join(value.split()).rstrip(';')


def execute_batch(c,sql):
    # ODBC batches can return multiple completion/error results. Consume all of
    # them before another command; do not discard a late DDL error or COMMIT.
    cursor=c.connection.driver_connection.cursor()
    try:
        cursor.execute(sql)
        while cursor.nextset():pass
    finally:cursor.close()


def refund_guard_body(original):
    guard=original.replace('CREATE PROCEDURE','CREATE OR ALTER PROCEDURE',1)
    assert guard.count('s.platform_rate')==1 and guard.count('FROM dbo.SettlementDetail d')==1
    return guard.replace('s.platform_rate','d.platform_rate').replace('FROM dbo.SettlementDetail d','FROM dbo.v_SettlementOrderIncome d')


def install(c):
    assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
    views=(ROOT/'04_SQL脚本与数据库实施/sql/views/d_views.sql').read_text(encoding='utf-8')
    old_view=views.split('CREATE VIEW dbo.v_SettlementLedger',1)[1].split('\nGO',1)[0]
    live=c.execute(text("SELECT OBJECT_DEFINITION(OBJECT_ID('dbo.v_SettlementLedger'))")).scalar_one()
    assert canonical(live)==canonical('CREATE VIEW dbo.v_SettlementLedger'+old_view), 'Ledger definition differs; inspect before migration'
    routines=(ROOT/'04_SQL脚本与数据库实施/sql/routines/d_flows.sql').read_text(encoding='utf-8')
    old='CREATE PROCEDURE dbo.usp_CheckSettlementRefundAmount'+routines.split('CREATE PROCEDURE dbo.usp_CheckSettlementRefundAmount',1)[1].split('\nGO',1)[0]
    actual=c.execute(text("SELECT OBJECT_DEFINITION(OBJECT_ID('dbo.usp_CheckSettlementRefundAmount'))")).scalar_one()
    assert canonical(actual)==canonical(old), 'Refund guard definition differs; inspect before migration'
    switch='DECLARE @ExecuteApprovedMigration bit=0;'
    schema=(ROOT/'docs/review/迟到入账补结结构_待审批.sql').read_text(encoding='utf-8-sig')
    assert schema.count(switch)==1
    execute_batch(c,schema.replace(switch,'DECLARE @ExecuteApprovedMigration bit=1;'))
    for name in ('v_SettlementOrderIncome','v_SettlementLedger'):
        execute_batch(c,(ROOT/f'docs/review/{name}_补结.sql').read_text(encoding='utf-8'))
    # Only replace the source of the original-order rate, retaining every existing
    # refund identity, direction, mutual-exclusion and aggregate cap check.
    execute_batch(c,refund_guard_body(actual))


def run(apply=False):
    engine=create_engine_from_env()
    with engine.connect() as c:
        before=original_rows(c)
        ledger=[dict(r) for r in c.execute(text('SELECT * FROM dbo.v_SettlementLedger ORDER BY settlement_id')).mappings().all()]
        c.rollback();tx=c.begin()
        try:
            install(c)
            after=original_rows(c)
            assert set(after)-set(before)=={'SettlementSupplement'}
            assert all(after[k]==v for k,v in before.items()) and not after['SettlementSupplement'][1]
            rows=[dict(r) for r in c.execute(text('SELECT * FROM dbo.v_SettlementLedger ORDER BY settlement_id')).mappings().all()]
            assert [{k:r[k] for k in ledger[0]} for r in rows]==ledger if ledger else not rows
            assert all(r['supplement_amount']==0 and r['supplement_count']==0 for r in rows)
            if apply:tx.commit()
            else:
                tx.rollback();assert original_rows(c)==before
            print('PASS '+('applied' if apply else 'rollback rehearsal')+': supplement table, per-order income view, ledger and refund rate guard; all original rows/amounts/grants unchanged')
        finally:
            if tx.is_active:tx.rollback()
    engine.dispose()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');run(parser.parse_args().apply)
