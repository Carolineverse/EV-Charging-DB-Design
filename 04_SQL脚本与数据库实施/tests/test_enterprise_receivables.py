from copy import deepcopy
from datetime import datetime, date, time, timedelta
from decimal import Decimal as D

import pytest
from evplatform.enterprise_receivables import validate_order, financial_snapshot, digest


@pytest.fixture(autouse=True)
def guard_test_db():
    pass


@pytest.fixture
def facts():
    start = datetime(2026,9,15,23,30)
    end = start+timedelta(hours=1)
    order = dict(order_id=1,user_id='U1',binding_id=1,enterprise_quota_id='Q1',gun_id='G1',fleet_member_id='M1',vehicle_id='V1',
        member_enterprise='E1',member_user='U1',vehicle_enterprise='E1',vehicle_user=None,included=0,status='PENDING_PAYMENT',
        paid_amount=D(0),settled_at=None,payments=0,refund_amount=D(0),start_time=start,end_time=end,priced_at=end,
        device_released_at=end,active_commands=0,effective_start_at=datetime(2026,1,1),effective_end_at=None,
        joined_at=datetime(2026,1,1),left_at=None,quota_member='M1',quota_month=date(2026,9,1),reserved_amount=D(0),
        price_station='S1',opening_station_id='S1',price_enterprise=None,effective_from=datetime(2026,1,1),effective_to=None,
        energy_kwh=D(1),gross_amount=D(5),discount_amount=D(0),minimum_adjustment=D(2),minimum_amount=D(5),free_minutes=0,private_matches=0,startup_rule_version_id=1)
    base=dict(order_id=1,billing_rule_id=1,segment_energy_kwh=D('.5'),free_service_fee=D(0),station_id='S1',enterprise_id=None,
        effective_from=datetime(2026,1,1),effective_to=None,electricity_price=D(2),service_price=D(1),period_type='平',private_matches=0)
    midnight=datetime(2026,9,16)
    fees=[dict(base,order_fee_detail_id=1,segment_start=start,segment_end=midnight,period_start_time=time(23),period_end_time=time(0)),
          dict(base,order_fee_detail_id=2,segment_start=midnight,segment_end=end,period_start_time=time(0),period_end_time=time(8))]
    return order,fees


def test_midnight_segments_and_public_fallback_do_not_reprice(facts):
    order,fees=facts
    assert validate_order(order,fees,'E1',datetime(2026,12,2)) is None
    assert order['status']=='PENDING_PAYMENT' and order['paid_amount']==0


@pytest.mark.parametrize('change', [dict(status='PAID'),dict(paid_amount=D(1)),dict(included=1),dict(payments=1),
    dict(reserved_amount=D(1)),dict(member_enterprise='OTHER'),dict(vehicle_user='U1'),dict(quota_month=date(2026,8,1)),
    dict(active_commands=1),dict(priced_at=datetime(2026,9,15)),dict(discount_amount=D(4)),dict(minimum_adjustment=D(1)),dict(private_matches=1)])
def test_unverified_or_financially_conflicting_order_is_blocked(facts,change):
    order,fees=facts
    assert validate_order({**order,**change},fees,'E1',datetime(2026,12,2))


@pytest.mark.parametrize('change',[dict(segment_start=datetime(2026,9,15,23,59)),dict(segment_start=datetime(2026,9,16,0,1)),
    dict(free_service_fee=D(1)),dict(free_service_fee=D('.1')),dict(private_matches=1),dict(station_id='OTHER'),dict(enterprise_id='OTHER'),dict(period_start_time=time(1))])
def test_segment_overlap_gap_free_fee_scope_and_wrong_period_are_blocked(facts,change):
    order,fees=facts
    altered=deepcopy(fees);altered[1].update(change)
    assert validate_order(order,altered,'E1',datetime(2026,12,2))


def test_receipt_fingerprint_preserves_costs_but_not_present_day_membership(facts):
    order,fees=facts
    before=digest(financial_snapshot([order],{1:fees}))
    order['left_at']=datetime(2026,11,1)
    assert before==digest(financial_snapshot([order],{1:fees}))
    assert validate_order(order,fees,'E1',datetime(2026,12,2)) is None
    fees[0]['electricity_price']=D('2.1')
    assert before!=digest(financial_snapshot([order],{1:fees}))
