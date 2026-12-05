from decimal import Decimal
import json

import pytest

from src import contracts as c
from src.application.service import LeasingService
from src.data.importer import import_workbook


SAMPLES = {
    "L01": dict(headcount=25, area_target_sqm=200, budget_monthly=20000, lease_months=24,
                industry="数字经济", space_types=["独立办公"]),
    "L02": dict(headcount=8, area_target_sqm=60, budget_monthly=5000, lease_months=12,
                industry="文创设计", space_types=["共享办公"]),
    "L04": dict(headcount=40, area_min_sqm=300, budget_monthly=30000, lease_months=36, lease_term_confirmed=True, commercial_confirmed=True,
                industry="智能制造", space_types=["独立办公"]),
    "L05": dict(headcount=12, area_target_sqm=100, budget_monthly=8000, space_types=["共享办公", "独立办公"]),
    "L06": dict(headcount=20, area_target_sqm=150, lease_months=24, space_types=["独立办公"]),
    "L07": dict(headcount=50, area_min_sqm=350, budget_monthly=35000, lease_months=60, space_types=["独立办公"]),
    "L08": {},
}


class EvidenceModel:
    def __init__(self):
        self.calls = []

    def generate_structured(self, *, system_prompt, user_text, schema):
        payload = json.loads(user_text)
        self.calls.append((system_prompt, payload))
        return schema.model_validate({"candidates": [
            {"candidate_index": item["candidate_index"], "focus_dimensions": [0], "benefit_indices": [0]}
            for item in payload["candidates"]
        ]})


@pytest.fixture
def matching_service(tmp_path, monkeypatch):
    db = tmp_path / "analysis.db"
    import_workbook("data/source/official_D01.xlsx", db)
    service = LeasingService(db)
    monkeypatch.setenv("ADMIN_PASSWORD", "rule-test")
    service.publish_rules("rule-test", 1, "突出有明确证据的产业配套", 2000, 1000)
    for code, status in (("F02", c.PropertyStatus.SOLD), ("F07", c.PropertyStatus.LOCKED)):
        editable = service.get_property_editor(code)
        service.upsert_property(c.PropertyUpsertCommand(
            property=editable["property"].model_copy(update={"status": status}),
            pricing=editable["pricing"], change_reason="测试库存状态"))
    return service


@pytest.mark.parametrize("key", SAMPLES)
def test_official_sample_match_and_safe_quote(key, matching_service):
    service = matching_service
    raw = service.list_samples()[key]
    saved = service.save_customer_intake({"company_name": key, "source_channel": "D01", "raw_text": raw})
    customer_id, inquiry_id = saved["customer_id"], saved["inquiry_id"]
    if key == "L08":
        service.save_requirement(c.RequirementProfile(inquiry_id=inquiry_id,
                                                       intent=c.InquiryIntent.POLICY_QUESTION))
    else:
        service.confirm_requirement(inquiry_id, SAMPLES[key], 0, False)
    model = EvidenceModel()
    from src.ai.explainer import LLMRecommendationExplainer
    service.crm_explainer = LLMRecommendationExplainer(model)
    run = service.analyze_customer_match(customer_id, inquiry_id)
    if key == "L08":
        assert run is None and not model.calls
        assert service.get_workflow(inquiry_id).status == c.WorkflowStatus.POLICY_RESPONSE
        return
    assert (run.rule_version, run.budget_flex_amount) == (2, Decimal(2000))
    assert all(item.property.property_code not in {"F02", "F07"}
               for item in run.candidates)
    reopened = LeasingService(service.database)
    assert reopened.get_customer_details(customer_id)["matches"][0]["rule_version"] == 2

    if key in {"L05", "L06", "L08"}:
        if key == "L05":
            assert run.candidates and all(item.assumed_lease_months == 12 and item.pricing_preview and not item.can_create_quote for item in run.candidates)
        else:
            assert not run.candidates
        assert not model.calls
        assert reopened.get_workflow(inquiry_id).status == c.WorkflowStatus.NEEDS_CONFIRMATION
    elif key == "L07":
        assert run.candidates and all(not item.can_create_quote for item in run.candidates)
        assert all(item.recall_round > 0 for item in run.candidates)
    else:
        assert service.get_advisor_result(run.run_id)["error"]
    if key in {"L02", "L04"}:
        code, rent = ("F04", 4200) if key == "L02" else ("F05", 24570)
        selected = next(item for item in run.candidates if item.property.property_code == code)
        assert selected.pricing_preview.standard_monthly_rent == rent
        draft = service.create_candidate_draft(inquiry_id, selected.candidate_id)
        quote_id = draft["quote_id"]
        assert service.quotes.get(quote_id).status == c.QuoteStatus.DRAFT
        with pytest.raises(c.ServiceError):
            service.get_quote(quote_id, c.QuoteViewType.CUSTOMER)
        confirmed = service.confirm_quote_draft(quote_id)
        assert confirmed.snapshot.pricing_rule_version == 2
        assert confirmed.status == c.QuoteStatus.PENDING_APPROVAL
        assert confirmed.approval_required == (key == "L04")


def test_budget_groups_use_both_bounds():
    from types import SimpleNamespace
    from src.business.matcher import group_customer_candidates
    candidates = [SimpleNamespace(pricing_preview=SimpleNamespace(standard_monthly_rent=amount),
                                  can_create_quote=True) for amount in (3800, 4200, 4900, 5500, 6500)]
    run = SimpleNamespace(candidates=candidates, budget_flex_amount=1000)
    group_customer_candidates(run, 5000, 1000)
    assert [item.recommendation_group for item in candidates] == [
        "其他备选方案", "成本优化方案", "预算内方案", "预算升级方案", "其他备选方案",
    ]
    assert not candidates[-1].can_create_quote


def test_l05_after_lease_confirmation_and_l07_five_year_rate(matching_service):
    from src.business.pricing import discount_rule, price

    service = matching_service
    for key, values in (("L05", {**SAMPLES["L05"], "lease_months": 12}), ("L07", SAMPLES["L07"])):
        raw = service.list_samples()[key]
        intake = service.save_customer_intake({"company_name": key, "source_channel": "D01", "raw_text": raw})
        inquiry_id = intake["inquiry_id"]
        service.confirm_requirement(inquiry_id, values, 0, False)
        run = service.analyze_customer_match(intake["customer_id"], inquiry_id)
        if key == "L05":
            assert run.candidates and all(not item.can_create_quote for item in run.candidates)  # Broad recall retains budget/capacity tradeoffs.
        else:
            assert run.candidates and all(not item.can_create_quote and item.recall_round > 0 for item in run.candidates)
            requirement = service.get_workflow(inquiry_id).extraction.profile
            _, _, rules = service._inventory()
            assert discount_rule(rules, 60).discount_rate == Decimal("0.90")
            profile = service.get_property_editor("F05")["pricing"]
            calculation = price(profile, rules, requirement, months=60)
            assert calculation.lease_discount_rate == Decimal("0.90")
