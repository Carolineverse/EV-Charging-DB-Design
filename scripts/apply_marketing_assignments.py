"""Approved constraint extension only. Rehearsal receipt required to apply."""
import argparse
import hashlib
import json
from sqlalchemy import text
from evplatform.db import create_engine_from_env
from apply_settlement_supplements import ROOT
from apply_supplement_returns import snapshot
from verify_marketing_workflow import SCRIPT, install, verify

RECEIPT = ROOT / '.local/marketing-assignment-rehearsal.json'


def definitions(c):
    return dict(c.execute(text('''SELECT o.name,OBJECT_DEFINITION(o.object_id) FROM sys.objects o
        WHERE o.is_ms_shipped=0 AND o.type IN ('C','P','V','TR','FN','IF','TF') ORDER BY o.name''')).all())


def run(mode):
    engine = create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'
        before = snapshot(c); old = definitions(c)
        assert "'PROMOTION'" not in old['CK_ServiceCaseAssignment_type'], 'Already installed; inspect instead of repeating'
        evidence = {'script': hashlib.sha256(SCRIPT.read_bytes()).hexdigest(), 'rows': hashlib.sha256(repr(before).encode()).hexdigest(), 'definitions': hashlib.sha256(repr(old).encode()).hexdigest()}
        if mode == 'plan': print('READ ONLY: extend one assignment constraint; no table, permission or row changes'); return
        if mode == 'apply': assert RECEIPT.exists() and json.loads(RECEIPT.read_text()) == evidence, 'Rehearse unchanged script and baseline before applying'
        c.rollback(); outer = c.begin()
        try:
            install(c)
            after = definitions(c)
            assert "'PROMOTION'" in after['CK_ServiceCaseAssignment_type']
            after['CK_ServiceCaseAssignment_type'] = old['CK_ServiceCaseAssignment_type']
            assert after == old and snapshot(c) == before, 'Unexpected database change'
            if mode == 'rehearse': verify(c)
            assert snapshot(c) == before
            if mode == 'apply': outer.commit()
            else:
                outer.rollback()
                assert snapshot(c) == before and definitions(c) == old
                RECEIPT.write_text(json.dumps(evidence), encoding='utf-8')
            print('PASS '+mode+': one assignment constraint extended; all old rows, tables, permissions, routines and views preserved')
        finally:
            if outer.is_active: outer.rollback()
    engine.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--rehearse', action='store_true'); modes.add_argument('--apply', action='store_true'); args = parser.parse_args()
    run('apply' if args.apply else 'rehearse' if args.rehearse else 'plan')
