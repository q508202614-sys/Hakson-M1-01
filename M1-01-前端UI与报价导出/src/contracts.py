# Shared Pydantic contracts for M1-01 AI Leasing Agent.
# Python 3.11+ / Pydantic 2.x
# This is the cross-module contract. Do not change without architecture-owner approval.

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from enum import StrEnum
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True, use_enum_values=False)


class InquiryStatus(StrEnum):
    RECEIVED = "RECEIVED"
    EXTRACTED = "EXTRACTED"
    NEEDS_CONFIRMATION = "NEEDS_CONFIRMATION"
    DUPLICATE = "DUPLICATE"
    READY = "READY"
    ERROR = "ERROR"


class ExtractionStatus(StrEnum):
    SUCCESS = "SUCCESS"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
    FAILED = "FAILED"


class InquiryIntent(StrEnum):
    LEASING = "LEASING"
    POLICY_QUESTION = "POLICY_QUESTION"
    OTHER = "OTHER"
    UNCLEAR = "UNCLEAR"


class PropertyStatus(StrEnum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    LEASED = "LEASED"
    MAINTENANCE = "MAINTENANCE"


class FitStatus(StrEnum):
    PASS = "PASS"
    PARTIAL = "PARTIAL"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"


class CandidateTier(StrEnum):
    WITHIN_BUDGET = "WITHIN_BUDGET"
    BUDGET_UPGRADE = "BUDGET_UPGRADE"
    TRADEOFF = "TRADEOFF"
    OUT_OF_BUDGET = "OUT_OF_BUDGET"
    NOT_FEASIBLE = "NOT_FEASIBLE"


class MatchRunStatus(StrEnum):
    CURRENT = "CURRENT"
    STALE = "STALE"
    FAILED = "FAILED"


class PricingAuthorityStatus(StrEnum):
    CONFIGURED = "CONFIGURED"
    NOT_CONFIGURED = "NOT_CONFIGURED"
    EXPIRED = "EXPIRED"


class QuoteStatus(StrEnum):
    DRAFT = "DRAFT"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    ISSUED = "ISSUED"
    VOID = "VOID"


class ApprovalStatus(StrEnum):
    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class WorkflowStatus(StrEnum):
    NEEDS_CONFIRMATION = "NEEDS_CONFIRMATION"
    POLICY_RESPONSE = "POLICY_RESPONSE"
    DUPLICATE_REVIEW = "DUPLICATE_REVIEW"
    CANDIDATES_READY = "CANDIDATES_READY"
    NO_CANDIDATES = "NO_CANDIDATES"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    QUOTE_READY = "QUOTE_READY"
    AI_UNAVAILABLE = "AI_UNAVAILABLE"
    ERROR = "ERROR"


class QuoteViewType(StrEnum):
    INTERNAL = "INTERNAL"
    CUSTOMER = "CUSTOMER"


class ApprovalTriggerCode(StrEnum):
    BELOW_REFERENCE_MIN = "BELOW_REFERENCE_MIN"
    EFFECTIVE_DISCOUNT_BELOW_85 = "EFFECTIVE_DISCOUNT_BELOW_85"
    FREE_BENEFITS_OVER_3 = "FREE_BENEFITS_OVER_3"
    OUTSIDE_AUTHORIZED_RANGE = "OUTSIDE_AUTHORIZED_RANGE"
    AUTHORITY_NOT_CONFIGURED = "AUTHORITY_NOT_CONFIGURED"
    SPECIAL_TERMS = "SPECIAL_TERMS"
    DISCOUNT_RULE_NOT_FOUND = "DISCOUNT_RULE_NOT_FOUND"


class ErrorCode(StrEnum):
    VALIDATION_FAILED = "VALIDATION_FAILED"
    AI_PROVIDER_UNAVAILABLE = "AI_PROVIDER_UNAVAILABLE"
    AI_OUTPUT_INVALID = "AI_OUTPUT_INVALID"
    RECORD_NOT_FOUND = "RECORD_NOT_FOUND"
    DUPLICATE_INQUIRY = "DUPLICATE_INQUIRY"
    PRICING_RULE_NOT_FOUND = "PRICING_RULE_NOT_FOUND"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    STALE_MATCH_RESULT = "STALE_MATCH_RESULT"
    DATABASE_ERROR = "DATABASE_ERROR"
    EXPORT_ERROR = "EXPORT_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class FieldEvidence(ContractModel):
    field_name: str
    quoted_text: str
    confidence: float | None = Field(default=None, ge=0, le=1)
    inferred: bool = False


class CustomerRecord(ContractModel):
    customer_id: str
    company_name: str | None = None
    industry: str | None = None
    contact_name: str | None = None
    contact_channel: str | None = None
    notes: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class InquiryRecord(ContractModel):
    inquiry_id: str
    customer_id: str | None = None
    source_channel: str | None = None
    raw_text: str = Field(min_length=1)
    normalized_hash: str
    status: InquiryStatus = InquiryStatus.RECEIVED
    duplicate_of_inquiry_id: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


class RequirementProfile(ContractModel):
    inquiry_id: str
    intent: InquiryIntent = InquiryIntent.UNCLEAR
    industry: str | None = None
    headcount: int | None = Field(default=None, ge=1)
    required_workstations: int | None = Field(default=None, ge=1)
    area_min_sqm: Decimal | None = Field(default=None, gt=0)
    area_target_sqm: Decimal | None = Field(default=None, gt=0)
    area_max_sqm: Decimal | None = Field(default=None, gt=0)
    budget_monthly: Decimal | None = Field(default=None, ge=0)
    budget_currency: str = "CNY"
    lease_months: int | None = Field(default=None, ge=1)
    space_types: list[str] = Field(default_factory=list)
    must_have_features: list[str] = Field(default_factory=list)
    preferred_features: list[str] = Field(default_factory=list)
    location_preference: str | None = None
    benefit_preferences: list[str] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    inferred_fields: list[str] = Field(default_factory=list)
    field_evidence: list[FieldEvidence] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    requirement_version: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def validate_area_range(self) -> "RequirementProfile":
        if self.area_min_sqm is not None and self.area_max_sqm is not None:
            if self.area_min_sqm > self.area_max_sqm:
                raise ValueError("area_min_sqm cannot exceed area_max_sqm")
        return self


class RequirementExtractionResult(ContractModel):
    status: ExtractionStatus
    profile: RequirementProfile | None = None
    clarifying_questions: list[str] = Field(default_factory=list)
    provider: str | None = None
    model_name: str | None = None
    error_message: str | None = None


class PropertyRecord(ContractModel):
    property_id: str
    property_code: str
    building_location: str
    area_sqm: Decimal = Field(gt=0)
    workstations: int = Field(ge=0)
    space_type: str
    recommended_industries: list[str] = Field(default_factory=list)
    features: dict[str, Any] = Field(default_factory=dict)
    status: PropertyStatus = PropertyStatus.ACTIVE
    version: int = Field(default=1, ge=1)
    source_label: str = "D01"
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class PropertyPricingProfile(ContractModel):
    property_id: str
    currency: str = "CNY"
    rent_min_monthly: Decimal = Field(gt=0)
    rent_max_monthly: Decimal = Field(gt=0)
    base_rent_override: Decimal | None = Field(default=None, gt=0)
    authorized_min_monthly: Decimal | None = Field(default=None, gt=0)
    authorized_max_monthly: Decimal | None = Field(default=None, gt=0)
    max_autonomous_discount_rate: Decimal | None = Field(default=None, gt=0, le=1)
    authority_status: PricingAuthorityStatus = PricingAuthorityStatus.NOT_CONFIGURED
    price_valid_until: datetime | None = None
    version: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def validate_pricing_profile(self) -> "PropertyPricingProfile":
        if self.rent_min_monthly > self.rent_max_monthly:
            raise ValueError("rent_min_monthly cannot exceed rent_max_monthly")
        if self.authorized_min_monthly is not None and self.authorized_max_monthly is not None:
            if self.authorized_min_monthly > self.authorized_max_monthly:
                raise ValueError("authorized_min_monthly cannot exceed authorized_max_monthly")
        if self.authority_status == PricingAuthorityStatus.CONFIGURED:
            if self.authorized_min_monthly is None or self.authorized_max_monthly is None:
                raise ValueError("CONFIGURED authority requires authorized min and max")
        return self


class LeaseDiscountRule(ContractModel):
    min_months: int = Field(ge=1)
    max_months: int | None = Field(default=None, ge=1)
    discount_rate: Decimal = Field(gt=0, le=1)
    source: str = "D01"

    @model_validator(mode="after")
    def validate_term(self) -> "LeaseDiscountRule":
        if self.max_months is not None and self.min_months > self.max_months:
            raise ValueError("min_months cannot exceed max_months")
        return self


class PricingRuleSet(ContractModel):
    rule_set_id: str = "D01_DEFAULT"
    version: int = Field(default=1, ge=1)
    lease_discount_rules: list[LeaseDiscountRule] = Field(default_factory=lambda: [
        LeaseDiscountRule(min_months=12, max_months=12, discount_rate=Decimal("1.00")),
        LeaseDiscountRule(min_months=24, max_months=24, discount_rate=Decimal("0.95")),
        LeaseDiscountRule(min_months=36, max_months=None, discount_rate=Decimal("0.90")),
    ])
    minimum_effective_discount_before_approval: Decimal = Decimal("0.85")
    max_free_benefit_items_without_approval: int = Field(default=3, ge=0)
    required_fields: list[str] = Field(default_factory=lambda: [
        "area", "headcount", "budget_monthly", "lease_months"
    ])


class BenefitCatalogItem(ContractModel):
    benefit_id: str
    name: str
    description: str | None = None
    unit: str | None = None
    default_quantity: Decimal | None = Field(default=None, gt=0)
    unit_value: Decimal | None = Field(default=None, ge=0)
    currency: str | None = None
    free: bool = True
    source: str = "D01"


class SelectedBenefit(ContractModel):
    benefit_id: str
    quantity: Decimal | None = Field(default=None, gt=0)
    free: bool = True
    note: str | None = None


class BudgetFlex(ContractModel):
    customer_budget_monthly: Decimal = Field(gt=0)
    flex_amount: Decimal = Field(default=Decimal("0"), ge=0)
    currency: str = "CNY"

    @property
    def candidate_ceiling(self) -> Decimal:
        return self.customer_budget_monthly + self.flex_amount


class ProcessInquiryCommand(ContractModel):
    raw_text: str = Field(min_length=1)
    customer_id: str | None = None
    source_channel: str | None = None
    budget_flex_amount: Decimal = Field(default=Decimal("0"), ge=0)
    run_matching: bool = True


class PropertyFilters(ContractModel):
    status: PropertyStatus | None = PropertyStatus.ACTIVE
    space_type: str | None = None
    industry: str | None = None


class PropertyUpsertCommand(ContractModel):
    property: PropertyRecord
    pricing: PropertyPricingProfile
    change_reason: str = Field(min_length=1)
    operator: str = "local_operator"


class RunMatchingCommand(ContractModel):
    inquiry_id: str
    budget_flex_amount: Decimal = Field(default=Decimal("0"), ge=0)
    include_out_of_budget: bool = True
    include_near_matches: bool = True


class FitDimension(ContractModel):
    dimension: str
    status: FitStatus
    requirement_value: str | None = None
    property_value: str | None = None
    evidence: str | None = None
    inferred: bool = False


class ApprovalTrigger(ContractModel):
    code: ApprovalTriggerCode
    description: str
    official_rule: bool = False
    evidence_value: str | None = None


class PricingCalculation(ContractModel):
    property_id: str
    currency: str = "CNY"
    rent_min_monthly: Decimal
    rent_max_monthly: Decimal
    base_rent_monthly: Decimal
    lease_months: int
    lease_discount_rate: Decimal | None = None
    standard_monthly_rent: Decimal | None = None
    adjustment_amount_monthly: Decimal = Decimal("0")
    proposed_monthly_rent: Decimal | None = None
    annual_rent: Decimal | None = None
    total_contract_rent: Decimal | None = None
    effective_discount_rate: Decimal | None = None
    customer_budget_monthly: Decimal | None = None
    budget_flex_amount: Decimal = Decimal("0")
    candidate_budget_ceiling: Decimal | None = None
    authority_status: PricingAuthorityStatus = PricingAuthorityStatus.NOT_CONFIGURED
    within_authorized_range: bool | None = None
    approval_triggers: list[ApprovalTrigger] = Field(default_factory=list)
    calculation_version: int = 1


class CandidateRecord(ContractModel):
    candidate_id: str
    property: PropertyRecord
    pricing_profile: PropertyPricingProfile
    tier: CandidateTier
    fit_dimensions: list[FitDimension] = Field(default_factory=list)
    advantages: list[str] = Field(default_factory=list)
    tradeoffs: list[str] = Field(default_factory=list)
    unknown_attributes: list[str] = Field(default_factory=list)
    blocking_reasons: list[str] = Field(default_factory=list)
    pricing_preview: PricingCalculation | None = None
    can_create_quote: bool = False


class MatchRun(ContractModel):
    run_id: str
    inquiry_id: str
    requirement_version: int
    inventory_version: int
    budget_flex_amount: Decimal = Decimal("0")
    status: MatchRunStatus = MatchRunStatus.CURRENT
    candidates: list[CandidateRecord] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class CandidateExplanation(ContractModel):
    candidate_id: str
    summary: str
    advantages: list[str] = Field(default_factory=list)
    tradeoffs: list[str] = Field(default_factory=list)
    sales_talking_points: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)


class RecommendationExplanation(ContractModel):
    overall_summary: str
    candidates: list[CandidateExplanation] = Field(default_factory=list)
    disclaimer: str = "说明仅基于已提供的房源数据；未知属性不作推断。"


class CreateQuoteCommand(ContractModel):
    inquiry_id: str
    candidate_id: str
    lease_months: int = Field(ge=1)
    proposed_monthly_rent: Decimal | None = Field(default=None, gt=0)
    selected_benefits: list[SelectedBenefit] = Field(default_factory=list)
    special_terms: list[str] = Field(default_factory=list)
    adjustment_reason: str | None = None


class QuoteSnapshot(ContractModel):
    property_snapshot: dict[str, Any]
    pricing_snapshot: dict[str, Any]
    pricing_rules_snapshot: dict[str, Any]
    requirement_snapshot: dict[str, Any]
    benefits_snapshot: list[dict[str, Any]] = Field(default_factory=list)
    inventory_version: int
    pricing_rule_version: int
    requirement_version: int
    created_at: datetime = Field(default_factory=utc_now)


class QuoteRecord(ContractModel):
    quote_id: str
    inquiry_id: str
    property_id: str
    status: QuoteStatus
    pricing: PricingCalculation
    selected_benefits: list[SelectedBenefit] = Field(default_factory=list)
    snapshot: QuoteSnapshot
    approval_required: bool = False
    created_at: datetime = Field(default_factory=utc_now)
    issued_at: datetime | None = None


class ApprovalRecord(ContractModel):
    approval_id: str
    quote_id: str
    status: ApprovalStatus
    triggers: list[ApprovalTrigger] = Field(default_factory=list)
    decision: str | None = None
    decision_by: str | None = None
    decision_at: datetime | None = None
    comment: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


class ApprovalDecisionCommand(ContractModel):
    approval_id: str
    approved: bool
    decision_by: str = Field(min_length=1)
    comment: str | None = None


class InternalQuoteView(ContractModel):
    quote_id: str
    status: QuoteStatus
    property_code: str
    rent_min_monthly: Decimal
    rent_max_monthly: Decimal
    base_rent_monthly: Decimal
    standard_monthly_rent: Decimal | None = None
    proposed_monthly_rent: Decimal | None = None
    effective_discount_rate: Decimal | None = None
    authority_status: PricingAuthorityStatus
    approval_triggers: list[ApprovalTrigger] = Field(default_factory=list)
    selected_benefits: list[SelectedBenefit] = Field(default_factory=list)


class CustomerQuoteView(ContractModel):
    quote_id: str
    property_code: str
    building_location: str
    area_sqm: Decimal
    workstations: int
    space_type: str
    lease_months: int
    approved_monthly_rent: Decimal
    annual_rent: Decimal | None = None
    total_contract_rent: Decimal | None = None
    selected_benefits: list[SelectedBenefit] = Field(default_factory=list)
    issued_at: datetime
    # Deliberately excludes reference rent, floor price, authority and approval fields.


class WorkflowResult(ContractModel):
    status: WorkflowStatus
    inquiry: InquiryRecord | None = None
    extraction: RequirementExtractionResult | None = None
    match_run: MatchRun | None = None
    explanation: RecommendationExplanation | None = None
    quote: QuoteRecord | None = None
    messages: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class ServiceError(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        recoverable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.recoverable = recoverable
        self.details = details or {}


# Provider and repository interfaces. Implementations live in their owning modules.
class LLMProvider(Protocol):
    def generate_structured(
        self, *, system_prompt: str, user_text: str, schema: type[BaseModel]
    ) -> BaseModel:
        ...


class InquiryExtractor(Protocol):
    def extract(self, raw_text: str, inquiry_id: str) -> RequirementExtractionResult:
        ...


class RecommendationExplainer(Protocol):
    def explain(
        self, requirements: RequirementProfile, candidates: list[CandidateRecord]
    ) -> RecommendationExplanation:
        ...


class CustomerRepository(Protocol):
    def create_or_get(self, customer: CustomerRecord) -> CustomerRecord:
        ...


class InquiryRepository(Protocol):
    def create(self, inquiry: InquiryRecord) -> InquiryRecord:
        ...

    def get(self, inquiry_id: str) -> InquiryRecord | None:
        ...

    def find_by_hash(self, normalized_hash: str) -> InquiryRecord | None:
        ...


class PropertyRepository(Protocol):
    def list(self, filters: PropertyFilters | None = None) -> list[PropertyRecord]:
        ...

    def get(self, property_id: str) -> PropertyRecord | None:
        ...

    def upsert(
        self, property: PropertyRecord, pricing: PropertyPricingProfile, change_reason: str
    ) -> PropertyRecord:
        ...


class MatchRepository(Protocol):
    def save(self, match_run: MatchRun) -> MatchRun:
        ...

    def mark_stale_for_property(self, property_id: str, new_inventory_version: int) -> int:
        ...


class QuoteRepository(Protocol):
    def save(self, quote: QuoteRecord) -> QuoteRecord:
        ...

    def get(self, quote_id: str) -> QuoteRecord | None:
        ...


class ApprovalRepository(Protocol):
    def save(self, approval: ApprovalRecord) -> ApprovalRecord:
        ...

    def get(self, approval_id: str) -> ApprovalRecord | None:
        ...


class ApplicationService(Protocol):
    def process_inquiry(self, command: ProcessInquiryCommand) -> WorkflowResult:
        ...

    def list_properties(self, filters: PropertyFilters | None = None) -> list[PropertyRecord]:
        ...

    def upsert_property(self, command: PropertyUpsertCommand) -> PropertyRecord:
        ...

    def run_matching(self, command: RunMatchingCommand) -> MatchRun:
        ...

    def create_quote(self, command: CreateQuoteCommand) -> QuoteRecord:
        ...

    def submit_for_approval(self, quote_id: str, comment: str | None = None) -> ApprovalRecord:
        ...

    def decide_approval(self, command: ApprovalDecisionCommand) -> ApprovalRecord:
        ...

    def deactivate_property(self, property_id: str, reason: str) -> PropertyRecord:
        ...

    def get_quote(
        self, quote_id: str, view: QuoteViewType
    ) -> InternalQuoteView | CustomerQuoteView:
        ...
