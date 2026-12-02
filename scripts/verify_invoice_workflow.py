"""Approved invoice receipt lifecycle. New records only, all writes roll back."""
import json
import os
import re
from datetime import timedelta
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows, assert_original_rows
from verify_settlement_carryovers import build_scenario


def run():
    os.environ.update(EV_SETTLEMENT_GENERATION_ENABLED='1', EV_SETTLEMENT_CONFIRMATION_ENABLED='1', EV_SETTLEMENT_INVOICES_ENABLED='1')
    engine = create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'
        sql = (Path(__file__).resolve().parents[1]/'04_SQL脚本与数据库实施/sql/routines/d_flows.sql').read_text(encoding='utf-8')
        for name in ('usp_RegisterInvoice', 'usp_ApplyRedFlush', 'usp_ApproveRedFlush'):
            expected = 'CREATE PROCEDURE dbo.'+name+sql.split('CREATE PROCEDURE dbo.'+name, 1)[1].split('\nGO', 1)[0]
            actual = c.execute(text('SELECT OBJECT_DEFINITION(OBJECT_ID(:name))'), {'name': 'dbo.'+name}).scalar_one()
            def normalize(v):
                v = v.replace('\r\n', '\n')
                return ''.join(re.sub(r'--[^\n]*', '', v[v.index('CREATE PROCEDURE'):]).split())
            assert normalize(actual) == normalize(expected), 'Installed routine differs: '+name
        before = original_rows(c)
        accounts = dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03','demo_engineer_r02','B_DEMO_USER01','B_DEMO_ENT01')")).all())
        c.rollback()
        tx = c.begin()
        try:
            app = create_app(session_factory=lambda: Session(bind=c, join_transaction_mode='create_savepoint'))
            with TestClient(app, raise_server_exceptions=False) as client:
                def h(name):
                    return {'Authorization': 'Bearer '+app.state.token_service.create(accounts[name])[0]}
                service, admin = h('demo_settlement_r03'), h('demo_admin_r01')
                sample = build_scenario(c, client, app, accounts)
                sid = sample['bills']['202608']
                base = f'/api/settlement-invoices/{sid}'
                def get(who=service):
                    r = client.get(base, headers=who)
                    assert r.status_code == 200, r.text
                    return r.json()
                def post(path, body, who=service, status=200):
                    r = client.post(path, headers=who, json=body)
                    assert r.status_code == status, f'{path}: {r.status_code} {r.text}'
                    return r.json() if status != 500 else None
                now = c.execute(text('SELECT SYSDATETIME()')).scalar_one()
                blue_at = now-timedelta(days=1)
                def receipt(amount='4.00', no=None, who=service):
                    return {'context_hash': get(who)['context_hash'], 'request_id': str(uuid4()), 'invoice_no': no or 'WEB-TEST-'+uuid4().hex,
                            'invoice_title': '独立验收平台购方', 'tax_number': 'TESTONLY', 'amount': amount, 'issued_at': blue_at.isoformat(),
                            'evidence': '虚构验收凭据BLUE-01：仅用于本次事务回滚验证', 'verified': True}
                def pending(iid):
                    return {'context_hash': get()['context_hash'], 'request_id': str(uuid4()), 'reason': '验收原票抬头有误，整张红冲', 'evidence': '虚构核对单RED-01，关联原票整张金额'}
                def decision(approved=True):
                    result = {'context_hash': get(admin)['context_hash'], 'request_id': str(uuid4()), 'decision': 'APPROVED' if approved else 'REJECTED',
                              'opinion': '验收核对通过' if approved else '依据不充分，退回核实', 'evidence': '虚构验收红票核对单，不涉及真实税务渠道'}
                    if approved:
                        result.update(invoice_no='WEB-RED-'+uuid4().hex, issued_at=(blue_at+timedelta(hours=1)).isoformat(), verified=True)
                    return result
                first_body = receipt()
                os.environ['EV_SETTLEMENT_INVOICES_ENABLED'] = '0'
                post(base+'/blue', first_body, status=503)
                os.environ['EV_SETTLEMENT_INVOICES_ENABLED'] = '1'
                assert get()['can_register_blue']
                for name in ('demo_admin_r01', 'demo_engineer_r02', 'B_DEMO_USER01', 'B_DEMO_ENT01'):
                    post(base+'/blue', first_body, h(name), 403)
                assert client.post(base+'/blue', json=first_body).status_code == 401
                post(base+'/blue', {**first_body, 'issued_at': (now+timedelta(days=1)).isoformat()}, status=422)
                post(base+'/blue', {**first_body, 'amount': '13.21'}, status=409)
                # Another connection contends for the actual statement mutex.
                with engine.connect() as competing:
                    competing.execute(text("DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=:key,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=0; SELECT @r"), {'key': 'invoice-statement:'+str(sid)}).scalar_one()
                    post(base+'/blue', first_body, status=409)
                    competing.rollback()
                first = post(base+'/blue', first_body)['invoice_id']
                snapshot = next(r for r in get()['items'] if r['invoice_id'] == first)
                assert get()['invoice_balance'] == '9.20' and snapshot['verified_record'] and snapshot['can_request_red']
                assert post(base+'/blue', first_body)['is_idempotent']
                post(base+'/blue', {**first_body, 'amount': '3'}, status=409)
                post(base+'/blue', {**receipt(), 'invoice_no': first_body['invoice_no']}, status=409)
                post(base+'/blue', {**first_body, 'request_id': str(uuid4()), 'invoice_no': 'STALE-TEST'}, status=409)
                second_body = receipt('9.20')
                with patch('evplatform.web.settlement_invoice_write_routes.audit', side_effect=RuntimeError('audit fault')):
                    post(base+'/blue', second_body, status=500)
                assert len(get()['items']) == 1 and get()['invoice_balance'] == '9.20'
                second = post(base+'/blue', second_body)['invoice_id']
                assert get()['summary']['status'] == 2 and get()['invoice_balance'] == '0.00'
                assert next(r for r in get()['items'] if r['invoice_id'] == first) == snapshot
                print('PASS partial/full verified blue receipts, actual time, stale/over-limit/duplicate/idempotent/gate/roles and competing mutex')

                path = base+f'/blue/{first}/red'
                request_body = pending(first)
                with patch('evplatform.web.settlement_invoice_write_routes.audit', side_effect=RuntimeError('audit fault')):
                    post(path, request_body, status=500)
                assert len(get()['items']) == 2 and get()['invoice_balance'] == '0.00'
                red = post(path, request_body)['invoice_id']
                assert post(path, request_body)['is_idempotent']
                post(path, pending(first), status=409)
                assert get()['pending_red_count'] == 1 and get()['invoice_balance'] == '0.00'
                review_path = base+f'/red/{red}/decision'
                approve = decision()
                post(review_path, {k: v for k, v in approve.items() if k not in ('invoice_no', 'issued_at', 'verified')}, admin, 422)
                post(review_path, {**approve, 'issued_at': (blue_at-timedelta(days=1)).isoformat()}, admin, 422)
                post(review_path, {**approve, 'invoice_no': first_body['invoice_no']}, admin, 409)
                post(review_path, approve, service, 403)
                c.execute(text('UPDATE dbo.SettlementInvoice SET created_by=:actor WHERE invoice_id=:id'), {'actor': accounts['demo_admin_r01'], 'id': int(red)})
                post(review_path, decision(), admin, 403)
                c.execute(text('UPDATE dbo.SettlementInvoice SET created_by=:actor WHERE invoice_id=:id'), {'actor': accounts['demo_settlement_r03'], 'id': int(red)})
                with patch('evplatform.web.settlement_invoice_write_routes.audit', side_effect=RuntimeError('audit fault')):
                    post(review_path, approve, admin, 500)
                assert get()['pending_red_count'] == 1 and get()['effective_amount'] == '13.20'
                post(review_path, approve, admin)
                assert post(review_path, approve, admin)['is_idempotent']
                assert get()['summary']['status'] == 1 and get()['invoice_balance'] == '4.00'
                assert get()['summary']['payable_amount'] == '13.20' and get()['effective_amount'] == '9.20'
                assert next(r for r in get()['items'] if r['invoice_id'] == first)['invoice_no'] == snapshot['invoice_no']
                post(path, pending(first), status=409)
                post(review_path, decision(), admin, 409)
                print('PASS pending red no deduction, independent verified receipt approval, no self-review, original retained and exact balance restored')

                second_path = base+f'/blue/{second}/red'
                second_red = post(second_path, pending(second))['invoice_id']
                rejection = decision(False)
                with patch('evplatform.web.settlement_invoice_write_routes.audit', side_effect=RuntimeError('audit fault')):
                    post(base+f'/red/{second_red}/decision', rejection, admin, 500)
                assert get()['pending_red_count'] == 1
                post(base+f'/red/{second_red}/decision', rejection, admin)
                assert get()['pending_red_count'] == 0 and get()['invoice_balance'] == '4.00'
                post(second_path, pending(second))
                assert get()['pending_red_count'] == 1 and len(get()['history']) == 7
                # A history-free seed invoice cannot be changed through this workflow.
                legacy = client.get('/api/settlement-invoices/24', headers=service).json()
                assert legacy['write_blockers'] and not legacy['can_register_blue']
                assert all(not r['can_request_red'] for r in legacy['items'])
                c.execute(text('UPDATE dbo.SettlementStatement SET assigned_account_id=:actor WHERE settlement_id=:id'), {'actor': accounts['demo_admin_r01'], 'id': sid})
                post(base+'/blue', receipt(who=admin), status=404)
                assert client.get('/api/v1/settlement-invoices/'+str(sid), headers=admin).status_code == 200
                print('PASS rejection/reapply and immutable history, audit failures fully roll back, legacy read-only and assignment loss denied')
        finally:
            if tx.is_active:
                tx.rollback()
        assert assert_original_rows(c, before) == {}
        print('PASS all new invoice scenarios rolled back; every original business row unchanged')
    engine.dispose()


if __name__ == '__main__':
    run()
