from types import SimpleNamespace

import pytest

from src import contracts as c
from src.business.approval import decide
from src.business.workflow import create_quote, issue_quote, process_inquiry


@pytest.mark.parametrize(("intent", "budget", "expected"), [
    ("LEASING", 30000, "CANDIDATES_READY"),
    ("LEASING", None, "NEEDS_CONFIRMATION"),
    ("POLICY_QUESTION", None, "POLICY_RESPONSE"),
])
def test_inquiry_and_approval(intent, budget, expected):
    records = []
    def create(inquiry):
        records.append(inquiry)
        return inquiry

    def extract(raw, inquiry_id):
        return c.RequirementExtractionResult(status="SUCCESS", profile=c.RequirementProfile(
            inquiry_id=inquiry_id, intent=intent, area_min_sqm=300, headcount=40,
            lease_months=36, budget_monthly=budget,
        ))

    prop = c.PropertyRecord(property_id="F05", property_code="F05", building_location="C栋",
                            area_sqm=320, workstations=45, space_type="独立办公")
    pricing = c.PropertyPricingProfile(property_id="F05", rent_min_monthly=25600, rent_max_monthly=29000)
    rules = c.PricingRuleSet()
    repo = SimpleNamespace(create=create, find_by_hash=lambda key: next(
        (item for item in records if item.normalized_hash == key), None))
    args = (repo, SimpleNamespace(extract=extract), lambda: (1, [(prop, pricing)], rules),
            SimpleNamespace(save=lambda run: run))
    command = c.ProcessInquiryCommand(raw_text="  XYZ ")
    result = process_inquiry(command, *args)
    assert result.status == expected
    duplicate = process_inquiry(c.ProcessInquiryCommand(raw_text="xyz"), *args)
    assert duplicate.status == "DUPLICATE_REVIEW"
    assert duplicate.inquiry.raw_text == "xyz"
    if expected == "POLICY_RESPONSE":
        assert result.match_run is None
        return
    if expected == "NEEDS_CONFIRMATION":
        assert not result.match_run.candidates
        command = c.CreateQuoteCommand(inquiry_id=result.inquiry.inquiry_id,candidate_id="unavailable",lease_months=36)
        with pytest.raises(c.ServiceError):
            create_quote(command,result.match_run,result.extraction.profile,1,rules,[])
        return
    candidate = result.match_run.candidates[0]
    quote_command = c.CreateQuoteCommand(inquiry_id=result.inquiry.inquiry_id, candidate_id=candidate.candidate_id,
                                         lease_months=36)
    inputs = (quote_command, result.match_run, result.extraction.profile)
    with pytest.raises(c.ServiceError) as error:
        create_quote(*inputs, 2, rules, [])
    assert error.value.code == "STALE_MATCH_RESULT"
    quote, approval = create_quote(*inputs, 1, rules, [])
    assert quote.status == "PENDING_APPROVAL"
    with pytest.raises(c.ServiceError):
        issue_quote(quote)
    approved, _ = decide(quote, approval, c.ApprovalDecisionCommand(
        approval_id=approval.approval_id, approved=True, decision_by="reviewer"))
    prop.building_location = "新位置"
    _, view = issue_quote(approved)
    assert view.building_location == "C栋" and view.approved_monthly_rent == 24570
    assert "rent_min_monthly" not in view.model_dump()
