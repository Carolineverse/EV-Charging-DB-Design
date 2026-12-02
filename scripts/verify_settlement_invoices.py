"""Real SQL/API invoice evidence checks; every fixture is rolled back."""
import os
from decimal import Decimal as D
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from evplatform.db import create_engine_from_env
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows, assert_original_rows
from verify_settlement_carryovers import build_scenario


def run():
    os.environ.update(EV_SETTLEMENT_GENERATION_ENABLED='1', EV_SETTLEMENT_CONFIRMATION_ENABLED='1')
    engine = create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'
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
                def get(url, who=service, **kw):
                    response = client.get(url, headers=who, **kw)
                    assert response.status_code == 200, response.text
                    return response.json()
                sample = build_scenario(c, client, app, accounts)
                sid = sample['bills']['202608']
                url = f'/api/settlement-invoices/{sid}'
                assert get(url)['invoice_balance'] == '13.20'
                assert get(url)['writes_enabled'] is False
                unconfirmed = sample['bills']['202609']
                assert client.get(f'/api/settlement-invoices/{unconfirmed}', headers=service).status_code == 404
                assert get('/api/settlement-invoices', params={'keyword': str(unconfirmed)})['total'] == 0
                for name in ('demo_engineer_r02', 'B_DEMO_USER01', 'B_DEMO_ENT01'):
                    assert client.get(url, headers=h(name)).status_code == 403
                assert client.get(url).status_code == 401
                assert client.post(url, headers=service, json={}).status_code == 405
                assert client.get('/api/settlement-invoices?state=bad', headers=service).status_code == 422
                assert client.get('/api/settlement-invoices?size=0', headers=service).status_code == 422
                assert client.get('/api/settlement-invoices/9223372036854775808', headers=service).status_code == 422
                assert get('/api/settlement-invoices?keyword=%')['total'] == 0

                def blue(amount):
                    number = 'READ-ONLY-TEST-'+uuid4().hex
                    c.execute(text('''EXEC dbo.usp_RegisterInvoice @settlement_id=:id,@invoice_no=:no,
                        @invoice_title=N'虚构验收购方',@tax_number='TEST',@amount=:amount,@created_by=:actor'''),
                        {'id': sid, 'no': number, 'amount': D(amount), 'actor': accounts['demo_settlement_r03']})
                    return c.execute(text('SELECT invoice_id FROM dbo.SettlementInvoice WHERE invoice_no=:no'), {'no': number}).scalar_one()
                first = blue('4.00')
                assert get(url)['effective_amount'] == '4.00' and get(url)['invoice_balance'] == '9.20'
                blue('9.20')
                assert get(url)['summary']['status'] == 2 and not get(url)['issues']
                assert get('/api/settlement-invoices', params={'keyword': str(sid), 'state': 'INVOICED'})['total'] == 1
                c.execute(text("EXEC dbo.usp_ApplyRedFlush @original_invoice_id=:id,@red_reason=N'回滚验收整张红冲',@created_by=:actor"),
                          {'id': first, 'actor': accounts['demo_settlement_r03']})
                red = c.execute(text('SELECT invoice_id FROM dbo.SettlementInvoice WHERE original_invoice_id=:id'), {'id': first}).scalar_one()
                pending = get(url)
                assert pending['pending_red_count'] == 1 and pending['invoice_balance'] == '0.00'
                assert get('/api/settlement-invoices', params={'keyword': str(sid), 'state': 'RED_PENDING'})['total'] == 1
                c.execute(text('EXEC dbo.usp_ApproveRedFlush @red_application_id=:id,@red_invoice_no=:no,@approved_by=:actor'),
                          {'id': red, 'no': 'READ-RED-'+uuid4().hex, 'actor': accounts['demo_admin_r01']})
                done = get(url)
                assert done['invoice_balance'] == '4.00' and done['effective_amount'] == '9.20'
                assert done['summary']['payable_amount'] == '13.20' and done['summary']['status'] == 1
                assert not done['issues']
                assert len(done['items']) == 3 and sum(r['status'] == 1 for r in done['items']) == 2
                assert get(f'/api/v1/settlement-invoices/{sid}', admin)['invoice_balance'] == '4.00'
                c.execute(text('UPDATE dbo.SettlementStatement SET assigned_account_id=:actor WHERE settlement_id=:id'),
                          {'actor': accounts['demo_admin_r01'], 'id': sid})
                assert client.get(url, headers=service).status_code == 404
                assert get('/api/settlement-invoices', params={'keyword': str(sid)})['total'] == 0
                assert get(url, admin)['summary']['settlement_id'] == str(sid)
                nav = get('/api/navigation', admin)
                assert any(i['path'] == '/admin/settlement-invoices' and i['implemented'] for g in nav['groups'] for i in g['items'])
                print('PASS exact partial/full balance, pending red not counted, effective red restores balance and retains original')
                print('PASS assigned-source isolation, other roles/anonymous rejected, invalid inputs, literal search, v1, no write endpoint')
        finally:
            if tx.is_active:
                tx.rollback()
        assert assert_original_rows(c, before) == {}
        print('PASS all fixture additions rolled back; every original table row unchanged')
    engine.dispose()


if __name__ == '__main__':
    run()
