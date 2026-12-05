from pathlib import Path

APP_PATH = Path(__file__).resolve().parents[1] / 'app.py'

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from src.contracts import CustomerQuoteView, SelectedBenefit
from src.export.quote_exporter import customer_quote_rows, export_quote_pdf


def test_customer_quote_uses_allowlist():
    view = CustomerQuoteView(
        quote_id="Q-001", property_code="F01", building_location="A栋3层",
        area_sqm=120, workstations=16, space_type="独立办公", lease_months=24,
        approved_monthly_rent="12345.67", issued_at=datetime.now(timezone.utc),
        selected_benefits=[SelectedBenefit(benefit_id="会议室", note="PRIVATE_NOTE")],
    )
    rows = str(customer_quote_rows(view))
    assert "12345.67" in rows and "会议室" in rows
    assert "PRIVATE_NOTE" not in rows
    assert export_quote_pdf(view).startswith(b"%PDF-")
    with pytest.raises(TypeError):
        export_quote_pdf(view.model_dump())



def test_missing_service_is_visible(monkeypatch):
    monkeypatch.setenv("M1_UI_SERVICE_FACTORY", "")
    app = AppTest.from_file(APP_PATH).run()
    assert not app.exception
    assert "尚未连接" in app.error[0].value


def test_inquiry_dispatches_to_service():
    sent = []

    def process(command):
        sent.append(command)
        return {"inquiry_id": "I-1"}

    app = AppTest.from_file(APP_PATH)
    app.session_state["leasing_service"] = SimpleNamespace(
        process_inquiry=process,
        list_quotes=lambda filters: [],
        list_approvals=lambda filters: [],
        get_workflow=lambda inquiry_id: {
            "inquiry_id": inquiry_id, "requirement": {"team_size": 12},
            "match_run": {"status": "CURRENT", "recommendation_count": 1},
        },
    )
    app.run()
    app.text_area[0].set_value("我们有12人，找办公室")
    app.button[0].click().run()
    assert not app.exception
    assert sent == [{"raw_text": "我们有12人，找办公室", "budget_flex_amount": "0"}]
    assert app.metric[1].value == "1"


def test_unprivileged_approval_has_no_decision_controls():
    app = AppTest.from_file(APP_PATH)
    app.session_state["leasing_service"] = SimpleNamespace(
        list_quotes=lambda filters: [],
        list_approvals=lambda filters: [
            {"approval_id": "A-1", "status": "PENDING", "can_decide": False}
        ],
    )
    app.run()
    app.sidebar.radio[0].set_value("报价历史查询").run()
    app.segmented_control[0].set_value("人工审核").run()
    assert not app.exception
    assert not any(button.label in {"批准", "拒绝"} for button in app.button)
    assert any("无审批权限" in item.value for item in app.caption)




def test_advantages_and_limitations_have_distinct_status_colors():
    app=AppTest.from_string('from src.ui.pages.matching import render_strengths_limits\nrender_strengths_limits(["预算内"], ["配套待确认"])').run()
    assert not app.exception
    assert "预算内" in app.success[0].value
    assert "配套待确认" in app.warning[0].value


def test_missing_lease_estimate_is_visible_on_page():
    app=AppTest.from_string('from src.ui.pages.matching import summary\nsummary({"assumed_lease_months":12,"requirement":{"headcount":8,"area_target_sqm":60,"budget_monthly":5000}})').run()
    assert not app.exception
    assert any("租期未确认" in item.value and "12个月" in item.value for item in app.warning)


def test_friendly_contact_notice_is_prominent():
    app=AppTest.from_string('from src.ui.pages.matching import summary\nsummary({"status":"NEEDS_CONFIRMATION","needs_customer_follow_up":True,"core_missing_count":2,"suggested_follow_up":"您好，请问预计多少人入驻？"})').run()
    assert not app.exception
    assert any("请先联系客户" in item.value and "缺少2项" in item.value for item in app.warning)
    assert any("建议回复" in item.value for item in app.info)


def test_management_pages_are_hidden_until_password_unlock_and_can_relock(monkeypatch):
    import streamlit as st
    from src.ui.pages import customers,properties
    monkeypatch.setattr(customers,"render",lambda service:st.write("PRIVATE_CUSTOMER_VIEW"))
    monkeypatch.setattr(properties,"render",lambda service:st.write("PRIVATE_PROPERTY_VIEW"))
    service=SimpleNamespace(management_password_hint=lambda:"123456",
                            authenticate_management_access=lambda password:password=="123456")
    app=AppTest.from_file(APP_PATH)
    app.session_state["leasing_service"]=service
    app.session_state["leasing_page"]="客户管理"
    app.run()
    assert not app.exception
    assert not any("PRIVATE_" in element.value for element in app.markdown)
    assert app.text_input[0].placeholder=="演示密码：123456"
    app.text_input[0].set_value("wrong")
    next(button for button in app.button if button.label=="解锁管理页面").click().run()
    assert any("密码错误" in element.value for element in app.error)
    assert not any("PRIVATE_" in element.value for element in app.markdown)
    app.text_input[0].set_value("123456")
    next(button for button in app.button if button.label=="解锁管理页面").click().run()
    assert any("PRIVATE_CUSTOMER_VIEW" in element.value for element in app.markdown)
    app.sidebar.radio[0].set_value("房源管理").run()
    assert any("PRIVATE_PROPERTY_VIEW" in element.value for element in app.markdown)
    next(button for button in app.button if button.label=="重新上锁").click().run()
    assert not any("PRIVATE_" in element.value for element in app.markdown)
    assert app.text_input[0].label=="管理员密码"


def test_management_auth_uses_environment_and_does_not_store_password(tmp_path,monkeypatch):
    from src.application.service import LeasingService
    monkeypatch.setenv("DEMO_MANAGEMENT_PASSWORD","123456")
    monkeypatch.setenv("SHOW_DEMO_PASSWORD_HINT","true")
    db=tmp_path/"no-password-storage.db"
    service=LeasingService(db)
    assert service.authenticate_management_access("123456")
    assert not service.authenticate_management_access("wrong")
    assert service.management_password_hint()=="123456"
    monkeypatch.setenv("SHOW_DEMO_PASSWORD_HINT","false")
    assert service.management_password_hint() is None
    assert not db.exists()
