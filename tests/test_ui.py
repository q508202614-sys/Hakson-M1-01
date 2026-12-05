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
        list_approvals=lambda filters: [
            {"approval_id": "A-1", "status": "PENDING", "can_decide": False}
        ],
    )
    app.run()
    app.sidebar.radio[0].set_value("报价审批").run()
    assert not app.exception
    assert not app.button
    assert any("无审批权限" in item.value for item in app.caption)


