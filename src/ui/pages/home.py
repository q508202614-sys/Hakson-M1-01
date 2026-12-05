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



def manual_form(service, inquiry_id, profile):
    with st.form("manual_requirement"):
        st.subheader("填写或确认需求")
        fields = {
            "industry": "行业", "headcount": "团队人数", "required_workstations": "工位",
            "area_min_sqm": "最小面积（㎡）", "area_target_sqm": "目标面积（㎡）",
            "area_max_sqm": "最大面积（㎡）", "budget_monthly": "客户月预算（元）",
            "lease_months": "租期（月）",
        }
        values = {key: st.text_input(label, str(profile.get(key) or "")).strip() or None
                  for key, label in fields.items()}
        spaces = st.text_input("空间类型（用逗号分隔）", ",".join(profile.get("space_types", [])))
        flex = st.text_input("本次预算弹性（元/月）", "0")
        confirmed = st.form_submit_button("保存并匹配")
    if confirmed:
        values["space_types"] = [item.strip() for item in spaces.replace("，", ",").split(",") if item.strip()]
        call(service, "confirm_requirement", inquiry_id, values, flex)
        st.rerun()


def render(service):
    inquiry_form(service)
    if hasattr(service, "list_samples"):
        with st.expander("D01 官方样本"):
            samples = call(service, "list_samples")
            sample = st.selectbox("样本编号", list(samples), index=None)
            if sample:
                st.write(samples[sample])
                if st.button("分析此样本"):
                    call(service, "process_sample", sample)
                    st.session_state.leasing_inquiry = sample
    inquiry_id = st.session_state.get("leasing_inquiry")
    pending = call(service, "list_approvals", {"status": "PENDING"})
    workflow = call(service, "get_workflow", inquiry_id) if inquiry_id else {}
    run = workflow.get("match_run") or {}
    first, second, third = st.columns(3)
    first.metric("当前匹配任务", run.get("status") or "暂无任务")
    second.metric("推荐房源", run.get("recommendation_count", "—"))
    third.metric("待审批报价", len(pending))
    summary(workflow)


    if inquiry_id:
        manual_form(service, inquiry_id, workflow.get('requirement') or {})
