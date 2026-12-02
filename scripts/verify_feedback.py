"""Feedback acceptance through real APIs/SQL. All fixtures and writes roll back."""
import os
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from evplatform.db import create_engine_from_env
from evplatform.services import log_operation
from evplatform.web.app import create_app
from create_difference_acceptance_fixture import original_rows, assert_original_rows


def run(browser=False):
    os.environ['EV_CUSTOMER_FEEDBACK_ENABLED'] = '1'
    os.environ['EV_MANUAL_FEEDBACK_ALARMS_ENABLED'] = '1'
    os.environ['EV_ALARM_CHECKS_ENABLED'] = '1'
    engine = create_engine_from_env()
    with engine.connect() as c:
        assert c.execute(text('SELECT DB_NAME()')).scalar_one() == 'EV_WEB_TEST'
        before = original_rows(c)
        accounts = dict(c.execute(text("SELECT username,account_id FROM dbo.SysAccount WHERE username IN ('demo_admin_r01','demo_settlement_r03','demo_engineer_r02','B_DEMO_ENT01','B_DEMO_USER01')")).all())
        user = c.execute(text('SELECT user_id FROM dbo.UserProfile WHERE account_id=:id'), {'id': accounts['B_DEMO_USER01']}).scalar_one()
        staff = c.execute(text('SELECT staff_id FROM dbo.StaffProfile WHERE account_id=:id'), {'id': accounts['demo_settlement_r03']}).scalar_one()
        engineer = c.execute(text('SELECT staff_id FROM dbo.StaffProfile WHERE account_id=:id'), {'id': accounts['demo_engineer_r02']}).scalar_one()
        other = c.execute(text("SELECT TOP(1) a.account_id,u.user_id FROM dbo.UserProfile u JOIN dbo.SysAccount a ON a.account_id=u.account_id JOIN dbo.SysRole r ON r.role_id=a.role_id WHERE u.user_id<>:u AND u.status='ACTIVE' AND a.status=1 AND r.role_code='R04' ORDER BY a.account_id"), {'u': user}).mappings().one()
        other_staff = c.execute(text("SELECT TOP(1) a.account_id FROM dbo.StaffProfile f JOIN dbo.SysAccount a ON a.account_id=f.account_id JOIN dbo.SysRole r ON r.role_id=a.role_id WHERE f.staff_id<>:staff AND f.employment_status='ACTIVE' AND a.status=1 AND r.role_code='R03' AND r.status=1 ORDER BY a.account_id"), {'staff': staff}).scalar_one()
        now = c.execute(text('SELECT CAST(SYSDATETIME() AS datetime2(3))')).scalar_one()
        base = c.execute(text("SELECT TOP(1) order_id FROM dbo.ChargingOrder WHERE user_id=:u AND order_type='PERSONAL' AND status='PAID' ORDER BY order_id"), {'u': user}).scalar_one()
        c.rollback()
        tx = c.begin()
        try:
            token = uuid4().hex[:15].upper()
            station, pile, gun = 'FS'+token, 'FP'+token, 'FG'+token
            c.execute(text('''INSERT dbo.ChargingStation(station_id,station_name,address,longitude,latitude,operator_id,
                total_spaces,business_hours,parking_fee_standard,workorder_notice_account_id)
                SELECT TOP(1) :id,N'朝阳创智园客户反馈验收站',address,longitude,latitude,operator_id,2,business_hours,parking_fee_standard,:actor FROM dbo.ChargingStation'''), {'id': station, 'actor': accounts['demo_admin_r01']})
            c.execute(text('''INSERT dbo.ChargingPile(pile_id,station_id,device_model,rated_power_kw,communication_protocol,commissioned_date,warranty_end_date,status)
                SELECT TOP(1) :id,:station,device_model,rated_power_kw,communication_protocol,commissioned_date,warranty_end_date,'IDLE' FROM dbo.ChargingPile'''), {'id': pile, 'station': station})
            c.execute(text('''INSERT dbo.ChargingGun(gun_id,pile_id,gun_sequence,gun_type,interface_standard,max_output_power_kw,status)
                SELECT TOP(1) :id,:pile,1,gun_type,interface_standard,max_output_power_kw,'IDLE' FROM dbo.ChargingGun'''), {'id': gun, 'pile': pile})
            for person in (staff, engineer):
                c.execute(text('INSERT dbo.StaffStationAssignment(staff_id,station_id,effective_from) VALUES(:staff,:station,:time)'), {'staff': person, 'station': station, 'time': now-timedelta(days=1)})

            def fresh(who=user, unfinished=False):
                key = c.execute(text('''INSERT dbo.ChargingOrder(order_type,user_id,gun_id,start_time,end_time,energy_kwh,status,gross_amount,
                    minimum_adjustment,discount_amount,paid_amount,refund_amount,opening_station_id,settled_at,startup_rule_version_id,priced_at,device_released_at)
                    OUTPUT inserted.order_id SELECT 'PERSONAL',:user,:gun,start_time,end_time,energy_kwh,'PENDING_PAYMENT',gross_amount,
                    minimum_adjustment,discount_amount,0,0,:station,NULL,startup_rule_version_id,priced_at,device_released_at
                    FROM dbo.ChargingOrder WHERE order_id=:old'''), {'user': who, 'gun': gun, 'station': station, 'old': base}).scalar_one()
                if unfinished:
                    c.execute(text("UPDATE dbo.ChargingOrder SET status='CHARGING',end_time=NULL,priced_at=NULL,device_released_at=NULL WHERE order_id=:id"), {'id': key})
                return key

            def new_alarm(state='PENDING_REVIEW'):
                return c.execute(text('''INSERT dbo.Alarm(pile_id,gun_id,alarm_code,alarm_level,alarm_description,alarm_source,occurred_at,status)
                    OUTPUT inserted.alarm_id SELECT TOP(1) :pile,:gun,alarm_code,alarm_level,N'验收：枪头接触异常','MANUAL_ENTRY',:time,:state FROM dbo.Alarm'''),
                    {'pile': pile, 'gun': gun, 'time': now-timedelta(hours=1), 'state': state}).scalar_one()

            good, duplicate, audit, unfinished, foreign = fresh(), fresh(), fresh(), fresh(unfinished=True), fresh(other['user_id'])
            alarm_id = new_alarm()
            work_id = c.execute(text('''INSERT dbo.WorkOrder(alarm_id,engineer_staff_id,assigned_at,accept_deadline,accepted_at,arrival_at,repaired_at,result,status)
                OUTPUT inserted.work_order_id VALUES(:alarm,:staff,:assigned,:deadline,:accepted,:arrival,:repaired,N'验收负载复测记录','PENDING_REVIEW')'''),
                {'alarm': alarm_id, 'staff': engineer, 'assigned': now-timedelta(minutes=55), 'deadline': now-timedelta(minutes=45),
                 'accepted': now-timedelta(minutes=50), 'arrival': now-timedelta(minutes=40), 'repaired': now-timedelta(minutes=20)}).scalar_one()
            fixture_session = Session(bind=c, join_transaction_mode='create_savepoint')
            log_operation(fixture_session, 'C', 'WorkOrder', work_id, 'REPAIR_SUBMIT', actor_account_id=accounts['demo_engineer_r02'], after_data='{"evidence":"rollback acceptance"}')
            fixture_session.commit()
            fixture_session.close()
            app = create_app(session_factory=lambda: Session(bind=c, join_transaction_mode='create_savepoint'))
            if browser:
                from rollback_browser import serve
                browser_alarm=new_alarm('PENDING_VERIFY')
                browser_feedback=c.execute(text('''INSERT dbo.CustomerFeedback(user_id,feedback_type,station_id,pile_id,gun_id,content,status,assigned_staff_id)
                    OUTPUT inserted.feedback_id VALUES(:user,'FAULT_REPORT',:station,:pile,:gun,N'回滚验收：插枪后未能启动，请核实设备','PROCESSING',:staff)'''),
                    {'user':user,'station':station,'pile':pile,'gun':gun,'staff':staff}).scalar_one()
                c.execute(text('INSERT dbo.FeedbackAlarm(feedback_id,alarm_id) VALUES(:feedback,:alarm)'),{'feedback':browser_feedback,'alarm':browser_alarm})
                print('BROWSER verification alarm',browser_alarm,'feedback',browser_feedback,flush=True)
                print('BROWSER order', good, 'station', station, 'pile', pile, 'alarm', alarm_id, 'work', work_id, flush=True)
                serve(app, 'feedback')
                tx.rollback()
                assert assert_original_rows(c, before) == {}
                print('PASS browser actions fully rolled back; all original rows unchanged', flush=True)
                return
            with TestClient(app, raise_server_exceptions=False) as client:
                def h(name):
                    return {'Authorization': 'Bearer '+app.state.token_service.create(accounts[name])[0]}

                own, admin, service = h('B_DEMO_USER01'), h('demo_admin_r01'), h('demo_settlement_r03')
                other_h = {'Authorization': 'Bearer '+app.state.token_service.create(other['account_id'])[0]}
                other_service = {'Authorization': 'Bearer '+app.state.token_service.create(other_staff)[0]}

                def call(method, path, headers, expected=200, **kwargs):
                    response = getattr(client, method)('/api'+path, headers=headers, **kwargs)
                    assert response.status_code == expected, (path, response.status_code, response.text)
                    return response.json() if expected != 500 else None

                def payload(kind='COMPLAINT', **extra):
                    return dict(request_id=str(uuid4()), feedback_type=kind, content='验收：服务处理与说明需要改善', **extra)

                def staff_detail(key):
                    return call('get', '/service/feedback/'+str(key), service)

                def assign(key):
                    detail = call('get', '/admin/feedback-assignments/'+str(key), admin)
                    body = dict(request_id=str(uuid4()), feedback_hash=detail['feedback_hash'], staff_id=staff)
                    result = call('post', '/admin/feedback-assignments/'+str(key), admin, json=body)
                    assert call('post', '/admin/feedback-assignments/'+str(key), admin, json=body)['is_idempotent']
                    return result

                def receive(key):
                    detail = staff_detail(key)
                    body = dict(request_id=str(uuid4()), feedback_hash=detail['feedback_hash'])
                    call('post', f'/service/feedback/{key}/receive', service, json=body)
                    assert call('post', f'/service/feedback/{key}/receive', service, json=body)['is_idempotent']

                def reply_body(key):
                    detail = staff_detail(key)
                    return dict(request_id=str(uuid4()), feedback_hash=detail['feedback_hash'], evidence_hash=detail['evidence_hash'], reply_content='经核实已完成处理，感谢反馈。')

                review = payload('REVIEW', order_id=good, rating=5)
                with engine.connect() as blocker:
                    acquired = blocker.execute(text("DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource=:resource,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=0; SELECT @r"), {'resource': 'feedback-review-order:'+str(good)}).scalar_one()
                    assert acquired >= 0
                    call('post', '/feedback', own, 409, json=review)
                    blocker.rollback()
                result = call('post', '/feedback', own, json=review)
                assert result['status'] == 'CLOSED'
                assert call('post', '/feedback', own, json=review)['is_idempotent']
                assert call('get', '/feedback/'+result['feedback_id'], own)['feedback']['closed_at']
                call('post', '/feedback', own, 409, json=payload('REVIEW', order_id=good, rating=4))
                call('post', '/feedback', own, 409, json={**review, 'content': '同号不同内容'})
                call('post', '/feedback', own, 409, json=payload('REVIEW', order_id=unfinished, rating=5))
                call('post', '/feedback', own, 404, json=payload('REVIEW', order_id=foreign, rating=5))
                for changes in (dict(user_id=other['user_id']), dict(status='CLOSED'), dict(content=' '), dict(rating=6), dict(rating=True)):
                    call('post', '/feedback', own, 422, json={**payload('REVIEW', order_id=duplicate, rating=4), **changes})
                request = payload('REVIEW', order_id=audit, rating=4)
                with patch('evplatform.web.feedback_routes.log_operation', side_effect=RuntimeError('audit failure')):
                    call('post', '/feedback', own, 500, json=request)
                assert not c.execute(text("SELECT 1 FROM dbo.CustomerFeedback WHERE order_id=:id AND feedback_type='REVIEW'"), {'id': audit}).first()
                call('post', '/feedback', own, json=request)
                print('PASS ownership, ended-but-unpaid review, one review/order, integer ratings, duplicate request and audit rollback')

                for role in ('demo_admin_r01', 'demo_engineer_r02', 'demo_settlement_r03', 'B_DEMO_ENT01'):
                    call('post', '/feedback', h(role), 403, json=payload())
                    call('get', '/feedback', h(role), 403)
                call('get', '/feedback', {}, 401)
                complaint = call('post', '/feedback', own, json=payload())['feedback_id']
                call('get', '/feedback/'+complaint, other_h, 404)
                call('get', '/service/feedback/'+complaint, service, 404)
                admin_detail = call('get', '/admin/feedback-assignments/'+complaint, admin)
                assert 'content' not in admin_detail['feedback'] and 'user_id' not in admin_detail['feedback']
                route = '/admin/feedback-assignments/'+complaint
                assign_body = dict(request_id=str(uuid4()), feedback_hash=admin_detail['feedback_hash'], staff_id=staff)
                call('post', route, admin, 409, json={**assign_body, 'staff_id': engineer})
                with patch('evplatform.web.feedback_routes.log_operation', side_effect=RuntimeError('audit failure')):
                    call('post', route, admin, 500, json=assign_body)
                assert c.execute(text('SELECT status FROM dbo.CustomerFeedback WHERE feedback_id=:id'), {'id': complaint}).scalar_one() == 'SUBMITTED'
                assign(complaint)
                call('get', '/service/feedback/'+complaint, other_service, 404)
                call('post', f'/service/feedback/{complaint}/receive', other_service, 404, json=dict(request_id=str(uuid4()), feedback_hash=staff_detail(complaint)['feedback_hash']))
                receive(complaint)
                request = reply_body(complaint)
                with patch('evplatform.web.feedback_routes.log_operation', side_effect=RuntimeError('audit failure')):
                    call('post', f'/service/feedback/{complaint}/reply', service, 500, json=request)
                assert staff_detail(complaint)['feedback']['status'] == 'PROCESSING'
                call('post', f'/service/feedback/{complaint}/reply', service, json=request)
                assert call('post', f'/service/feedback/{complaint}/reply', service, json=request)['is_idempotent']
                public = call('get', '/feedback/'+complaint, own)
                assert public['feedback']['reply_content'] == request['reply_content'] and 'alarms' not in public
                call('post', f'/service/feedback/{complaint}/reply', service, 409, json=reply_body(complaint))
                print('PASS explicit assignment, minimal admin data, ordinary complaint receive/final reply, write atomicity and retries')

                call('post', '/feedback', own, 422, json=payload('FAULT_REPORT'))
                bad_pile = c.execute(text('SELECT TOP(1) pile_id FROM dbo.ChargingPile WHERE station_id<>:id'), {'id': station}).scalar_one()
                call('post', '/feedback', own, 409, json=payload('FAULT_REPORT', station_id=station, pile_id=bad_pile))
                fault = call('post', '/feedback', own, json=payload('FAULT_REPORT', station_id=station, pile_id=pile, gun_id=gun))['feedback_id']
                assign(fault)
                receive(fault)
                assert not staff_detail(fault)['can_reply']
                call('post', f'/service/feedback/{fault}/reply', service, 409, json=reply_body(fault))
                choices = call('get', f'/service/feedback/{fault}/alarm-options', service)
                assert str(alarm_id) in {r['alarm_id'] for r in choices['items']}
                link_body = dict(request_id=str(uuid4()), feedback_hash=staff_detail(fault)['feedback_hash'], alarm_id=alarm_id, reason='桩枪编号、发生时间和现场故障现象一致')
                foreign_alarm = c.execute(text('SELECT TOP(1) alarm_id FROM dbo.Alarm WHERE pile_id<>:pile ORDER BY alarm_id'), {'pile': pile}).scalar_one()
                call('post', f'/service/feedback/{fault}/alarms', service, 404, json={**link_body,'alarm_id':foreign_alarm})
                with patch('evplatform.web.feedback_routes.log_operation', side_effect=RuntimeError('audit failure')):
                    call('post', f'/service/feedback/{fault}/alarms', service, 500, json=link_body)
                assert not c.execute(text('SELECT 1 FROM dbo.FeedbackAlarm WHERE feedback_id=:id'), {'id': fault}).first()
                call('post', f'/service/feedback/{fault}/alarms', service, json=link_body)
                assert not staff_detail(fault)['can_reply']
                call('post', f'/service/feedback/{fault}/reply', service, 409, json=reply_body(fault))
                call('post', f'/workorders/{work_id}/review', admin, json=dict(request_id=str(uuid4()), decision='APPROVED', review_evidence='回滚验收：独立复测通过', device_recovery_evidence='回滚验收：负载测试正常，无新增阻断'))
                assert staff_detail(fault)['can_reply'], staff_detail(fault)
                stale = reply_body(fault)
                c.execute(text("UPDATE dbo.WorkOrderReview SET device_recovery_evidence=N'复核补充测试记录' WHERE work_order_id=:id"), {'id': work_id})
                call('post', f'/service/feedback/{fault}/reply', service, 409, json=stale)
                call('post', f'/service/feedback/{fault}/reply', service, json=reply_body(fault))
                assert call('get', '/feedback/'+fault, own)['feedback']['status'] == 'CLOSED'
                print('PASS report without order, hierarchy, alarm linking, all-alarm recovery evidence and real independent work-order review')

                # Approved manual registration: only NEW dictionary rows/assets in the rollback fixture.
                for blocked_flag in (0, 1):
                    code_name='FC'+uuid4().hex[:15]
                    c.execute(text('''INSERT dbo.AlarmCodeDict(alarm_code,alarm_name,target_type,default_level,status,blocks_new_order,recovery_rule_description)
                        SELECT TOP(1) :code,N'回滚验收核查类别','BOTH',alarm_level,'ACTIVE',:blocked,N'独立检查和复核依据' FROM dbo.AlarmLevelPolicy'''), {'code':code_name,'blocked':blocked_flag})
                    manual_feedback=call('post','/feedback',own,json=payload('FAULT_REPORT',station_id=station,pile_id=pile,gun_id=gun))['feedback_id']
                    assign(manual_feedback);receive(manual_feedback)
                    options=call('get',f'/service/feedback/{manual_feedback}/manual-alarm-options',service)
                    definition=next(x for x in options['items'] if x['alarm_code']==code_name)
                    manual_body=dict(request_id=str(uuid4()),feedback_hash=staff_detail(manual_feedback)['feedback_hash'],alarm_code=code_name,
                        definition_hash=definition['definition_hash'],description='回滚验收：核实用户所述设备表现',reason='已核对桩枪编号和反馈现象')
                    route=f'/service/feedback/{manual_feedback}/manual-alarm'
                    call('post',route,other_service,404,json=manual_body)
                    call('post',route,service,409,json={**manual_body,'definition_hash':'0'*64})
                    with patch('evplatform.web.feedback_routes.log_operation',side_effect=RuntimeError('audit failure')):
                        call('post',route,service,500,json=manual_body)
                    assert not c.execute(text('SELECT 1 FROM dbo.Alarm WHERE alarm_code=:code'),{'code':code_name}).first()
                    result=call('post',route,service,json=manual_body)
                    assert result['blocks_new_order']==bool(blocked_flag)
                    assert call('post',route,service,json=manual_body)['is_idempotent']
                    call('post',route,service,409,json={**manual_body,'request_id':str(uuid4())})
                    stored=c.execute(text('SELECT status,alarm_source,recovered_at FROM dbo.Alarm WHERE alarm_id=:id'),{'id':result['alarm_id']}).mappings().one()
                    assert stored['status']=='PENDING_VERIFY' and stored['alarm_source']=='MANUAL_ENTRY' and stored['recovered_at'] is None
                    assert c.execute(text('SELECT status FROM dbo.ChargingGun WHERE gun_id=:id'),{'id':gun}).scalar_one()=='IDLE'
                    assert c.execute(text('SELECT status FROM dbo.ChargingOrder WHERE order_id=:id'),{'id':unfinished}).scalar_one()=='CHARGING'
                    check_path=f"/engineer/alarm-checks/{result['alarm_id']}"
                    engineer_h=h('demo_engineer_r02')
                    current=call('get',check_path,engineer_h)
                    inspection=dict(request_id=str(uuid4()),alarm_hash=current['alarm_hash'],checked_at=current['server_time'],
                        conclusion='NO_FAULT' if not blocked_flag else 'CONFIRMED_FAULT',inspection_evidence='现场接线、枪头和接地检查结果已记录',function_test_evidence='带载启动停止功能测试通过')
                    with patch('evplatform.web.alarm_check_routes.log_operation',side_effect=RuntimeError('audit failure')):
                        call('post',check_path,engineer_h,500,json=inspection)
                    assert not c.execute(text('SELECT 1 FROM dbo.AlarmVerification WHERE alarm_id=:id'),{'id':result['alarm_id']}).first()
                    record=call('post',check_path,engineer_h,json=inspection)
                    assert call('post',check_path,engineer_h,json=inspection)['is_idempotent']
                    if not blocked_flag:
                        call('post',check_path,engineer_h,409,json={**inspection,'request_id':str(uuid4())})
                        review_path='/admin/alarm-checks/'+record['verification_id']
                        review=call('get',review_path,admin)
                        review_body=dict(request_id=str(uuid4()),review_hash=review['review_hash'],decision='RETURNED',review_opinion='请补充复测过程')
                        call('post',review_path,admin,json=review_body)
                        updated=call('get',check_path,engineer_h)
                        assert updated['can_submit']
                        record=call('post',check_path,engineer_h,json={**inspection,'request_id':str(uuid4()),'checked_at':updated['server_time'],'inspection_evidence':'补充复测：接线及负载测试均无异常'})
                        review_path='/admin/alarm-checks/'+record['verification_id']
                        review=call('get',review_path,admin)
                        review_body=dict(request_id=str(uuid4()),review_hash=review['review_hash'],decision='APPROVED',review_opinion='已核对独立检查与功能测试依据，确认未发现故障')
                        with patch('evplatform.web.alarm_check_routes.log_operation',side_effect=RuntimeError('audit failure')):
                            call('post',review_path,admin,500,json=review_body)
                        assert c.execute(text('SELECT status FROM dbo.Alarm WHERE alarm_id=:id'),{'id':result['alarm_id']}).scalar_one()=='PENDING_VERIFY'
                        call('post',review_path,admin,json=review_body)
                        assert call('post',review_path,admin,json=review_body)['is_idempotent']
                        assert staff_detail(manual_feedback)['can_reply'],staff_detail(manual_feedback)
                        c.execute(text("UPDATE dbo.AlarmCodeDict SET recovery_rule_description=N'变更后的核查条件' WHERE alarm_code=:code"),{'code':code_name})
                        assert not staff_detail(manual_feedback)['can_reply']
                        c.execute(text("UPDATE dbo.AlarmCodeDict SET recovery_rule_description=N'独立检查和复核依据' WHERE alarm_code=:code"),{'code':code_name})
                        assert staff_detail(manual_feedback)['can_reply']
                        call('post',f'/service/feedback/{manual_feedback}/reply',service,json=reply_body(manual_feedback))
                    else:
                        assert c.execute(text('SELECT status FROM dbo.Alarm WHERE alarm_id=:id'),{'id':result['alarm_id']}).scalar_one()=='PENDING'
                print('PASS manual registration, blocking/nonblocking categories, default severity, duplicate prevention and atomic rollback; no auto-stop/status rewrite')
                engineer_h=h('demo_engineer_r02')
                checks=call('get','/engineer/alarm-checks',engineer_h)
                assert checks['write_enabled'] is True
                check_detail=call('get',f"/engineer/alarm-checks/{result['alarm_id']}",engineer_h)
                assert check_detail['alarm']['pile_id']==pile and check_detail['write_enabled']
                assert 'feedback' not in check_detail and 'user_id' not in check_detail['alarm']
                for role in ('demo_admin_r01','demo_settlement_r03','B_DEMO_USER01','B_DEMO_ENT01'):
                    call('get','/engineer/alarm-checks',h(role),403)
                c.execute(text('UPDATE dbo.StaffStationAssignment SET effective_to=:end WHERE staff_id=:staff AND station_id=:station'),
                    {'end':now-timedelta(seconds=1),'staff':engineer,'station':station})
                call('get',f"/engineer/alarm-checks/{result['alarm_id']}",engineer_h,404)
                print('PASS engineer verification queue and detail, exact role/permission scope, expired station access and no unapproved writes')

                # No status-only bypass, and another unresolved linked alarm blocks closure.
                blocked = call('post', '/feedback', own, json=payload('FAULT_REPORT', station_id=station, pile_id=pile))['feedback_id']
                assign(blocked);receive(blocked)
                for aid in (alarm_id, new_alarm('CLOSED_UNCONFIRMED')):
                    call('post', f'/service/feedback/{blocked}/alarms', service, json=dict(request_id=str(uuid4()), feedback_hash=staff_detail(blocked)['feedback_hash'], alarm_id=aid, reason='回滚核对：同一桩的关联事项'))
                assert not staff_detail(blocked)['can_reply']
                call('post', f'/service/feedback/{blocked}/reply', service, 409, json=reply_body(blocked))
                # Revoking this NEW fixture station assignment removes alarm visibility and closure authority.
                c.execute(text('UPDATE dbo.StaffStationAssignment SET effective_to=:end WHERE staff_id=:staff AND station_id=:station'), {'end': now-timedelta(seconds=1), 'staff': staff, 'station': station})
                assert not staff_detail(blocked)['alarms']
                call('get', f'/service/feedback/{blocked}/alarm-options', service, 403)
                call('post', f'/service/feedback/{blocked}/reply', service, 409, json=reply_body(blocked))
                assert 'WEB_FEEDBACK_LINK' not in {e['action_code'] for e in call('get', '/feedback/'+blocked, own)['events']}
                os.environ['EV_CUSTOMER_FEEDBACK_ENABLED'] = '0'
                call('post', '/feedback', own, 503, json=payload())
                os.environ['EV_CUSTOMER_FEEDBACK_ENABLED'] = '1'
                assert client.get('/api/v1/feedback', headers=own).status_code == 200
                print('PASS unresolved/uncorroborated alarms block closure, station expiry isolates evidence, owner privacy and feature gate')
        finally:
            if tx.is_active:
                tx.rollback()
        assert assert_original_rows(c, before) == {}
        print('PASS full rollback: all original rows, schema and grants unchanged')
    engine.dispose()


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--browser', action='store_true')
    run(parser.parse_args().browser)
