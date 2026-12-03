from evplatform.web.access import AccountContext


_MENU_GROUPS = (
    {
        "group": "工作台",
        "items": (
            {"key": "admin-dashboard", "label": "运营总览", "permission": "KPI_VIEW", "roles": ("R01",), "path": "/dashboard", "implemented": True},
            {"key": "engineer-dashboard", "label": "运维总览", "permission": "DEVICE_VIEW", "roles": ("R02",), "path": "/dashboard", "implemented": True},
            {"key": "service-dashboard", "label": "我的待办", "permission": "ORDER_VIEW", "roles": ("R03",), "path": "/dashboard", "implemented": True},
            {"key": "personal-dashboard", "label": "个人充电概览", "permission": "STATION_VIEW", "roles": ("R04",), "path": "/dashboard", "implemented": True},
            {"key": "enterprise-dashboard", "label": "企业运营总览", "permission": "FLEET_ORDER_VIEW", "roles": ("R05",), "path": "/dashboard", "implemented": True},
        ),
    },
    {
        "group": "网络运营",
        "items": (
            {"key": "stations", "label": "场站管理", "permission": "STATION_VIEW", "roles": ("R01",), "path": "/stations", "implemented": True, "actions": ("STATION_MANAGE",)},
            {"key": "public-stations", "label": "找充电站", "permission": "STATION_VIEW", "roles": ("R04", "R05"), "path": "/stations", "implemented": True},
            {"key": "devices", "label": "设备信息", "permission": "DEVICE_VIEW", "actions": ("DEVICE_MANAGE",), "path": "/devices", "ready_scopes": {"R01": "ALL", "R02": "ASSIGNED", "R03": "ASSIGNED"}},
            {"key": "operators", "label": "运营商管理", "permission": "OPERATOR_MANAGE"},
            {"key": "device-change-apply", "label": "设备变更申请", "permission": "DEVICE_CHANGE_APPLY", "actions": ("DEVICE_ACCEPTANCE",), "path": "/asset-changes", "ready_scopes": {"R02": "ASSIGNED"}},
            {"key": "device-change-review", "label": "设备变更审批", "permission": "DEVICE_CHANGE_REVIEW", "path": "/asset-changes", "ready_scopes": {"R01": "ALL"}},
        ),
    },
    {
        "group": "运营配置",
        "items": (
            {"key": "tariffs", "label": "计费规则", "permission": "TARIFF_MANAGE", "roles": ("R01",), "path":"/tariffs", "ready_scopes":{"R01":"ALL"}},
            {"key":"promotion-assign","label":"营销任务分派","permission":"ASSIGNMENT_MANAGE","roles":("R01",),"path":"/marketing-tasks","ready_scopes":{"R01":"ALL"}},
            {"key":"promotion-review","label":"活动审核","permission":"PROMOTION_REVIEW","roles":("R01",),"path":"/marketing-activities","ready_scopes":{"R01":"ALL"}},
            {"key":"newcomer-review","label":"新人资格核验","permission":"NEWCOMER_VERIFY","roles":("R01",),"path":"/newcomer-review","ready_scopes":{"R01":"ALL"}},
            {"key":"promotion-create","label":"营销活动","permission":"PROMOTION_CREATE","roles":("R03",),"path":"/marketing-activities","ready_scopes":{"R03":"ASSIGNED"}},
            {"key":"promotion-issue","label":"定向发券","permission":"PROMOTION_ISSUE","roles":("R03",),"path":"/marketing-issuance","ready_scopes":{"R03":"ASSIGNED"}},
            {"key": "price-adjustments", "label": "价格调整审批", "permission": "PRICE_ADJUST_APPROVE", "roles":("R01",), "path":"/price-reviews", "ready_scopes":{"R01":"ALL"}},
        ),
    },
    {
        "group": "设备运维",
        "items": (
            {"key":"alarm-checks","label":"报障核查","permission":"ALARM_HANDLE","roles":("R02",),"path":"/alarm-checks","ready_scopes":{"R02":"ASSIGNED"}},
            {"key":"alarm-check-reviews","label":"核查复核","permission":"ALARM_VERIFICATION_REVIEW","roles":("R01",),"path":"/alarm-check-reviews","ready_scopes":{"R01":"ALL"}},
            {"key": "monitoring", "label": "设备运行数据", "permission": "MONITORING_VIEW", "path":"/monitoring", "ready_scopes":{"R01":"ALL","R02":"ASSIGNED"}},
            {"key": "alarms", "label": "待处理告警", "permission": "ALARM_VIEW", "actions": ("ALARM_HANDLE", "ALARM_CREATE_MANUAL", "WORKORDER_DISPATCH"), "path": "/alarms", "ready_scopes": {"R01": "ALL", "R02": "ASSIGNED", "R03": "ASSIGNED"}},
            {"key": "workorders", "label": "维修工单", "permission": "WORKORDER_VIEW", "actions": ("WORKORDER_ACCEPT", "WORKORDER_UPDATE", "WORKORDER_URGE", "WORKORDER_REASSIGN", "WORKORDER_REVIEW"), "path": "/workorders", "ready_scopes": {"R01": "ALL", "R02": "ASSIGNED"}},
            {"key": "inspections", "label": "日常巡检", "permission": "INSPECTION_RECORD", "roles":("R02",), "path":"/inspections", "ready_scopes":{"R02":"ASSIGNED"}},
            {"key":"parts-replacements","label":"备件更换记录","permission":"PARTS_REPLACEMENT_RECORD","requires_scopes":{"WORKORDER_VIEW":"ASSIGNED"},"roles":("R02",),"path":"/parts-replacements","ready_scopes":{"R02":"ASSIGNED"}},
            {"key": "staff-stations", "label": "员工场站分配", "permission": "STAFF_STATION_MANAGE", "path": "/staff-stations", "ready_scopes": {"R01":"ALL"}},
            {"key": "duty", "label": "工程师值班", "permission": "DUTY_MANAGE", "path": "/duties", "ready_scopes": {"R01":"ALL"}},
            {"key": "assignments", "label": "业务事项分派", "permission": "ASSIGNMENT_MANAGE", "path":"/service-assignments", "ready_scopes":{"R01":"ALL"}},
        ),
    },
    {
        "group": "客户服务",
        "items": (
            {"key": "customers", "label": "客户档案", "permission": "CUSTOMER_PROFILE_MANAGE"},
            {"key": "feedback-assign", "label": "反馈分派", "permission": "ASSIGNMENT_MANAGE", "roles": ("R01",), "path": "/feedback-assignments", "ready_scopes": {"R01": "ALL"}},
            {"key": "feedback-handle", "label": "客户反馈处理", "permission": "FEEDBACK_HANDLE", "roles": ("R03",), "path": "/feedback", "ready_scopes": {"R03": "ASSIGNED"}},
            {"key": "feedback-self", "label": "服务反馈", "permission": "FEEDBACK_VIEW", "roles": ("R04",), "path": "/feedback", "ready_scopes": {"R04": "SELF"}, "actions": ("FAULT_REPORT", "SERVICE_REVIEW", "COMPLAINT_SUBMIT")},
        ),
    },
    {
        "group": "订单与充电",
        "items": (
            {"key": "orders", "label": "充电订单", "permission": "ORDER_VIEW", "actions": ("CHARGING_EXCEPTION_HANDLE",), "path": "/orders", "ready_scopes": {"R04": "SELF", "R03": "ASSIGNED"}},
            {"key":"order-exceptions", "label":"订单异常处理", "permission":"CHARGING_EXCEPTION_HANDLE", "path":"/order-exceptions", "ready_scopes":{"R03":"ASSIGNED"}},
            {"key": "refunds", "label": "退款处理", "permission": "REFUND_HANDLE", "path":"/refunds", "ready_scopes":{"R03":"ASSIGNED"}},
            {"key": "charging-start", "label": "开始充电", "permission": "CHARGING_START", "path": "/charging/start", "ready_scopes": {"R04": "SELF"}},
            {"key": "charging-progress", "label": "当前充电进度", "permission": "CHARGING_PROGRESS_VIEW", "actions": ("CHARGING_STOP",), "path": "/charging/current", "ready_scopes": {"R04": "SELF"}},
            {"key": "payments", "label": "支付记录", "permission": "PAYMENT_EXECUTE"},
        ),
    },
    {
        "group": "财务结算",
        "items": (
            {"key": "settlements", "label": "结算数据", "permission": "SETTLEMENT_VIEW", "actions": ("SETTLEMENT_GENERATE", "OPERATOR_CONFIRM_FOLLOW"), "path": "/settlements", "ready_scopes": {"R01": "ALL", "R03": "ASSIGNED"}},
            {"key": "settlement-approvals", "label": "结算差异审批", "permission": "SETTLEMENT_ADJUST_APPROVE", "path":"/settlement-differences", "ready_scopes":{"R01":"ALL"}, "actions": ("SETTLEMENT_CONFIRM",)},
            {"key": "differences", "label": "对账差异处理", "permission": "RECONCILIATION_HANDLE", "path":"/settlement-differences", "ready_scopes":{"R03":"ASSIGNED"}},
            {"key":"late-orders-view","label":"迟到入账核对","permission":"SETTLEMENT_VIEW","roles":("R01",),"path":"/settlement-late-orders","ready_scopes":{"R01":"ALL"}},
            {"key":"late-orders-handle","label":"迟到入账核对","permission":"RECONCILIATION_HANDLE","requires_scopes":{"SETTLEMENT_VIEW":"ASSIGNED"},"roles":("R03",),"path":"/settlement-late-orders","ready_scopes":{"R03":"ASSIGNED"}},
            {"key":"settlement-refunds-handle","label":"退款结算核对","permission":"RECONCILIATION_HANDLE","roles":("R03",),"path":"/settlement-refunds","ready_scopes":{"R03":"ASSIGNED"}},
            {"key":"settlement-refunds-review","label":"退款扣回审批","permission":"SETTLEMENT_ADJUST_APPROVE","roles":("R01",),"path":"/settlement-refunds","ready_scopes":{"R01":"ALL"}},
            {"key":"carryovers-handle","label":"退款跨期扣回","permission":"RECONCILIATION_HANDLE","roles":("R03",),"path":"/settlement-carryovers","ready_scopes":{"R03":"ASSIGNED"}},
            {"key":"carryovers-review","label":"跨期核定审批","permission":"SETTLEMENT_ADJUST_APPROVE","roles":("R01",),"path":"/settlement-carryovers","ready_scopes":{"R01":"ALL"}},
            {"key": "invoices", "label": "运营商票据核对", "permission": "INVOICE_ISSUE", "actions": ("INVOICE_RED_FLUSH",), "roles": ("R03",), "path": "/settlement-invoices", "ready_scopes": {"R03": "ASSIGNED"}},
            {"key": "red-approvals", "label": "运营商票据查询", "permission": "INVOICE_RED_APPROVE", "roles": ("R01",), "path": "/settlement-invoices", "ready_scopes": {"R01": "ALL"}},
            {"key": "personal-invoice-handle", "label": "个人发票办理", "permission": "PERSONAL_INVOICE_HANDLE", "path": "/personal-invoices", "roles": ("R03",), "ready_scopes": {"R03": "ASSIGNED"}},
            {"key": "personal-invoice-assign", "label": "个人发票分派", "permission": "ASSIGNMENT_MANAGE", "path": "/personal-invoice-assignments", "roles": ("R01",), "ready_scopes": {"R01": "ALL"}},
        ),
    },
    {
        "group": "个人服务",
        "items": (
            {"key":"fleet-invitations-self","label":"车队邀请","permission":"FLEET_INVITATION_VIEW","actions":("FLEET_INVITATION_RESPOND",),"path":"/fleet-invitations","ready_scopes":{"R04":"SELF"}},
            {"key": "vehicles", "label": "我的车辆", "permission": "VEHICLE_MANAGE_SELF", "roles": ("R04",), "path": "/vehicles", "ready_scopes": {"R04": "SELF"}},
            {"key":"coupons-self","label":"我的优惠券","permission":"COUPON_VIEW_SELF","roles":("R04",),"path":"/coupons","ready_scopes":{"R04":"SELF"}},
            {"key": "wallet", "label": "账户余额", "permission": "BALANCE_VIEW", "actions": ("WALLET_RECHARGE",), "path": "/wallet", "ready_scopes": {"R04": "SELF"}},
            {"key": "personal-invoice-apply", "label": "发票服务", "permission": "INVOICE_APPLY", "path": "/personal-invoices", "roles": ("R04",), "ready_scopes": {"R04": "SELF"}},
        ),
    },
    {
        "group": "企业服务",
        "items": (
            {"key": "enterprise-cards", "label": "企业卡管理", "permission": "ENTERPRISE_CARD_MANAGE", "path": "/enterprise-cards", "ready_scopes": {"R05": "ENTERPRISE"}},
            {"key": "vehicle-bindings", "label": "车辆绑定", "permission": "VEHICLE_BIND", "path":"/vehicles/bindings", "ready_scopes":{"R05":"ENTERPRISE"}},
            {"key":"fleet-invitations","label":"成员邀请","permission":"DRIVER_MANAGE","path":"/fleet-invitations","ready_scopes":{"R05":"ENTERPRISE"}},
            {"key": "drivers", "label": "车队成员管理", "permission": "DRIVER_MANAGE", "path":"/fleet", "ready_scopes":{"R05":"ENTERPRISE"}},
            {"key": "quotas", "label": "用车额度管理", "permission": "QUOTA_MANAGE", "path":"/quotas", "ready_scopes":{"R05":"ENTERPRISE"}},
            {"key": "fleet-orders", "label": "车队订单明细", "permission": "FLEET_ORDER_VIEW", "path": "/fleet-orders", "ready_scopes": {"R05": "ENTERPRISE"}},
            {"key": "monthly-bills", "label": "企业月结账单", "permission": "MONTHLY_BILL_VIEW", "actions": ("ENTERPRISE_BILL_CONFIRM", "ENTERPRISE_PAYMENT_SUBMIT"), "path": "/monthly-bills", "ready_scopes": {"R05": "ENTERPRISE"}},
            {"key": "monthly-preview", "label": "月结核对预览", "permission": "MONTHLY_BILL_VIEW", "requires_scopes": {"FLEET_ORDER_VIEW": "ENTERPRISE"}, "roles": ("R05",), "path": "/monthly-preview", "ready_scopes": {"R05": "ENTERPRISE"}},
            {"key":"enterprise-receipt-review","label":"企业收款核验","permission":"ENTERPRISE_RECEIPT_REVIEW","path":"/enterprise-payment-submissions","ready_scopes":{"R01":"ALL"}},
            {"key":"enterprise-service-review","label":"企业申请审核","permission":"ENTERPRISE_SERVICE_REVIEW","path":"/enterprise-service-reviews","ready_scopes":{"R01":"ALL"}},
            {"key": "enterprise-services", "label": "企业服务申请", "permission": "CORPORATE_SETTLEMENT_APPLY", "actions": ("ENTERPRISE_PRICE_APPLY",), "any_permissions":("CORPORATE_SETTLEMENT_APPLY","ENTERPRISE_PRICE_APPLY"), "path":"/service-applications", "ready_scopes":{"R05":"ENTERPRISE"}},
            {"key": "enterprise-bill-handle", "label": "企业月结办理", "permission": "ENTERPRISE_BILL_HANDLE", "path": "/monthly-preview", "ready_scopes": {"R03": "ASSIGNED"}, "roles": ("R03",)},
            {"key": "enterprise-bill-assign", "label": "企业月结分派", "permission": "ASSIGNMENT_MANAGE", "path": "/enterprise-bill-assignments", "ready_scopes": {"R01": "ALL"}, "roles": ("R01",)},
            {"key": "invoice-appeals", "label": "个人发票申诉", "permission": "INVOICE_APPEAL_HANDLE"},
        ),
    },
    {
        "group": "系统管理",
        "items": (
            {"key": "roles", "label": "角色权限配置", "permission": "ROLE_GRANT"},
            {"key": "sensitive-export", "label": "敏感数据导出", "permission": "SENSITIVE_EXPORT"},
        ),
    },
    {
        "group": "消息中心",
        "items": (
            {"key": "notifications", "label": "我的通知", "permission": "NOTIFICATION_VIEW", "path": "/notifications", "implemented": True},
        ),
    },
)


def build_navigation(account: AccountContext) -> list[dict]:
    groups = []
    for group in _MENU_GROUPS:
        items = []
        for item in group["items"]:
            roles = item.get("roles")
            if roles and account.role_code not in roles:
                continue
            permission = next((code for code in item.get("any_permissions", (item["permission"],)) if account.has_permission(code)), None)
            if permission is None:
                continue
            if any(account.scope_for(code) != required for code, required in item.get('requires_scopes', {}).items()):
                continue
            scope = account.scope_for(permission)
            ready_scope = item.get("ready_scopes", {}).get(account.role_code)
            implemented = item.get("implemented", False) or (ready_scope is not None and scope == ready_scope)
            path = item["path"] if implemented else f"/modules/{item['key']}"
            items.append({
                "key": item["key"],
                "label": item["label"],
                "path": f"/{account.route_prefix}{path}",
                "permission_code": permission,
                "data_scope": scope,
                "implemented": implemented,
                "action_permissions": [
                    code for code in item.get("actions", ()) if account.has_permission(code)
                ],
            })
        if items:
            groups.append({"group": group["group"], "items": items})
    return groups
