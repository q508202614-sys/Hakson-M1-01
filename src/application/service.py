"""Composition root for the local leasing application."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv

from .. import contracts as c
from ..ai.explainer import LLMRecommendationExplainer
from ..ai.extractor import LLMInquiryExtractor
from ..ai.llm_client import OpenAICompatibleProvider
from ..business import approval, matcher, pricing, workflow
from ..data import repositories as data
from ..data.importer import import_workbook


class PersistingExtractor:
    def __init__(self, service, extractor):
        self.service = service
        self.extractor = extractor

    def extract(self, raw_text, inquiry_id):
        if self.extractor is None:
            raise c.ServiceError(c.ErrorCode.AI_PROVIDER_UNAVAILABLE, "请配置模型或手动填写需求。")
        result = self.extractor.extract(raw_text, inquiry_id)
        if result.profile is not None:
            result.profile = self.service.save_requirement(result.profile)
        return result


class LeasingService:
    def __init__(self, database, provider=None):
        self.database = database
        self.inquiries = data.SQLiteInquiryRepository(database)
        self.properties = data.SQLitePropertyRepository(database)
        self.matches = data.SQLiteMatchRepository(database)
        self.quotes = data.SQLiteQuoteRepository(database)
        self.approvals = data.SQLiteApprovalRepository(database)
        self.extractor = PersistingExtractor(self, LLMInquiryExtractor(provider) if provider else None)
        self.explainer = LLMRecommendationExplainer(provider) if provider else None
        self.results = {}

    def _inventory(self):
        return data.load_inventory(self.database)

    def process_inquiry(self, command):
        result = workflow.process_inquiry(command, self.inquiries, self.extractor,
                                          self._inventory, self.matches, self.explainer)
        self.results[result.inquiry.inquiry_id] = result
        return result

    def list_samples(self):
        return data.list_imported_inquiries(self.database)

    def process_sample(self, inquiry_id):
        inquiry = self.inquiries.get(inquiry_id)
        if inquiry_id not in self.list_samples() or inquiry is None:
            raise c.ServiceError(c.ErrorCode.RECORD_NOT_FOUND, "官方样本不存在。")
        result = workflow.process_inquiry(
            c.ProcessInquiryCommand(raw_text=inquiry.raw_text),
            self.inquiries, self.extractor, self._inventory, self.matches, self.explainer, inquiry=inquiry,
        )
        self.results[inquiry_id] = result

    def save_requirement(self, profile):
        previous = data._load_requirement(self.database, profile.inquiry_id)
        profile = profile.model_copy(update={"requirement_version": previous.requirement_version + 1 if previous else 1})
        _, _, rules = self._inventory()
        status = c.InquiryStatus.NEEDS_CONFIRMATION if matcher.missing_fields(profile, rules) else c.InquiryStatus.READY
        return data._store_requirement(self.database, profile, status)


    def confirm_requirement(self, inquiry_id, values, budget_flex_amount):
        inquiry = self.inquiries.get(inquiry_id)
        if inquiry is None:
            raise c.ServiceError(c.ErrorCode.RECORD_NOT_FOUND, "询盘不存在。")
        previous = data._load_requirement(self.database, inquiry_id)
        values = {**(previous.model_dump() if previous else {}), **values,
                  "inquiry_id": inquiry_id, "intent": c.InquiryIntent.LEASING,
                  "field_evidence": [item for item in previous.field_evidence
                                     if item.field_name not in values] if previous else [],
                  "inferred_fields": []}
        command = c.RunMatchingCommand(inquiry_id=inquiry_id, budget_flex_amount=budget_flex_amount)
        profile = c.RequirementProfile.model_validate(values)
        version, inventory, rules = self._inventory()
        missing = matcher.missing_fields(profile, rules)
        profile.missing_fields = missing
        profile = self.save_requirement(profile)
        run = self.matches.save(matcher.run_matching(command, profile, inventory, rules, version))
        self.results[inquiry_id] = c.WorkflowResult(
            status=c.WorkflowStatus.NEEDS_CONFIRMATION if missing else c.WorkflowStatus.CANDIDATES_READY,
            inquiry=inquiry, extraction=c.RequirementExtractionResult(
                status=c.ExtractionStatus.NEEDS_CLARIFICATION if missing else c.ExtractionStatus.SUCCESS,
                profile=profile,
            ), match_run=run,
        )
        return run


    def get_workflow(self, inquiry_id):
        inquiry = self.inquiries.get(inquiry_id)
        if inquiry is None:
            raise c.ServiceError(c.ErrorCode.RECORD_NOT_FOUND, "询盘不存在。")
        result = self.results.get(inquiry_id)
        if result is None:
            profile = data._load_requirement(self.database, inquiry_id)
            status = c.WorkflowStatus.NEEDS_CONFIRMATION
            extraction = None
            if profile is not None:
                _, _, rules = self._inventory()
                missing = matcher.missing_fields(profile, rules)
                if profile.intent == c.InquiryIntent.POLICY_QUESTION:
                    status = c.WorkflowStatus.POLICY_RESPONSE
                elif not missing and profile.intent == c.InquiryIntent.LEASING:
                    status = c.WorkflowStatus.CANDIDATES_READY
                extraction = c.RequirementExtractionResult(
                    status=c.ExtractionStatus.NEEDS_CLARIFICATION if missing else c.ExtractionStatus.SUCCESS,
                    profile=profile,
                )
            elif inquiry.duplicate_of_inquiry_id:
                status = c.WorkflowStatus.DUPLICATE_REVIEW
            result = c.WorkflowResult(status=status, inquiry=inquiry, extraction=extraction)
        run = data.latest_match(self.database, inquiry_id)
        if run:
            run = matcher.refresh_status(run, data._inventory_version(self.database))
        return result.model_copy(update={"match_run": run})

    def run_matching(self, command):
        requirement = data._load_requirement(self.database, command.inquiry_id)
        if requirement is None:
            raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED, "请先填写结构化需求。")
        version, inventory, rules = self._inventory()
        return self.matches.save(matcher.run_matching(command, requirement, inventory, rules, version))

    def list_properties(self, filters=None):
        return self.properties.list(filters)

    def upsert_property(self, command):
        return self.properties._upsert(command.property, command.pricing, command.change_reason, command.operator)

    def deactivate_property(self, property_id, reason):
        return data._deactivate_property(self.properties, property_id, reason)

    def quote_benefit_options(self, inquiry_id, candidate_id):
        run = data.latest_match(self.database, inquiry_id)
        candidate = next((item for item in run.candidates if item.candidate_id == candidate_id), None) if run else None
        if candidate is None:
            raise c.ServiceError(c.ErrorCode.RECORD_NOT_FOUND, "候选房源不存在。")
        requirement = data._load_requirement(self.database, inquiry_id)
        _, catalog = data._load_d01_rules(self.database)
        suggestions = pricing.recommend_benefits(
            catalog, candidate.property, requirement, per_workstation_ids=frozenset({"工位补贴"}),
            industry_benefit_ids=frozenset({"高企政策代办", "产业资源对接"}),
        )
        return {"catalog": {item.benefit_id: item.name for item in catalog},
                "suggested": [item.benefit_id for item in suggestions]}

    def create_quote(self, command):
        run = data.latest_match(self.database, command.inquiry_id)
        if run is None:
            raise c.ServiceError(c.ErrorCode.RECORD_NOT_FOUND, "当前没有匹配结果。")
        requirement = data._load_requirement(self.database, command.inquiry_id)
        version, _, rules = self._inventory()
        _, catalog = data._load_d01_rules(self.database)
        quote, record = workflow.create_quote(command, run, requirement, version, rules, catalog,
                                              per_workstation_ids=frozenset({"工位补贴"}))
        return data.save_quote_with_approval(self.database, quote, record)

    def _quote(self, quote_id):
        quote = self.quotes.get(quote_id)
        if quote is None:
            raise c.ServiceError(c.ErrorCode.RECORD_NOT_FOUND, "报价不存在。")
        return quote

    def submit_for_approval(self, quote_id, comment=None):
        quote = self._quote(quote_id)
        record = data.approval_for_quote(self.database, quote_id)
        if quote.status != c.QuoteStatus.PENDING_APPROVAL or record is None:
            raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED, "该报价没有待审批记录。")
        if comment:
            record.comment = comment
            data.save_quote_with_approval(self.database, quote, record, quote.status)
        return record

    def decide_approval(self, command):
        record = self.approvals.get(command.approval_id)
        if record is None:
            raise c.ServiceError(c.ErrorCode.RECORD_NOT_FOUND, "审批不存在。")
        quote = self._quote(record.quote_id)
        updated, decision = approval.decide(quote, record, command)
        data.save_quote_with_approval(self.database, updated, decision, quote.status)
        return decision

    def get_quote(self, quote_id, view):
        quote = self._quote(quote_id)
        if view == c.QuoteViewType.CUSTOMER:
            issued, customer = workflow.issue_quote(quote)
            if quote.status != issued.status:
                data.save_quote_with_approval(self.database, issued, previous_status=quote.status)
            return customer
        payload = quote.pricing.model_dump()
        fields = {key: value for key, value in payload.items() if key in c.InternalQuoteView.model_fields}
        return c.InternalQuoteView(quote_id=quote.quote_id, status=quote.status,
                                   property_code=quote.snapshot.property_snapshot["property_code"],
                                   selected_benefits=quote.selected_benefits, **fields)

    def list_quotes(self, filters):
        return data.quote_rows(self.database, filters.get("view") == "CUSTOMER")

    def get_property_editor(self, property_id):
        prop = self.properties.get(property_id)
        price = data._load_pricing(self.database, property_id)
        if prop is None or price is None:
            raise c.ServiceError(c.ErrorCode.RECORD_NOT_FOUND, "房源不存在。")
        return {"property": prop, "pricing": price}

    def save_property_editor(self, command, *, expected_version, discount_rules=None, benefits=None):
        if discount_rules is not None or benefits is not None:
            raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED, "房源租期规则与权益沿用 D01 目录。")
        return self.properties._upsert(command.property, command.pricing, command.change_reason,
                                       command.operator, expected_version=expected_version)

    def list_property_versions(self, property_id):
        return data.property_versions(self.database, property_id)


    def list_approvals(self, filters):
        return data.approval_rows(self.database, filters.get("status"))

    def current_operator(self):
        return "local_operator"


def create_service():
    root = Path(__file__).resolve().parents[2]
    load_dotenv(root / ".env")
    demo = os.getenv("M1_DEMO_MODE", "").lower() in {"1", "true"}
    demo_directory = TemporaryDirectory(prefix="m1-leasing-demo-") if demo else None
    database = Path(demo_directory.name) / "app.db" if demo_directory else root / "data" / "app.db"
    import_workbook(root / "data" / "source" / "official_D01.xlsx", database)
    try:
        provider = OpenAICompatibleProvider.from_env()
    except (c.ServiceError, ValueError):
        provider = None
    service = LeasingService(database, provider)
    service.demo_directory = demo_directory
    return service

