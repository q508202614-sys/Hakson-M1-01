import streamlit as st

from src.ui.gateway import call, notice, saved

FIELDS = {
    "property_code": "房源编号", "area_sqm": "面积（㎡）", "workstations": "工位",
    "building_location": "楼栋位置", "industries": "产业定位", "rent_range": "参考月租区间",
    "unknown_attributes": "未知信息", "explanation": "推荐说明", "tier": "匹配层级", "dimensions": "匹配度（逐项）",
    "base_rent": "基准月租", "lease_discount_rate": "租期折扣",
    "standard_monthly": "标准月租", "adjustment_scope": "自主调价空间",
    "budget_difference": "预算差额", "advantages": "优势",
    "limitations": "不足", "approval_status": "审批状态",
}


def summary(workflow):
    st.subheader("客户需求摘要")
    if workflow.get("status"):
        st.write("询盘状态", workflow["status"])
    if workflow.get("error"):
        st.error(str(workflow["error"]))
    if workflow.get("requirement"):
        st.json(workflow["requirement"], expanded=True)
    else:
        st.caption("暂无结构化需求。")
    if workflow.get("raw_text"):
        with st.expander("查看原始询盘"):
            st.write(workflow["raw_text"])
    for message in workflow.get("messages", []):
        st.write(message)
    for question in workflow.get("clarification_questions", []):
        st.write(str(question))


def current_run(service):
    inquiry_id = st.session_state.get("leasing_inquiry")
    return call(service, "get_workflow", inquiry_id) if inquiry_id else {}


def display(value):
    if value is None or value == "" or value == [] or value == {}:
        return "暂无数据"
    if isinstance(value, dict):
        return "；".join(f"{key} {val}" for key, val in value.items())
    if isinstance(value, list):
        return "；".join(map(str, value))
    return str(value)


def render(service):
    from src.ui.pages.home import inquiry_form

    with st.expander("输入客户需求", expanded=not st.session_state.get("leasing_inquiry")):
        inquiry_form(service)
    workflow = current_run(service)
    if not workflow:
        st.info("请输入客户需求并提交询盘。")
        return
    summary(workflow)
    run = workflow.get("match_run") or {}
    st.metric("客户原始月预算", display(workflow.get("customer_budget")))
    if workflow.get("workstation_estimated") is True:
        st.caption("按团队人数估算工位需求")
    with st.form("rerun_matching"):
        flex = st.text_input("预算弹性（元/月）", str(run.get("budget_flex_amount") or "0"))
        submitted = st.form_submit_button("重新匹配")
    if submitted:
        call(service, "run_matching", {"inquiry_id": workflow["inquiry_id"], "budget_flex_amount": flex})
        saved("匹配请求已处理。")
    notice()
    st.caption(f"匹配状态 · {run.get('status') or '暂无任务'}")
    if run.get("status") == "STALE":
        st.warning("房源或需求已更新，请重新匹配。")
    if run.get("status") != "CURRENT":
        return
    candidates = {item["candidate_id"]: item for item in run["candidates"]}
    label = lambda key: candidates[key]["property_code"]
    selected = st.multiselect("横向比较", list(candidates), format_func=label)
    if selected:
        st.dataframe({
            "指标": list(FIELDS.values()),
            **{f"{label(key)} · {key}": [display(candidates[key].get(field)) for field in FIELDS] for key in selected},
        }, hide_index=True)
    if not candidates:
        st.info("本次匹配暂无候选房源。")
    items = list(candidates.values())
    for offset in range(0, len(items), 2):
        for column, item in zip(st.columns(2), items[offset:offset + 2]):
            with column.container(border=True):
                st.subheader(str(item["property_code"]))
                for field, title in FIELDS.items():
                    if field != "property_code":
                        st.write(title, display(item.get(field)))

