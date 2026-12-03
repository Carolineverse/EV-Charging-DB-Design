import os
import secrets

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from evplatform.db import SessionLocal
from evplatform.web.routes import router
from evplatform.web.coupon_routes import router as coupon_router
from evplatform.web.newcomer_routes import router as newcomer_router
from evplatform.web.marketing_routes import router as marketing_router
from evplatform.web.checkout_routes import router as checkout_router
from evplatform.web.repair_parts_routes import router as repair_parts_router
from evplatform.web.inspection_routes import router as inspection_router
from evplatform.web.asset_routes import router as asset_router
from evplatform.web.monitoring_routes import router as monitoring_router
from evplatform.web.business_routes import router as business_router
from evplatform.web.charging_routes import router as charging_router
from evplatform.web.maintenance_admin_routes import router as maintenance_admin_router
from evplatform.web.staffing_routes import router as staffing_router
from evplatform.web.reassignment_routes import router as reassignment_router
from evplatform.web.response_routes import router as response_router
from evplatform.web.service_exception_routes import router as exception_router
from evplatform.web.service_assignment_routes import router as service_assignment_router
from evplatform.web.service_refund_routes import router as service_refund_router
from evplatform.web.enterprise_fleet_routes import router as enterprise_fleet_router
from evplatform.web.enterprise_bill_routes import router as enterprise_bill_router
from evplatform.web.enterprise_monthly_preview_routes import router as enterprise_monthly_preview_router
from evplatform.web.enterprise_bill_assignment_routes import router as enterprise_bill_assignment_router
from evplatform.web.enterprise_monthly_generation_routes import router as enterprise_monthly_generation_router
from evplatform.web.personal_invoice_routes import router as personal_invoice_router
from evplatform.web.feedback_routes import router as feedback_router
from evplatform.web.alarm_check_routes import router as alarm_check_router
from evplatform.web.tariff_publication_routes import router as tariff_publication_router
from evplatform.web.invitation_routes import router as invitation_router
from evplatform.web.enterprise_application_routes import router as enterprise_application_router
from evplatform.web.enterprise_review_routes import router as enterprise_review_router
from evplatform.web.enterprise_payment_routes import router as enterprise_payment_router
from evplatform.web.security import TokenService
from evplatform.web.tariff_routes import router as tariff_router
from evplatform.web.tariff_review_routes import router as tariff_review_router
from evplatform.web.maintenance_routes import router as maintenance_router
from evplatform.web.settlement_detail_routes import router as settlement_detail_router
from evplatform.web.settlement_preview_routes import router as settlement_preview_router
from evplatform.web.settlement_generation_routes import router as settlement_generation_router
from evplatform.web.settlement_difference_routes import router as settlement_difference_router
from evplatform.web.settlement_late_routes import router as settlement_late_router
from evplatform.web.settlement_supplement_routes import router as settlement_supplement_router
from evplatform.web.settlement_confirmation_routes import router as settlement_confirmation_router
from evplatform.web.settlement_refund_routes import router as settlement_refund_router
from evplatform.web.settlement_carryover_routes import router as settlement_carryover_router
from evplatform.web.settlement_invoice_routes import router as settlement_invoice_router
from evplatform.web.settlement_invoice_write_routes import router as settlement_invoice_write_router


def create_app(*, session_factory=SessionLocal, auth_secret: str | None = None) -> FastAPI:
    app = FastAPI(
        title="新能源汽车充电桩运营服务平台 API",
        version="0.1.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    origins = os.environ.get(
        "EV_WEB_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin.strip() for origin in origins if origin.strip()],
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.state.session_factory = session_factory
    app.state.token_service = TokenService(auth_secret or os.environ.get("EV_AUTH_SECRET") or secrets.token_bytes(48))
    for prefix in ("/api", "/api/v1"):
        app.include_router(coupon_router, prefix=prefix)
        app.include_router(newcomer_router, prefix=prefix)
        app.include_router(marketing_router, prefix=prefix)
        app.include_router(checkout_router, prefix=prefix)
        app.include_router(repair_parts_router, prefix=prefix)
        app.include_router(inspection_router, prefix=prefix)
        app.include_router(asset_router, prefix=prefix)
        app.include_router(monitoring_router, prefix=prefix)
        app.include_router(settlement_detail_router, prefix=prefix)
        app.include_router(settlement_preview_router, prefix=prefix)
        app.include_router(settlement_generation_router, prefix=prefix)
        app.include_router(settlement_difference_router, prefix=prefix)
        app.include_router(settlement_late_router, prefix=prefix)
        app.include_router(settlement_supplement_router, prefix=prefix)
        app.include_router(settlement_confirmation_router, prefix=prefix)
        app.include_router(settlement_refund_router, prefix=prefix)
        app.include_router(settlement_carryover_router, prefix=prefix)
        app.include_router(settlement_invoice_router, prefix=prefix)
        app.include_router(settlement_invoice_write_router, prefix=prefix)
        app.include_router(tariff_router, prefix=prefix)
        app.include_router(tariff_review_router, prefix=prefix)
        app.include_router(router, prefix=prefix)
        app.include_router(business_router, prefix=prefix)
        app.include_router(charging_router, prefix=prefix)
        app.include_router(maintenance_router, prefix=prefix)
        app.include_router(maintenance_admin_router, prefix=prefix)
        app.include_router(staffing_router, prefix=prefix)
        app.include_router(reassignment_router, prefix=prefix)
        app.include_router(response_router, prefix=prefix)
        app.include_router(exception_router, prefix=prefix)
        app.include_router(service_assignment_router, prefix=prefix)
        app.include_router(service_refund_router, prefix=prefix)
        app.include_router(enterprise_fleet_router, prefix=prefix)
        app.include_router(enterprise_bill_router, prefix=prefix)
        app.include_router(enterprise_monthly_preview_router, prefix=prefix)
        app.include_router(enterprise_bill_assignment_router, prefix=prefix)
        app.include_router(enterprise_monthly_generation_router, prefix=prefix)
        app.include_router(personal_invoice_router, prefix=prefix)
        app.include_router(feedback_router, prefix=prefix)
        app.include_router(alarm_check_router, prefix=prefix)
        app.include_router(tariff_publication_router, prefix=prefix)
        app.include_router(invitation_router, prefix=prefix)
        app.include_router(enterprise_application_router, prefix=prefix)
        app.include_router(enterprise_review_router, prefix=prefix)
        app.include_router(enterprise_payment_router, prefix=prefix)
    return app


app = create_app()
