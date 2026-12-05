import streamlit as st

from src.ui.gateway import call
from src.ui.pages.matching import summary


def inquiry_form(service):
    with st.form("inquiry"):
        text = st.text_area("客户原始需求", placeholder="输入客户的找房需求、预算与租期")
        flex = st.text_input("预算弹性（元/月）", "0")
        submitted = st.form_submit_button("处理询盘", type="primary")
    if submitted:
        if not text.strip():
            st.warning("请输入客户需求。")
        else:
            result = call(service, "process_inquiry", {"raw_text": text, "budget_flex_amount": flex})
            st.session_state.leasing_inquiry = result["inquiry_id"]


def render(service):
    inquiry_form(service)
    inquiry_id = st.session_state.get("leasing_inquiry")
    pending = call(service, "list_approvals", {"status": "PENDING"})
    workflow = call(service, "get_workflow", inquiry_id) if inquiry_id else {}
    run = workflow.get("match_run") or {}
    first, second, third = st.columns(3)
    first.metric("当前匹配任务", run.get("status") or "暂无任务")
    second.metric("推荐房源", run.get("recommendation_count", "—"))
    third.metric("待审批报价", len(pending))
    summary(workflow)

