import streamlit as st

from src.ui.gateway import call, notice, saved
from src.ui.pages.matching import display

FIELDS = {
    "customer_name": "客户", "property_code": "房源",
    "current_monthly": "当前报价", "reasons": "触发审批原因",
    "original_monthly": "原始价格", "adjusted_monthly": "调整价格",
    "status": "审批状态", "comment": "备注",
}


def render(service):
    notice()
    rows = call(service, "list_approvals", {})
    if not rows:
        st.info("暂无审批记录。")
    for row in rows:
        approval_id = row["approval_id"]
        with st.expander(f"{row.get('property_code', '房源')} · {row['status']} · {approval_id}"):
            for key, label in FIELDS.items():
                st.text(f"{label}  {display(row.get(key))}")
            if row["status"] != "PENDING":
                continue
            if row.get("can_decide") is not True:
                st.caption("当前账号无审批权限。")
                continue
            with st.form(f"approval_{approval_id}"):
                comment = st.text_area("审批备注")
                approve = st.form_submit_button("批准")
                reject = st.form_submit_button("拒绝")
            if approve or reject:
                call(service, "decide_approval", {
                    "approval_id": approval_id,
                    "decision": "APPROVED" if approve else "REJECTED",
                    "comment": comment,
                })
                saved("审批决定已保存。")
