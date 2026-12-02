from datetime import datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError
from evplatform.web.enterprise_bill_assignment_routes import Assignment
from evplatform.web.catalog import build_navigation
from test_web_catalog import account
from evplatform.web.access import PermissionGrant
from dataclasses import replace


@pytest.fixture(autouse=True)
def guard_test_db():
    pass


def test_assignment_preserves_large_account_ids_and_local_time_precision():
    body = Assignment(enterprise_id='B_DEMO_ENT01', period_month='202611', account_id='9007199254740993',
                      start='2026-12-02T15:00:00.123456', request_id=uuid4())
    assert body.account_id == 9007199254740993
    assert body.start == datetime(2026, 12, 2, 15, 0, 0, 123000)


@pytest.mark.parametrize('change', [{'enterprise_id': 'a|202611'}, {'start': '2026-12-02T15:00:00+08:00'},
                                   {'account_id': 0}, {'account_id': 2**63}, {'extra': True}])
def test_assignment_rejects_scope_delimiter_timezone_and_invalid_payload(change):
    with pytest.raises(ValidationError):
        Assignment(**{'enterprise_id': 'E1', 'period_month': '202611', 'account_id': 1,
                      'start': '2026-12-02T15:00:00', 'request_id': str(uuid4()), **change})


def test_enterprise_case_navigation_requires_actual_role_and_scope():
    def items(principal):
        return {i['key']: i for group in build_navigation(principal) for i in group['items']}
    admin = account('R01', {'ASSIGNMENT_MANAGE'})
    assert items(admin)['enterprise-bill-assign']['path'] == '/admin/enterprise-bill-assignments'
    staff = replace(account('R03', set()), permissions=(PermissionGrant('ENTERPRISE_BILL_HANDLE', '月结', 'A2', 'HANDLE', 'ASSIGNED'),))
    assert items(staff)['enterprise-bill-handle']['path'] == '/service/monthly-preview'
    assert 'enterprise-bill-assign' not in items(staff)
    assert 'enterprise-bill-handle' not in items(account('R05', {'ENTERPRISE_BILL_HANDLE'}))
