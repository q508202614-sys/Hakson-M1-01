from decimal import Decimal
from pathlib import Path
import pytest
from src import contracts as c
from src.data import repositories as data
from test_quote_acceptance import ready_quote,customer_feedback_quote
from test_quote_request_audit import request_quote,final_approve


@pytest.fixture
def preview_quote(request_quote):
    s,old,reviewer=request_quote
    active=data.active_leasing_rules(s.database)
    rules=active.pricing.model_dump(mode="json");rules["quote_confirm_before_audit"]=True
    data.publish_leasing_rules(s.database,active.rule_version,changes={"pricing":rules})
    run=s.prepare_candidate_list(old.snapshot.customer_id,old.inquiry_id)
    candidate=next(x for x in run.candidates if x.property.property_code=="F04")
    q=s.create_quote(c.CreateQuoteCommand(inquiry_id=old.inquiry_id,candidate_id=candidate.candidate_id,
        lease_months=12,selected_benefits=[c.SelectedBenefit(benefit_id="工位补贴",quantity=8)]))
    reviewer.requests.clear();return s,q,reviewer


def save(s,qid,**payload):
    return s.save_quote_proposal(c.QuoteCustomerResponse(quote_id=qid,decision="NEGOTIATE",**payload))


def test_saving_rate_then_price_refreshes_actual_calculation_not_lease_rule(preview_quote):
    s,q,reviewer=preview_quote;number=s.list_quotes({"view":"INTERNAL"})[0]["quote_number"]
    first=save(s,q.quote_id,effective_discount_rate="0.7")
    q1=s.quotes.get(first["quote_id"])
    assert q1.status==c.QuoteStatus.DRAFT and q1.pricing.proposed_monthly_rent==2940
    assert q1.pricing.effective_discount_rate==Decimal("0.7") and q1.pricing.lease_discount_rate==1
    assert q1.pricing.annual_rent==35280 and not reviewer.requests and first["review"] is None
    rows=dict(s.get_customer_proposal(q1.quote_id)["rows"])
    assert "70.00%" in rows["本次报价折扣"] and "100" in rows["官方租期优惠"]
    assert list(rows).index("最终年租")==list(rows).index("最终月租")+1
    assert "35280.00" in rows["最终年租"] and "× 12" in rows["最终年租"]
    assert not first["requires_exception_approval"]
    with pytest.raises(c.ServiceError):s.confirm_quote_draft(q1.quote_id)
    assert data.approval_for_quote(s.database,q1.quote_id) is None
    second=save(s,q1.quote_id,proposed_monthly_rent=4000)
    q2=s.quotes.get(second["quote_id"])
    assert q2.pricing.proposed_monthly_rent==4000 and q2.pricing.annual_rent==48000
    assert q2.pricing.effective_discount_rate==Decimal(4000)/Decimal(4200)
    assert q2.snapshot.pricing_snapshot["requested_effective_discount_rate"] is None
    assert not reviewer.requests and len(s.list_quotes({"view":"INTERNAL"}))==1
    assert s.list_quotes({"view":"INTERNAL"})[0]["quote_number"]==number


def test_adding_rights_preserves_saved_price_and_accept_triggers_one_audit(preview_quote):
    s,q,reviewer=preview_quote
    p=save(s,q.quote_id,effective_discount_rate="0.7")
    p=save(s,p["quote_id"],new_benefits=["额外停车权益"])
    qid=p["quote_id"]
    assert s.quotes.get(qid).pricing.proposed_monthly_rent==2940 and not reviewer.requests
    assert "额外停车权益" in str(s.get_customer_proposal(qid)["rows"])
    result=s.respond_to_quote(c.QuoteCustomerResponse(quote_id=qid,decision="ACCEPT"))
    assert len(reviewer.requests)==1 and result["workflow_status"]=="未审批"
    with pytest.raises(c.ServiceError):s.generate_quote_pdf(qid)


def test_accept_even_initial_template_audits_then_requires_review_and_production(preview_quote):
    s,q,reviewer=preview_quote
    assert not reviewer.requests
    result=s.respond_to_quote(c.QuoteCustomerResponse(quote_id=q.quote_id,decision="ACCEPT"))
    assert len(reviewer.requests)==1 and result["workflow_status"]=="未审核"
    final_approve(s,q.quote_id)
    assert s.get_quote_package(q.quote_id)["workflow_status"]=="待制作"
    pdf=s.generate_quote_pdf(q.quote_id)
    assert pdf.startswith(b"%PDF") and s.get_quote_package(q.quote_id)["workflow_status"]=="可下载"
    assert len(reviewer.requests)==1


def test_ui_save_refreshes_dialog_and_report_before_any_ai_then_final_make(preview_quote):
    from streamlit.testing.v1 import AppTest
    from src.ui.service_adapter import ServiceAdapter
    s,q,reviewer=preview_quote
    app=AppTest.from_file(Path("app.py").resolve(),default_timeout=30)
    app.session_state["leasing_service"]=ServiceAdapter(s)
    app.session_state["leasing_page"]="报价历史查询"
    app.session_state["quote_section"]="客户反馈"
    app.session_state["leasing_quote"]=q.quote_id
    app.session_state["generated_quote_pdf"]=(q.quote_id,b"OLD_PDF")
    app.run()
    def click(label):
        next(x for x in app.button if x.label==label).click().run()
        assert not app.exception,app.exception
    next(x for x in app.radio if x.label=="议价方式").set_value("填写期望折扣").run()
    next(x for x in app.text_input if x.label.startswith("期望折扣")).set_value("0.7")
    click("保存提交（刷新报价表）")
    assert not reviewer.requests and app.segmented_control[0].value=="客户反馈"
    assert next(x for x in app.metric if x.label=="本次报价月租（元）").value=="2940.00"
    assert next(x for x in app.metric if x.label=="本次报价折扣").value=="7折"
    assert "generated_quote_pdf" not in app.session_state
    next(x for x in app.radio if x.label=="议价方式").set_value("填写期望月租").run()
    next(x for x in app.text_input if x.label.startswith("期望月租")).set_value("4000")
    click("保存提交（刷新报价表）")
    assert not reviewer.requests
    assert next(x for x in app.metric if x.label=="本次报价月租（元）").value=="4000.00"
    click("接受方案，进入AI审核")
    assert len(reviewer.requests)==1 and app.segmented_control[0].value=="AI审核"
    click("进入人工审核")
    next(x for x in app.checkbox if x.label=="已核对房源、价格、折扣、权益和商务条件").check()
    click("批准")
    assert app.segmented_control[0].value=="报价制作"
    click("制作正式报价单PDF")
    assert any(x.label=="下载报价单PDF" for x in app.get("download_button"))
    assert len(reviewer.requests)==1
