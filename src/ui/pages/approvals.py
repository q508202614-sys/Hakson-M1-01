import streamlit as st

from src.ui.gateway import call, notice, saved
from src.ui.pages.matching import display

FIELDS = {
    "customer_name": "客户", "property_code": "房源",
    "current_monthly": "当前报价", "reasons": "需人工核对事项",
    "original_monthly": "原始价格", "adjusted_monthly": "调整价格",
    "lease_months": "租期（月）", "effective_discount_rate": "有效折扣系数",
    "selected_benefits": "扶持权益", "special_terms": "特殊商业条件", "business_notes": "内部商务备注",
    "status": "审批状态", "comment": "备注",
}


def render(service,stage="FINAL"):
    notice()
    records={row["quote_id"]:row for row in call(service,"list_quotes",{"view":"INTERNAL"})}
    rows = [row for row in call(service, "list_approvals", {}) if not row.get("quote_id") or row.get("quote_id") in records]
    if not rows:
        st.info("暂无审批记录。")
    for row in rows:
        approval_id = row["approval_id"]
        number=records.get(row.get("quote_id"),{}).get("quote_number",row.get("quote_id",approval_id)[:8])
        with st.expander(f"{number} · {row.get('property_code', '房源')} · {row['status']}",
                         expanded=row.get("quote_id")==st.session_state.get("leasing_quote")):
            if row.get("quote_id"):
                from src.ui.pages.quotes import show_quote_package
                package=show_quote_package(service,row["quote_id"])
                if package.get("needs_request_audit",True) and row["status"]=="PENDING" and ((package.get("review") or {}).get("report") or {}).get("audit_version")!=2:
                    st.warning("旧核验报告不完整，请补做AI报价核验后再审批。")
                    if st.button("补做AI核验",key=f'reaudit_{approval_id}'):
                        call(service,"review_quote_revision",row["quote_id"])
                        saved("已保存核验报告，请逐项复核。")
            if row.get("quote_id"):
                if row.get("quote_status")=="VOID":
                    st.caption("原报价已作废，仅供历史查询。")
                    continue
                exception=package.get("exception_approval")
                if stage=="EXCEPTION":
                    if not package.get("requires_exception_approval"):
                        st.caption("未触发越权审批，直接进入最终人工审核。")
                        continue
                    if row.get("can_decide") is not True:
                        st.caption("当前账号无审批权限。")
                        continue
                    st.error("必须人工审批："+"；".join(package.get("exception_reasons",[])))
                    if not exception or exception["status"]!="PENDING":
                        st.info("人工审批结果："+(exception["status"] if exception else "待提交"))
                        continue
                    from src.ui.pages.quotes import render_approval_revision
                    render_approval_revision(service,row["quote_id"],package)
                    with st.form(f"exception_{approval_id}"):
                        checked=st.checkbox("已核对本次红线与特殊权益申请")
                        comment=st.text_area("人工审批意见")
                        accept=st.form_submit_button("批准例外申请")
                        deny=st.form_submit_button("驳回例外申请")
                    if (accept or deny) and not checked:
                        st.warning("请先核对审批内容。")
                    elif accept or deny:
                        call(service,"decide_exception_approval",row["quote_id"],accept,comment or None)
                        st.session_state.leasing_quote=row["quote_id"]
                        st.session_state.leasing_navigation=("报价历史查询","人工审核" if accept else "历史查询")
                        saved("人工审批已保存。"+("还需最终人工审核，尚不可下载。" if accept else "申请未通过，不生成正式报价。"))
                    continue
                if package.get("final_review_notices"):
                    st.warning("常规调价授权需本次人工审核确认："+"；".join(package["final_review_notices"])+"。未自动授予业务员自主调价权限。")
                if package.get("requires_exception_approval") and (not exception or exception["status"]!="APPROVED"):
                    st.error("须先通过人工审批，不能跳过并直接完成人工审核。")
                    continue
            for key, label in FIELDS.items():
                st.text(f"{label}  {display(row.get(key))}")
            if row.get("quote_status") == "VOID":
                st.caption("原报价已作废，此审批记录仅供历史查阅。")
                continue
            if row["status"] != "PENDING":
                continue
            if row.get("can_decide") is not True:
                st.caption("当前账号无审批权限。")
                continue
            with st.form(f"approval_{approval_id}"):
                reviewed = st.checkbox("已核对房源、价格、折扣、权益和商务条件")
                comment = st.text_area("审批备注")
                approve = st.form_submit_button("批准")
                reject = st.form_submit_button("拒绝")
            if approve and not reviewed:
                st.warning("请先核对报价内容。")
                continue
            if approve or reject:
                call(service, "decide_approval", {
                    "approval_id": approval_id,
                    "decision": "APPROVED" if approve else "REJECTED",
                    "comment": comment,
                })
                st.session_state.leasing_quote=row.get("quote_id")
                st.session_state.leasing_navigation=("报价历史查询","报价制作" if approve and package.get("confirm_before_audit") else "历史查询")
                saved("最终人工审核已保存。"+("请制作正式报价单。" if approve else "本次未通过。"))
