"""Deterministic approval rules and state transitions."""
from .. import contracts as c


def evaluate(pricing: c.PricingCalculation, rules: c.PricingRuleSet,
             benefits: list[c.SelectedBenefit], special_terms: list[str]) -> list[c.ApprovalTrigger]:
    C = c.ApprovalTriggerCode
    rent = pricing.proposed_monthly_rent
    rate = pricing.effective_discount_rate
    count = sum(item.free for item in benefits)
    annual_base = pricing.base_rent_monthly * 12
    checks = [
        (rules.key_account_annual_threshold is not None and annual_base >= rules.key_account_annual_threshold,
         C.KEY_ACCOUNT, "大客户：基准年租金达到门槛，必须人工处理及审批", False, annual_base),
        (pricing.lease_discount_rate is None, C.DISCOUNT_RULE_NOT_FOUND, "租期没有明确折扣档", True, pricing.lease_months),
        (rent is not None and rent < pricing.rent_min_monthly, C.BELOW_REFERENCE_MIN, "月租低于参考下限", True, rent),
        (rate is not None and rate < rules.minimum_effective_discount_before_approval,
         C.EFFECTIVE_DISCOUNT_BELOW_85, "有效折扣低于审批阈值", True, rate),
        (count > rules.max_free_benefit_items_without_approval, C.FREE_BENEFITS_OVER_3,
         "免费权益项目数超过上限", True, count),
        (pricing.within_authorized_range is False and pricing.authority_status != c.PricingAuthorityStatus.CONFIGURED,
         C.AUTHORITY_NOT_CONFIGURED, "自主调价授权未配置或已过期", False, pricing.authority_status),
        (pricing.within_authorized_range is False and pricing.authority_status == c.PricingAuthorityStatus.CONFIGURED,
         C.OUTSIDE_AUTHORIZED_RANGE, "拟报价超出自主授权", False, rent),
        (bool(special_terms), C.SPECIAL_TERMS, "存在特殊商业条件", False, "；".join(special_terms)),
    ]
    return [c.ApprovalTrigger(code=code, description=description, official_rule=official,
                              evidence_value=str(value))
            for triggered, code, description, official, value in checks if triggered]


def decide(quote: c.QuoteRecord, approval: c.ApprovalRecord,
           command: c.ApprovalDecisionCommand) -> tuple[c.QuoteRecord, c.ApprovalRecord]:
    if (approval.approval_id != command.approval_id or approval.quote_id != quote.quote_id
            or approval.status != c.ApprovalStatus.PENDING
            or quote.status != c.QuoteStatus.PENDING_APPROVAL or not command.decision_by.strip()):
        raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED, "审批记录或状态无效")
    decision = c.ApprovalStatus.APPROVED if command.approved else c.ApprovalStatus.REJECTED
    if command.approved and quote.pricing.proposed_monthly_rent is None:
        raise c.ServiceError(c.ErrorCode.PRICING_RULE_NOT_FOUND, "请确认适用规则并重新测算")
    return (
        quote.model_copy(deep=True, update={"status": c.QuoteStatus(decision.value)}),
        approval.model_copy(deep=True, update={"status": decision, "decision": decision.value,
                                              "decision_by": command.decision_by, "decision_at": c.utc_now(),
                                              "comment": command.comment}),
    )


def exception_triggers(quote):
    """Ordinary unconfigured-authority requests still require final human authorization."""
    if quote.snapshot.pricing_rules_snapshot.get("customer_response_required"):
        return [item for item in quote.pricing.approval_triggers if item.code!=c.ApprovalTriggerCode.AUTHORITY_NOT_CONFIGURED]
    return quote.pricing.approval_triggers
