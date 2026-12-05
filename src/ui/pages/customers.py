import streamlit as st

from src.ui.gateway import call, notice, saved
from src.ui.pages.home import manual_form
from src.ui.pages.matching import summary

CONTACT_FIELDS = {
    "company_name": "公司名称", "contact_name": "联系人", "phone": "电话",
    "whatsapp": "WhatsApp", "email": "邮箱",
}
STATUS = {
    "RECEIVED": "待提取", "READY": "已提取", "EXTRACTED": "已提取",
    "NEEDS_CONFIRMATION": "待确认", "DUPLICATE": "重复询盘", "ERROR": "提取失败",
    "CURRENT": "已匹配", "STALE": "待更新", "FAILED": "匹配失败",
}


def contact_fields(customer):
    columns = st.columns(2)
    return {key: columns[index % 2].text_input(label, customer.get(key) or "")
            for index, (key, label) in enumerate(CONTACT_FIELDS.items())}


def inquiry_fields():
    return {
        "source_channel": st.text_input("客户来源"),
        "raw_text": st.text_area("原始客户需求"),
    }


def save_intake(service, source, customer_id=None):
    with st.spinner("正在保存询盘并提取需求…"):
        result = call(service,"analyze_intake",source,customer_id) if hasattr(service,"analyze_intake") else call(service,"save_customer_intake",source,customer_id)
    if result.get("pending_duplicate_review"):
        from src.ui.intake_review import accept_intake_result
        accept_intake_result(result)
        saved("需求已提取，发现相似客户，请确认入库方式。")
    st.session_state.crm_selected = result["customer_id"]
    st.session_state.crm_inquiry = result["inquiry_id"]
    saved(f'询盘已保存 · {STATUS[result["status"]]}')


def summary_row(row):
    customer = row["customer"]
    requirement = row["requirement"] or {}
    contacts = " · ".join(customer[key] for key in ("phone", "whatsapp", "email") if customer.get(key))
    area = " · ".join(f"{label} {requirement[key]}" for key, label in (
        ("area_min_sqm", "最小"), ("area_target_sqm", "目标"), ("area_max_sqm", "最大")
    ) if requirement.get(key) is not None)
    budget = requirement.get("budget_monthly")
    return {
        "客户": customer["company_name"] or customer.get("display_name"), "联系人": customer["contact_name"],
        "联系方式": contacts, "行业": requirement.get("industry"), "人数": requirement.get("headcount"),
        "面积（㎡）": area, "月预算": f'{budget} {requirement.get("budget_currency", "CNY")}' if budget is not None else None,
        "租期（月）": requirement.get("lease_months"),
        "提取状态": STATUS.get(row["extraction_status"], "待录入"),
        "匹配状态": STATUS.get(row["match_status"], "未匹配"),
        "创建时间": customer["created_at"],
    }


def match_button(service, customer_id, inquiry_id, key, *, disabled):
    if st.button("进入客户匹配", key=key, disabled=disabled):
        st.session_state.leasing_inquiry = inquiry_id
        st.session_state.crm_selected = customer_id
        st.session_state.crm_inquiry = inquiry_id
        st.session_state.leasing_navigation = ("招商工作台", "智能匹配")
        saved("已进入客户匹配，请先生成Python候选清单。")


def render_details(service, customer_id):
    detail = call(service, "get_customer_details", customer_id)
    customer = detail["customer"]
    st.subheader(customer["company_name"] or customer.get("display_name") or "客户详情")
    if st.button("关闭详情", key="close_crm_details"):
        st.session_state.pop("crm_selected", None)
        st.session_state.pop("crm_inquiry", None)
        st.rerun()
    with st.expander("修改客户资料"):
        with st.form(f"edit_customer_{customer_id}"):
            contact = contact_fields(customer)
            if st.form_submit_button("保存资料"):
                call(service, "update_customer_details", customer_id, contact)
                saved("客户资料已保存。")
    with st.expander("新增询盘"):
        with st.form(f"new_inquiry_{customer_id}", clear_on_submit=True):
            values = inquiry_fields()
            if st.form_submit_button("保存并提取"):
                save_intake(service, values, customer_id)
    inquiries = {item["inquiry_id"]: item for item in detail["inquiries"]}
    if inquiries:
        selected = st.session_state.get("crm_inquiry")
        if selected not in inquiries:
            selected = next(iter(inquiries))
        inquiry_id = st.selectbox("查看询盘", list(inquiries), index=list(inquiries).index(selected),
                                 format_func=lambda key: f'{key if key.startswith("L") else key[:8]} · {inquiries[key]["created_at"][:10]}')
        inquiry = inquiries[inquiry_id]
        view = call(service, "get_workflow", inquiry_id)
        st.badge(STATUS.get(inquiry["extraction_status"], inquiry["extraction_status"]))
        st.text(f'客户来源：{inquiry["source_channel"] or "未填写"}')
        if inquiry["duplicate_of_inquiry_id"]:
            st.info("该线索与原询盘重复。请选择原始询盘发起匹配。")
        if inquiry.get("extraction_error") and not view.get("error"):
            st.warning(inquiry["extraction_error"])
        summary(view)
        profile = view.get("requirement")
        match_button(service, customer_id, inquiry_id, f"crm_detail_match_{inquiry_id}",
                     disabled=not profile or bool(inquiry["duplicate_of_inquiry_id"]))
        if not inquiry["duplicate_of_inquiry_id"]:
            left, right = st.columns(2)
            if left.button("重新提取需求", key=f"retry_{inquiry_id}"):
                call(service, "retry_customer_extraction", customer_id, inquiry_id)
                saved("需求已重新提取。")
            with st.expander("手工补录需求"):
                manual_form(service, inquiry_id, profile or {}, match=False)
    detail["quotes"]=[{k:v for k,v in row.items() if k!="versions"}
                      for row in call(service,"list_quotes",{"view":"INTERNAL","customer_id":customer_id})]
    for label, key in (("历史匹配", "matches"), ("历史报价", "quotes")):
        st.subheader(label)
        if detail[key]:
            st.dataframe(detail[key], hide_index=True)
            if key == "matches":
                selected_run = st.selectbox("查看某次历史AI推荐", [item["run_id"] for item in detail[key]],
                    format_func=lambda value: next(f'{item["created_at"]} · {item["candidates"]}套 · v{item["rule_version"]}' for item in detail[key] if item["run_id"] == value))
                history = call(service, "get_customer_match_history", customer_id, selected_run)
                st.caption("历史快照：只读取已保存结果，不重新调用AI；旧推荐可能已过期。")
                st.dataframe(history["candidates"], hide_index=True)
                analysis = history.get("analysis") or {}
                if analysis.get("decision"):
                    st.write(analysis["decision"]["overall_analysis"])
                elif analysis.get("error"):
                    st.warning("当时AI分析失败：" + analysis["error"])
            if key == "quotes":
                quote_ids = {item["quote_id"]: item for item in detail[key]}
                chosen_quote = st.selectbox("选择历史报价", list(quote_ids),
                    format_func=lambda value: f'{quote_ids[value]["property_code"]} · {quote_ids[value]["status"]} · {quote_ids[value].get("quote_number",value[:8])}')
                if st.button("查看报价历史", key=f'open_customer_quote_{customer_id}'):
                    st.session_state.leasing_quote = chosen_quote
                    st.session_state.pop("quote_history_INTERNAL", None)
                    st.session_state.leasing_navigation = ("报价历史查询", "历史查询")
                    st.rerun()
        else:
            st.caption("暂无记录。")


def render(service):
    notice()
    with st.expander("录入客户", expanded=False):
        with st.form("crm_intake", clear_on_submit=True):
            values = {**contact_fields({}), **inquiry_fields()}
            if st.form_submit_button("保存客户并提取需求", type="primary"):
                save_intake(service, values)
    selected = st.session_state.get("crm_selected")
    if selected:
        render_details(service, selected)
        return
    rows = call(service, "list_customers")
    if not rows:
        st.info("暂无客户资料。可先录入客户及原始需求。")
        return
    st.subheader("客户名册")
    total, pending, matched = st.columns(3)
    total.metric("客户档案", len(rows))
    pending.metric("待提取或确认", sum(row["extraction_status"] in {"RECEIVED", "ERROR", "NEEDS_CONFIRMATION"} for row in rows))
    matched.metric("已匹配", sum(row["match_status"] == "CURRENT" for row in rows))
    query = st.text_input("搜索客户、样本或联系人").strip().casefold()
    if query:
        rows = [row for row in rows if any(query in str(row["customer"].get(key) or "").casefold()
                                         for key in ("company_name", "display_name", "contact_name"))]
    if not rows:
        st.info("未找到符合条件的客户。")
        return
    st.dataframe([summary_row(row) for row in rows], hide_index=True)
    st.subheader("客户操作")
    for row in rows:
        customer = row["customer"]
        customer_id = customer["customer_id"]
        name, status, detail, actions = st.columns([4, 2, 2, 2], vertical_alignment="center")
        name.write(customer["company_name"] or customer.get("display_name") or "未填写公司")
        status.badge(STATUS.get(row["extraction_status"], "待录入"))
        if detail.button("查看详情", key=f"crm_detail_{customer_id}"):
            st.session_state.crm_selected = customer_id
            st.session_state.crm_inquiry = row["inquiry_id"]
            st.rerun()
        with actions:
            match_button(service, customer_id, row["inquiry_id"], f"crm_match_{customer_id}",
                         disabled=not row["requirement"] or bool(row["duplicate_of"]))

