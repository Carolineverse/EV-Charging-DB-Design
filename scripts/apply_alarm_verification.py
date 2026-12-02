"""Approved additive migration. Default is a complete rollback rehearsal."""
import argparse
from pathlib import Path
from sqlalchemy import text
from evplatform.db import create_engine_from_env
from create_difference_acceptance_fixture import original_rows


def run(apply=False):
    script=(Path(__file__).resolve().parents[1]/'docs/review/告警核查记录与独立复核_待审批.sql').read_text(encoding='utf-8-sig')
    switch='DECLARE @ExecuteApprovedMigration bit = 0;'
    assert script.count(switch)==1
    script=script.replace(switch,'DECLARE @ExecuteApprovedMigration bit = 1;')
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=original_rows(c);c.rollback();tx=c.begin()
        try:
            c.exec_driver_sql(script)
            after=original_rows(c)
            assert set(after)-set(before)=={'AlarmVerification','AlarmVerificationReview'}
            for table,(keys,rows) in before.items():
                assert after[table][0]==keys
                assert all(after[table][1].get(key)==value for key,value in rows.items()),table
                expected=1 if table in ('SysPermission','RolePermission') else 0
                assert len(after[table][1])-len(rows)==expected,table
            assert not after['AlarmVerification'][1] and not after['AlarmVerificationReview'][1]
            if apply:tx.commit()
            else:
                tx.rollback();assert original_rows(c)==before
            print('PASS '+('applied' if apply else 'rollback rehearsal')+': two empty tables, one permission and R01 grant; every original row preserved')
        finally:
            if tx.is_active:tx.rollback()
    engine.dispose()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true')
    run(parser.parse_args().apply)
