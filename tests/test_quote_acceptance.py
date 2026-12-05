from decimal import Decimal

import pytest

from src import contracts as c
from src.application.service import LeasingService
from src.data.importer import import_workbook
from src.export.quote_exporter import customer_quote_rows


@pytest.fixture
def ready_quote(tmp_path):
    db = tmp_path / "quotes.db"
    import_workbook("data/source/official_D01.xlsx", db)
    service = LeasingService(db)
    intake = service.save_customer_intake({"company_name": "脱敏客户", "contact_name": "验收联系人",
                                           "phone": "INTERNAL_PHONE", "source_channel": "D01",
                                           "raw_text": service.list_samples()["L02"]})
    inquiry_id = intake["inquiry_id"]
    service.confirm_requirement(inquiry_id, dict(headcount=8, area_target_sqm=60, budget_monthly=5000,
                                                 lease_months=12, space_types=["共享办公"]), 0, False)
    run = service.analyze_customer_match(intake["customer_id"], inquiry_id)
    item = next(item for item in run.candidates if item.property.property_code == "F04")
    quote = service.create_quote(c.CreateQuoteCommand(inquiry_id=inquiry_id, candidate_id=item.candidate_id,
                                                      lease_months=12, business_notes="PRIVATE_BUSINESS"))
    return service, quote, run


def approve(service, quote_id):
    service.confirm_quote_draft(quote_id)
    record = service.submit_for_approval(quote_id)
    return service.decide_approval(c.ApprovalDecisionCommand(
        approval_id=record.approval_id, approved=True, decision_by="验收员"))


def test_pdf_requires_explicit_approval_and_generation(ready_quote):
    service, quote, run = ready_quote
    assert quote.status == c.QuoteStatus.DRAFT
    internal = service.get_quote(quote.quote_id, c.QuoteViewType.INTERNAL)
    assert "rent_min_monthly" not in internal.model_dump()
    assert "rent_max_monthly" not in internal.model_dump()
    assert internal.customer["phone"] == "INTERNAL_PHONE"
    assert (internal.match_run_id, internal.rule_version) == (run.run_id, run.rule_version)
    assert internal.valid_until and internal.business_notes == "PRIVATE_BUSINESS"
    for _ in range(2):
        with pytest.raises(c.ServiceError):
            service.generate_quote_pdf(quote.quote_id)
        if service.quotes.get(quote.quote_id).status == c.QuoteStatus.DRAFT:
            service.confirm_quote_draft(quote.quote_id)
    approval = service.submit_for_approval(quote.quote_id)
    service.decide_approval(c.ApprovalDecisionCommand(approval_id=approval.approval_id,
                                                     approved=True, decision_by="验收"))
    preview = service.get_quote(quote.quote_id, c.QuoteViewType.CUSTOMER)
    assert preview.issued_at is None
    assert service.quotes.get(quote.quote_id).status == c.QuoteStatus.APPROVED
    rows = str(customer_quote_rows(preview))
    assert "PRIVATE_BUSINESS" not in rows and "INTERNAL_PHONE" not in rows
    assert not {"rent_min_monthly", "authority_status", "approval_triggers", "business_notes"} & preview.model_fields_set
    pdf = service.generate_quote_pdf(quote.quote_id)
    assert pdf.startswith(b"%PDF-")
    issued = service.quotes.get(quote.quote_id)
    assert issued.status == c.QuoteStatus.ISSUED and issued.issued_at
    assert issued.snapshot == quote.snapshot


def test_revision_invalidates_approval_and_rechecks_discount_and_benefits(ready_quote):
    service, original, _ = ready_quote
    old_approval = approve(service, original.quote_id)
    revised = service.revise_quote(original.quote_id, c.QuoteDraftTerms(
        effective_discount_rate=Decimal("0.80"), business_notes="修订业务备注",
        selected_benefits=[c.SelectedBenefit(benefit_id="工位补贴", quantity=2)]))
    assert revised.status == c.QuoteStatus.DRAFT and revised.quote_id != original.quote_id
    assert revised.snapshot.supersedes_quote_id == original.quote_id
    assert revised.pricing.proposed_monthly_rent == 3360 and revised.selected_benefits[0].quantity == 2
    assert c.ApprovalTriggerCode.EFFECTIVE_DISCOUNT_BELOW_85 in {t.code for t in revised.pricing.approval_triggers}
    old = service.quotes.get(original.quote_id)
    assert old.status == c.QuoteStatus.VOID and old.snapshot == original.snapshot
    assert service.approvals.get(old_approval.approval_id).status == c.ApprovalStatus.APPROVED
    for quote in (original, revised):
        with pytest.raises(c.ServiceError):
            service.generate_quote_pdf(quote.quote_id)
    with pytest.raises(c.ServiceError):
        service.revise_quote(revised.quote_id, c.QuoteDraftTerms(
            selected_benefits=[c.SelectedBenefit(benefit_id="工位补贴", quantity=999)]))
    assert service.quotes.get(revised.quote_id).status == c.QuoteStatus.DRAFT


@pytest.mark.parametrize("state", [c.PropertyStatus.LOCKED, c.PropertyStatus.SOLD, c.PropertyStatus.INACTIVE, None])
def test_sqlite_property_changes_block_approval(ready_quote, state):
    service, quote, _ = ready_quote
    service.confirm_quote_draft(quote.quote_id)
    approval = service.submit_for_approval(quote.quote_id)
    editor = service.get_property_editor("F04")
    prop = editor["property"].model_copy(update={"status": state}) if state else editor["property"]
    profile = (editor["pricing"] if state else
               editor["pricing"].model_copy(update={"rent_max_monthly": Decimal("5000")}))
    service.upsert_property(c.PropertyUpsertCommand(property=prop, pricing=profile, change_reason="核验测试"))
    with pytest.raises(c.ServiceError) as submitted:
        service.submit_for_approval(quote.quote_id)
    assert submitted.value.code == c.ErrorCode.STALE_MATCH_RESULT
    with pytest.raises(c.ServiceError) as decided:
        service.decide_approval(c.ApprovalDecisionCommand(approval_id=approval.approval_id,
                                                         approved=True, decision_by="验收"))
    assert decided.value.code == c.ErrorCode.STALE_MATCH_RESULT
    assert service.quotes.get(quote.quote_id).snapshot == quote.snapshot


def test_revision_review_green_and_red_paths(ready_quote):
    from types import SimpleNamespace
    service, original, _ = ready_quote
    class Reviewer:
        def generate_structured(self, **kwargs):
            return kwargs["schema"](requires_human=False, explanation="商务条件清晰",
                checks=[dict(item=scope,scope=scope,status="NEEDS_CONFIRMATION" if scope=="OTHER_COSTS" else "PASS",
                explanation="按输入事实核验",evidence_ids=[evidence]) for scope,evidence in
                (("CAPACITY","property.workstations"),("RENT","rent.final_monthly"),("DISCOUNT","rent.lease_discount"),
                 ("BENEFITS","benefits.selected"),("OTHER_COSTS","fees.confirmed"))])
    service.advisor = SimpleNamespace(provider=Reviewer())
    green = service.revise_quote(original.quote_id, c.QuoteDraftTerms(revised_lease_months=24))
    assert green.pricing.standard_monthly_rent == 3990
    assert green.pricing.annual_rent == 47880
    assert service.get_quote_editor(green.quote_id)["review"]["status"] == "GREEN"
    service.release_reviewed_quote(green.quote_id)
    assert service.quotes.get(green.quote_id).status == c.QuoteStatus.PENDING_APPROVAL
    with pytest.raises(c.ServiceError):
        service.generate_quote_pdf(green.quote_id)
    record=service.submit_for_approval(green.quote_id)
    service.decide_approval(c.ApprovalDecisionCommand(approval_id=record.approval_id,approved=True,decision_by="人工确认员"))
    assert service.generate_quote_pdf(green.quote_id).startswith(b"%PDF-")
    red = service.revise_quote(green.quote_id, c.QuoteDraftTerms(
        revised_lease_months=12, effective_discount_rate=Decimal("0.8"),
        custom_benefits=["定制活动支持", "免费招牌", "额外服务", "特别支持"]))
    assert service.get_quote_editor(red.quote_id)["review"]["status"] == "RED"
    assert any(item.code == c.ApprovalTriggerCode.FREE_BENEFITS_OVER_3 for item in red.pricing.approval_triggers)
    submitted=service.release_reviewed_quote(red.quote_id)
    assert submitted.status==c.QuoteStatus.PENDING_APPROVAL
    with pytest.raises(c.ServiceError):
        service.generate_quote_pdf(red.quote_id)


@pytest.mark.parametrize("stale", [False, True])
def test_green_pending_quote_release_reuses_approval_and_checks_inventory(ready_quote, stale):
    from src.application.service import data
    service, quote, _ = ready_quote
    data.save_quote_review(service.database, quote.quote_id, "GREEN", "无风险")
    service.confirm_quote_draft(quote.quote_id)
    pending = data.approval_for_quote(service.database, quote.quote_id)
    if stale:
        editor = service.get_property_editor("F04")
        service.upsert_property(c.PropertyUpsertCommand(
            property=editor["property"].model_copy(update={"status": c.PropertyStatus.LOCKED}),
            pricing=editor["pricing"], change_reason="核验回归"))
        with pytest.raises(c.ServiceError):
            service.release_reviewed_quote(quote.quote_id)
        assert data.approval_for_quote(service.database, quote.quote_id).status == c.ApprovalStatus.PENDING
    else:
        released = service.release_reviewed_quote(quote.quote_id)
        assert released.status == c.QuoteStatus.PENDING_APPROVAL
        approval = data.approval_for_quote(service.database, quote.quote_id)
        assert approval.approval_id == pending.approval_id
        assert approval.status == c.ApprovalStatus.PENDING
        with pytest.raises(c.ServiceError):
            service.generate_quote_pdf(quote.quote_id)
        service.decide_approval(c.ApprovalDecisionCommand(approval_id=approval.approval_id,approved=True,decision_by="人工确认员"))
        assert service.generate_quote_pdf(quote.quote_id).startswith(b"%PDF-")


def test_demo_reset_is_backed_up_and_preserves_inventory_rules_and_samples(ready_quote):
    from src.application.service import data
    import sqlite3
    from pathlib import Path
    service, quote, _ = ready_quote
    rules = service.get_rule_overview()
    inventory = data.load_inventory(service.database)
    with pytest.raises(c.ServiceError):
        service.reset_demo_customers()
    result = service.reset_demo_customers(confirmed=True)
    assert result["backup_created"]
    assert result["counts"]["quotes"] == 1
    assert service.quotes.get(quote.quote_id) is None
    assert service.list_customers() == []
    assert len(service.list_samples()) == 8
    assert data.load_inventory(service.database) == inventory
    assert service.get_rule_overview() == rules
    backup = next((Path(service.database).parent / "backups").glob("*.db"))
    with sqlite3.connect(backup) as db:
        assert db.execute("SELECT COUNT(*) FROM quotes").fetchone()[0] == 1
    with sqlite3.connect(service.database) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_temporary_demo_does_not_write_original_customer_database(ready_quote):
    service, quote, _ = ready_quote
    demo = service.start_temporary_demo()
    try:
        assert demo.list_customers() == []
        assert demo.quotes.get(quote.quote_id) is None
        demo.save_customer_intake({"source_channel": "临时演示", "raw_text": "新团队想咨询办公场地"})
        assert len(demo.list_customers()) == 1
        assert len(service.list_customers()) == 1
        assert service.quotes.get(quote.quote_id) == quote
    finally:
        demo.demo_directory.cleanup()


def test_minimum_term_and_space_need_explicit_human_confirmation(ready_quote):
    service, _, _ = ready_quote
    intake = service.save_customer_intake({"company_name":"人工确认测试", "source_channel":"测试",
        "raw_text":"智能制造40人，必须独立整层或半层，300平方米起，预算三万，至少3年"})
    inquiry = intake["inquiry_id"]
    service.confirm_requirement(inquiry, dict(headcount=40, area_min_sqm=300, budget_monthly=30000,
        lease_months=36, space_types=["独立办公"]), 0, False)
    from src.requirement_policy import quote_blockers
    assert quote_blockers(service._requirement(inquiry))
    service.confirm_requirement(inquiry, dict(lease_months=36, lease_term_confirmed=True,
        commercial_confirmed=True), 0, False)
    assert not quote_blockers(service._requirement(inquiry))
    run = service.analyze_customer_match(intake["customer_id"], inquiry)
    candidate = next(x for x in run.candidates if x.property.property_code == "F05")
    assert candidate.can_create_quote
    created = service.create_candidate_draft(inquiry, candidate.candidate_id)
    quote = service.quotes.get(created["quote_id"])
    assert quote.pricing.standard_monthly_rent == 24570
    assert quote.pricing.approval_triggers
    with pytest.raises(c.ServiceError):
        service.generate_quote_pdf(quote.quote_id)


@pytest.mark.parametrize("base,expected", [("24999.99",False),("25000",True),("27300",True)])
def test_key_account_uses_base_annual_not_discounted_rent(ready_quote,base,expected):
    from src.business.approval import evaluate
    service,quote,_=ready_quote
    _,_,rules=service._inventory()
    rules=rules.model_copy(update={"key_account_annual_threshold":Decimal("300000")})
    calculation=quote.pricing.model_copy(update={"base_rent_monthly":Decimal(base),
        "proposed_monthly_rent":Decimal(base)*Decimal(".9"),"effective_discount_rate":Decimal(".9")})
    triggers=evaluate(calculation,rules,[],[])
    assert any(x.code==c.ApprovalTriggerCode.KEY_ACCOUNT for x in triggers)==expected


def test_customer_history_reads_persisted_candidates_without_ai(ready_quote):
    service,quote,run=ready_quote
    reopened=LeasingService(service.database)
    history=reopened.get_customer_match_history(quote.snapshot.customer_id,run.run_id)
    assert any(item["房源"]=="F04" for item in history["candidates"])
    assert history["rule_version"]==run.rule_version
    with pytest.raises(c.ServiceError):
        reopened.get_customer_match_history("other-customer",run.run_id)


def test_saved_ai_rankings_are_visible_in_customer_history_after_reopen(ready_quote):
    from src.ai.advisor import LeasingAdvisor
    import json
    service,quote,_=ready_quote
    class DecisionProvider:
        model_name="test-only"
        def generate_structured(self,**kwargs):
            payload=json.loads(kwargs["user_text"])
            return kwargs["schema"](analysis_level="COMPLETE",overall_analysis="持久历史推荐",
                recommendations=[dict(candidate_id=item["candidate_id"],rank=index+1,score=90-index,
                section="条件妥协方案",reason="按真实工位对比",advantages=["见工位证据"],limitations=["配套未知"],
                industry_analysis="未推断额外产业政策",required_compromises=["配套需确认"],
                evidence_ids=[item["candidate_id"]+"/workstations"])
                for index,item in enumerate(payload["candidates"])])
    service.advisor=LeasingAdvisor(DecisionProvider())
    run=service.analyze_customer_match(quote.snapshot.customer_id,quote.inquiry_id)
    history=LeasingService(service.database).get_customer_match_history(quote.snapshot.customer_id,run.run_id)
    assert history["candidates"][0]["AI排名"]==1
    assert history["candidates"][0]["AI评分"]==90
    assert history["analysis"]["decision"]["overall_analysis"]=="持久历史推荐"


def test_two_stage_matching_and_edit_invalidation(ready_quote):
    from types import SimpleNamespace
    service,quote,_=ready_quote
    calls=[]
    def advise(request):
        calls.append(request)
        return c.AdvisorDecision(analysis_level="COMPLETE",overall_analysis="两阶段测试",
            recommendations=[c.AdvisorRecommendation(candidate_id=item.candidate_id,rank=index+1,score=90-index,
                section="条件妥协方案",reason="真实房源比较",advantages=["工位资料可查"],limitations=["配套未知"],
                industry_analysis="按真实资料",required_compromises=["配套需核实"],evidence_ids=[item.candidate_id+"/workstations"])
                for index,item in enumerate(request.candidates)])
    service.advisor=SimpleNamespace(provider=SimpleNamespace(model_name="test-only"),advise=advise)
    customer=quote.snapshot.customer_id
    inquiry=quote.inquiry_id
    with pytest.raises(c.ServiceError):
        service.analyze_candidate_list(customer,inquiry,"missing-list")
    run=service.prepare_candidate_list(customer,inquiry)
    assert not calls and service.get_advisor_result(run.run_id) is None
    csv=service.export_candidate_list(customer,inquiry,run.run_id).decode("utf-8-sig")
    assert "F04" in csv and "非正式报价" in csv
    assert not calls
    service.analyze_candidate_list(customer,inquiry,run.run_id)
    assert len(calls)==1
    service.analyze_candidate_list(customer,inquiry,run.run_id)
    assert len(calls)==1
    service.confirm_requirement(inquiry,{"budget_monthly":6000},0,False)
    for operation in (service.analyze_candidate_list,service.export_candidate_list):
        with pytest.raises(c.ServiceError) as exc:
            operation(customer,inquiry,run.run_id)
        assert exc.value.code==c.ErrorCode.STALE_MATCH_RESULT
    assert len(calls)==1
    fresh=service.prepare_candidate_list(customer,inquiry)
    assert fresh.run_id!=run.run_id and service.get_advisor_result(fresh.run_id) is None
    service.analyze_candidate_list(customer,inquiry,fresh.run_id)
    assert len(calls)==2
    assert service.get_advisor_result(run.run_id)["decision"] is not None


def test_progressive_recall_is_finite_and_never_grants_quote_permission(ready_quote):
    from src.business.matcher import progressive_screen
    service,_,original=ready_quote
    _,_,rules=service._inventory()
    sample=original.candidates[0]
    def candidate(area):
        return sample.model_copy(update={"property":sample.property.model_copy(update={"area_sqm":Decimal(area)}),
                                         "can_create_quote":True})
    nearest,farther=candidate(320),candidate(240)
    req=c.RequirementProfile(inquiry_id="large",area_min_sqm=350,headcount=50)
    result=progressive_screen(req,[nearest,farther],Decimal(1000),rules=rules)
    assert len(result)==1 and result[0].property.area_sqm==320
    assert result[0].recall_round==1 and not result[0].can_create_quote
    assert result[0].blocking_reasons and req.area_min_sqm==350
    assert nearest.can_create_quote and nearest.recall_round==0
    req.area_min_sqm=Decimal(850)
    result=progressive_screen(req,[nearest,farther],Decimal(1000),rules=rules)
    assert result[0].recall_round==11
    assert progressive_screen(req,[],Decimal(1000),rules=rules)==[]
    req.area_min_sqm=Decimal(300)
    assert progressive_screen(req,[nearest,farther],Decimal(1000),rules=rules)==[nearest]


def test_l07_python_expansion_keeps_original_constraints_and_history(ready_quote):
    service,_,_=ready_quote
    saved=service.save_customer_intake({"company_name":"扩展搜索测试","source_channel":"测试",
                                      "raw_text":service.list_samples()["L07"]})
    inquiry=saved["inquiry_id"]
    service.confirm_requirement(inquiry,dict(headcount=50,area_min_sqm=350,budget_monthly=35000,
                                           lease_months=60,space_types=["独立办公"]),0,False)
    run=service.prepare_candidate_list(saved["customer_id"],inquiry)
    assert [item.property.property_code for item in run.candidates]==["F05"]
    candidate=run.candidates[0]
    assert candidate.recall_round==1 and not candidate.can_create_quote
    assert any(item.dimension=="工位" and item.status==c.FitStatus.FAIL for item in candidate.fit_dimensions)
    assert service._requirement(inquiry).area_min_sqm==350
    assert service.get_advisor_result(run.run_id) is None
    reopened=LeasingService(service.database)
    history=reopened.get_customer_match_history(saved["customer_id"],run.run_id)
    assert history["candidates"][0]["搜索轮次"]==1
    with pytest.raises(c.ServiceError):
        service.create_candidate_draft(inquiry,candidate.candidate_id)


@pytest.mark.parametrize("missing",["headcount","budget_monthly","area"])
def test_nonlease_core_missing_blocks_recommendations(ready_quote,missing):
    service,quote,_=ready_quote
    values={"headcount":8,"area_target_sqm":60,"area_min_sqm":None,"area_max_sqm":None,
            "budget_monthly":5000,"lease_months":12}
    values["area_target_sqm" if missing=="area" else missing]=None
    service.confirm_requirement(quote.inquiry_id,values,0,False)
    run=service.prepare_candidate_list(quote.snapshot.customer_id,quote.inquiry_id)
    assert not run.candidates and service.get_advisor_result(run.run_id) is None
    with pytest.raises(c.ServiceError):
        service.analyze_candidate_list(quote.snapshot.customer_id,quote.inquiry_id,run.run_id)


def test_missing_lease_uses_twelve_only_for_estimate_and_keeps_original_missing(ready_quote):
    service,quote,_=ready_quote
    inquiry=quote.inquiry_id
    customer=quote.snapshot.customer_id
    service.confirm_requirement(inquiry,{"lease_months":None,"lease_term_confirmed":False},0,False)
    run=service.prepare_candidate_list(customer,inquiry)
    candidate=next(item for item in run.candidates if item.property.property_code=="F04")
    assert candidate.assumed_lease_months==12
    assert candidate.pricing_preview.lease_months==12
    assert candidate.pricing_preview.standard_monthly_rent==4200
    assert candidate.pricing_preview.total_contract_rent is None
    assert not candidate.can_create_quote
    assert service._requirement(inquiry).lease_months is None
    assert "lease_months" in service._requirement(inquiry).missing_fields
    assert service.get_recommendation_policy(inquiry)["assumed_lease_months"]==12
    assert "暂按12个月" in service.export_candidate_list(customer,inquiry,run.run_id).decode("utf-8-sig")
    history=LeasingService(service.database).get_customer_match_history(customer,run.run_id)
    assert any(item["临时测算租期"]==12 for item in history["candidates"])
    with pytest.raises(c.ServiceError):
        service.create_candidate_draft(inquiry,candidate.candidate_id)


@pytest.mark.parametrize("missing,expected", [(["budget_monthly"],False),(["budget_monthly","lease_months"],True),
                                             (["headcount","budget_monthly","lease_months"],True)])
def test_two_or_more_missing_core_fields_prompt_friendly_contact(ready_quote,missing,expected):
    service,quote,_=ready_quote
    service.confirm_requirement(quote.inquiry_id,{key:None for key in missing},0,False)
    policy=service.get_recommendation_policy(quote.inquiry_id)
    assert policy["needs_customer_follow_up"]==expected
    assert policy["core_missing_count"]==len(missing)
    if expected:
        assert "感谢" in policy["suggested_follow_up"]
        assert policy["suggested_follow_up"].count("？")==1
    else:
        assert policy["suggested_follow_up"] is None


def test_policy_only_is_not_treated_as_incomplete_leasing_lead(ready_quote):
    service,quote,_=ready_quote
    service.save_requirement(c.RequirementProfile(inquiry_id=quote.inquiry_id,intent=c.InquiryIntent.POLICY_ONLY))
    policy=service.get_recommendation_policy(quote.inquiry_id)
    assert not policy["needs_customer_follow_up"] and policy["core_missing_count"]==0


class FullQuoteReviewer:
    model_name="mock-quote-audit"
    def __init__(self): self.requests=[]
    def generate_structured(self,**kwargs):
        import json
        self.requests.append(json.loads(kwargs["user_text"]))
        demo_zero=self.requests[-1]["facts"].get("fees.demo_zero",False)
        return kwargs["schema"](requires_human=False,explanation="演示费用按0元列示" if demo_zero else "逐项核验，未录入费用保持待确认",
            checks=[dict(item=scope,scope=scope,status="NEEDS_CONFIRMATION" if scope=="OTHER_COSTS" and not demo_zero else "PASS",
                explanation="依据输入快照核验",evidence_ids=[key]) for scope,key in
                (("CAPACITY","property.workstations"),("RENT","rent.final_monthly"),("DISCOUNT","rent.lease_discount"),
                 ("BENEFITS","benefits.selected"),("OTHER_COSTS","fees.confirmed"))],missing_information=[] if demo_zero else ["未填写的其他费用"])


def test_full_quote_audit_costs_manual_approval_and_public_calculation(ready_quote):
    from types import SimpleNamespace
    from src.export.quote_exporter import customer_quote_rows
    service,original,_=ready_quote
    reviewer=FullQuoteReviewer();service.advisor=SimpleNamespace(provider=reviewer)
    quote=service.revise_quote(original.quote_id,c.QuoteDraftTerms(
        selected_benefits=[c.SelectedBenefit(benefit_id="工位补贴",quantity=8)],
        additional_costs=[c.QuoteAdditionalCost(name="物业费",amount=300),
            c.QuoteAdditionalCost(name="押金",amount=5000,period="ONE_TIME"),c.QuoteAdditionalCost(name="空调费")]))
    assert len(reviewer.requests)==1
    facts=reviewer.requests[0]["facts"]
    assert facts["customer.headcount"]==8 and facts["rent.final_monthly"]=="4200.00"
    assert facts["property.workstations"]==8
    assert "rent_min_monthly" not in str(reviewer.requests)
    review=service.get_quote_package(quote.quote_id)["review"]
    assert len(review["report"]["checks"])==5 and review["report"]["model_available"]
    with pytest.raises(c.ServiceError): service.generate_quote_pdf(quote.quote_id)
    approve(service,quote.quote_id)
    assert len(reviewer.requests)==1
    customer=service.get_quote(quote.quote_id,c.QuoteViewType.CUSTOMER)
    text=str(customer_quote_rows(customer))
    assert "4500" in text and "5000" in text and "800" in text
    assert "空调费" in text and "待确认" in text
    assert "PRIVATE_BUSINESS" not in text and "INTERNAL_PHONE" not in text
    assert not any(word in text for word in ("租金下限","租金上限","审批红线","授权范围"))
    assert service.generate_quote_pdf(quote.quote_id).startswith(b"%PDF-")
    assert LeasingService(service.database).get_quote_package(quote.quote_id)["review"]["report"]==review["report"]


def test_incomplete_ai_audit_is_not_reported_as_success(ready_quote):
    from types import SimpleNamespace
    service,quote,_=ready_quote
    class IncompleteReviewer:
        calls=0
        def generate_structured(self,**kwargs):
            self.calls+=1
            return kwargs["schema"](requires_human=False,explanation="没有逐项核验")
    reviewer=IncompleteReviewer()
    service.advisor=SimpleNamespace(provider=reviewer)
    result=service.review_quote_revision(quote.quote_id)
    assert result["status"]=="RED" and not result["report"]["model_available"]
    service.confirm_quote_draft(quote.quote_id)
    assert reviewer.calls==1


def test_public_cost_notes_cannot_leak_internal_pricing(ready_quote):
    service,quote,_=ready_quote
    revised=service.revise_quote(quote.quote_id,c.QuoteDraftTerms(
        additional_costs=[c.QuoteAdditionalCost(name="物业费",amount=300,remarks="内部底价不得外传")]))
    approve(service,revised.quote_id)
    with pytest.raises(c.ServiceError):service.generate_quote_pdf(revised.quote_id)


def test_ui_quote_creation_audit_human_confirmation_history_pdf(ready_quote):
    from pathlib import Path
    from types import SimpleNamespace
    from streamlit.testing.v1 import AppTest
    from src.ui.service_adapter import ServiceAdapter
    service,quote,_=ready_quote
    reviewer=FullQuoteReviewer();service.advisor=SimpleNamespace(provider=reviewer)
    app=AppTest.from_file(Path("app.py").resolve(),default_timeout=30)
    app.session_state["leasing_service"]=ServiceAdapter(service)
    app.session_state["leasing_page"]="报价历史查询"
    app.session_state["quote_section"]="报价制作"
    app.session_state["leasing_quote"]=quote.quote_id
    app.run()
    def click(label):
        next(button for button in app.button if button.label==label).click().run()
        assert not app.exception and not app.error,(app.exception,app.error)
    click("AI核验并生成报价表")
    assert len(reviewer.requests)==1
    assert not any("招商人员修订" in item.label for item in app.expander)
    click("展示客户反馈界面")
    click("接受方案，提交人工审核")
    assert app.segmented_control[0].value=="人工审核"
    assert service.quotes.get(quote.quote_id).status==c.QuoteStatus.PENDING_APPROVAL
    next(item for item in app.checkbox if item.label=="已核对房源、价格、折扣、权益和商务条件").check()
    click("批准")
    app.segmented_control[0].set_value("历史查询").run()
    click("生成可下载PDF")
    assert any(item.label=="下载报价单PDF" for item in app.get("download_button"))


@pytest.fixture
def customer_feedback_quote(ready_quote):
    from src.application.service import data
    from types import SimpleNamespace
    service,old,_=ready_quote
    active=data.active_leasing_rules(service.database)
    rules=active.pricing.model_dump(mode="json")
    rules.update(customer_response_required=True,separate_exception_review=True,demo_other_costs_unavailable=True,demo_other_costs_zero=True)
    data.publish_leasing_rules(service.database,active.rule_version,changes={"pricing":rules})
    editor=service.get_property_editor("F04")
    profile=editor["pricing"].model_copy(update={"authority_status":c.PricingAuthorityStatus.CONFIGURED,
        "authorized_min_monthly":Decimal("3800"),"authorized_max_monthly":Decimal("4600"),
        "max_autonomous_discount_rate":Decimal("0.15")})
    service.upsert_property(c.PropertyUpsertCommand(property=editor["property"],pricing=profile,change_reason="测试授权范围"))
    run=service.prepare_candidate_list(old.snapshot.customer_id,old.inquiry_id)
    candidate=next(item for item in run.candidates if item.property.property_code=="F04")
    quote=service.create_quote(c.CreateQuoteCommand(inquiry_id=old.inquiry_id,candidate_id=candidate.candidate_id,lease_months=12,
        selected_benefits=[c.SelectedBenefit(benefit_id="工位补贴",quantity=8)]))
    reviewer=FullQuoteReviewer();service.advisor=SimpleNamespace(provider=reviewer)
    service.review_quote_revision(quote.quote_id)
    return service,quote,reviewer


@pytest.mark.parametrize("payload,exception",[
    ({"decision":"ACCEPT"},False),
    ({"decision":"NEGOTIATE","proposed_monthly_rent":4000},False),
    ({"decision":"NEGOTIATE","effective_discount_rate":"0.95"},False),
    ({"decision":"NEGOTIATE","effective_discount_rate":"0.7"},True),
    ({"decision":"NEGOTIATE","proposed_monthly_rent":3700},True),
    ({"decision":"NEGOTIATE","new_benefits":["展示活动优先","交流活动邀请"]},False),
    ({"decision":"NEGOTIATE","new_benefits":["展示活动优先","交流活动邀请","创业活动协同"]},True)])
def test_customer_response_routes_to_exception_then_separate_final_review(customer_feedback_quote,payload,exception):
    service,original,reviewer=customer_feedback_quote
    with pytest.raises(c.ServiceError):service.confirm_quote_draft(original.quote_id)
    result=service.respond_to_quote(c.QuoteCustomerResponse(quote_id=original.quote_id,**payload))
    quote=service.quotes.get(result["quote_id"])
    assert result["requires_exception_approval"]==exception
    assert quote.status==c.QuoteStatus.PENDING_APPROVAL
    if payload["decision"]=="NEGOTIATE":
        assert service.quotes.get(original.quote_id).status==c.QuoteStatus.VOID
    record=service.submit_for_approval(quote.quote_id)
    command=c.ApprovalDecisionCommand(approval_id=record.approval_id,approved=True,decision_by="最终人工审核员")
    if exception:
        with pytest.raises(c.ServiceError):service.decide_approval(command)
        service.decide_exception_approval(quote.quote_id,True,"批准本次例外")
        assert service.quotes.get(quote.quote_id).status==c.QuoteStatus.PENDING_APPROVAL
    with pytest.raises(c.ServiceError):service.generate_quote_pdf(quote.quote_id)
    service.decide_approval(command)
    assert service.generate_quote_pdf(quote.quote_id).startswith(b"%PDF-")
    assert len(reviewer.requests)==(1 if payload["decision"]=="ACCEPT" else 2)


def test_demo_expenses_are_zero_and_customer_view_hides_internal_rules(customer_feedback_quote):
    service,quote,_=customer_feedback_quote
    proposal=service.get_customer_proposal(quote.quote_id)
    text=str(proposal["rows"])
    assert "仅作为演示" in text and "0 元" in text and "800" in text
    assert len(quote.snapshot.additional_costs)==5
    assert all(cost.amount==0 for cost in quote.snapshot.additional_costs)
    assert not any(item in text for item in ("底价","审批红线","授权范围","PRIVATE_BUSINESS"))
    assert service.get_quote_package(quote.quote_id)["facts"]["fees.pending"]==[]
    result=service.respond_to_quote(c.QuoteCustomerResponse(quote_id=quote.quote_id,decision="DECLINE"))
    assert result["customer_response"]["decision"]=="DECLINE"
    assert service.quotes.get(quote.quote_id).status==c.QuoteStatus.DRAFT
    with pytest.raises(c.ServiceError):service.generate_quote_pdf(quote.quote_id)


def test_negotiation_price_discount_are_mutually_exclusive():
    with pytest.raises(ValueError):
        c.QuoteCustomerResponse(quote_id="test",decision="NEGOTIATE",proposed_monthly_rent=3000,effective_discount_rate="0.7")


def test_exception_rejection_never_passes_final_review(customer_feedback_quote):
    service,quote,_=customer_feedback_quote
    result=service.respond_to_quote(c.QuoteCustomerResponse(quote_id=quote.quote_id,decision="NEGOTIATE",effective_discount_rate="0.7"))
    service.decide_exception_approval(result["quote_id"],False,"不批准该申请")
    assert service.quotes.get(result["quote_id"]).status==c.QuoteStatus.REJECTED
    with pytest.raises(c.ServiceError):service.generate_quote_pdf(result["quote_id"])


@pytest.mark.parametrize("discount,expected",[(None,"人工审核"),("0.7","人工审批")])
def test_customer_feedback_ui_and_two_manual_stages(customer_feedback_quote,discount,expected):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    from src.ui.service_adapter import ServiceAdapter
    service,quote,_=customer_feedback_quote
    app=AppTest.from_file(Path("app.py").resolve(),default_timeout=30)
    app.session_state["leasing_service"]=ServiceAdapter(service)
    app.session_state["leasing_page"]="报价历史查询"
    app.session_state["quote_section"]="客户反馈"
    app.session_state["leasing_quote"]=quote.quote_id
    app.run()
    assert not app.exception
    def click(label):
        next(item for item in app.button if item.label==label).click().run()
        assert not app.exception,app.exception
        assert all(item.value.startswith("必须人工审批：") for item in app.error),[item.value for item in app.error]
    if discount:
        next(item for item in app.radio if item.label=="议价方式").set_value("填写期望折扣").run()
        next(item for item in app.text_input if item.label.startswith("期望折扣")).set_value(discount)
        click("提交议价 / 权益申请")
    else:
        click("接受方案，提交人工审核")
    assert app.segmented_control[0].value==expected
    current=app.session_state["leasing_quote"]
    if discount:
        assert any(item.label=="我已知晓" for item in app.button)
        click("我已知晓")
        next(item for item in app.checkbox if item.label=="已核对本次红线与特殊权益申请").check()
        click("批准例外申请")
        assert app.segmented_control[0].value=="人工审核"
        assert service.quotes.get(current).status==c.QuoteStatus.PENDING_APPROVAL
        with pytest.raises(c.ServiceError):service.generate_quote_pdf(current)
    next(item for item in app.checkbox if item.label=="已核对房源、价格、折扣、权益和商务条件").check()
    click("批准")
    assert app.segmented_control[0].value=="历史查询"
    assert service.quotes.get(current).status==c.QuoteStatus.APPROVED
    click("生成可下载PDF")
    assert any(item.label=="下载报价单PDF" for item in app.get("download_button"))


def test_unconfigured_authority_still_needs_explicit_final_human_review(customer_feedback_quote):
    service,old,_=customer_feedback_quote
    editor=service.get_property_editor("F04")
    profile=editor["pricing"].model_copy(update={"authority_status":c.PricingAuthorityStatus.NOT_CONFIGURED,
        "authorized_min_monthly":None,"authorized_max_monthly":None,"max_autonomous_discount_rate":None})
    service.upsert_property(c.PropertyUpsertCommand(property=editor["property"],pricing=profile,change_reason="移除测试授权"))
    run=service.prepare_candidate_list(old.snapshot.customer_id,old.inquiry_id)
    candidate=next(item for item in run.candidates if item.property.property_code=="F04")
    quote=service.create_quote(c.CreateQuoteCommand(inquiry_id=old.inquiry_id,candidate_id=candidate.candidate_id,lease_months=12))
    service.review_quote_revision(quote.quote_id)
    result=service.respond_to_quote(c.QuoteCustomerResponse(quote_id=quote.quote_id,decision="NEGOTIATE",effective_discount_rate="0.95"))
    assert not result["requires_exception_approval"] and result["final_review_notices"]
    assert service.quotes.get(result["quote_id"]).status==c.QuoteStatus.PENDING_APPROVAL
    with pytest.raises(c.ServiceError):service.generate_quote_pdf(result["quote_id"])
    assert service.get_property_editor("F04")["pricing"].authority_status==c.PricingAuthorityStatus.NOT_CONFIGURED


def test_existing_entitlement_request_does_not_duplicate_or_recall_ai(customer_feedback_quote):
    service,quote,reviewer=customer_feedback_quote
    with pytest.raises(c.ServiceError):
        service.respond_to_quote(c.QuoteCustomerResponse(quote_id=quote.quote_id,decision="NEGOTIATE",new_benefits=["工位补贴"]))
    assert len(reviewer.requests)==1
    assert service.quotes.get(quote.quote_id).status==c.QuoteStatus.DRAFT


def test_accepting_an_already_below_floor_template_still_requires_exception(customer_feedback_quote):
    service,quote,_=customer_feedback_quote
    revised=service.revise_quote(quote.quote_id,c.QuoteDraftTerms(proposed_monthly_rent=3700))
    result=service.respond_to_quote(c.QuoteCustomerResponse(quote_id=revised.quote_id,decision="ACCEPT"))
    assert result["requires_exception_approval"] and result["exception_approval"]["status"]=="PENDING"
    record=service.submit_for_approval(revised.quote_id)
    with pytest.raises(c.ServiceError):
        service.decide_approval(c.ApprovalDecisionCommand(approval_id=record.approval_id,approved=True,decision_by="审核人"))


def test_quote_audit_accepts_detailed_checks_covering_all_five_categories(ready_quote):
    from types import SimpleNamespace
    service,quote,_=ready_quote
    class DetailedReviewer(FullQuoteReviewer):
        def generate_structured(self,**kwargs):
            result=super().generate_structured(**kwargs)
            return result.model_copy(update={"checks":[*result.checks,
                c.QuoteReviewFinding(item="单独核对面积",scope="CAPACITY",status="PASS",explanation="读取实际面积",
                    evidence_ids=["property.area_sqm"]),
                c.QuoteReviewFinding(item="单独核对基准价",scope="RENT",status="PASS",explanation="读取实际基准价",
                    evidence_ids=["rent.base_monthly"])]})
    service.advisor=SimpleNamespace(provider=DetailedReviewer())
    review=service.review_quote_revision(quote.quote_id)
    assert review["report"]["model_available"] and len(review["report"]["checks"])==7


def test_one_visible_quote_per_customer_preserves_versions_and_number(customer_feedback_quote):
    service,original,_=customer_feedback_quote
    before=service.list_quotes({"view":"INTERNAL"})
    assert len(before)==1
    number=before[0]["quote_number"]
    first=service.revise_quote(original.quote_id,c.QuoteDraftTerms(effective_discount_rate="0.95"))
    second=service.revise_quote(first.quote_id,c.QuoteDraftTerms(effective_discount_rate="0.7"))
    rows=service.list_quotes({"view":"INTERNAL"})
    assert len(rows)==1 and rows[0]["quote_id"]==second.quote_id
    assert rows[0]["quote_number"]==number
    assert second.snapshot.quote_number==number
    ids=[v["quote_id"] for v in rows[0]["versions"]]
    assert original.quote_id in ids and first.quote_id in ids and second.quote_id in ids
    assert service.quotes.get(first.quote_id).status==c.QuoteStatus.VOID
    assert service.get_quote_package(second.quote_id)["requires_exception_approval"]


def test_history_status_tracks_exception_and_final_review(customer_feedback_quote):
    service,quote,_=customer_feedback_quote
    assert service.list_quotes({"view":"INTERNAL"})[0]["workflow_status"]=="待客户反馈"
    result=service.respond_to_quote(c.QuoteCustomerResponse(quote_id=quote.quote_id,decision="NEGOTIATE",effective_discount_rate="0.7"))
    qid=result["quote_id"]
    assert result["workflow_status"]=="未审批" and result["next_step"]=="人工审批"
    a=service.submit_for_approval(qid)
    with pytest.raises(c.ServiceError):service.decide_approval(c.ApprovalDecisionCommand(approval_id=a.approval_id,approved=True,decision_by="验收"))
    service.decide_exception_approval(qid,True,"批准")
    assert service.list_quotes({"view":"INTERNAL"})[0]["workflow_status"]=="未审核"
    with pytest.raises(c.ServiceError):service.generate_quote_pdf(qid)
    service.decide_approval(c.ApprovalDecisionCommand(approval_id=a.approval_id,approved=True,decision_by="验收"))
    assert service.list_quotes({"view":"INTERNAL"})[0]["workflow_status"]=="可下载"


def test_normal_response_skips_exception_but_never_final_review(customer_feedback_quote):
    service,quote,reviewer=customer_feedback_quote
    result=service.respond_to_quote(c.QuoteCustomerResponse(quote_id=quote.quote_id,decision="ACCEPT"))
    assert result["workflow_status"]=="未审核" and not result["requires_exception_approval"]
    assert len(reviewer.requests)==1
    assert reviewer.requests[0]["facts"]["fees.demo_zero"] is True
    assert len(reviewer.requests[0]["facts"]["fees.confirmed"])==5
    with pytest.raises(c.ServiceError):service.generate_quote_pdf(result["quote_id"])


def test_customer_conditions_only_use_same_feedback_route(customer_feedback_quote):
    service,quote,_=customer_feedback_quote
    result=service.respond_to_quote(c.QuoteCustomerResponse(quote_id=quote.quote_id,decision="NEGOTIATE",remarks="需要提前入驻"))
    assert result["requires_exception_approval"] and result["workflow_status"]=="未审批"
    assert "提前入驻" in str(service.quotes.get(result["quote_id"]).snapshot.pricing_snapshot["special_terms"])


def test_demo_template_ui_has_blue_notice_and_no_staff_editor(customer_feedback_quote):
    from streamlit.testing.v1 import AppTest
    from src.ui.service_adapter import ServiceAdapter
    service,quote,_=customer_feedback_quote
    from pathlib import Path
    app=AppTest.from_file(Path("app.py").resolve(),default_timeout=30)
    app.session_state["leasing_service"]=ServiceAdapter(service)
    app.session_state["leasing_page"]="报价历史查询"
    app.session_state["quote_section"]="报价制作"
    app.session_state["leasing_quote"]=quote.quote_id
    app.run()
    assert not app.exception
    assert any("仅作为演示" in item.value and "0元" in item.value for item in app.info)
    assert not any("招商人员修订" in item.label for item in app.expander)
    assert not any("保存" in item.label for item in app.button)
    app.segmented_control[0].set_value("历史查询").run()
    assert any("处理状态" in list(item.value.columns) for item in app.dataframe)
