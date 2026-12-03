import re
from dataclasses import replace
from pathlib import Path

import pytest

from evplatform.web.access import AccountContext, PermissionGrant
from evplatform.web.catalog import _MENU_GROUPS, build_navigation


@pytest.fixture(autouse=True)
def guard_test_db():
    pass


def account(role_code: str, codes: set[str]) -> AccountContext:
    role_id = int(role_code[-2:])
    return AccountContext(
        account_id=role_id,
        username=role_code.lower(),
        role_id=role_id,
        role_code=role_code,
        role_name=role_code,
        subject_type={"R01": "STAFF", "R02": "STAFF", "R03": "STAFF", "R04": "PERSONAL", "R05": "ENTERPRISE"}[role_code],
        display_name=role_code,
        staff_id=None,
        user_id="U01" if role_code == "R04" else None,
        enterprise_id="E01" if role_code == "R05" else None,
        permissions=tuple(
            PermissionGrant(code, code, code[:2], "VIEW", "ALL") for code in sorted(codes)
        ),
    )


def seed_codes() -> set[str]:
    seed = (Path(__file__).parents[1] / "sql" / "seed" / "r_base.sql").read_text(encoding="utf-8")
    section = seed.split("INSERT INTO @PermissionSeed", 1)[1].split("UPDATE p SET", 1)[0]
    return set(re.findall(r"^\s*\('([A-Z_]+)'", section, re.MULTILINE))


def test_catalog_covers_the_real_permission_dictionary():
    catalog_codes = {
        code
        for group in _MENU_GROUPS
        for item in group["items"]
        for code in (item["permission"], *item.get("actions", ()))
    }
    assert len(seed_codes()) == 70
    # The baseline seed stays unchanged; approved additive migrations extend it.
    migration = (Path(__file__).parents[2] / 'docs' / 'review' / '运维复核与首次派单_待审批.sql').read_text(encoding='utf-8-sig')
    inserted = migration.split('INSERT dbo.SysPermission(', 1)[1].split('INSERT dbo.RolePermission', 1)[0]
    added_codes = set(re.findall(r"\('([A-Z_]+)',N'", inserted))
    assert added_codes == {'WORKORDER_REVIEW', 'WORKORDER_DISPATCH'}
    invitation = (Path(__file__).parents[2] / 'docs' / 'review' / '车队成员邀请_待审批.sql').read_text(encoding='utf-8-sig')
    invitation_insert = invitation.split('INSERT dbo.SysPermission(', 1)[1].split('INSERT dbo.RolePermission', 1)[0]
    invitation_codes = set(re.findall(r"\('([A-Z_]+)',N'", invitation_insert))
    assert invitation_codes == {'FLEET_INVITATION_VIEW', 'FLEET_INVITATION_RESPOND'}
    review = (Path(__file__).parents[2] / 'docs' / 'review' / '企业服务申请审核权限_待审批.sql').read_text(encoding='utf-8-sig')
    review_insert = review.split('INSERT dbo.SysPermission(', 1)[1].split('INSERT dbo.RolePermission', 1)[0]
    review_codes = set(re.findall(r"\('([A-Z_]+)',N'", review_insert))
    assert review_codes == {'ENTERPRISE_SERVICE_REVIEW'}
    receipt = (Path(__file__).parents[2] / 'docs' / 'review' / '企业付款申报与收款核验_V2_待审批.sql').read_text(encoding='utf-8-sig')
    receipt_insert = receipt.split('INSERT dbo.SysPermission(', 1)[1].split('INSERT dbo.RolePermission', 1)[0]
    receipt_codes = set(re.findall(r"\('([A-Z_]+)',N'", receipt_insert))
    assert receipt_codes == {'ENTERPRISE_RECEIPT_REVIEW'}
    coupon = (Path(__file__).parents[2] / 'docs' / 'review' / '车主本人优惠券查看权限_待审批.sql').read_text(encoding='utf-8')
    coupon_codes = set(re.findall(r"\('([A-Z_]+)',N'", coupon.split('INSERT dbo.SysPermission(',1)[1].split('INSERT dbo.RolePermission',1)[0]))
    assert coupon_codes == {'COUPON_VIEW_SELF'}
    newcomer_sql = (Path(__file__).parents[2] / 'docs' / 'review' / '新人资格核验权限_待审批.sql').read_text(encoding='utf-8')
    newcomer_codes = set(re.findall(r"VALUES\('([A-Z_]+)',N'", newcomer_sql))
    assert newcomer_codes == {'NEWCOMER_VERIFY'}
    assert catalog_codes == seed_codes() | added_codes | invitation_codes | review_codes | receipt_codes | coupon_codes | newcomer_codes | {'ALARM_VERIFICATION_REVIEW'}


def test_coupon_navigation_does_not_expand_wallet_or_other_role_access():
    principal=replace(account('R04',{'COUPON_VIEW_SELF'}),permissions=(PermissionGrant('COUPON_VIEW_SELF','','','VIEW_SELF','SELF'),))
    assert any(item['path']=='/driver/coupons' and item['implemented'] for group in build_navigation(principal) for item in group['items'])
    for role in ('R01','R02','R03','R05'):
        wrong=replace(principal,role_code=role)
        assert not any(item['key']=='coupons-self' for group in build_navigation(wrong) for item in group['items'])
    wallet=account('R04',{'BALANCE_VIEW'})
    assert not any(item['key']=='coupons-self' for group in build_navigation(wallet) for item in group['items'])


def test_navigation_only_returns_granted_role_pages():
    r01 = build_navigation(account("R01", {"KPI_VIEW", "STATION_VIEW", "STATION_MANAGE", "NOTIFICATION_VIEW"}))
    r04 = build_navigation(account("R04", {"STATION_VIEW", "NOTIFICATION_VIEW"}))
    r01_items = [item for group in r01 for item in group["items"]]
    r04_items = [item for group in r04 for item in group["items"]]
    assert {item["label"] for item in r01_items} == {"运营总览", "场站管理", "我的通知"}
    assert {item["label"] for item in r04_items} == {"个人充电概览", "找充电站", "我的通知"}
    assert r01_items[1]["action_permissions"] == ["STATION_MANAGE"]
    assert all(not item["path"].endswith("/modules/roles") for item in r01_items + r04_items)


@pytest.mark.parametrize('role,permission,scope,path', [
    ('R01','ASSIGNMENT_MANAGE','ALL','/admin/feedback-assignments'),
    ('R03','FEEDBACK_HANDLE','ASSIGNED','/service/feedback'),
    ('R04','FEEDBACK_VIEW','SELF','/driver/feedback'),
])
def test_feedback_navigation_preserves_role_and_exact_scope(role,permission,scope,path):
    subject = account(role,{permission})
    subject = replace(subject, permissions=tuple(replace(g,data_scope=scope) for g in subject.permissions))
    items = [item for group in build_navigation(subject) for item in group['items']]
    assert any(item['path']==path and item['implemented'] for item in items)
    wrong = replace(subject, permissions=tuple(replace(g,data_scope='ENTERPRISE') for g in subject.permissions))
    assert not any(item['path']==path and item['implemented'] for group in build_navigation(wrong) for item in group['items'])


def test_navigation_covers_all_seeded_grants_and_preserves_data_scopes():
    seed = (Path(__file__).parents[1] / "sql" / "seed" / "r_base.sql").read_text(encoding="utf-8")
    section = seed.split("INSERT INTO @GrantSeed", 1)[1].split("UPDATE dbo.SysPermission", 1)[0]
    rows = re.findall(r"\('(R0[1-5])', '([A-Z_]+)', '([A-Z]+)'\)", section)
    assert len(rows) == 84
    for role, expected_count in {"R01": 24, "R02": 12, "R03": 21, "R04": 15, "R05": 12}.items():
        grants = {code: scope for r, code, scope in rows if r == role}
        assert len(grants) == expected_count
        principal = replace(account(role, set()), permissions=tuple(
            PermissionGrant(code, code, "", "", scope) for code, scope in grants.items()
        ))
        items = [item for group in build_navigation(principal) for item in group["items"]]
        visible_codes = {
            code for item in items for code in (item["permission_code"], *item["action_permissions"])
        }
        assert visible_codes == grants.keys()
        assert all(item["data_scope"] == grants[item["permission_code"]] for item in items)
        assert all(item["path"].startswith(f"/{principal.route_prefix}/") for item in items)
        assert all(item["key"] != "devices" or item["implemented"] for item in items)
