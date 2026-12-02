"""User-approved independent EV_WEB_TEST reviewer; never restores old accounts."""
import argparse
import json
import secrets
from pathlib import Path
from sqlalchemy import text
from evplatform.auth import hash_password,generate_salt,verify_password
from evplatform.db import create_engine_from_env

NAME='demo_price_reviewer_r01'
FILE=Path(__file__).resolve().parents[1]/'.local/price-reviewer-credential.json'

def run(apply=False):
    engine=create_engine_from_env()
    with engine.connect() as c:
        tx=c.begin()
        try:
            assert c.execute(text('SELECT DB_NAME()')).scalar_one()=='EV_WEB_TEST'
            old=c.execute(text('SELECT account_id,password_hash,status FROM dbo.SysAccount WITH (UPDLOCK,HOLDLOCK) WHERE username=:name'),{'name':NAME}).mappings().one_or_none()
            if old:
                assert FILE.exists(),'Existing account; do not reset without approval'
                credential=json.loads(FILE.read_text(encoding='utf-8'))
                assert verify_password(credential['password'],old['password_hash']) and old['status']==1,'Existing account changed; inspect first'
                assert c.execute(text("SELECT log_id FROM dbo.OperationLog WHERE object_type='SysAccount' AND object_id=:id AND action_code='CREATE_REVIEW_FIXTURE'"),{'id':str(old['account_id'])}).first()
                print('Existing dedicated reviewer preserved; no reset');return
            password='EVReview-'+secrets.token_urlsafe(12)
            role=c.execute(text("SELECT role_id FROM dbo.SysRole WHERE role_code='R01' AND status=1")).scalar_one()
            actor=c.execute(text("SELECT account_id FROM dbo.SysAccount WHERE username='demo_admin_r01' AND status=1")).scalar_one()
            id=c.execute(text('INSERT dbo.SysAccount(username,password_hash,role_id) OUTPUT inserted.account_id VALUES(:name,:hash,:role)'),
                {'name':NAME,'hash':hash_password(password,generate_salt()),'role':role}).scalar_one()
            c.execute(text("""INSERT dbo.OperationLog(module_code,object_type,object_id,action_code,actor_type,actor_account_id,occurred_at,after_data)
                VALUES('R','SysAccount',:id,'CREATE_REVIEW_FIXTURE','HUMAN',:actor,SYSDATETIME(),:data)"""),
                {'id':str(id),'actor':actor,'data':json.dumps({'username':NAME,'purpose':'user-approved independent reviewer acceptance; no existing account changes'})})
            if apply:
                tx.commit()
                FILE.parent.mkdir(exist_ok=True)
                FILE.write_text(json.dumps({'username':NAME,'password':password},ensure_ascii=False),encoding='utf-8')
                print('Created dedicated reviewer; credential saved only in ignored .local directory')
            else:
                tx.rollback();print('PASS dry run; account and audit rolled back')
        finally:
            if tx.is_active:tx.rollback()
    engine.dispose()

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--apply',action='store_true');run(p.parse_args().apply)
