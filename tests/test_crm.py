import json

import pytest

from src import contracts as c
from src.application.service import LeasingService
from src.data.importer import import_workbook


class CRMProvider:
    def __init__(self, responses):
        self.responses = responses
        self.requests = []

    def generate_structured(self, *, system_prompt, user_text, schema):
        raw = json.loads(user_text)["inquiry"]
        self.requests.append(raw)
        response = self.responses[raw]
        if isinstance(response, Exception):
            raise response
        fields, quotes = response
        return schema.model_validate({"values": fields, "evidence": [
            {"field_name": key, "quoted_text": quote, "confidence": 1.0} for key, quote in quotes.items()
        ], "questions": [], "ambiguities": []})


@pytest.fixture
def crm(tmp_path):
    database = tmp_path / "crm.db"
    import_workbook("data/source/official_D01.xlsx", database)
    service = LeasingService(database)
    return database, service.list_samples()


def test_l01_l02_l03_l06_crm_and_manual_match(crm):
    db, raws = crm
    cases = [
        ("L01", 25, 200, 20000, 24, "数字经济方向", "独立房间", "预算 2 万/月左右", "先租 2 年"),
        ("L02", 8, 60, 5000, 12, "文创小团队", "共享工位", "预算一个月 5 千左右", "租期 1 年"),
        ("L06", 20, 150, None, 24, "数字经济相关业务", "独立房间", None, "租 2 年"),
    ]
    responses = {}
    for key, count, area, budget, term, industry, space, budget_quote, lease_quote in cases:
        raw = raws[key]
        fields = dict(intent="LEASING", headcount=count, area_target_sqm=area, lease_months=term,
                      industry=industry, space_types=["共享办公" if key == "L02" else "独立办公"])
        quotes = dict(intent=raw, headcount=f"{count} 人", area_target_sqm=f"{area}㎡", lease_months=lease_quote,
                      industry=industry, space_types=space)
        if key in {"L02", "L06"}:
            quotes["headcount"] = f"{count} 个人"
        if budget is not None:
            fields["budget_monthly"] = budget
            quotes["budget_monthly"] = budget_quote
        responses[raw] = fields, quotes

    provider = CRMProvider(responses)
    service = LeasingService(db, crm_provider=provider)
    records = {}
    for key, *_ in cases:
        contact = {"company_name": f"CRM {key}", "contact_name": "联系人", "phone": "10086",
                   "whatsapp": "+86000000", "email": "demo@example.test"}
        result = service.save_customer_intake({**contact, "source_channel": "D01", "raw_text": raws[key]})
        records[key] = result
        assert service.get_workflow(result["inquiry_id"]).match_run is None
        customer = service.get_customer_details(result["customer_id"])["customer"]
        assert all(customer[k] == v for k, v in contact.items())
        assert contact["email"] not in provider.requests[-1]
    duplicate = service.save_customer_intake({"source_channel": "D01", "raw_text": raws["L03"]},
                                             records["L01"]["customer_id"])
    assert duplicate["status"] == "DUPLICATE"
    assert service.inquiries.get(duplicate["inquiry_id"]).duplicate_of_inquiry_id == records["L01"]["inquiry_id"]
    assert len(provider.requests) == 3

    reopened = LeasingService(db)
    rows = {item["customer"]["company_name"]: item for item in reopened.list_customers()}
    assert rows["CRM L02"]["requirement"]["budget_monthly"] == "5000"
    assert rows["CRM L06"]["extraction_status"] == "NEEDS_CONFIRMATION"
    assert rows["CRM L06"]["requirement"]["budget_monthly"] is None
    assert all(item["match_status"] is None for item in rows.values())
    with pytest.raises(c.ServiceError) as error:
        reopened.analyze_customer_match(duplicate["customer_id"], duplicate["inquiry_id"])
    assert error.value.code == c.ErrorCode.DUPLICATE_INQUIRY

    l02 = records["L02"]
    run = reopened.analyze_customer_match(l02["customer_id"], l02["inquiry_id"])
    candidate = next(x for x in run.candidates if x.property.property_code == "F04")
    reopened.create_quote(c.CreateQuoteCommand(
        inquiry_id=l02["inquiry_id"], candidate_id=candidate.candidate_id, lease_months=12))
    detail = reopened.get_customer_details(l02["customer_id"])
    assert detail["matches"][0]["candidates"] > 0
    assert detail["quotes"][0]["monthly_rent"] == "4200.00"
    reopened.update_customer_details(l02["customer_id"], {"company_name": "已更新", "email": "updated@example.test"})
    assert reopened.get_customer_details(l02["customer_id"])["customer"]["email"] == "updated@example.test"

    l06 = records["L06"]
    run = reopened.analyze_customer_match(l06["customer_id"], l06["inquiry_id"])
    assert not run.candidates
    assert reopened.get_recommendation_policy(l06["inquiry_id"])["recommendation_blockers"] == ["预算"]


def test_failed_extraction_retains_contact_and_original_inquiry(crm):
    db, raws = crm
    raw = raws["L02"]
    provider = CRMProvider({raw: c.ServiceError(c.ErrorCode.AI_PROVIDER_UNAVAILABLE, "测试中断")})
    service = LeasingService(db, crm_provider=provider)
    result = service.save_customer_intake({"company_name": "失败保留测试", "phone": "10000",
                                           "source_channel": "测试", "raw_text": raw})
    reopened = LeasingService(db)
    detail = reopened.get_customer_details(result["customer_id"])
    assert detail["customer"]["phone"] == "10000"
    assert detail["inquiries"][0]["raw_text"] == raw
    assert reopened.list_customers()[0]["extraction_status"] == "ERROR"
    assert detail["matches"] == []


    reopened.confirm_requirement(result["inquiry_id"], {"headcount": 8, "area_target_sqm": 60,
                                 "budget_monthly": 5000, "lease_months": 12}, 0, False)
    detail = reopened.get_customer_details(result["customer_id"])
    assert detail["inquiries"][0]["extraction_status"] == "ERROR"
    assert detail["inquiries"][0]["extraction_error"]
    assert reopened.list_customers()[0]["match_status"] is None
def test_manual_confirmation_rechecks_previous_missing_fields(crm):
    db, raws = crm
    service = LeasingService(db)
    result = service.save_customer_intake({"company_name": "补录测试", "source_channel": "D01",
                                           "raw_text": raws["L06"]})
    inquiry = result["inquiry_id"]
    service.save_requirement(c.RequirementProfile(
        inquiry_id=inquiry, intent=c.InquiryIntent.LEASING, headcount=20, area_target_sqm=150,
        lease_months=24, missing_fields=["budget_monthly"]))
    service.confirm_requirement(inquiry, {"budget_monthly": 18000}, 0, False)
    reopened = LeasingService(db)
    assert reopened.inquiries.get(inquiry).status == c.InquiryStatus.READY
    assert reopened.get_workflow(inquiry).extraction.profile.missing_fields == []
    assert reopened.get_customer_details(result["customer_id"])["matches"] == []
