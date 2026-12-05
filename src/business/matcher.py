"""Inventory-wide matching and comparisons based on stored facts."""
from decimal import Decimal, ROUND_CEILING
from uuid import uuid4

from .. import contracts as c
from ..requirement_policy import missing_core, quote_blockers, recommendation_blockers
from .pricing import authority_bounds, price


def missing_fields(req: c.RequirementProfile, rules: c.PricingRuleSet) -> list[str]:
    missing = missing_core(req)
    if req.intent in (c.InquiryIntent.POLICY_ONLY, c.InquiryIntent.POLICY_QUESTION):
        return missing
    required = [key for key in rules.required_fields if key not in {"area", "headcount", "budget_monthly", "lease_months"}]
    return [*missing, *(key for key in required if getattr(req, key, None) is None)]


def match_score(candidate: c.CandidateRecord) -> Decimal | None:
    weights = {c.FitStatus.PASS: 2, c.FitStatus.PARTIAL: 1, c.FitStatus.FAIL: 0}
    points = [weights[d.status] for d in candidate.fit_dimensions if d.status in weights]
    return Decimal(50 * sum(points)) / len(points) if points else None


def _candidate(req, prop, profile, rules, flex, *, suppress_prices=False):
    S, T = c.FitStatus, c.CandidateTier
    dims, blocking, advantages, tradeoffs, unknown = [], [], [], [], []

    def add(name, wanted, actual, *, hard=False, passed=None, partial=False, inferred=False):
        status = (S.UNKNOWN if passed is None else S.PASS if passed else S.PARTIAL if partial else S.FAIL)
        actual_text = str(actual) if actual is not None else "暂无数据"
        evidence = f"{name}：{actual_text}" + (f"（需求 {wanted}）" if wanted is not None else "")
        if inferred:
            evidence += "（按团队人数估算工位需求）"
        dims.append(c.FitDimension(dimension=name, status=status,
                                   requirement_value=str(wanted) if wanted is not None else None,
                                   property_value=actual_text, evidence=evidence, inferred=inferred))
        if hard and status != S.PASS:
            blocking.append(evidence)
        if status == S.PASS:
            advantages.append(evidence)
        elif status in (S.FAIL, S.PARTIAL):
            tradeoffs.append(evidence)
        elif actual is None:
            unknown.append(name)

    area = prop.area_sqm
    if req.area_min_sqm is not None:
        add("最小面积", req.area_min_sqm, area, hard=True, passed=area >= req.area_min_sqm)
    if req.area_max_sqm is not None:
        add("最大面积", req.area_max_sqm, area, hard=True, passed=area <= req.area_max_sqm)
    target = req.area_target_sqm
    add("目标面积", target, area, passed=abs(area - target) <= target * Decimal(".10") if target else None,
        partial=bool(target and abs(area - target) <= target * Decimal(".25")))
    capacity = req.required_workstations or req.headcount
    add("工位", capacity, prop.workstations, hard=capacity is not None,
        passed=prop.workstations >= capacity if capacity else None,
        inferred=req.required_workstations is None and capacity is not None)
    add("空间类型", req.space_types or None, prop.space_type, hard=bool(req.space_types),
        passed=prop.space_type in req.space_types if req.space_types else None)
    industries = prop.recommended_industries
    add("产业适配", req.industry, " / ".join(industries) or None,
        passed=req.industry in industries if req.industry and industries else None)
    if req.location_preference:
        add("位置偏好", req.location_preference, prop.building_location,
            passed=req.location_preference in prop.building_location)
    for key in sorted(set(prop.features) | set(req.must_have_features) | set(req.preferred_features)
                      | {"交通", "周边配套", "停车", "装修", "可租日期"}):
        value = prop.features.get(key)
        wanted = key in req.must_have_features or key in req.preferred_features
        add(key, "需要" if wanted else None, value, hard=key in req.must_have_features,
            passed=bool(value) if wanted and value is not None else None)
    same_currency = req.budget_monthly is None or profile.currency == req.budget_currency
    preview = (price(profile, rules, req, months=req.lease_months, flex=flex)
               if req.lease_months and same_currency and not suppress_prices and
               (req.lease_term_confirmed or req.lease_term_kind in (c.LeaseTermKind.EXACT, c.LeaseTermKind.MINIMUM)) else None)
    standard = preview.standard_monthly_rent if preview else None
    budget = req.budget_monthly
    delta = standard - budget if standard is not None and budget is not None else None
    add("月租参考区间", None, f"{profile.rent_min_monthly}–{profile.rent_max_monthly} {profile.currency}")
    add("租期（月）", req.lease_months, preview.lease_months if preview else None)
    add("标准月租", None, standard)
    add("月租减客户预算", None, delta)
    if preview and standard is not None:
        _, floor, ceiling = authority_bounds(profile, preview.base_rent_monthly)
        if floor is not None and floor <= ceiling:
            add("自主上调空间", None, max(Decimal(0), ceiling - standard))
            add("自主下浮空间", None, max(Decimal(0), standard - floor))
    if delta is not None and req.budget_kind == c.BudgetKind.UPPER_LIMIT and delta > 0:
        blocking.append("标准月租超过客户明确预算上限")
    if not same_currency:
        blocking.append("预算与租金币种不一致")
    if blocking:
        tier = T.NOT_FEASIBLE
    elif delta is not None and delta > flex:
        tier = T.OUT_OF_BUDGET
    elif tradeoffs:
        tier = T.TRADEOFF
    elif delta is None:
        tier = T.TRADEOFF
    else:
        tier = T.BUDGET_UPGRADE if delta > 0 else T.WITHIN_BUDGET
    return c.CandidateRecord(candidate_id=uuid4().hex, property=prop, pricing_profile=profile,
                             tier=tier, fit_dimensions=dims, advantages=advantages, tradeoffs=tradeoffs,
                             unknown_attributes=unknown, blocking_reasons=blocking, pricing_preview=preview,
                             can_create_quote=not blocking and not missing_fields(req, rules) and not quote_blockers(req)
                             and req.intent == c.InquiryIntent.LEASING)


def run_matching(command: c.RunMatchingCommand, requirement: c.RequirementProfile,
                 inventory: list[tuple[c.PropertyRecord, c.PropertyPricingProfile]],
                 rules: c.PricingRuleSet, inventory_version: int, *,
                 suppress_prices=False, midpoint_only=False) -> c.MatchRun:
    if command.inquiry_id != requirement.inquiry_id:
        raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED, "需求与询盘不一致")
    blocked = recommendation_blockers(requirement)
    assumed_months = rules.provisional_lease_months if requirement.lease_months is None and not blocked else None
    calculation_requirement = requirement
    if assumed_months is not None:
        calculation_requirement = requirement.model_copy(update={"lease_months":assumed_months,
            "lease_term_kind":c.LeaseTermKind.EXACT,"lease_term_confirmed":False})
        suppress_prices = False
    candidates = []
    for prop, profile in ([] if blocked else inventory):
        if prop.status != c.PropertyStatus.ACTIVE:
            continue
        if prop.property_id != profile.property_id:
            raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED, "房源与价格配置不一致")
        if midpoint_only and profile.base_rent_override is not None:
            profile = profile.model_copy(update={"base_rent_override": None})
        candidate = _candidate(calculation_requirement, prop, profile, rules, command.budget_flex_amount,
                               suppress_prices=suppress_prices)
        if assumed_months is not None:
            candidate.assumed_lease_months = assumed_months
            candidate.can_create_quote = False
            if candidate.pricing_preview:
                candidate.pricing_preview = candidate.pricing_preview.model_copy(update={"total_contract_rent":None})
        if candidate.tier == c.CandidateTier.NOT_FEASIBLE and not command.include_near_matches:
            continue
        if candidate.tier == c.CandidateTier.OUT_OF_BUDGET and not command.include_out_of_budget:
            continue
        candidates.append(candidate)
    order = list(c.CandidateTier)
    target = requirement.area_target_sqm or requirement.area_min_sqm or requirement.area_max_sqm
    candidates.sort(key=lambda item: (
        order.index(item.tier), len(item.blocking_reasons),
        abs(item.property.area_sqm - target) if target else 0,
        -(match_score(item) or 0), item.property.property_code, item.property.property_id,
    ))
    return c.MatchRun(run_id=uuid4().hex, inquiry_id=requirement.inquiry_id,
                      requirement_version=requirement.requirement_version, inventory_version=inventory_version,
                      budget_flex_amount=command.budget_flex_amount, rule_version=rules.version, candidates=candidates).model_copy(deep=True)


def refresh_status(run: c.MatchRun, inventory_version: int) -> c.MatchRun:
    if run.status == c.MatchRunStatus.CURRENT and run.inventory_version != inventory_version:
        return run.model_copy(update={"status": c.MatchRunStatus.STALE})
    return run

def group_customer_candidates(run, budget, budget_down):
    """Partition eligible offers using absolute CNY exploration bounds."""
    amounts = [item.pricing_preview.standard_monthly_rent for item in run.candidates if item.pricing_preview]
    cost = min((amount for amount in amounts if amount is not None and budget is not None
                and budget - budget_down <= amount < budget), default=None)
    for item in run.candidates:
        amount = item.pricing_preview.standard_monthly_rent if item.pricing_preview else None
        group = "其他备选方案"
        if amount is None or budget is None:
            item.can_create_quote = False
        elif amount > budget + run.budget_flex_amount:
            item.can_create_quote = False
        elif amount == cost:
            group = "成本优化方案"
        elif budget - budget_down <= amount <= budget:
            group = "预算内方案"
        elif amount > budget:
            group = "预算升级方案"
        item.recommendation_group = group




def screening_requirement(requirement, tolerance=Decimal("50")):
    """Use ±50 sqm around targets/AI-inferred ranges; retain explicit customer limits."""
    inferred_area = any(item.field == "area_sqm" for item in requirement.inferred_ranges)
    target = requirement.area_target_sqm
    if target is None and inferred_area and requirement.area_min_sqm is not None and requirement.area_max_sqm is not None:
        target = (requirement.area_min_sqm + requirement.area_max_sqm) / 2
    if target is None:
        return requirement
    updates = {}
    for key, value in (("area_min_sqm", max(Decimal("0.01"), target-tolerance)),
                       ("area_max_sqm", target+tolerance)):
        if getattr(requirement, key) is None or inferred_area:
            updates[key] = value
    return requirement.model_copy(update=updates)


def coarse_screen(requirement, candidates, budget_up, *, rules=None):
    """Area limits recall; capacity/budget/lease gaps stay for AI compromise analysis."""
    req = screening_requirement(requirement, rules.area_target_tolerance_sqm if rules else Decimal("50"))
    return [item for item in candidates
            if (req.area_min_sqm is None or item.property.area_sqm >= req.area_min_sqm)
            and (req.area_max_sqm is None or item.property.area_sqm <= req.area_max_sqm)]


def progressive_screen(requirement, candidates, budget_up, *, rules):
    """Find the first nonempty 50-sqm expansion without relaxing quote eligibility."""
    initial = coarse_screen(requirement, candidates, budget_up, rules=rules)
    if initial or not candidates:
        return initial
    step = rules.area_target_tolerance_sqm
    req = screening_requirement(requirement, step)
    distances = []
    for item in candidates:
        area = item.property.area_sqm
        distance = max(Decimal(0), (req.area_min_sqm-area) if req.area_min_sqm is not None else Decimal(0),
                       (area-req.area_max_sqm) if req.area_max_sqm is not None else Decimal(0))
        distances.append((item, int((distance/step).to_integral_value(rounding=ROUND_CEILING))))
    # Equivalent to querying each successive round, but bounded by the actual inventory size.
    first_round = min(round_number for _,round_number in distances)
    results=[]
    for item,round_number in distances:
        if round_number > first_round:
            continue
        note = f"常规范围无结果，扩大第{first_round}轮召回（每轮{step}㎡）；原始需求未改变，须客户确认妥协。"
        results.append(item.model_copy(update={"recall_round":first_round,"recall_notes":[note],
            "can_create_quote":False,"tier":c.CandidateTier.NOT_FEASIBLE,
            "blocking_reasons":[*item.blocking_reasons,note]}))
    return results
