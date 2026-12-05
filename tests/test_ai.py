# M1-01 · 窗口 2 · AI 工程测试

import io
import json
import unittest
from unittest.mock import patch

from src.ai.explainer import LLMRecommendationExplainer
from src.ai.extractor import LLMInquiryExtractor
from src.ai.llm_client import OpenAICompatibleProvider
from src.contracts import (
    CandidateRecord, ContractModel, ErrorCode, ExtractionStatus, RequirementProfile, ServiceError,
)


class FakeProvider:
    def __init__(self, result):
        self.result = result

    def generate_structured(self, *, system_prompt, user_text, schema):
        self.payload = json.loads(user_text)
        if isinstance(self.result, Exception):
            raise self.result
        return schema.model_validate(self.result)


def extraction(values, quotes, *, questions=None, ambiguities=None):
    return FakeProvider({
        "values": values,
        "evidence": [{"field_name": name, "quoted_text": quote, "confidence": 0.95}
                     for name, quote in quotes.items()],
        "questions": questions or [],
        "ambiguities": ambiguities or [],
    })


class ExtractorTests(unittest.TestCase):
    def test_normal_inquiry_and_ambiguity(self):
        quotes = {
            "intent": "需要200平左右的独立办公空间", "industry": "软件公司", "headcount": "25个人",
            "area_target_sqm": "200平左右", "budget_monthly": "每个月2万元",
            "lease_months": "最好能够签两年", "space_types": "独立办公空间",
            "preferred_features": "环境更好的也可以考虑",
        }
        provider = extraction({
            "intent": "LEASING", "industry": "软件", "headcount": 25, "area_target_sqm": 200,
            "budget_monthly": 20000, "lease_months": 24, "space_types": ["独立办公"],
            "preferred_features": ["环境更好"],
        }, quotes, ambiguities=["200平左右"])
        result = LLMInquiryExtractor(provider).extract("，".join(quotes.values()), "L01")
        self.assertEqual(result.status, ExtractionStatus.SUCCESS)
        self.assertEqual(result.profile.budget_monthly, 20000)
        self.assertEqual(result.profile.lease_months, 24)
        self.assertIsNone(result.profile.required_workstations)
        self.assertEqual(len(result.profile.field_evidence), len(quotes))
        self.assertLessEqual(len(result.clarifying_questions), 1)

    def test_unsupported_numeric_value_is_dropped(self):
        provider = extraction({"budget_monthly": 20000, "area_target_sqm": 200, "lease_months": 24},
                              {key: "约20人" for key in ("budget_monthly", "area_target_sqm", "lease_months")})
        result = LLMInquiryExtractor(provider).extract("约20人，预算未定", "L06")
        self.assertIsNone(result.profile.budget_monthly)
        self.assertIsNone(result.profile.area_target_sqm)
        self.assertIsNone(result.profile.lease_months)
        self.assertIn("budget_monthly", result.profile.missing_fields)
        self.assertEqual(result.profile.field_evidence, [])

    def test_nonverbatim_evidence_and_outage_return_failure(self):
        for provider in (
            extraction({"headcount": 25}, {"headcount": "25人"}),
            FakeProvider(ServiceError(ErrorCode.AI_PROVIDER_UNAVAILABLE, "超时")),
        ):
            with self.subTest(provider=provider):
                result = LLMInquiryExtractor(provider).extract("约20人", "L06")
                self.assertEqual(result.status, ExtractionStatus.FAILED)
                self.assertIsNone(result.profile)

    def test_policy_consultation(self):
        raw = "请问新入驻企业有哪些扶持政策"
        result = LLMInquiryExtractor(extraction(
            {"intent": "POLICY_QUESTION"}, {"intent": raw}
        )).extract(raw, "L08")
        self.assertEqual(result.profile.intent, "POLICY_ONLY")
        self.assertIsNone(result.profile.budget_monthly)


def candidate():
    return CandidateRecord.model_validate({
        "candidate_id": "candidate-05", "tier": "NOT_FEASIBLE",
        "property": {"property_id": "p05", "property_code": "F05", "building_location": "C",
                     "area_sqm": 320, "workstations": 45, "space_type": "独立办公"},
        "pricing_profile": {"property_id": "p05", "rent_min_monthly": 25600, "rent_max_monthly": 29000},
        "fit_dimensions": [{"dimension": "area", "status": "FAIL"},
                           {"dimension": "capacity", "status": "FAIL"}],
        "unknown_attributes": ["停车"], "blocking_reasons": ["面积不足"],
    })


class ExplainerTests(unittest.TestCase):
    def test_infeasible_candidate_and_no_internal_fields(self):
        record = candidate()
        before = record.model_dump()
        provider = FakeProvider({"candidates": [{"candidate_index": 0, "focus_dimensions": [1]}]})
        result = LLMRecommendationExplainer(provider).explain(RequirementProfile(inquiry_id="L07"), [record])
        explanation = result.candidates[0]
        self.assertIn("未满足硬性条件", explanation.summary)
        self.assertEqual(explanation.tradeoffs[0], "容量未满足。")
        self.assertTrue(explanation.unknowns)
        self.assertNotIn("25600", json.dumps(provider.payload))
        self.assertNotIn("25600", result.model_dump_json())
        self.assertEqual(before, record.model_dump())

    def test_invalid_reference(self):
        provider = FakeProvider({"candidates": [{"candidate_index": 0, "focus_dimensions": [9]}]})
        with self.assertRaises(ServiceError) as error:
            LLMRecommendationExplainer(provider).explain(RequirementProfile(inquiry_id="L07"), [candidate()])
        self.assertEqual(error.exception.code, ErrorCode.AI_OUTPUT_INVALID)


class _Response(ContractModel):
    answer: int


def response(content):
    return io.BytesIO(json.dumps({
        "choices": [{"finish_reason": "stop", "message": {"content": content}}],
    }).encode())


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.provider = OpenAICompatibleProvider(api_key="test", model_name="test",
                                                 base_url="https://example.invalid", max_attempts=3)

    @patch("src.ai.llm_client.time.sleep")
    @patch("src.ai.llm_client.urlopen")
    def test_retries_timeout_and_invalid_json(self, urlopen, sleep):
        urlopen.side_effect = [TimeoutError(), response("bad json"), response('{"answer": 2}')]
        result = self.provider.generate_structured(system_prompt="test", user_text="test", schema=_Response)
        self.assertEqual(result.answer, 2)
        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    @patch("src.ai.llm_client.time.sleep")
    @patch("src.ai.llm_client.urlopen")
    def test_exhausted_retries(self, urlopen, sleep):
        for failure, expected in ((True, ErrorCode.AI_PROVIDER_UNAVAILABLE),
                                  (False, ErrorCode.AI_OUTPUT_INVALID)):
            urlopen.side_effect = [TimeoutError() if failure else response('{"answer": null}') for _ in range(3)]
            with self.assertRaises(ServiceError) as error:
                self.provider.generate_structured(system_prompt="test", user_text="test", schema=_Response)
            self.assertEqual(error.exception.code, expected)


if __name__ == "__main__":
    unittest.main()

def test_monthly_budget_with_numeric_thousand():
    from decimal import Decimal
    from src.ai.extractor import _has_numeric_support

    assert _has_numeric_support("budget_monthly", Decimal("5000"), "预算一个月 5 千左右")
    assert _has_numeric_support("budget_monthly", Decimal("30000"), "预算 3 万")

def test_evidence_recovers_literal_spacing():
    from src.ai.extractor import _source_quote

    assert _source_quote("预算一个月 5 千左右", "预算一个月5千左右") == "预算一个月 5 千左右"

def test_retries_invalid_evidence_with_correction():
    from unittest.mock import Mock

    from src.ai.extractor import _ExtractionDraft

    invalid = extraction({"headcount": 25}, {"headcount": "25人"})
    corrected = extraction({"headcount": 20}, {"headcount": "20人"})
    provider = Mock(provider_name="test-provider", model_name="test-model")
    provider.generate_structured.side_effect = [invalid.generate_structured(
        system_prompt="", user_text="{}", schema=_ExtractionDraft), corrected.generate_structured(
        system_prompt="", user_text="{}", schema=_ExtractionDraft)]
    result = LLMInquiryExtractor(provider).extract("约20人", "manual")
    assert result.profile.headcount == 20
    assert provider.generate_structured.call_count == 2
    assert "上一次响应未通过验证" in provider.generate_structured.call_args.kwargs["system_prompt"]

def test_descriptive_ambiguity_keeps_verified_requirements():
    provider = extraction({"headcount": 8}, {"headcount": "8 人"},
                          questions=["请确认面积。"], ambiguities=["面积未说明，需补充"])
    result = LLMInquiryExtractor(provider).extract("团队有 8 人", "crm")
    assert result.profile.headcount == 8
    assert result.status == ExtractionStatus.NEEDS_CLARIFICATION
    assert len(result.clarifying_questions) == 1

def test_inferred_colloquial_range_with_source_evidence():
    provider = FakeProvider({
        "values": {"intent": "LEASING", "area_min_sqm": 50, "area_max_sqm": 70},
        "evidence": [
            {"field_name": "intent", "quoted_text": "想找五六十平左右", "confidence": 1.0},
            {"field_name": "area_min_sqm", "quoted_text": "五六十平左右", "confidence": 0.9, "inferred": True},
            {"field_name": "area_max_sqm", "quoted_text": "五六十平左右", "confidence": 0.9, "inferred": True},
        ],
        "questions": [], "ambiguities": [],
        "inferred_ranges": [{"field": "area_sqm", "lower": 50, "upper": 70,
                              "source_text": "五六十平左右", "reasoning": "依据项目口语范围约定"}],
        "semantic_segments": [{"topic": "面积", "source_text": "五六十平左右",
                                "interpretation": "约50至70平方米"}],
    })
    result = LLMInquiryExtractor(provider).extract("想找五六十平左右", "range")
    assert result.profile.area_min_sqm == 50 and result.profile.area_max_sqm == 70
    assert "area_sqm" not in result.profile.missing_fields
    assert len(result.profile.semantic_segments) == 1


@patch("src.ai.llm_client.time.sleep")
@patch("src.ai.llm_client.urlopen")
def test_provider_retries_incomplete_http_response(urlopen, sleep):
    from http.client import IncompleteRead
    urlopen.side_effect = [IncompleteRead(b"", 100), response('{"answer": 2}')]
    provider = OpenAICompatibleProvider(api_key="test", model_name="test", base_url="https://example.invalid")
    assert provider.generate_structured(system_prompt="test", user_text="test", schema=_Response).answer == 2
    assert urlopen.call_count == 2


def test_unqualified_rmb_budget_kept_but_annual_not_misread():
    from decimal import Decimal
    from src.ai.extractor import _has_numeric_support
    for text in ("预算三万", "预算 3 万", "预算30000", "月租不超过三万元"):
        assert _has_numeric_support("budget_monthly", Decimal("30000"), text)
        result = LLMInquiryExtractor(extraction({"budget_monthly":30000}, {"budget_monthly":text})).extract(text, "budget")
        assert result.profile.budget_monthly == 30000
        assert result.profile.budget_currency == "CNY"
    for text in ("年预算三万", "预算每年3万元", "预算三万/年"):
        assert not _has_numeric_support("budget_monthly", Decimal("30000"), text)


def test_default_cny_does_not_require_invented_source_evidence():
    provider = extraction({"budget_monthly":30000,"budget_currency":"CNY"}, {"budget_monthly":"预算三万"})
    result = LLMInquiryExtractor(provider).extract("预算三万", "default-cny")
    assert result.profile.budget_monthly == 30000
    assert result.profile.budget_currency == "CNY"
    assert all(x.field_name != "budget_currency" for x in result.profile.field_evidence)
