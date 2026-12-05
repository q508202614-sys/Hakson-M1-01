import streamlit as st

from src.ui.gateway import call, notice, saved

FIELDS = {
    "property_code": "房源编号", "area_sqm": "面积（㎡）", "workstations": "工位",
    "building_location": "楼栋位置", "industries": "产业定位",
    "unknown_attributes": "未知信息", "explanation": "推荐说明", "tier": "匹配层级", "dimensions": "匹配度（逐项）",
    "base_rent": "基准月租", "lease_discount_rate": "租期折扣",
    "standard_monthly": "标准月租", "adjustment_scope": "自主调价空间",
    "advantages": "优势",
    "limitations": "不足", "approval_status": "审批状态",
}


def render_strengths_limits(advantages, limitations):
    if advantages:
        st.success("优势：" + display(advantages))
    if limitations:
        st.warning("不足 / 待确认：" + display(limitations))


def summary(workflow):
    if not workflow:
        return
    st.subheader("客户需求")
    statuses = {
        "DUPLICATE_REVIEW": "重复询盘", "AI_UNAVAILABLE": "模型不可用",
        "ERROR": "提取失败", "NEEDS_CONFIRMATION": "待确认",
        "CANDIDATES_READY": "需求就绪", "NO_CANDIDATES": "没有可报价的候选",
        "POLICY_RESPONSE": "政策咨询",
    }
    status = workflow.get("status")
    if status == "NEEDS_CONFIRMATION":
        st.warning("## 待确认", icon="⚠️")
    elif status:
        st.badge(statuses.get(status, status))
    if workflow.get("needs_customer_follow_up"):
        st.warning(f'## 信息不足 · 请先联系客户\n\n四项核心信息缺少{workflow["core_missing_count"]}项，请先友好答复并联系客户补充需求，暂不推荐房源。', icon="☎️")
        st.info("建议回复：" + workflow["suggested_follow_up"])
    if workflow.get("error"):
        st.warning(str(workflow["error"]))
    profile = workflow.get("requirement")
    if profile:
        area = profile.get("area_target_sqm")
        if area is None:
            lower, upper = profile.get("area_min_sqm"), profile.get("area_max_sqm")
            area = (f"{lower}–{upper}" if lower is not None and upper is not None else
                    f"≥ {lower}" if lower is not None else f"≤ {upper}" if upper is not None else None)
        headcount, sqm, budget, lease = st.columns(4)
        headcount.metric("团队人数", display(profile.get("headcount")))
        sqm.metric("需求面积（㎡）", display(area))
        budget.metric("月预算", display(profile.get("budget_monthly")))
        lease.metric("租期（月）", display(profile.get("lease_months")))
        if workflow.get("assumed_lease_months"):
            st.warning(f'租期未确认：本次暂按{workflow["assumed_lease_months"]}个月测算，仅供推荐参考，不可生成正式报价。')
        st.caption(f'行业 {display(profile.get("industry"))} · 房型 {display(profile.get("space_types"))}')
        if profile.get("semantic_segments"):
            with st.expander("AI 分段理解"):
                for segment in profile["semantic_segments"]:
                    st.write(segment["topic"], segment["source_text"], "→", segment["interpretation"])
        if profile.get("inferred_ranges"):
            st.caption("范围由 AI 根据口语估算，保留原文和依据供核对。")
        with st.expander("结构化字段及证据"):
            st.json(profile, expanded=False)
    else:
        st.caption("暂无结构化需求。")
    if workflow.get("raw_text"):
        with st.expander("原始询盘"):
            st.write(workflow["raw_text"])
    questions = list(dict.fromkeys([*workflow.get("messages", []), *workflow.get("clarification_questions", [])]))
    if questions:
        with st.expander("待确认事项", expanded=not profile):
            for question in questions:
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


def draft_action(service, workflow, candidate_id):
    quote = call(service, "create_candidate_draft", workflow["inquiry_id"], candidate_id)
    st.session_state.leasing_quote = quote["quote_id"]
    st.session_state.pop("quote_history_INTERNAL", None)
    st.session_state.leasing_navigation = ("报价历史查询", "客户反馈")
    saved("报价草稿已创建。核对商务条件后即可提交审批。")


def customer_quote_actions(service, workflow, candidates):
    eligible = {key: item for key, item in candidates.items() if item["can_quote"]}
    if eligible:
        left, right = st.columns([3, 2], vertical_alignment="bottom")
        selected = left.selectbox("可报价房源", list(eligible), format_func=lambda key:
                                  f'{eligible[key]["property_code"]} · {display(eligible[key]["standard_monthly"])} 元/月')
        if right.button("生成报价草稿", type="primary", key="primary_quote_draft"):
            draft_action(service, workflow, selected)
    elif workflow.get("status") == "NEEDS_CONFIRMATION":
        profile = workflow.get("requirement") or {}
        if profile.get("intent") == "LEASING" and not profile.get("missing_fields"):
            if st.button("确认当前需求并重新匹配", type="primary"):
                call(service, "confirm_customer_match", workflow["customer_id"], workflow["inquiry_id"])
                saved("需求已确认，匹配已更新。")
        else:
            if st.button("去补齐客户需求", type="primary"):
                st.session_state.crm_selected = workflow["customer_id"]
                st.session_state.crm_inquiry = workflow["inquiry_id"]
                st.session_state.leasing_navigation = ("客户管理", None)
                st.rerun()
    else:
        st.caption("暂无可报价的候选房源，可回到客户档案核对需求。")



def render(service):
    st.subheader("客户匹配")
    workflow = current_run(service)
    if not workflow:
        st.info("请先在招商工作台分析或确认需求，再进入客户匹配。")
        return
    summary(workflow)
    profile = workflow.get("requirement") or {}
    run = workflow.get("match_run") or {}
    customer_id = workflow.get("customer_id")
    analysis = workflow.get("advisor") or {}
    policy_only = profile.get("intent") in ("POLICY_ONLY", "POLICY_QUESTION")
    st.caption("① Python生成清单 → ② AI分析推荐 → 选择房源进入报价管理。修改需求后须重新执行①②。")
    first, second, third = st.columns(3)
    if first.button("① 生成候选清单", disabled=not profile or policy_only or bool(workflow.get("recommendation_blockers")) or bool(workflow.get("duplicate_of")), type="primary"):
        with st.spinner("Python正在读取最新房源并初筛…"):
            call(service, "prepare_candidate_list", customer_id, workflow["inquiry_id"])
        st.session_state.pop("matching_edit_requirement", None)
        saved("Python候选清单已生成，尚未调用AI；请执行第二步。")
    ready = run.get("status") == "CURRENT" and bool(run.get("candidates"))
    if second.button("② AI分析推荐", disabled=not ready or bool(workflow.get("recommendation_blockers")) or bool(analysis.get("decision"))):
        with st.spinner("AI正在分析本次Python候选清单…"):
            call(service, "analyze_candidate_list", customer_id, workflow["inquiry_id"], run["match_run_id"])
        saved("AI分析已结束，请查看推荐结果或失败原因。")
    if third.button("③ 修改客户需求"):
        st.session_state.matching_edit_requirement = not st.session_state.get("matching_edit_requirement", False)
    if st.session_state.get("matching_edit_requirement"):
        from src.ui.pages.home import manual_form
        with st.container(border=True):
            st.caption("修改并保存后页面自动刷新，原清单及AI推荐过期，需重新生成清单再分析。")
            manual_form(service, workflow["inquiry_id"], profile, match=False)
    if workflow.get("recommendation_blockers") and not policy_only:
        st.warning("需求待确认：请先补齐"+"、".join(workflow["recommendation_blockers"])+"，再生成候选清单和AI推荐。")
        return
    if policy_only:
        st.info("当前是政策咨询，不强制进行房源匹配。")
        return
    notice()
    st.caption(f"匹配状态 · {run.get('status') or '暂无任务'}")
    if run.get("status") == "STALE":
        st.warning("房源、需求或规则已更新，请重新匹配。")
    if run.get("status") != "CURRENT":
        return
    st.caption(f'匹配规则版本 v{run["rule_version"]}')
    for message in workflow.get("messages", []):
        st.info(message)
    candidates = {item["candidate_id"]: item for item in run["candidates"]}
    expanded_round=max((item.get("recall_round",0) for item in candidates.values()),default=0)
    if expanded_round:
        st.warning(f"常规搜索无结果，已扩大第{expanded_round}轮找到备选。以下为需妥协方案，仍需AI分析及客户确认，不代表满足原需求。")
    if any(item.get("key_account") for item in candidates.values()):
        st.error("大客户 · 必须人工处理：候选方案基准年租金达到30万元，选择此类方案后必须人工审批。")
    export = call(service, "export_candidate_list", customer_id, workflow["inquiry_id"], run["match_run_id"])
    st.download_button("下载候选清单", export, file_name="内部候选清单.csv", mime="text/csv", help="Python初筛结果，不是正式报价；不会调用AI。")
    st.subheader("AI推荐结果" if analysis.get("decision") else "Python候选清单")
    st.dataframe([{"AI排名": item.get("rank", "未生成"), "AI评分": item.get("score", "未生成"),
                   "推荐分区": item.get("group", "未生成"), "房源": item["property_code"], "基准月租": item["base_rent"],
                   "租期折扣": item["lease_discount_rate"], "折后月租": item["standard_monthly"],
                   "推荐权益": "、".join(item.get("advisor_detail", {}).get("benefit_ids", [])),
                   "状态": "待AI分析" if not analysis.get("decision") else "可创建草稿" if item["can_quote"] else "待确认或需妥协"}
                  for item in candidates.values()], hide_index=True)
    label = lambda key: candidates[key]["property_code"]
    selected = st.multiselect("横向比较", list(candidates), format_func=label)
    if selected:
        st.dataframe({
            "指标": list(FIELDS.values()),
            **{f"{label(key)} · {key}": [display(candidates[key].get(field)) for field in FIELDS] for key in selected},
        }, hide_index=True)
    if not candidates:
        st.info("本次匹配暂无候选房源。")
    analysis = workflow.get("advisor")
    if analysis and analysis.get("error"):
        st.warning(analysis["error"])
    if analysis and analysis.get("decision"):
        st.write(analysis["decision"]["overall_analysis"])
    else:
        st.warning("以下是Python初筛清单，尚无AI推荐排名；请点击“② AI分析推荐”。")
    items = list(candidates.values())
    for offset in range(0, len(items), 2):
        for column, item in zip(st.columns(2), items[offset:offset + 2]):
            with column.container(border=True):
                st.subheader((f'第 {item["rank"]} 名 · ' if item.get("rank") else "待 AI 评估 · ") + str(item["property_code"]))
                st.caption(display(item["building_location"]))
                if item.get("recall_round"):
                    st.warning("扩大搜索备选："+display(item.get("recall_notes")))
                if item.get("assumed_lease_months"):
                    st.warning(f'租期未确认 · 暂按{item["assumed_lease_months"]}个月测算，不是正式报价。')
                if item.get("key_account"):
                    st.badge("大客户 · 必须人工处理", color="red")
                if item.get("score") is not None:
                    st.metric("AI 适配评分", f'{item["score"]}/100')
                    st.write(item["advisor_reason"])
                    advice = item["advisor_detail"]
                    render_strengths_limits(advice.get("advantages"), advice.get("limitations"))
                    if advice.get("required_compromises"):
                        st.warning("需要接受的妥协：" + display(advice["required_compromises"]))
                    with st.expander("AI 顾问分析与证据"):
                        st.json(item["advisor_detail"], expanded=True)
                if item.get("group"):
                    st.badge(item["group"])
                price, budget, area, desks = st.columns([2, 2, 1, 1])
                price.metric("折后月租（元/月）", display(item["standard_monthly"]))
                budget.metric("客户月预算（元/月）", display(workflow.get("customer_budget")))
                area.metric("面积（㎡）", display(item["area_sqm"]))
                desks.metric("工位", display(item["workstations"]))
                if item.get("requires_human_approval"):
                    st.error("必须转人工审批：该测算已触发价格或权益审批规则。AI推荐不代表报价获批。")
                elif item.get("approval_status"):
                    st.badge(item["approval_status"], color="orange")
                explanation = item.get("explanation")
                if explanation:
                    st.write(explanation["summary"])
                with st.expander("匹配依据与价格明细"):
                    if not item.get("advisor_detail"):
                        render_strengths_limits(item.get("advantages"), item.get("limitations"))
                    for field, title in FIELDS.items():
                        if field not in {"property_code", "area_sqm", "workstations", "building_location",
                                         "standard_monthly", "explanation", "approval_status"}:
                            if field not in {"advantages", "limitations"}:
                                st.write(title, display(item.get(field)))
                    if explanation:
                        render_strengths_limits(explanation.get("advantages"), explanation.get("tradeoffs"))
                        st.write("建议权益", display(explanation.get("recommended_benefits")))
                if customer_id:
                    st.caption(f'推荐等级：第 {item["rank"]} 名 · {item.get("score")}/100 · {item.get("group")}'
                               if item.get("rank") else "推荐等级：AI评估未完成")
                    if st.button("选择并报价", key=f'quote_{item["candidate_id"]}', disabled=not item["can_quote"] or not bool(analysis and analysis.get("decision"))):
                        draft_action(service, workflow, item["candidate_id"])
                    st.caption("进入报价制作填写明细，AI核验后人工审批；通过后到历史查询下载。")
                    if not item["can_quote"]:
                        st.caption("当前可作参考分析；正式报价前需补齐核心字段、确认商务条件或解决房源冲突。")
