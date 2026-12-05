from pathlib import Path
from types import SimpleNamespace
import pytest
from src import contracts as c
from src.data import repositories as data
from test_quote_acceptance import ready_quote,customer_feedback_quote,FullQuoteReviewer


@pytest.fixture
def request_quote(customer_feedback_quote):
    s,old,reviewer=customer_feedback_quote
    active=data.active_leasing_rules(s.database)
    rules=active.pricing.model_dump(mode="json");rules["quote_ai_on_request"]=True
    data.publish_leasing_rules(s.database,active.rule_version,changes={"pricing":rules})
    run=s.prepare_candidate_list(old.snapshot.customer_id,old.inquiry_id)
    candidate=next(x for x in run.candidates if x.property.property_code=="F04")
    quote=s.create_quote(c.CreateQuoteCommand(inquiry_id=old.inquiry_id,candidate_id=candidate.candidate_id,
        lease_months=12,selected_benefits=[c.SelectedBenefit(benefit_id="工位补贴",quantity=8)]))
    reviewer.requests.clear()
    return s,quote,reviewer


def final_approve(s,qid):
    a=s.submit_for_approval(qid)
    return s.decide_approval(c.ApprovalDecisionCommand(approval_id=a.approval_id,approved=True,decision_by="验收"))


def test_initial_template_and_accept_never_call_quote_ai(request_quote):
    s,q,reviewer=request_quote
    p=s.get_quote_package(q.quote_id)
    assert p["review"] is None and p["workflow_status"]=="待客户反馈" and not p["requires_exception_approval"]
    result=s.respond_to_quote(c.QuoteCustomerResponse(quote_id=q.quote_id,decision="ACCEPT"))
    assert result["workflow_status"]=="未审核" and not reviewer.requests
    with pytest.raises(c.ServiceError):s.generate_quote_pdf(q.quote_id)
    final_approve(s,q.quote_id)
    assert s.generate_quote_pdf(q.quote_id).startswith(b"%PDF") and not reviewer.requests


@pytest.mark.parametrize("payload,exception",[({"effective_discount_rate":"0.95"},False),({"effective_discount_rate":"0.7"},True),
    ({"new_benefits":["asdf随意内容"]},True)])
def test_one_request_one_ai_call_and_python_floor_remains_independent(request_quote,payload,exception):
    s,q,reviewer=request_quote
    p=s.respond_to_quote(c.QuoteCustomerResponse(quote_id=q.quote_id,decision="NEGOTIATE",**payload))
    assert len(reviewer.requests)==1
    assert p["requires_exception_approval"]==exception
    assert p["workflow_status"]==("未审批" if exception else "未审核")
    if exception:
        with pytest.raises(c.ServiceError):final_approve(s,p["quote_id"])
    else:final_approve(s,p["quote_id"])
    assert len(reviewer.requests)==1


@pytest.mark.parametrize("result_type",["RISK","NEEDS_CONFIRMATION","FAILED"])
def test_ai_nonpass_routes_to_exception_without_any_numeric_redline(request_quote,result_type):
    s,q,reviewer=request_quote
    class Reviewer(FullQuoteReviewer):
        def generate_structured(self,**kwargs):
            if result_type=="FAILED":raise c.ServiceError(c.ErrorCode.AI_PROVIDER_UNAVAILABLE,"模拟超时")
            result=super().generate_structured(**kwargs)
            result.checks[0].status=result_type
            return result
    s.advisor=SimpleNamespace(provider=Reviewer())
    p=s.respond_to_quote(c.QuoteCustomerResponse(quote_id=q.quote_id,decision="NEGOTIATE",effective_discount_rate="0.95"))
    assert p["requires_exception_approval"] and p["exception_approval"]["status"]=="PENDING"
    assert any("AI" in reason for reason in p["exception_reasons"])
    with pytest.raises(c.ServiceError):final_approve(s,p["quote_id"])
    s.decide_exception_approval(p["quote_id"],True,"人工复核例外")
    final_approve(s,p["quote_id"])


def test_approval_edit_reaudits_and_requires_new_exception_then_final_review(request_quote):
    s,q,reviewer=request_quote
    p=s.respond_to_quote(c.QuoteCustomerResponse(quote_id=q.quote_id,decision="NEGOTIATE",effective_discount_rate="0.7"))
    old=p["quote_id"];number=s.list_quotes({"view":"INTERNAL"})[0]["quote_number"]
    p=s.revise_approval_request(old,{"effective_discount_rate":"0.95","selected_benefits":[{"benefit_id":"工位补贴","quantity":8}],"adjustment_reason":"审批调整"})
    new=p["quote_id"]
    assert old!=new and s.quotes.get(old).status==c.QuoteStatus.VOID and len(reviewer.requests)==2
    assert s.list_quotes({"view":"INTERNAL"})[0]["quote_number"]==number
    assert p["requires_exception_approval"] and p["workflow_status"]=="未审批"
    with pytest.raises(c.ServiceError):s.decide_exception_approval(old,True,"不可复用旧版")
    with pytest.raises(c.ServiceError):final_approve(s,new)
    s.decide_exception_approval(new,True,"批准本次修订")
    assert s.get_quote_package(new)["workflow_status"]=="未审核"
    with pytest.raises(c.ServiceError):s.generate_quote_pdf(new)
    final_approve(s,new)
    assert len(reviewer.requests)==2
    with pytest.raises(c.ServiceError):s.revise_approval_request(new,{"effective_discount_rate":"0.9"})


def test_ui_initial_template_row_addition_and_approval_editor(request_quote):
    from streamlit.testing.v1 import AppTest
    from src.ui.service_adapter import ServiceAdapter
    s,q,reviewer=request_quote
    app=AppTest.from_file(Path("app.py").resolve(),default_timeout=30)
    app.session_state["leasing_service"]=ServiceAdapter(s)
    app.session_state["leasing_page"]="报价历史查询"
    app.session_state["quote_section"]="报价制作"
    app.session_state["leasing_quote"]=q.quote_id
    app.run()
    assert not app.exception and not reviewer.requests
    assert not any(x.label=="AI核验并生成报价表" for x in app.button)
    next(x for x in app.text_input if x.label=="新增权益第1条").set_value("asdf")
    next(x for x in app.button if x.label=="新增一条").click().run()
    assert next(x for x in app.text_input if x.label=="新增权益第1条").value=="asdf"
    next(x for x in app.text_input if x.label=="新增权益第2条").set_value("额外停车权益")
    next(x for x in app.button if x.label=="提交议价 / 权益申请").click().run()
    assert not app.exception and app.segmented_control[0].value=="人工审批" and len(reviewer.requests)==1
    next(x for x in app.button if x.label=="我已知晓").click().run()
    assert any(x.label=="审批中修改方案" for x in app.expander)
    for item in app.text_input:
        if item.label.startswith("新增权益第"):item.set_value("")
    next(x for x in app.text_input if x.label=="审批修改说明").set_value("删除无效权益，采用标准方案")
    next(x for x in app.button if x.label=="保存修改并重新核验").click().run()
    assert not app.exception and len(reviewer.requests)==2
    assert app.segmented_control[0].value=="人工审批"
    next(x for x in app.checkbox if x.label=="已核对本次红线与特殊权益申请").check()
    next(x for x in app.button if x.label=="批准例外申请").click().run()
    assert not app.exception and app.segmented_control[0].value=="人工审核"


def test_initial_custom_terms_cannot_pretend_to_be_standard_template(request_quote):
    s,q,reviewer=request_quote
    modified=s.create_quote(c.CreateQuoteCommand(inquiry_id=q.inquiry_id,candidate_id=q.snapshot.candidate_id,
        lease_months=12,custom_benefits=["未核实额外权益"]))
    p=s.respond_to_quote(c.QuoteCustomerResponse(quote_id=modified.quote_id,decision="ACCEPT"))
    assert len(reviewer.requests)==1 and p["requires_exception_approval"]


def test_real_catalog_entitlement_can_pass_ai_without_exception(request_quote):
    s,q,reviewer=request_quote
    benefit=next(x for x in data.active_leasing_rules(s.database).benefits if x.benefit_id!="工位补贴")
    p=s.respond_to_quote(c.QuoteCustomerResponse(quote_id=q.quote_id,decision="NEGOTIATE",new_benefits=[benefit.name]))
    assert len(reviewer.requests)==1 and not p["requires_exception_approval"]
    assert p["workflow_status"]=="未审核"
