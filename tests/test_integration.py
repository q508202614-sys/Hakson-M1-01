from decimal import Decimal

import pytest

from src import contracts as c
from src.application.service import LeasingService
from src.data.importer import import_workbook


@pytest.fixture
def service(tmp_path):
    database = tmp_path / "integration.db"
    import_workbook("data/source/official_D01.xlsx", database)
    return LeasingService(database)


def quote_for(service, inquiry_id, run, code, months):
    candidate = next(item for item in run.candidates if item.property.property_code == code)
    return service.create_quote(c.CreateQuoteCommand(
        inquiry_id=inquiry_id, candidate_id=candidate.candidate_id, lease_months=months))


def approve_quote(service, quote_id):
    service.confirm_quote_draft(quote_id)
    record = service.submit_for_approval(quote_id)
    service.decide_approval(c.ApprovalDecisionCommand(
        approval_id=record.approval_id, approved=True, decision_by="测试审批员"))


def test_manual_fallback_and_history(service):
    raw = "我们做舞台插画，8个人，想找60平共享办公，每月不超过5000元，租一年。"
    result = service.process_inquiry(c.ProcessInquiryCommand(raw_text=raw))
    assert result.status == c.WorkflowStatus.AI_UNAVAILABLE
    inquiry_id = result.inquiry.inquiry_id
    assert service.inquiries.get(inquiry_id).raw_text == raw
    values = dict(industry="文创设计", headcount=8, area_target_sqm=60,
                  budget_monthly=5000, lease_months=12, space_types=["共享办公"])
    run = service.confirm_requirement(inquiry_id, values, 0)
    assert len(run.candidates) == 8
    quote = quote_for(service, inquiry_id, run, "F04", 12)
    approve_quote(service, quote.quote_id)
    assert service.generate_quote_pdf(quote.quote_id).startswith(b"%PDF-")
    view = service.get_quote(quote.quote_id, c.QuoteViewType.CUSTOMER)
    assert view.approved_monthly_rent == 4200
    assert "rent_min_monthly" not in view.model_dump()
    editor = service.get_property_editor("F04")
    command = c.PropertyUpsertCommand(
        property=editor["property"],
        pricing=editor["pricing"].model_copy(update={"rent_max_monthly": Decimal("4800")}),
        change_reason="测试调整租金",
    )
    service.upsert_property(command)
    assert service.get_workflow(inquiry_id).match_run.status == c.MatchRunStatus.STALE
    assert service.get_quote(quote.quote_id, c.QuoteViewType.CUSTOMER) == view
    new_run = service.run_matching(c.RunMatchingCommand(inquiry_id=inquiry_id))
    assert quote_for(service, inquiry_id, new_run, "F04", 12).pricing.standard_monthly_rent == 4300


def test_official_large_customer_and_missing_budget(service):
    run = service.confirm_requirement("L04", dict(
        industry="智能制造", headcount=40, area_min_sqm=300, budget_monthly=30000,
        lease_months=36, lease_term_confirmed=True, commercial_confirmed=True, space_types=["独立办公"]), 0)
    quote = quote_for(service, "L04", run, "F05", 36)
    assert quote.pricing.proposed_monthly_rent == 24570
    assert quote.pricing.rent_min_monthly == 25600
    assert quote.status == c.QuoteStatus.DRAFT
    assert c.ApprovalTriggerCode.BELOW_REFERENCE_MIN in {x.code for x in quote.pricing.approval_triggers}
    with pytest.raises(c.ServiceError, match="当前报价不可"):
        service.get_quote(quote.quote_id, c.QuoteViewType.CUSTOMER)
    service.confirm_quote_draft(quote.quote_id)
    row, = service.list_approvals({"status": "PENDING"})
    assert row["property_code"] == "F05" and "月租低于参考下限" in row["reasons"]
    approval = service.submit_for_approval(quote.quote_id)
    service.decide_approval(c.ApprovalDecisionCommand(
        approval_id=approval.approval_id, approved=True, decision_by="审批员"))
    assert service.get_quote(quote.quote_id, c.QuoteViewType.CUSTOMER).approved_monthly_rent == 24570
    run = service.confirm_requirement("L06", dict(headcount=20, area_target_sqm=150, lease_months=24), 0)
    assert service.get_workflow("L06").status == c.WorkflowStatus.NEEDS_CONFIRMATION
    assert all(not item.can_create_quote for item in run.candidates)
    assert not run.candidates
    with pytest.raises(c.ServiceError):
        service.create_quote(c.CreateQuoteCommand(inquiry_id="L06",candidate_id="unavailable",lease_months=24))


def test_official_l02_benefits_and_pdf(service):
    from src.export.quote_exporter import export_quote_pdf

    service.process_sample("L02")
    assert service.get_workflow("L02").status == c.WorkflowStatus.AI_UNAVAILABLE
    service.confirm_requirement("L02", dict(
        headcount=8, industry="文创设计", area_target_sqm=60,
        budget_monthly=5000, lease_months=12, space_types=["共享办公"]), 0)
    run = service.analyze_customer_match(service.inquiries.get("L02").customer_id, "L02")
    candidate = next(item for item in run.candidates if item.property.property_code == "F04")
    choices = service.quote_benefit_options("L02", candidate.candidate_id)
    assert 1 <= len(choices["suggested"]) <= 2
    quote = service.create_quote(c.CreateQuoteCommand(
        inquiry_id="L02", candidate_id=candidate.candidate_id, lease_months=12,
        selected_benefits=[c.SelectedBenefit(benefit_id=key) for key in choices["suggested"]],
    ))
    approve_quote(service, quote.quote_id)
    assert service.generate_quote_pdf(quote.quote_id).startswith(b"%PDF-")
    view = service.get_quote(quote.quote_id, c.QuoteViewType.CUSTOMER)
    assert view.approved_monthly_rent == 4200
    assert len(view.selected_benefits) == len(choices["suggested"])
    assert export_quote_pdf(view).startswith(b"%PDF-")

def test_public_demo_isolates_sqlite_sessions(monkeypatch):
    from src.application.service import create_service
    monkeypatch.setenv("M1_DEMO_MODE", "true")
    first, second = create_service(), create_service()
    try:
        assert first.database != second.database
        first.deactivate_property("F04", "isolation test")
        assert len(first.list_properties()) == 7
        assert len(second.list_properties()) == 8
    finally:
        first.demo_directory.cleanup()
        second.demo_directory.cleanup()

def test_sample_archive_and_crm_navigation(service):
    first = service.process_sample("L02")
    assert first["customer_id"] == "d01:L02"
    assert first["status"] == "ERROR"
    assert service.inquiries.get("L02").customer_id == first["customer_id"]
    assert service.get_workflow("L02").match_run is None
    assert service.list_customers()[0]["customer"]["display_name"] == "D01 样本 · L02"
    service.confirm_requirement("L02", dict(headcount=8, area_target_sqm=60, budget_monthly=5000,
                                            lease_months=12, space_types=["共享办公"]), 0, False)
    assert service.process_sample("L02")["customer_id"] == first["customer_id"]
    detail = service.get_customer_details(first["customer_id"])
    assert len(detail["inquiries"]) == 1 and detail["matches"] == []
    assert detail["inquiries"][0]["raw_text"] == service.list_samples()["L02"]
    assert not detail["customer"]["company_name"]

    duplicate = service.process_sample("L03")
    assert duplicate["status"] == "DUPLICATE"
    assert duplicate["duplicate_of"] == "L01"
    assert service.process_sample("L01")["customer_id"] == duplicate["customer_id"]
    assert {item["inquiry_id"] for item in service.get_customer_details(duplicate["customer_id"])["inquiries"]} == {
        "L01", "L03",
    }


def test_previously_analyzed_sample_backfills_the_same_inquiry(service):
    run = service.confirm_requirement("L02", dict(headcount=8, area_target_sqm=60, budget_monthly=5000,
                                                  lease_months=12, space_types=["共享办公"]), 0)
    assert service.inquiries.get("L02").customer_id is None
    row, = service.list_customers()
    assert row["inquiry_id"] == "L02" and row["match_status"] == "CURRENT"
    assert service.get_workflow("L02").match_run.run_id == run.run_id


@pytest.mark.parametrize("sample,profile", [
    ("L01",dict(headcount=25,area_target_sqm=200,budget_monthly=20000,lease_months=24,space_types=["独立办公"])),
    ("L02",dict(headcount=8,area_target_sqm=60,budget_monthly=5000,lease_months=12,space_types=["共享办公"]))])
def test_workflow_buttons_open_approved_next_workspace(service,sample,profile):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    from src.ui.service_adapter import ServiceAdapter

    app = AppTest.from_file(Path("app.py").resolve(), default_timeout=30)
    app.session_state["leasing_service"] = ServiceAdapter(service)
    app.run()
    app.selectbox[0].set_value(sample).run()
    def click(label):
        next(button for button in app.button if button.label == label).click().run()
        assert not app.exception and not app.error, (app.exception, app.error)
    click("分析样本")
    assert any("已归档到客户管理" in item.value for item in app.success)
    service = app.session_state["leasing_service"].service
    inquiry_id=app.session_state["leasing_inquiry"]
    assert inquiry_id!=sample  # Sample labels are input data, never the CRM identity.
    service.confirm_requirement(inquiry_id,profile,0,False)
    from types import SimpleNamespace
    def advise(request):
        return c.AdvisorDecision(analysis_level="COMPLETE",overall_analysis="测试多方案",
            recommendations=[c.AdvisorRecommendation(candidate_id=item.candidate_id,rank=index+1,score=90-index,
                section="条件妥协方案",reason="根据真实工位比较",advantages=["可比较工位"],limitations=["配套未知"],
                industry_analysis="按真实资料",required_compromises=["需核实配套"],evidence_ids=[item.candidate_id+"/workstations"])
                for index,item in enumerate(request.candidates)])
    service.advisor=SimpleNamespace(provider=SimpleNamespace(model_name="test-only"),advise=advise)
    app.run()
    click("进入客户匹配")
    assert app.sidebar.radio[0].value == "招商工作台"
    assert app.segmented_control[0].value == "智能匹配"
    click("① 生成候选清单")
    assert service.get_advisor_result(app.session_state["leasing_service"].get_workflow(inquiry_id)["match_run"]["match_run_id"]) is None
    click("② AI分析推荐")
    click("③ 修改客户需求")
    next(field for field in app.text_input if field.label=="★ 月预算（人民币元）").set_value(str(profile["budget_monthly"]+1000))
    click("保存需求")
    assert next(button for button in app.button if button.label=="② AI分析推荐").disabled
    click("① 生成候选清单")
    click("② AI分析推荐")
    click("选择并报价")
    assert app.sidebar.radio[0].value == "报价历史查询"
    quote = service.quotes.get(app.session_state["leasing_quote"])
    assert quote.status == c.QuoteStatus.DRAFT
    assert quote.snapshot.customer_id == service.inquiries.get(inquiry_id).customer_id
    assert not app.get("download_button")

