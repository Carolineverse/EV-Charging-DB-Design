"""Approved release-receipt infrastructure; does not publish any tariff."""
import argparse
from pathlib import Path
from sqlalchemy import text
from evplatform.db import create_engine_from_env
from create_difference_acceptance_fixture import original_rows


def run(apply=False):
    sql=(Path(__file__).resolve().parents[1]/'docs/review/公共价格发布结构_待审批.sql').read_text(encoding='utf-8-sig')
    switch='DECLARE @ExecuteApprovedMigration bit=0;'
    assert sql.count(switch)==1
    sql=sql.replace(switch,'DECLARE @ExecuteApprovedMigration bit=1;')
    engine=create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
        before=original_rows(c)
        sequences=set(c.execute(text('SELECT name FROM sys.sequences')).scalars().all())
        c.rollback();tx=c.begin()
        try:
            c.exec_driver_sql(sql)
            after=original_rows(c)
            assert set(after)-set(before)=={'PublicTariffPublication'}
            assert all(after[table]==rows for table,rows in before.items())
            assert not after['PublicTariffPublication'][1]
            assert set(c.execute(text('SELECT name FROM sys.sequences')).scalars().all())-sequences=={'PublicTariffVersionSequence'}
            assert c.execute(text("SELECT COUNT(*) FROM sys.triggers WHERE name='tr_PublicTariffPublication_Immutable' AND is_disabled=0")).scalar_one()==1
            if apply:tx.commit()
            else:
                tx.rollback();assert original_rows(c)==before
                assert set(c.execute(text('SELECT name FROM sys.sequences')).scalars().all())==sequences
            print('PASS '+('applied' if apply else 'rollback rehearsal')+': empty publication table, immutable receipt trigger and version sequence; all existing prices/orders/grants unchanged')
        finally:
            if tx.is_active:tx.rollback()
    engine.dispose()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');run(parser.parse_args().apply)
