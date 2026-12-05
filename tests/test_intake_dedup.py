from pathlib import Path
from types import SimpleNamespace
import json
import pytest
from src import contracts as c
from src.application.service import LeasingService
from src.data.importer import import_workbook
from src.data import repositories as data


class Extractor:
    def __init__(self):self.calls=[]
    def extract(self,raw,inquiry_id):
        self.calls.append(raw)
        return c.RequirementExtractionResult(status=c.ExtractionStatus.SUCCESS,profile=c.RequirementProfile(
            inquiry_id=inquiry_id,intent=c.InquiryIntent.LEASING,industry="数字经济",headcount=25,
            area_target_sqm=200,budget_monthly=20000,lease_months=24,space_types=["独立办公"]))


class DuplicateAI:
    model_name="mock-dedup"
    def __init__(self):self.calls=[];self.fail=False;self.invalid=False
    def generate_structured(self,**kwargs):
        payload=json.loads(kwargs["user_text"]);self.calls.append(payload)
        if self.fail:raise c.ServiceError(c.ErrorCode.AI_PROVIDER_UNAVAILABLE,"模拟查重超时")
        return kwargs["schema"](summary="原文高度相似，但公司身份需要人工确认",assessments=[dict(
            customer_id="unknown-id" if self.invalid else x["customer_id"],same_company="UNCERTAIN",confidence=.96,
            demand_similarity=1,reason="需求原文相同，缺少公司身份资料，不能直接合并",evidence_fields=["raw_text"])
            for x in payload["existing_customers"]])


@pytest.fixture
def intake(tmp_path):
    db=tmp_path/"app.db";import_workbook("data/source/official_D01.xlsx",db)
    s=LeasingService(db);ex=Extractor();ai=DuplicateAI()
    s.crm_extractor=SimpleNamespace(extractor=ex);s.advisor=SimpleNamespace(provider=ai)
    return s,ex,ai


def raw():return "我们是做数字经济方向的，团队25人，想要独立房间，大概200㎡，预算2万/月左右，打算先租2年。"


def test_pasted_text_and_sample_source_have_identical_database_dedup(intake):
    s,ex,ai=intake
    first=s.analyze_intake({"raw_text":raw(),"source_channel":"D01样本 · L01"})
    assert len(s.list_customers())==1 and not ai.calls
    second=s.analyze_intake({"raw_text":raw(),"source_channel":"手动粘贴"})
    assert second["pending_duplicate_review"] and len(ex.calls)==2 and len(ai.calls)==1
    assert len(s.list_customers())==1
    staged=s.get_intake_review(second["review_id"])
    assert staged["report"]["assessments"][0]["demand_similarity"]==1
    assert staged["report"]["assessments"][0]["confidence"]==.96
    linked=s.resolve_intake({"review_id":second["review_id"],"decision":"SAME","customer_id":first["customer_id"]})
    assert linked["customer_id"]==first["customer_id"] and linked["duplicate_of"]==first["inquiry_id"]
    assert len(s.list_customers())==1
    assert len(s.get_customer_details(first["customer_id"])["inquiries"])==2
    assert s.inquiries.get(linked["inquiry_id"]).source_channel=="手动粘贴"
    assert s.resolve_intake({"review_id":second["review_id"],"decision":"SAME","customer_id":first["customer_id"]})==linked
    assert len(ex.calls)==2 and len(ai.calls)==1


def test_operator_can_keep_identical_demands_as_separate_customers(intake):
    s,ex,ai=intake
    s.analyze_intake({"raw_text":raw(),"source_channel":"渠道A","company_name":"同名企业","phone":"123"})
    pending=s.analyze_intake({"raw_text":raw(),"source_channel":"渠道B","company_name":"同名企业","phone":"123"})
    result=s.resolve_intake({"review_id":pending["review_id"],"decision":"SEPARATE"})
    assert len(s.list_customers())==2 and result["duplicate_of"] is None
    assert s._requirement(result["inquiry_id"]).budget_monthly==20000


def test_new_channel_never_overwrites_original_contacts_or_requirement(intake):
    s,_,_=intake
    old=s.analyze_intake({"raw_text":raw(),"source_channel":"官网","company_name":"原企业","phone":"111"})
    original=s.get_customer_details(old["customer_id"])["customer"]
    req=s._requirement(old["inquiry_id"])
    pending=s.analyze_intake({"raw_text":raw(),"source_channel":"WhatsApp","company_name":"另一个名称","phone":"222"})
    result=s.resolve_intake({"review_id":pending["review_id"],"decision":"SAME","customer_id":old["customer_id"]})
    assert s.get_customer_details(old["customer_id"])["customer"]==original
    assert s._requirement(old["inquiry_id"])==req
    assert s.get_intake_review(pending["review_id"])["customer"]["phone"]=="222"
    assert result["duplicate_of"]==old["inquiry_id"]


@pytest.mark.parametrize("failure",["fail","invalid"])
def test_ai_failure_or_invalid_ids_never_fake_a_duplicate_verdict(intake,failure):
    s,_,ai=intake;s.analyze_intake({"raw_text":raw(),"source_channel":"A"})
    setattr(ai,failure,True)
    pending=s.analyze_intake({"raw_text":raw(),"source_channel":"B"})
    review=s.get_intake_review(pending["review_id"])
    assert review["ai_error"] and review["report"] is None
    assert review["raw_text"]==raw() and review["profile"]["headcount"]==25
    assert len(s.list_customers())==1
    ai.fail=False;ai.invalid=False;s.retry_intake_duplicate_check(pending["review_id"])
    assert s.get_intake_review(pending["review_id"])["report"]


def test_invalid_merge_target_is_rejected_without_any_customer_mutation(intake):
    s,_,_=intake;s.analyze_intake({"raw_text":raw(),"source_channel":"A"})
    pending=s.analyze_intake({"raw_text":raw(),"source_channel":"B"})
    with pytest.raises(c.ServiceError):s.resolve_intake({"review_id":pending["review_id"],"decision":"SAME","customer_id":"invented"})
    assert len(s.list_customers())==1


def test_nonverbatim_paraphrase_is_recalled_from_structured_requirements(intake):
    s,_,ai=intake;s.analyze_intake({"raw_text":raw(),"source_channel":"A"})
    result=s.analyze_intake({"raw_text":"二十五位同事做互联网业务，计划两百平方米独立办公室，每月两万，先签两年。","source_channel":"B"})
    assert result["pending_duplicate_review"] and len(ai.calls)==1
    assert "L01" not in json.dumps(ai.calls[-1],ensure_ascii=False)


def test_extraction_failure_retains_incoming_data(intake):
    s,_,_=intake
    s.crm_extractor=SimpleNamespace(extractor=None)
    result=s.analyze_intake({"raw_text":"全新未填写需求","source_channel":"电话","company_name":"测试企业"})
    assert result["status"]=="ERROR" and s.inquiries.get(result["inquiry_id"]).raw_text=="全新未填写需求"
    assert len(s.list_customers())==1
    assert s.get_workflow(result["inquiry_id"]).errors


@pytest.mark.parametrize("action,expected",[("视为同一客户，关联已有档案",1),("分别入库（新客户）",2)])
def test_ui_can_choose_to_keep_or_link_with_confidence(intake,action,expected):
    from streamlit.testing.v1 import AppTest
    from src.ui.service_adapter import ServiceAdapter
    s,_,_=intake;s.analyze_intake({"raw_text":raw(),"source_channel":"A"})
    result=s.analyze_intake({"raw_text":raw(),"source_channel":"B"})
    app=AppTest.from_file(Path("app.py").resolve(),default_timeout=30)
    app.session_state["leasing_service"]=ServiceAdapter(s)
    app.session_state["pending_intake_review"]=result["review_id"]
    app.run()
    assert not app.exception
    assert any("96%" in item.value for item in app.markdown)
    next(x for x in app.button if x.label==action).click().run()
    assert not app.exception and len(s.list_customers())==expected
    assert app.session_state["leasing_inquiry"]



def test_pending_review_survives_service_reload_and_demo_reset_clears_it(intake,tmp_path):
    s,_,_=intake;s.analyze_intake({"raw_text":raw(),"source_channel":"A"})
    pending=s.analyze_intake({"raw_text":raw(),"source_channel":"B"})
    fresh=LeasingService(s.database)
    assert fresh.list_pending_intakes()[0]["review_id"]==pending["review_id"]
    data.reset_customer_demo_data(s.database,tmp_path/"backup.db")
    assert fresh.list_pending_intakes()==[] and fresh.list_customers()==[]


def test_existing_customer_touchpoint_also_runs_extract_then_ai_review(intake):
    s,ex,ai=intake
    first=s.analyze_intake({"raw_text":raw(),"source_channel":"A","company_name":"已存企业","phone":"123"})
    result=s.analyze_intake({"raw_text":raw(),"source_channel":"B"},first["customer_id"])
    assert result["pending_duplicate_review"] and len(ex.calls)==2 and len(ai.calls)==1


def test_official_l01_l03_are_inputs_not_fixed_duplicate_customer_ids(intake):
    s,ex,ai=intake
    first=s.analyze_intake({"raw_text":s.list_samples()["L01"],"source_channel":"D01样本 · L01"})
    other=s.analyze_intake({"raw_text":s.list_samples()["L03"],"source_channel":"D01样本 · L03"})
    assert other["pending_duplicate_review"]
    assert len(ex.calls)==2 and len(ai.calls)==1 and len(s.list_customers())==1
    report=s.get_intake_review(other["review_id"])
    assert report["candidates"][0]["customer_id"]==first["customer_id"]
    assert first["customer_id"]!="d01:L01"


def test_workbench_sample_then_paste_triggers_shared_dedup_panel(intake):
    from streamlit.testing.v1 import AppTest
    from src.ui.service_adapter import ServiceAdapter
    s,ex,ai=intake
    s.demo_directory=SimpleNamespace() # Test fixture already uses an isolated temporary database.
    app=AppTest.from_file(Path("app.py").resolve(),default_timeout=30)
    app.session_state["leasing_service"]=ServiceAdapter(s)
    app.run()
    app.selectbox[0].set_value("L01").run()
    next(x for x in app.button if x.label=="分析样本").click().run()
    assert not app.exception and len(s.list_customers())==1
    next(x for x in app.text_area if x.label=="客户原始需求").set_value(s.list_samples()["L01"])
    next(x for x in app.button if x.label=="分析需求").click().run()
    assert not app.exception and len(s.list_customers())==1
    assert len(ex.calls)==2 and len(ai.calls)==1
    assert any("高度相似" in x.value for x in app.warning)
    assert any(x.label=="分别入库（新客户）" for x in app.button)
    assert any(x.label=="视为同一客户，关联已有档案" for x in app.button)
