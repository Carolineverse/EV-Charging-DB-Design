"""Read-only plan by default. Rehearsal/application require explicit approval."""
import argparse
import hashlib
import json
import re
from sqlalchemy import text
from evplatform.db import create_engine_from_env
from apply_settlement_supplements import ROOT,canonical,execute_batch

SCRIPT=ROOT/'docs/review/补结退回补正_待审批.sql'
RECEIPT=ROOT/'.local/supplement-return-rehearsal.json'


def trigger_body(source):
    match=re.search(r"EXEC sys.sp_executesql N'(CREATE (?:OR ALTER )?TRIGGER dbo\.tr_SettlementSupplement_AppliedImmutable[\s\S]*?)';",source)
    assert match,'Missing reviewed trigger'
    return match[1].replace("''", "'")


def snapshot(c):
    data={}
    for table in c.execute(text('SELECT name FROM sys.tables WHERE is_ms_shipped=0 ORDER BY name')).scalars().all():
        assert table.replace('_','').isalnum()
        columns=c.execute(text('SELECT name FROM sys.columns WHERE object_id=OBJECT_ID(:name) ORDER BY column_id'),{'name':'dbo.'+table}).scalars().all()
        rows=c.execute(text(f'SELECT * FROM dbo.[{table}]')).all()
        data[table]=(columns,sorted([tuple(r) for r in rows],key=repr))
    return data


def original_projection(c,before):
    for table,(columns,rows) in before.items():
        assert all(col.replace('_','').isalnum() for col in columns)
        names=','.join('['+col+']' for col in columns)
        actual=sorted([tuple(r) for r in c.execute(text(f'SELECT {names} FROM dbo.[{table}]'))],key=repr)
        assert actual==rows,'Original rows changed: '+table
    assert len(before)==c.execute(text('SELECT COUNT(*) FROM sys.tables WHERE is_ms_shipped=0')).scalar_one()


def baseline(c):
    assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
    assert c.execute(text("SELECT COL_LENGTH('dbo.SettlementSupplement','previous_supplement_id')")).scalar_one() is None,'Amendment exists; inspect, do not repeat'
    live=c.execute(text("SELECT OBJECT_DEFINITION(OBJECT_ID('dbo.tr_SettlementSupplement_AppliedImmutable'))")).scalar_one()
    old=(ROOT/'docs/review/迟到入账补结结构_待审批.sql').read_text(encoding='utf-8')
    assert live and canonical(live)==canonical(trigger_body(old)),'Unexpected prior trigger; inspect first'
    status=c.execute(text("""SELECT definition FROM sys.check_constraints WHERE parent_object_id=OBJECT_ID('dbo.SettlementSupplement')
        AND parent_column_id=COLUMNPROPERTY(OBJECT_ID('dbo.SettlementSupplement'),'status','ColumnId')""")).scalar_one()
    assert set(re.findall(r"'([A-Z]+)'",status))=={'PENDING','APPROVED','REJECTED','APPLIED'}


def run(mode):
    sql=SCRIPT.read_text(encoding='utf-8')
    digest=hashlib.sha256(sql.encode()).hexdigest()
    engine=create_engine_from_env()
    with engine.connect() as c:
        baseline(c)
        before=snapshot(c)
        ledger=[tuple(r) for r in c.execute(text('SELECT * FROM dbo.v_SettlementLedger ORDER BY settlement_id'))]
        evidence={'script_sha256':digest,'data_sha256':hashlib.sha256(repr(before).encode()).hexdigest()}
        if mode=='plan':
            print(json.dumps({'mode':'READ_ONLY','tables':len(before),'supplement_records':len(before['SettlementSupplement'][1]),'new_columns':['previous_supplement_id','submission_number','returned_by','returned_at','return_reason'],'script_sha256':digest},ensure_ascii=False))
            return
        if mode=='apply':assert RECEIPT.exists() and json.loads(RECEIPT.read_text(encoding='utf-8'))==evidence,'Rehearse the same script and unchanged data first'
        c.rollback();tx=c.begin()
        try:
            assert sql.count('DECLARE @ExecuteApprovedMigration bit=0;')==1
            execute_batch(c,sql.replace('DECLARE @ExecuteApprovedMigration bit=0;','DECLARE @ExecuteApprovedMigration bit=1;'))
            original_projection(c,before)
            assert [tuple(r) for r in c.execute(text('SELECT * FROM dbo.v_SettlementLedger ORDER BY settlement_id'))]==ledger
            for row in c.execute(text('SELECT previous_supplement_id,submission_number,returned_by,returned_at,return_reason FROM dbo.SettlementSupplement')):
                assert tuple(row)==(None,1,None,None,None)
            live=c.execute(text("SELECT OBJECT_DEFINITION(OBJECT_ID('dbo.tr_SettlementSupplement_AppliedImmutable'))")).scalar_one()
            assert canonical(live)==canonical(trigger_body(sql))
            if mode=='apply':tx.commit()
            else:
                tx.rollback();assert snapshot(c)==before
                RECEIPT.parent.mkdir(exist_ok=True);RECEIPT.write_text(json.dumps(evidence),encoding='utf-8')
            print('PASS '+mode+': five metadata columns and return/resubmission protection; all original columns, ledger amounts, tables and grants unchanged')
        except Exception:
            if tx.is_active:tx.rollback()
            assert snapshot(c)==before
            baseline(c)
            print('PASS failed attempt rolled back; prior schema and every original row verified unchanged')
            raise
        finally:
            if tx.is_active:tx.rollback()
    engine.dispose()


if __name__=='__main__':
    parser=argparse.ArgumentParser();group=parser.add_mutually_exclusive_group();group.add_argument('--rehearse',action='store_true');group.add_argument('--apply',action='store_true');args=parser.parse_args()
    run('apply' if args.apply else 'rehearse' if args.rehearse else 'plan')
