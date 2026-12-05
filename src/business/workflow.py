"""Application orchestration helpers; persistence belongs to the caller."""
import hashlib
import unicodedata
from collections.abc import Callable
from uuid import uuid4

from .. import contracts as c
from ..requirement_policy import POLICY_INTENTS, quote_blockers
from .matcher import missing_fields, refresh_status, run_matching
from .pricing import discount_rule, money, price, validate_benefits


def process_inquiry(
    command: c.ProcessInquiryCommand, inquiries: c.InquiryRepository,
    extractor: c.InquiryExtractor,
    load_inventory: Callable[[], tuple[int, list[tuple[c.PropertyRecord, c.PropertyPricingProfile]], c.PricingRuleSet]],
    matches: c.MatchRepository, explainer: c.RecommendationExplainer | None = None,
    *, inquiry: c.InquiryRecord | None = None,
) -> c.WorkflowResult:
    if inquiry is None:
        normalized = " ".join(unicodedata.normalize("NFKC", command.raw_text).casefold().split())
        if not normalized:
            raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED, "询盘不能为空白")
        fingerprint = hashlib.sha256(normalized.encode()).hexdigest()
        duplicate = inquiries.find_by_hash(fingerprint)
        inquiry = inquiries.create(c.InquiryRecord(
            inquiry_id=uuid4().hex, customer_id=command.customer_id, source_channel=command.source_channel,
            raw_text=command.raw_text, normalized_hash=fingerprint,
            status=c.InquiryStatus.DUPLICATE if duplicate else c.InquiryStatus.RECEIVED,
            duplicate_of_inquiry_id=duplicate.inquiry_id if duplicate else None,
        ))
    else:
        duplicate = inquiry.duplicate_of_inquiry_id
    W = c.WorkflowStatus
    result = c.WorkflowResult(status=W.DUPLICATE_REVIEW, inquiry=inquiry)
    if duplicate:
        return result
    try:
        extracted = c.RequirementExtractionResult.model_validate(
            extractor.extract(inquiry.raw_text, inquiry.inquiry_id), from_attributes=True)
    except c.ServiceError as error:
        result.status = W.AI_UNAVAILABLE if error.code == c.ErrorCode.AI_PROVIDER_UNAVAILABLE else W.ERROR
        result.errors.append(error.code.value)
        return result
    except (TypeError, ValueError):
        result.status = W.ERROR
        result.errors.append(c.ErrorCode.AI_OUTPUT_INVALID.value)
        return result
    result.extraction = extracted
    req = extracted.profile
    if extracted.status == c.ExtractionStatus.FAILED:
        message = extracted.error_message or c.ErrorCode.AI_OUTPUT_INVALID.value
        result.status = W.AI_UNAVAILABLE if message.startswith(c.ErrorCode.AI_PROVIDER_UNAVAILABLE.value) else W.ERROR
        result.errors.append(message)
        return result
    if req is not None and req.inquiry_id != inquiry.inquiry_id:
        result.status = W.ERROR
        result.errors.append(c.ErrorCode.AI_OUTPUT_INVALID.value)
        return result
    if req is not None and req.intent in POLICY_INTENTS:
        result.status = W.POLICY_RESPONSE
        result.messages.append("可咨询园区扶持目录。申请资格和可用权益由园区确认。")
        return result
    if req is None or req.intent != c.InquiryIntent.LEASING:
        result.status = W.NEEDS_CONFIRMATION
        return result
    version, inventory, rules = load_inventory()
    missing = missing_fields(req, rules)
    needs_confirmation = bool(missing)
    if needs_confirmation:
        result.messages.extend(f"待确认：{field}" for field in missing)
    if command.run_matching:
        run = run_matching(c.RunMatchingCommand(inquiry_id=inquiry.inquiry_id,
                           budget_flex_amount=command.budget_flex_amount), req, inventory, rules, version, suppress_prices=needs_confirmation)
        if needs_confirmation:
            for candidate in run.candidates:
                candidate.can_create_quote = False
        result.match_run = matches.save(run)
        if explainer is not None and not needs_confirmation and run.candidates:
            try:
                explanation = explainer.explain(req.model_copy(deep=True), [
                    item.model_copy(deep=True) for item in run.candidates
                ])
                result.explanation = c.RecommendationExplanation.model_validate(explanation)
            except Exception:
                result.messages.append("AI 推荐解释暂不可用")
    if needs_confirmation:
        result.status = W.NEEDS_CONFIRMATION
    elif not command.run_matching:
        result.status = W.CANDIDATES_READY
        result.messages.append("需求已校验，等待运行匹配")
    else:
        result.status = (W.CANDIDATES_READY if any(item.can_create_quote for item in run.candidates)
                         else W.NO_CANDIDATES)
    return result


def create_quote(
    command: c.CreateQuoteCommand, run: c.MatchRun, requirement: c.RequirementProfile,
    inventory_version: int, rules: c.PricingRuleSet, catalog: list[c.BenefitCatalogItem],
    *, per_workstation_ids: frozenset[str] = frozenset(),
    exclusive_groups: tuple[frozenset[str], ...] = (),
) -> tuple[c.QuoteRecord, c.ApprovalRecord | None]:
    if (refresh_status(run, inventory_version).status != c.MatchRunStatus.CURRENT
            or run.requirement_version != requirement.requirement_version
            or run.rule_version != rules.version):
        raise c.ServiceError(c.ErrorCode.STALE_MATCH_RESULT, "请重新运行匹配")
    candidate = next((item for item in run.candidates if item.candidate_id == command.candidate_id), None)
    if (command.inquiry_id != run.inquiry_id or requirement.inquiry_id != run.inquiry_id
            or candidate is None or not candidate.can_create_quote
            or candidate.tier == c.CandidateTier.NOT_FEASIBLE
            or missing_fields(requirement, rules) or quote_blockers(requirement)
            or command.lease_months != requirement.lease_months):
        raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED, "请先确认需求及可报价候选")
    benefits, benefit_snapshots = validate_benefits(
        catalog, command.selected_benefits, candidate.property, requirement,
        per_workstation_ids=per_workstation_ids, exclusive_groups=exclusive_groups,
    )
    proposed = command.proposed_monthly_rent
    if command.effective_discount_rate is not None:
        profile = candidate.pricing_profile
        base = profile.base_rent_override or (profile.rent_min_monthly + profile.rent_max_monthly) / 2
        proposed = money(base * command.effective_discount_rate)
    pricing = price(candidate.pricing_profile, rules, requirement, months=command.lease_months,
                    flex=run.budget_flex_amount, proposed=proposed,
                    benefits=tuple(benefits), special_terms=tuple(command.special_terms))
    rule = discount_rule(rules, command.lease_months)
    snapshot = c.QuoteSnapshot(
        property_snapshot=candidate.property.model_dump(mode="json"),
        pricing_snapshot={
            "profile": candidate.pricing_profile.model_dump(mode="json"),
            "calculation": pricing.model_dump(mode="json"),
            "applied_lease_discount": rule.model_dump(mode="json") if rule else None,
            "requested_monthly_rent": str(proposed) if proposed is not None else None,
            "requested_effective_discount_rate":str(command.effective_discount_rate) if command.effective_discount_rate is not None else None,
            "adjustment_reason": command.adjustment_reason, "special_terms": list(command.special_terms),
        },
        pricing_rules_snapshot=rules.model_dump(mode="json"),
        requirement_snapshot=requirement.model_dump(mode="json"),
        benefits_snapshot=benefit_snapshots, inventory_version=inventory_version,
        pricing_rule_version=rules.version, requirement_version=requirement.requirement_version,
    )
    if len([item for item in benefits if item.free]) + len(command.custom_benefits) > rules.max_free_benefit_items_without_approval:
        pricing.approval_triggers.append(c.ApprovalTrigger(code=c.ApprovalTriggerCode.FREE_BENEFITS_OVER_3,
            description="含自定义权益的免费权益超过3项", official_rule=True))
    required = bool(pricing.approval_triggers)
    quote = c.QuoteRecord(
        quote_id=uuid4().hex, inquiry_id=run.inquiry_id, property_id=candidate.property.property_id,
        status=c.QuoteStatus.PENDING_APPROVAL if required else c.QuoteStatus.APPROVED,
        pricing=pricing, selected_benefits=benefits, snapshot=snapshot, approval_required=required,
    )
    approval = (c.ApprovalRecord(approval_id=uuid4().hex, quote_id=quote.quote_id,
                                 status=c.ApprovalStatus.PENDING,
                                 triggers=[trigger.model_copy(deep=True) for trigger in pricing.approval_triggers])
                if required else None)
    return quote, approval


def issue_quote(quote: c.QuoteRecord) -> tuple[c.QuoteRecord, c.CustomerQuoteView]:
    if (quote.status not in (c.QuoteStatus.APPROVED, c.QuoteStatus.ISSUED)
            or quote.pricing.proposed_monthly_rent is None):
        raise c.ServiceError(c.ErrorCode.APPROVAL_REQUIRED, "当前报价不可对外出具")
    issued = quote.model_copy(deep=True, update={
        "status": c.QuoteStatus.ISSUED, "issued_at": quote.issued_at or c.utc_now(),
    })
    prop = quote.snapshot.property_snapshot
    from .quotation import public_calculation_lines
    view = c.CustomerQuoteView(
        calculation_details=public_calculation_lines(quote,validate_public=True),
        quote_number=quote.snapshot.quote_number,
        quote_id=quote.quote_id, property_code=prop["property_code"], building_location=prop["building_location"],
        area_sqm=prop["area_sqm"], workstations=prop["workstations"], space_type=prop["space_type"],
        lease_months=quote.pricing.lease_months, approved_monthly_rent=quote.pricing.proposed_monthly_rent,
        annual_rent=quote.pricing.annual_rent, total_contract_rent=quote.pricing.total_contract_rent,
        selected_benefits=[item.model_copy(deep=True, update={"note": None}) for item in quote.selected_benefits]
            + [c.SelectedBenefit(benefit_id=text, free=True) for text in quote.snapshot.custom_benefits],
        issued_at=issued.issued_at, valid_until=quote.snapshot.valid_until,
        company_name=(quote.snapshot.customer or {}).get("company_name"),
    )
    return issued, view
