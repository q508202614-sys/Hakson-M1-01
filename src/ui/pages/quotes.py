import streamlit as st

from src.export.quote_exporter import customer_quote_rows
from src.ui.gateway import UIError, call, notice, saved
from src.ui.pages.matching import current_run, display


def create_draft_from_current_match(service):
    workflow = current_run(service)
    run = workflow.get("match_run") or {}
    candidates = {item["candidate_id"]: item for item in run.get("candidates", [])
                  if run.get("status") == "CURRENT" and item.get("can_quote") is True}
    if not candidates:
        st.caption("当前没有可报价的推荐方案。")
        return
    with st.expander("从匹配结果创建报价草稿"):
        candidate = st.selectbox("推荐方案", list(candidates),
                                 format_func=lambda key: candidates[key]["property_code"])
        if st.button("创建报价草稿", key="create_quote_manager"):
            created = call(service, "create_candidate_draft", workflow["inquiry_id"], candidate)
            select_quote(created["quote_id"])
            saved("报价草稿已保存。")


def select_quote(quote_id):
    st.session_state.leasing_quote = quote_id
    st.session_state.pop("quote_history_INTERNAL", None)
    st.session_state.leasing_navigation=("报价历史查询","客户反馈")


def render_quote_details(detail):
    customer = detail["customer"] or {}
    property_info = detail["property"]
    st.badge(detail["status"])
    st.caption(f'房源版本 {display(detail["property_version"])} · 规则版本 {display(detail["rule_version"])}')
    left, right = st.columns(2)
    with left:
        st.subheader("客户与房源")
        for field, label in (("company_name", "公司"), ("contact_name", "联系人"), ("phone", "电话"),
                             ("whatsapp", "WhatsApp"), ("email", "邮箱")):
            st.text(f"{label}  {display(customer.get(field))}")
        st.text(f'房源  {display(detail["property_code"])}')
        st.text(f'位置  {display(property_info.get("building_location"))}')
        st.text(f'房型  {display(property_info.get("space_type"))}')
        st.text(f'面积（㎡）  {display(property_info.get("area_sqm"))}')
        st.text(f'工位  {display(property_info.get("workstations"))}')
    with right:
        st.subheader("商务条件")
        for field, label in (("proposed_monthly_rent", "拟报价月租"), ("effective_discount_rate", "有效折扣系数"),
                             ("annual_rent", "年度租金"), ("lease_months", "租赁期限（月）"),
                             ("valid_until", "有效期至"), ("business_notes", "商务备注"),
                             ("special_terms", "特殊商业条件")):
            st.text(f"{label}  {display(detail[field])}")
        benefits = [f'{item["benefit_id"]} × {item["quantity"]}' if item["quantity"] is not None
                    else item["benefit_id"] for item in detail["selected_benefits"]]
        st.text(f"扶持权益  {display(benefits)}")
    with st.expander("内部核验"):
        st.text(f'匹配记录  {display(detail["match_run_id"])}')
        st.text(f'修订来源  {display(detail["supersedes_quote_id"])}')
        st.text(f'触发审批原因  {display([item["description"] for item in detail["approval_triggers"]])}')


def show_quote_package(service, quote_id):
    package=call(service,"get_quote_package",quote_id)
    st.badge(package.get("workflow_status",package["status"]))
    if package.get("demo_zero_costs"):
        st.info("仅作为演示：物业费、空调费、水电及其他能耗费、押金、税费口径统一按0元列示，不代表实际收费或免收承诺。")
    if package.get("customer_response"):
        decision=package["customer_response"]["decision"]
        if package["customer_response"].get("details",{}).get("draft_only"):
            st.info("修改已保存，等待接受当前方案后进入AI审核。")
        else:
            st.info("客户反馈："+{"ACCEPT":"接受方案","NEGOTIATE":"已提交议价或权益申请","DECLINE":"暂不接受，继续沟通"}.get(decision,decision))
    if package.get("requires_exception_approval"):
        result=package.get("exception_approval")
        st.warning("前置人工审批："+({"PENDING":"待审批","APPROVED":"已通过，仍需最终人工审核","REJECTED":"已驳回"}.get(result["status"],result["status"]) if result else "待提交"))
    st.table([{"项目":label,"内容":value} for label,value in package["rows"]])
    review=package.get("review")
    if review:
        (st.success if review["status"]=="GREEN" else st.warning)(review["explanation"])
        report=review.get("report") or {}
        if report.get("checks"):
            st.dataframe([{"核验项":item["item"],"结果":{"PASS":"通过","NEEDS_CONFIRMATION":"待确认","RISK":"风险"}.get(item["status"],item["status"]),"核验说明":item["explanation"]}
                          for item in report["checks"]],hide_index=True)
        if report.get("missing_information"):
            st.warning("尚待确认："+"；".join(report["missing_information"]))
    return package


def selected_quote(service, key):
    rows=call(service,"list_quotes",{"view":"INTERNAL"})
    if not rows:
        st.info("暂无报价记录，请从客户匹配选择房源。")
        return None
    choices={item["quote_id"]:item for item in rows}
    current=st.session_state.get("leasing_quote")
    ids=list(choices)
    return st.selectbox("选择报价记录",ids,index=ids.index(current) if current in ids else 0,key=key,
        format_func=lambda value:f'{choices[value].get("quote_number", value[:8])} · {choices[value]["property_code"]} · {choices[value].get("workflow_status",choices[value]["status"])}')


def render(service):
    notice()
    st.subheader("报价模板")
    quote_id=selected_quote(service,"quote_composer_history")
    if not quote_id:
        return
    st.session_state.leasing_quote=quote_id
    package=call(service,"get_quote_package",quote_id)
    if package.get("request_audit_flow") and package["status"]=="DRAFT":
        render_customer_response(service,quote_id)
        return
    package=show_quote_package(service,quote_id)
    if package["status"] in {"DRAFT","PENDING_APPROVAL"}:
        if (not package.get("review") or not ((package.get("review") or {}).get("report") or {}).get("model_available")) and st.button("AI核验并生成报价表",type="primary"):
            with st.spinner("AI正在核对工位、租金、折扣、权益及未知费用…"):
                call(service,"review_quote_revision",quote_id)
            saved("报价表及核验报告已保存，请人工确认。")
        if package["status"]=="DRAFT" and package.get("review"):
            if st.button("展示客户反馈界面",type="primary"):
                st.session_state.leasing_navigation=("报价历史查询","客户反馈")
                st.rerun()
    else:
        st.info("此记录仅供查阅。历史正式报价保持快照不变。")


def render_history(service):
    notice()
    st.subheader("报价历史查询")
    st.caption("查询已生成的报价表；只有人工审批通过的报价可以下载正式PDF。")
    records=call(service,"list_quotes",{"view":"INTERNAL"})
    if records:
        st.dataframe([{"报价序号":row.get("quote_number"),"房源":row["property_code"],"处理状态":row.get("workflow_status",row["status"])}
                      for row in records],hide_index=True)
    quote_id=selected_quote(service,"quote_query_history")
    if not quote_id:
        return
    package=show_quote_package(service,quote_id)
    record=next((row for row in call(service,"list_quotes",{"view":"INTERNAL"}) if row["quote_id"]==quote_id),None)
    if record and record.get("revision_count",1)>1:
        with st.expander(f"本条报价的修改记录（{record['revision_count']}版）"):
            st.caption("同一客户共用一个报价序号；以下是保留的版本快照，不是重复报价。")
            st.dataframe([{"版本":record["revision_count"]-i,"房源":v["property_code"],"状态":v["status"]}
                          for i,v in enumerate(record["versions"])],hide_index=True)
    if package["can_download"]:
        if package.get("confirm_before_audit") and package["status"]=="APPROVED":
            st.info("最终人工审核已通过，请进入最后一步制作正式报价单。")
            if st.button("前往制作报价单",type="primary"):
                st.session_state.leasing_quote=quote_id
                st.session_state.leasing_navigation=("报价历史查询","报价制作")
                st.rerun()
            return
        if st.button("生成可下载PDF",key=f"history_pdf_{quote_id}",type="primary"):
            st.session_state.generated_quote_pdf=(quote_id,call(service,"generate_quote_pdf",quote_id))
        generated=st.session_state.get("generated_quote_pdf")
        if generated and generated[0]==quote_id:
            st.download_button("下载报价单PDF",generated[1],file_name=f"园区报价-{quote_id[:8]}.pdf",mime="application/pdf")
    elif package["status"] in {"DRAFT","PENDING_APPROVAL"}:
        st.caption("当前状态："+package.get("workflow_status","处理中")+"；完成人工审核后才可下载。")
        if st.button("继续处理"):
            st.session_state.leasing_quote=quote_id
            st.session_state.leasing_navigation=("报价历史查询",package.get("next_step","报价制作"))
            st.rerun()


def render_customer_response(service,quote_id=None):
    notice()
    st.subheader("客户反馈（演示）")
    quote_id=quote_id or selected_quote(service,"customer_proposal_history")
    if not quote_id:return
    st.session_state.leasing_quote=quote_id
    proposal=call(service,"get_customer_proposal",quote_id)
    if proposal.get("demo_zero_costs"):
        st.info("仅作为演示：其他费用统一按0元列示，不代表实际收费或免收承诺。")
    if proposal.get("confirm_before_audit"):
        left,right=st.columns(2)
        left.metric("本次报价月租（元）",proposal["current_monthly_rent"])
        from decimal import Decimal
        right.metric("本次报价折扣",format(Decimal(proposal["current_effective_discount_rate"])*10,".2f").rstrip("0").rstrip(".")+"折")
    st.table([{"项目":label,"内容":value} for label,value in proposal["rows"]])
    if not proposal["can_respond"]:
        st.info("该方案已提交处理或结束，请到对应人工处理步骤查看。")
        return
    st.caption("修改后请先保存提交，确认上方最新报价表后再接受方案。" if proposal.get("confirm_before_audit") else "接受仅表示愿意按此方案继续，由人工审核后才能生成正式报价。")
    st.caption(f'当前免费权益共{proposal["free_benefit_count"]}项；每条输入一项，可点击新增一条。')
    if st.button("接受方案，进入AI审核" if proposal.get("confirm_before_audit") else "接受方案，提交人工审核",type="primary"):
        with st.spinner("正在对当前确认版本进行AI审核…"):
            result=call(service,"respond_to_quote",quote_id,{"decision":"ACCEPT"})
        st.session_state.leasing_quote=result["quote_id"]
        queue_approval_alert(result)
        target="AI审核" if proposal.get("confirm_before_audit") else ("人工审批" if result["requires_exception_approval"] else "人工审核")
        st.session_state.leasing_navigation=("报价历史查询",target)
        saved("客户已接受当前保存方案，进入"+target+"；尚未生成正式报价单。")
    with st.expander("议价 / 申请其他权益",expanded=bool(st.session_state.get("proposal_editor_open"))):
        mode=st.radio("议价方式",["只申请权益","填写期望月租","填写期望折扣"],horizontal=True)
        with st.form("customer_negotiation"):
            price=st.text_input("期望月租（元/月）",value=proposal["current_monthly_rent"] if proposal.get("confirm_before_audit") else "",key="proposal_price_"+quote_id) if mode=="填写期望月租" else None
            rate=st.text_input("期望折扣系数（例如0.95、0.85、0.7）",value=proposal["current_effective_discount_rate"] if proposal.get("confirm_before_audit") else "",key="proposal_rate_"+quote_id) if mode=="填写期望折扣" else None
            benefits=benefit_input_rows("customer_"+quote_id)
            notes=st.text_area("客户附加商务条件（可选）",help="租金与权益以外的附加条件填写于此，需人工审批后再审核。")
            submit=st.form_submit_button("保存提交（刷新报价表）" if proposal.get("confirm_before_audit") else "提交议价 / 权益申请")
        if submit:
            payload={"proposed_monthly_rent":price.strip() if price is not None else None,
                "effective_discount_rate":rate.strip() if rate is not None else None,
                "new_benefits":benefits,"remarks":notes or None}
            if proposal.get("confirm_before_audit"):
                result=call(service,"save_quote_proposal",quote_id,payload)
                st.session_state.leasing_quote=result["quote_id"]
                st.session_state.pop("generated_quote_pdf",None)
                st.session_state.proposal_editor_open=True
                st.session_state.leasing_navigation=("报价历史查询","客户反馈")
                saved("修改已保存，报价表的月租、折扣、年度租金和权益已刷新；确认后点击接受方案进入AI审核。")
            else:
                result=call(service,"respond_to_quote",quote_id,{"decision":"NEGOTIATE",**payload})
                st.session_state.leasing_quote=result["quote_id"]
                queue_approval_alert(result)
                target="人工审批" if result["requires_exception_approval"] else "人工审核"
                st.session_state.leasing_navigation=("报价历史查询",target)
                saved("议价方案已核验。"+("触发红线：必须先人工审批，再人工审核。" if result["requires_exception_approval"] else "未触发审批红线，进入人工审核。"))
    if st.button("暂不接受，继续沟通"):
        call(service,"respond_to_quote",quote_id,{"decision":"DECLINE"})
        saved("已记录客户暂不接受，不提交审批，也不生成正式报价。")


def queue_approval_alert(package):
    if package.get("requires_exception_approval"):
        st.session_state.quote_approval_alert = "本次申请AI未通过、权益待核实或触及规则红线，必须先完成人工审批，之后还需人工审核，才能生成正式报价单。"


@st.dialog("必须人工审批", dismissible=False)
def approval_alert(message):
    st.error("必须人工审批："+message)
    st.markdown("**AI申请审核未通过、权益需核实，或有效折扣低于85折、跌破底价、免费权益超过3项，均不能直接出单。**")
    if st.button("我已知晓",type="primary",key="ack_quote_approval_alert"):
        st.session_state.pop("quote_approval_alert",None)
        st.rerun()


def show_pending_approval_alert():
    message=st.session_state.get("quote_approval_alert")
    if message:
        approval_alert(message)


def benefit_input_rows(prefix,defaults=None):
    """Inside a Streamlit form: adding a row submits and preserves all current inputs."""
    defaults=defaults or []
    key="benefit_rows_"+prefix
    st.session_state.setdefault(key,max(1,len(defaults)))
    count=st.session_state[key]
    values=[st.text_input(f"新增权益第{i+1}条",value=defaults[i] if i<len(defaults) else "",
              key=f"benefit_value_{prefix}_{i}") for i in range(count)]
    if st.form_submit_button("新增一条",disabled=count>=20):
        st.session_state[key]=count+1
        st.rerun()
    return list(dict.fromkeys(text.strip() for text in values if text.strip()))


def render_approval_revision(service,quote_id,package):
    with st.expander("审批中修改方案"):
        editor=call(service,"get_quote_editor",quote_id)
        mode=st.radio("审批修改方式",["按月租修改","按折扣修改"],horizontal=True,key="approval_mode_"+quote_id)
        with st.form("approval_revision_"+quote_id):
            price=st.text_input("审批月租（元/月）",str(package["facts"]["rent.final_monthly"])) if mode=="按月租修改" else None
            rate=st.text_input("审批折扣系数",str(package["facts"]["rent.effective_discount_rate"])) if mode=="按折扣修改" else None
            months=st.number_input("审批租期（月）",min_value=1,value=int(editor["lease_months"]),step=1)
            choices=st.multiselect("审批后保留的目录权益",list(editor["catalog"]),default=[x["benefit_id"] for x in editor["benefits"]],
                format_func=lambda value:editor["catalog"][value])
            custom=benefit_input_rows("approval_"+quote_id,editor["custom_benefits"])
            terms=st.text_area("审批后的商务条件（每行一项）","\n".join(editor["special_terms"]))
            reason=st.text_input("审批修改说明")
            submit=st.form_submit_button("保存修改并重新核验")
        if submit:
            if not reason.strip():st.warning("请填写审批修改说明。")
            else:
                selected={x["benefit_id"]:x for x in editor["benefits"]}
                with st.spinner("正在重新计算并由AI审核修订申请…"):
                    result=call(service,"revise_approval_request",quote_id,{
                        "proposed_monthly_rent":price.strip() if price is not None else None,
                        "effective_discount_rate":rate.strip() if rate is not None else None,
                        "revised_lease_months":int(months),"selected_benefits":[selected.get(value,{"benefit_id":value}) for value in choices],
                        "custom_benefits":custom,"special_terms":[x.strip() for x in terms.splitlines() if x.strip()],
                        "adjustment_reason":reason.strip(),"business_notes":editor["business_notes"],
                        "additional_costs":editor["additional_costs"],"valid_until":editor["valid_until"]})
                st.session_state.leasing_quote=result["quote_id"]
                st.session_state.leasing_navigation=("报价历史查询","人工审批")
                saved("本条报价已更新并重新核验；旧审批失效，请审批修订后的方案，再进行人工审核。")


def render_ai_audit(service):
    notice()
    st.subheader("AI审核")
    quote_id=selected_quote(service,"quote_audit_history")
    if not quote_id:return
    package=show_quote_package(service,quote_id)
    if package["status"]=="DRAFT":
        st.info("请先在报价表保存修改并接受当前方案，系统才会审核此版本。")
    elif package.get("review"):
        st.info("本版AI审核已完成，下一步："+package.get("next_step","人工审核"))
    next_step=package.get("next_step","客户反馈")
    label={"客户反馈":"返回报价表","报价制作":"进入制作报价单"}.get(next_step,"进入"+next_step)
    if st.button(label):
        st.session_state.leasing_quote=quote_id
        st.session_state.leasing_navigation=("报价历史查询",package.get("next_step","客户反馈"))
        st.rerun()


def render_production(service):
    notice()
    quote_id=selected_quote(service,"quote_production_history")
    if not quote_id:return
    package=call(service,"get_quote_package",quote_id)
    if not package.get("confirm_before_audit"):
        render(service)
        return
    st.subheader("制作正式报价单")
    show_quote_package(service,quote_id)
    if not package["can_download"]:
        st.warning("本版尚未完成审批及最终人工审核，不能制作正式报价单。")
        return
    if st.button("制作正式报价单PDF",type="primary"):
        st.session_state.generated_quote_pdf=(quote_id,call(service,"generate_quote_pdf",quote_id))
        st.rerun()
    generated=st.session_state.get("generated_quote_pdf")
    if generated and generated[0]==quote_id:
        st.download_button("下载报价单PDF",generated[1],file_name=f"园区报价-{quote_id[:8]}.pdf",mime="application/pdf")
