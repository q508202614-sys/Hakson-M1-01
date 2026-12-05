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
        lease_months=36, space_types=["独立办公"]), 0)
    quote = quote_for(service, "L04", run, "F05", 36)
    assert quote.pricing.proposed_monthly_rent == 24570
    assert quote.pricing.rent_min_monthly == 25600
    assert quote.status == c.QuoteStatus.PENDING_APPROVAL
    assert c.ApprovalTriggerCode.BELOW_REFERENCE_MIN in {x.code for x in quote.pricing.approval_triggers}
    with pytest.raises(c.ServiceError, match="当前报价不可"):
        service.get_quote(quote.quote_id, c.QuoteViewType.CUSTOMER)
    row, = service.list_approvals({"status": "PENDING"})
    assert row["property_code"] == "F05" and "月租低于参考下限" in row["reasons"]
    approval = service.submit_for_approval(quote.quote_id)
    service.decide_approval(c.ApprovalDecisionCommand(
        approval_id=approval.approval_id, approved=True, decision_by="审批员"))
    assert service.get_quote(quote.quote_id, c.QuoteViewType.CUSTOMER).approved_monthly_rent == 24570
    run = service.confirm_requirement("L06", dict(headcount=20, area_target_sqm=150, lease_months=24), 0)
    assert service.get_workflow("L06").status == c.WorkflowStatus.NEEDS_CONFIRMATION
    assert all(not item.can_create_quote for item in run.candidates)
    with pytest.raises(c.ServiceError):
        quote_for(service, "L06", run, "F06", 24)


def test_official_l02_benefits_and_pdf(service):
    from src.export.quote_exporter import export_quote_pdf

    service.process_sample("L02")
    assert service.get_workflow("L02").status == c.WorkflowStatus.AI_UNAVAILABLE
    run = service.confirm_requirement("L02", dict(
        headcount=8, industry="文创设计", area_target_sqm=60,
        budget_monthly=5000, lease_months=12, space_types=["共享办公"]), 0)
    candidate = next(item for item in run.candidates if item.property.property_code == "F04")
    choices = service.quote_benefit_options("L02", candidate.candidate_id)
    assert 1 <= len(choices["suggested"]) <= 2
    quote = service.create_quote(c.CreateQuoteCommand(
        inquiry_id="L02", candidate_id=candidate.candidate_id, lease_months=12,
        selected_benefits=[c.SelectedBenefit(benefit_id=key) for key in choices["suggested"]],
    ))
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
