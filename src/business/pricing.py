"""Calculate rents and validate catalog selections using frozen contracts."""
from datetime import timezone
from decimal import Decimal, ROUND_HALF_UP

from .. import contracts as c
from .approval import evaluate


def money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def discount_rule(rules: c.PricingRuleSet, months: int) -> c.LeaseDiscountRule | None:
    matches = [rule for rule in rules.lease_discount_rules if rule.min_months <= months
               and (rule.max_months is None or months <= rule.max_months)]
    if len(matches) > 1:
        raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED, "租期折扣规则重叠")
    return matches[0] if matches else None


def authority_bounds(profile: c.PropertyPricingProfile, base: Decimal) -> tuple[
        c.PricingAuthorityStatus, Decimal | None, Decimal | None]:
    status = profile.authority_status
    expiry = profile.price_valid_until
    if status == c.PricingAuthorityStatus.CONFIGURED and expiry is not None:
        if (expiry if expiry.tzinfo else expiry.replace(tzinfo=timezone.utc)) <= c.utc_now():
            status = c.PricingAuthorityStatus.EXPIRED
    if status != c.PricingAuthorityStatus.CONFIGURED:
        return status, None, None
    floor, ceiling = profile.authorized_min_monthly, profile.authorized_max_monthly
    if profile.max_autonomous_discount_rate is not None:
        floor = max(floor, base * (1 - profile.max_autonomous_discount_rate))
    return status, floor, ceiling


def price(profile: c.PropertyPricingProfile, rules: c.PricingRuleSet,
          requirement: c.RequirementProfile, *, months: int, flex: Decimal = Decimal(0),
          proposed: Decimal | None = None, benefits: tuple[c.SelectedBenefit, ...] = (),
          special_terms: tuple[str, ...] = ()) -> c.PricingCalculation:
    if months <= 0 or not flex.is_finite() or flex < 0:
        raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED, "租期或预算弹性无效")
    budget = requirement.budget_monthly
    if budget is not None and profile.currency != requirement.budget_currency:
        raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED, "预算和租金币种不一致")
    if proposed is not None and (not proposed.is_finite() or proposed <= 0 or proposed != money(proposed)):
        raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED, "拟报价须为正金额且最多两位小数")
    base = profile.base_rent_override or (profile.rent_min_monthly + profile.rent_max_monthly) / 2
    rule = discount_rule(rules, months)
    standard = money(base * rule.discount_rate) if rule else None
    rent = (proposed if proposed is not None else standard) if rule else None
    status, floor, ceiling = authority_bounds(profile, base)
    adjusted = rent is not None and rent != standard
    result = c.PricingCalculation(
        property_id=profile.property_id, currency=profile.currency,
        rent_min_monthly=profile.rent_min_monthly, rent_max_monthly=profile.rent_max_monthly,
        base_rent_monthly=base, lease_months=months, lease_discount_rate=rule.discount_rate if rule else None,
        standard_monthly_rent=standard, proposed_monthly_rent=rent,
        adjustment_amount_monthly=rent - standard if adjusted else Decimal(0),
        annual_rent=rent * 12 if rent is not None else None,
        total_contract_rent=(rent * months if rent is not None and
                             (requirement.lease_term_kind == c.LeaseTermKind.EXACT or requirement.lease_term_confirmed)
                             else None),
        effective_discount_rate=rent / base if rent is not None else None,
        customer_budget_monthly=budget, budget_flex_amount=flex,
        candidate_budget_ceiling=budget + flex if budget is not None else None,
        authority_status=status,
        within_authorized_range=(floor is not None and floor <= rent <= ceiling) if adjusted else None,
    )
    result.approval_triggers = evaluate(result, rules, list(benefits), list(special_terms))
    return result


def validate_benefits(catalog: list[c.BenefitCatalogItem], selections: list[c.SelectedBenefit],
                      property_record: c.PropertyRecord, requirement: c.RequirementProfile,
                      *, per_workstation_ids: frozenset[str] = frozenset(),
                      exclusive_groups: tuple[frozenset[str], ...] = ()) -> tuple[list[c.SelectedBenefit], list[dict]]:
    items = {item.benefit_id: item for item in catalog}
    ids = {item.benefit_id for item in selections}
    if (len(items) != len(catalog) or len(ids) != len(selections) or ids - items.keys()
            or any(len(ids & group) > 1 for group in exclusive_groups)):
        raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED, "权益目录、重复选择或互斥组合无效")
    validated, snapshots = [], []
    for selection in selections:
        item = items[selection.benefit_id]
        cap = item.default_quantity
        if item.benefit_id in per_workstation_ids:
            demand = requirement.required_workstations or requirement.headcount
            cap = Decimal(min(property_record.workstations, demand or 0))
        quantity = selection.quantity if selection.quantity is not None else cap
        if quantity is not None and (cap is None or quantity > cap or quantity <= 0
                                     or (item.benefit_id in per_workstation_ids and quantity % 1)):
            raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED, "权益数量超过适用范围")
        validated.append(c.SelectedBenefit(benefit_id=item.benefit_id, quantity=quantity, free=item.free))
        snapshot = item.model_dump(mode="json")
        snapshot["selection"] = validated[-1].model_dump(mode="json")
        if item.unit_value is not None and quantity is not None:
            snapshot["computed_value"] = str(money(item.unit_value * quantity))
        snapshots.append(snapshot)
    return validated, snapshots


def recommend_benefits(catalog: list[c.BenefitCatalogItem], property_record: c.PropertyRecord,
                       requirement: c.RequirementProfile, *, per_workstation_ids: frozenset[str],
                       industry_benefit_ids: frozenset[str],
                       exclusive_groups: tuple[frozenset[str], ...] = ()) -> list[c.SelectedBenefit]:
    """Return up to two eligible catalog suggestions; selection remains explicit."""
    preferred = set(requirement.benefit_preferences)
    ranked = sorted(catalog, key=lambda item: (
        item.benefit_id not in preferred and item.name not in preferred,
        not (requirement.industry in property_record.recommended_industries
             and item.benefit_id in industry_benefit_ids),
        item.benefit_id not in per_workstation_ids, item.benefit_id,
    ))
    selected = []
    for item in ranked:
        chosen = {selection.benefit_id for selection in selected}
        if item.benefit_id in chosen or any(item.benefit_id in group and chosen & group
                                            for group in exclusive_groups):
            continue
        if item.benefit_id in per_workstation_ids and not (
                property_record.workstations and (requirement.required_workstations or requirement.headcount)):
            continue
        selected.append(c.SelectedBenefit(benefit_id=item.benefit_id, free=item.free))
        if len(selected) == 2:
            break
    return validate_benefits(catalog, selected, property_record, requirement,
                             per_workstation_ids=per_workstation_ids,
                             exclusive_groups=exclusive_groups)[0]
