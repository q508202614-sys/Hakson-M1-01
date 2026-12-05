"""Shared operator-controlled duplicate review for samples, pasted text and CRM."""
import streamlit as st
from .gateway import call, saved


def accept_intake_result(result):
    if result.get("pending_duplicate_review"):
        st.session_state.pending_intake_review=result["review_id"]
        st.session_state.pop("leasing_inquiry",None)
        st.session_state.pop("sample_receipt",None)
        return False
    st.session_state.pop("pending_intake_review",None)
    st.session_state.leasing_inquiry=result["inquiry_id"]
    if result.get("customer_id"):
        st.session_state.crm_selected=result["customer_id"]
        st.session_state.crm_inquiry=result["inquiry_id"]
    return True


def render_pending_intake(service):
    review_id=st.session_state.get("pending_intake_review")
    pending=call(service,"list_pending_intakes") if hasattr(service,"list_pending_intakes") else []
    if not review_id and pending:
        review_id=pending[0]["review_id"]
        st.session_state.pending_intake_review=review_id
    if not review_id:return
    if len(pending)>1:
        options={x["review_id"]:x for x in pending}
        review_id=st.selectbox("待确认入库记录",list(options),index=list(options).index(review_id) if review_id in options else 0,
            format_func=lambda value:(options[value]["company_name"] or "未填公司")+" · "+options[value]["source_channel"])
        st.session_state.pending_intake_review=review_id
    review=call(service,"get_intake_review",review_id)
    if review["review_status"]=="RESOLVED":
        accept_intake_result(review["receipt"])
        return
    with st.container(border=True):
        st.subheader("🔶 发现相似客户，请人工确认入库方式")
        st.info("原始资料和AI提取结果已暂存。确认前不会重复创建客户，也不会覆盖已有档案。需求相同不等于一定是同一家公司。")
        if review.get("extraction_error"):st.warning("需求提取："+review["extraction_error"])
        st.write("本次需求："+review["raw_text"])
        if review.get("profile"):
            with st.expander("本次AI已提取需求"):st.json(review["profile"])
        if review.get("ai_error"):
            st.warning("AI查重未成功："+review["ai_error"]+"。以下仅为数据库相似候选，需人工判断。")
            if st.button("重试AI查重",key="retry_intake_dedup"):
                call(service,"retry_intake_duplicate_check",review_id);st.rerun()
        report=review.get("report") or {}
        if report.get("summary"):st.write(report["summary"])
        if any(x.get("demand_similarity",0)>=.85 for x in report.get("assessments",[])) or any("客户原文一致" in x["recall_signals"] for x in review["candidates"]):
            st.warning("高度相似：请确认是同一家公司，还是需求相似的不同客户。")
        assessments={x["customer_id"]:x for x in report.get("assessments",[])}
        labels={"LIKELY_SAME":"可能同一公司","UNCERTAIN":"公司身份待确认","DIFFERENT":"可能不同公司"}
        for item in review["candidates"]:
            customer=item["customer"];a=assessments.get(item["customer_id"])
            st.markdown("**已有客户："+(customer.get("company_name") or customer.get("display_name") or item["customer_id"][:8])+"**")
            st.caption("数据库比较："+"；".join(item["recall_signals"]))
            st.write("数据库原始需求："+item["raw_text"])
            if a:
                st.write(f"AI需求相似度：{a['demand_similarity']:.0%} · {labels[a['same_company']]} · 判断置信度：{a['confidence']:.0%}")
                st.write(a["reason"])
        choices={x["customer_id"]:x for x in review["candidates"]}
        selected=st.selectbox("选择需要关联的已有客户",list(choices),key="intake_duplicate_target_"+review_id,
            format_func=lambda value:choices[value]["customer"].get("company_name") or choices[value]["customer"].get("display_name") or value[:8])
        left,right=st.columns(2)
        if left.button("分别入库（新客户）",key="intake_keep_separate",type="primary"):
            result=call(service,"resolve_intake",{"review_id":review_id,"decision":"SEPARATE"})
            accept_intake_result(result);saved("已按人工选择单独创建客户，保留本次原文与AI需求。")
        if right.button("视为同一客户，关联已有档案",key="intake_link_existing"):
            result=call(service,"resolve_intake",{"review_id":review_id,"decision":"SAME","customer_id":selected})
            accept_intake_result(result);saved("已记录为已有客户的新渠道触点，未创建重复客户、未覆盖原资料。")
