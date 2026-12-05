import pytest
from src import contracts as c
from src.ai.advisor import make_request, validate_decision
from src.application.service import LeasingService
from src.data.importer import import_workbook


def test_advisor_ranking_and_invalid_references(tmp_path):
    db = tmp_path / "advisor.db"
    import_workbook("data/source/official_D01.xlsx", db)
    service = LeasingService(db)
    intake = service.process_sample("L02")
    service.confirm_requirement("L02", dict(headcount=8, area_target_sqm=60, budget_monthly=5000,
                                             lease_months=12), 0, False)
    run = service.analyze_customer_match(intake["customer_id"], "L02")
    from src.data.repositories import active_leasing_rules
    request = make_request(service.inquiries.get("L02"), service._requirement("L02"), run,
                           active_leasing_rules(db))
    assert request.customer_budget["amount"] == "5000"
    assert request.customer_budget["period"] == "MONTH"
    for item in request.candidates:
        assert item.rent_context["discounted_monthly_rent"] == item.pricing_preview["standard_monthly_rent"]
        assert item.rent_context["period"] == "MONTH"
        assert "budget_difference" not in item.rent_context
    decisions = [dict(candidate_id=item.candidate_id, score=100-i, rank=i+1,
                      section="条件妥协方案", reason="依据实际工位规模比较", advantages=["可比较工位"],
                      limitations=["需确认适用条件"], industry_analysis="以实际产业字段为准",
                      required_compromises=["需接受所列限制"], evidence_ids=[item.candidate_id+"/workstations"])
                 for i,item in enumerate(reversed(run.candidates))]
    decision = c.AdvisorDecision(analysis_level="COMPLETE", overall_analysis="多方案比较",
                                 recommendations=decisions)
    assert validate_decision(request,decision).recommendations[0].candidate_id == run.candidates[-1].candidate_id
    expensive = next((x for x in decision.recommendations
                      if not next(i for i in request.candidates if i.candidate_id == x.candidate_id).blocking_reasons
                      and next(i for i in request.candidates if i.candidate_id == x.candidate_id).pricing_preview
                      and float(next(i for i in request.candidates if i.candidate_id == x.candidate_id).pricing_preview["standard_monthly_rent"]) > float(request.requirements.budget_monthly + request.budget_up)), None)
    if expensive:
        expensive.section = "预算升级方案"
        before = (expensive.rank, expensive.score)
        validate_decision(request, decision)
        assert expensive.section == "条件妥协方案"
        assert (expensive.rank, expensive.score) == before
        assert any("Python预算核验" in text for text in expensive.required_compromises)

    decision.recommendations[0].evidence_ids=["invented/parking"]
    with pytest.raises(ValueError):
        validate_decision(request,decision)
    with pytest.raises(ValueError):
        c.AdvisorRecommendation.model_validate({**decisions[1], "price":1})



def test_budget_sections_are_explicit_without_determining_ai_rank():
    from decimal import Decimal
    from types import SimpleNamespace
    from src.ai.advisor import allowed_sections
    req = SimpleNamespace(budget_monthly=Decimal("20000"))
    item = SimpleNamespace(blocking_reasons=[], pricing_preview=SimpleNamespace(standard_monthly_rent=Decimal("25935")))
    assert "预算升级方案" not in allowed_sections(item, req, Decimal("1000"))
    item.pricing_preview.standard_monthly_rent = Decimal("20500")
    assert "预算升级方案" in allowed_sections(item, req, Decimal("1000"))
    item.blocking_reasons = ["硬条件冲突"]
    assert allowed_sections(item, req, Decimal("1000")) == ["条件妥协方案"]


def test_over_budget_section_downgrades_without_losing_ai_ranking():
    from types import SimpleNamespace
    from decimal import Decimal
    req = c.RequirementProfile(inquiry_id="test", headcount=20, area_target_sqm=150,
                               budget_monthly=20000, lease_months=24)
    candidate = SimpleNamespace(candidate_id="real", blocking_reasons=[],
                                pricing_preview={"standard_monthly_rent": "25935"})
    request = SimpleNamespace(requirements=req, candidates=[candidate], facts={"real/workstations": 45},
                              benefits=[], budget_up=Decimal("1000"))
    decision = c.AdvisorDecision(analysis_level="COMPLETE", overall_analysis="分析",
        recommendations=[c.AdvisorRecommendation(candidate_id="real", score=66, rank=1,
            section="预算升级方案", reason="可比较", advantages=["工位充足"], limitations=["超预算"],
            industry_analysis="按资料", required_compromises=[], evidence_ids=["real/workstations"])])
    result = validate_decision(request, decision).recommendations[0]
    assert result.section == "条件妥协方案"
    assert (result.score, result.rank) == (66, 1)
    assert any("Python预算核验" in x for x in result.required_compromises)


@pytest.mark.parametrize("budget,model_level,expected", [(20000,"PRELIMINARY","COMPLETE"),
                                                          (None,"COMPLETE","PRELIMINARY")])
def test_completeness_uses_current_fields_not_model_label(budget, model_level, expected):
    from types import SimpleNamespace
    req = c.RequirementProfile(inquiry_id="L06", headcount=20, area_target_sqm=150,
                               budget_monthly=budget, lease_months=24)
    request = SimpleNamespace(requirements=req, candidates=[], facts={}, benefits=[])
    decision = c.AdvisorDecision(analysis_level=model_level, overall_analysis="分析", recommendations=[])
    assert validate_decision(request, decision).analysis_level == expected
    from src.requirement_policy import missing_core
    assert bool(missing_core(req)) == (budget is None)


def test_coarse_screen_known_constraints_and_missing_values():
    from decimal import Decimal
    from types import SimpleNamespace
    from src.business.matcher import coarse_screen
    def candidate(area, desks, rent):
        return SimpleNamespace(property=SimpleNamespace(area_sqm=Decimal(area),workstations=desks),
            pricing_preview=SimpleNamespace(standard_monthly_rent=Decimal(rent)))
    small = candidate(40,8,3000)
    suitable = candidate(200,30,17000)
    expensive = candidate(210,30,25000)
    req=c.RequirementProfile(inquiry_id="custom",headcount=25,area_min_sqm=180,area_max_sqm=230,
                             budget_monthly=20000,lease_months=24)
    assert coarse_screen(req,[small,suitable,expensive],Decimal(1000)) == [suitable,expensive]
    req.budget_monthly=None
    assert coarse_screen(req,[small,suitable,expensive],Decimal(1000)) == [suitable,expensive]


def test_target_area_fifty_tolerance_and_preserved_explicit_limits():
    from decimal import Decimal
    from src.business.matcher import screening_requirement
    req=c.RequirementProfile(inquiry_id="test",area_target_sqm=200)
    screened=screening_requirement(req)
    assert (screened.area_min_sqm,screened.area_max_sqm)==(150,250)
    assert req.area_min_sqm is None
    req.area_min_sqm=Decimal("190")
    assert screening_requirement(req).area_min_sqm==190
