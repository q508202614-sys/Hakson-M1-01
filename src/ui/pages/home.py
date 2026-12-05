import streamlit as st

from src.ui.gateway import call
from src.ui.intake_review import accept_intake_result
from src.ui.pages.matching import summary


def inquiry_form(service):
    temporary = st.checkbox("临时演示（不写入正式客户库）", value=True, help="使用独立临时SQLite完成分析、推荐和报价；重置后可从新客户重新演示。")
    with st.form("inquiry"):
        company = st.text_input("公司名称（临时演示可不填）")
        text = st.text_area("客户原始需求", placeholder="输入客户的找房需求、预算与租期")
        flex = st.text_input("预算弹性（元/月）", "0")
        submitted = st.form_submit_button("分析需求", type="primary")
    if submitted:
        if not text.strip():
            st.warning("请输入客户需求。")
        else:
            if temporary and hasattr(service, "start_temporary_demo"):
                if getattr(service, "demo_directory", None) is None:
                    from src.ui.service_adapter import ServiceAdapter
                    service = ServiceAdapter(call(service, "start_temporary_demo"))
                    st.session_state.leasing_service = service
                result = call(service, "analyze_intake" if hasattr(service,"analyze_intake") else "save_customer_intake", {"raw_text": text, "company_name": company, "source_channel": "临时演示"})
            elif hasattr(service, "save_customer_intake"):
                result = call(service, "analyze_intake" if hasattr(service,"analyze_intake") else "save_customer_intake", {"raw_text": text, "company_name": company, "source_channel": "人工录入"})
            else:
                result = call(service, "process_inquiry", {"raw_text": text, "budget_flex_amount": flex})
            accept_intake_result(result)
    return service



def manual_form(service, inquiry_id, profile, *, match=True):
    with st.form("manual_requirement"):
        st.subheader("填写或确认需求")
        st.markdown("### 🔶 四项核心需求（正式报价必填）")
        st.caption("面积可填写目标值、下限或上限中的任意一项；约数与有效范围也算已提取。")
        core = [("headcount", "人数"), ("area_target_sqm", "目标面积（㎡）"),
                ("budget_monthly", "月预算（人民币元）"), ("lease_months", "租期（月）")]
        values = {}
        for column, (key, label) in zip(st.columns(4), core):
            with column:
                present = any(profile.get(name) is not None for name in ("area_target_sqm", "area_min_sqm", "area_max_sqm")) if key == "area_target_sqm" else profile.get(key) is not None
                st.markdown(("🟢 " if present else "🟡 **待补充 · ") + label + ("**" if not present else ""))
                values[key] = st.text_input("★ " + label, str(profile.get(key) or "")).strip() or None
        minimum, maximum = st.columns(2)
        values["area_min_sqm"] = minimum.text_input("面积下限（㎡，可代替目标面积）", str(profile.get("area_min_sqm") or "")).strip() or None
        values["area_max_sqm"] = maximum.text_input("面积上限（㎡，可代替目标面积）", str(profile.get("area_max_sqm") or "")).strip() or None
        st.caption("缺少任一核心项：允许初步匹配，禁止确定金额的正式报价。其余信息可稍后补充。")
        values["industry"] = st.text_input("行业", str(profile.get("industry") or "")).strip() or None
        values["required_workstations"] = st.text_input("工位（选填）", str(profile.get("required_workstations") or "")).strip() or None
        spaces = st.text_input("空间类型（用逗号分隔）", ",".join(profile.get("space_types", [])))
        flex = st.text_input("本次预算弹性（元/月）", "0") if match else "0"
        if profile.get("lease_term_kind") not in (None, "EXACT") and not profile.get("lease_term_confirmed"):
            values["lease_term_confirmed"] = st.checkbox("已与客户确认：以上租期为最终签约月数（不是最低年限）")
        if profile.get("required_commercial_details"):
            st.warning("需要人工核验：" + "、".join(profile["required_commercial_details"]))
            values["commercial_confirmed"] = st.checkbox("已核实房源满足以上商务硬条件", value=bool(profile.get("commercial_confirmed")))
        confirmed = st.form_submit_button("保存并匹配" if match else "保存需求")
    if confirmed:
        values["space_types"] = [item.strip() for item in spaces.replace("，", ",").split(",") if item.strip()]
        call(service, "confirm_requirement", inquiry_id, values, flex, match)
        st.rerun()


def open_workspace(page, section=None):
    st.session_state.leasing_navigation = (page, section)
    st.rerun()


def select_sample(service):
    samples = call(service, "list_samples")
    sample = st.selectbox("D01 样本", list(samples), index=None, placeholder="选择一条脱敏询盘")
    if not sample:
        return
    st.write(samples[sample])
    if st.button("分析样本", type="primary"):
        if hasattr(service, "start_temporary_demo") and getattr(service, "demo_directory", None) is None:
            from src.ui.service_adapter import ServiceAdapter
            service = ServiceAdapter(call(service, "start_temporary_demo"))
            st.session_state.leasing_service = service
        with st.spinner("正在提取需求…"):
            result = call(service,"analyze_intake",{"raw_text":samples[sample],"source_channel":"D01样本 · "+sample}) if hasattr(service,"analyze_intake") else call(service,"process_sample",sample)
        if accept_intake_result(result):st.session_state.sample_receipt=result
    return service


def render(service):
    st.info("""**📣 评委体验指南｜从客户需求到报价单**

1. **录入需求**：首次建议在右侧选择 **L02 → 分析样本**；也可以在左侧输入自己的需求，点击 **分析需求**。
2. **确认资料**：核对面积、人数、预算和租期；缺项按提示补充。发现相似客户时，手动选择“分别入库”或“关联已有档案”。
3. **查看推荐**：点击 **进入客户匹配 → ① 生成候选清单 → ② AI分析推荐**，查看排名、理由和优劣势，再点击 **选择并报价**。
4. **确认报价表**：需要议价或新增权益时，先点 **保存提交（刷新报价表）**；核对最新月租、折扣和权益后，点 **接受方案，进入AI审核**。
5. **审核并下载**：按提示完成 **人工审批（需要时）→ 人工审核 → 制作正式报价单PDF → 下载**。历史记录可在左侧“报价历史查询”查看。

**演示提示**：D01为脱敏模拟数据，其他费用的0元仅用于演示。重新演示可用左侧“演示重置 → 输入密码 → 勾选确认 → 清空演示数据”；管理页演示口令见密码框提示。
""")
    st.caption("先确认客户需求，再比较房源和租金。")
    left, right = st.columns([3, 2], gap="large")
    with left:
        with st.container(border=True):
            st.subheader("录入客户需求")
            service = inquiry_form(service)
    with right:
        if hasattr(service, "list_samples"):
            with st.container(border=True):
                st.subheader("试用 D01 样本")
                service = select_sample(service) or service

    if st.session_state.get("pending_intake_review"):
        return
    inquiry_id = st.session_state.get("leasing_inquiry")
    pending = call(service, "list_approvals", {"status": "PENDING"})
    workflow = call(service, "get_workflow", inquiry_id) if inquiry_id else {}
    run = workflow.get("match_run") or {}
    first, second, third = st.columns(3)
    first.metric("当前匹配任务", {"CURRENT": "可查看", "STALE": "需刷新", "FAILED": "匹配失败"}.get(
        run.get("status"), "未匹配"))
    second.metric("推荐房源", run.get("recommendation_count", "—"))
    third.metric("待审批报价", len(pending))

    if not inquiry_id:
        return
    receipt = st.session_state.get("sample_receipt", {})
    current_sample = receipt.get("inquiry_id") == inquiry_id
    if current_sample:
        st.success("样本已归档到客户管理。重复线索归入原客户。"
                   if receipt.get("duplicate_of") else "样本已归档到客户管理。")
    with st.container(border=True):
        summary(workflow)
        customer_id = workflow.get("customer_id")
        requirement = workflow.get("requirement") or {}
        duplicate = workflow.get("duplicate_of")
        if st.button("进入客户匹配", type="primary", disabled=not requirement and not duplicate):
            st.session_state.leasing_inquiry = duplicate or inquiry_id
            open_workspace("招商工作台", "智能匹配")
        st.caption("需求确认后统一从这里进入：先Python初筛，再点击AI分析。客户档案和历史可在客户管理查看。")
        if not duplicate:
            with st.expander("补录或确认需求"):
                manual_form(service, inquiry_id, requirement, match=False)

