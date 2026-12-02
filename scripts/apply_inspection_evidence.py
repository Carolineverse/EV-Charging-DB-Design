"""Read-only by default; explicitly approved schema-only rehearsal/application."""
import argparse
import hashlib
import json
from sqlalchemy import text
from evplatform.db import create_engine_from_env
from apply_settlement_supplements import ROOT,execute_batch
from apply_supplement_returns import snapshot

SCRIPT=ROOT/'docs/review/巡检证据与异常关联_待审批.sql'
RECEIPT=ROOT/'.local/inspection-evidence-rehearsal.json'
NEW={'DeviceInspectionEvidence','DeviceInspectionAlarm'}


def run(mode):
    sql=SCRIPT.read_text(encoding='utf-8');engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=snapshot(c)
        assert not NEW.intersection(before),'Objects already exist; inspect instead of repeating'
        evidence={'script_sha256':hashlib.sha256(sql.encode()).hexdigest(),'data_sha256':hashlib.sha256(repr(before).encode()).hexdigest()}
        if mode=='plan':
            print(json.dumps({'mode':'READ_ONLY','existing_tables':len(before),'new_tables':sorted(NEW),'old_inspection_cases':c.execute(text("SELECT COUNT(*) FROM dbo.DeviceAssetCase WHERE case_type='INSPECTION'")).scalar_one()},ensure_ascii=False));return
        if mode=='apply':assert RECEIPT.exists() and json.loads(RECEIPT.read_text(encoding='utf-8'))==evidence,'Rehearse the same script and unchanged data first'
        c.rollback();tx=c.begin()
        try:
            assert sql.count('DECLARE @ExecuteApprovedMigration bit=0;')==1
            execute_batch(c,sql.replace('DECLARE @ExecuteApprovedMigration bit=0;','DECLARE @ExecuteApprovedMigration bit=1;'))
            after=snapshot(c)
            assert set(after)-set(before)==NEW and all(after[k]==v for k,v in before.items())
            assert all(not after[k][1] for k in NEW)
            if mode=='apply':tx.commit()
            else:
                tx.rollback();assert snapshot(c)==before
                RECEIPT.parent.mkdir(exist_ok=True);RECEIPT.write_text(json.dumps(evidence),encoding='utf-8')
            print('PASS '+mode+': two empty inspection evidence tables; all original rows, structures and grants preserved')
        except Exception:
            if tx.is_active:tx.rollback()
            assert snapshot(c)==before
            raise
        finally:
            if tx.is_active:tx.rollback()
    engine.dispose()


if __name__=='__main__':
    parser=argparse.ArgumentParser();group=parser.add_mutually_exclusive_group();group.add_argument('--rehearse',action='store_true');group.add_argument('--apply',action='store_true');args=parser.parse_args()
    run('apply' if args.apply else 'rehearse' if args.rehearse else 'plan')
