import streamlit as st

from src.ui.gateway import UIError, load_service
from src.ui.access import require_management_access
from src.ui.pages import approvals, customers, home, matching, properties, quotes, rules

st.set_page_config(page_title="M1-01 园区招商工作台", layout="wide")


def workbench(service):
    st.session_state.setdefault("workbench_section", "询盘处理")
    section = st.segmented_control("工作台视图", ["询盘处理", "智能匹配"], key="workbench_section")
    (matching.render if section == "智能匹配" else home.render)(service)


def quote_workspace(service):
    st.session_state.setdefault("quote_section","历史查询")
    section = st.segmented_control("报价工作区",["客户反馈","AI审核","人工审批","人工审核","报价制作","历史查询"],
        format_func=lambda value:{"客户反馈":"报价表","报价制作":"制作报价单"}.get(value,value),key="quote_section")
    {"历史查询":quotes.render_history,"报价制作":quotes.render_production,"客户反馈":quotes.render_customer_response,
     "AI审核":quotes.render_ai_audit,
     "人工审批":lambda service:approvals.render(service,stage="EXCEPTION"),
     "人工审核":lambda service:approvals.render(service,stage="FINAL")}[section](service)


pages = {
    "招商工作台": workbench,
    "客户管理": customers.render,
    "房源管理": properties.render,
    "报价历史查询": quote_workspace,
    "招商规则设置": rules.render,
}
st.sidebar.title("M1-01 园区招商")
st.sidebar.caption("D01 为脱敏模拟数据")
navigation = st.session_state.pop("leasing_navigation", None)
if navigation:
    target, section = navigation
    if target == "报价管理":
        target = "报价历史查询"
    if target=="报价历史查询":
        st.session_state.pop("quote_composer_history",None)
        st.session_state.pop("quote_query_history",None)
        st.session_state.pop("customer_proposal_history",None)
        st.session_state.pop("quote_audit_history",None)
        st.session_state.pop("quote_production_history",None)
    st.session_state.leasing_page = target
    if section:
        if target == "报价历史查询":
            st.session_state.quote_section=section
        else:
            st.session_state.workbench_section=section
if st.session_state.get("leasing_page")=="报价管理":
    st.session_state.leasing_page="报价历史查询"
def reset_quote_history_on_navigation():
    if st.session_state.get("leasing_page")=="报价历史查询":
        st.session_state.quote_section="历史查询"

page = st.sidebar.radio("工作区", list(pages), key="leasing_page",on_change=reset_quote_history_on_navigation)
current_quote_section=st.session_state.get("quote_section","历史查询")
st.title({"客户反馈":"报价表","报价制作":"制作报价单"}.get(current_quote_section,current_quote_section) if page=="报价历史查询" else page)
try:
    service = load_service()
    if st.session_state.get("management_access_granted"):
        if st.sidebar.button("重新上锁", help="锁定客户管理及房源管理，再次查看需输入管理员密码。"):
            st.session_state.pop("management_access_granted", None)
            st.rerun()
    if page in {"客户管理", "房源管理"}:
        require_management_access(service)
    if getattr(service, "demo_directory", None) is not None:
        st.sidebar.caption("临时演示：不写入正式客户库。")
        if st.sidebar.button("返回正式数据", help="关闭本次临时演示，重新读取正式SQLite。"):
            st.session_state.clear()
            st.rerun()
    with st.sidebar.expander("演示工具"):
        st.caption("清缓存保留记录；重置客户数据会清除询盘、AI结果、匹配、报价和审批，保留房源、规则及原始D01样本。")
        if st.button("开始全新临时演示", help="不改正式客户库，打开空白客户临时库。"):
            from src.ui.service_adapter import ServiceAdapter
            demo = ServiceAdapter(service.start_temporary_demo())
            st.session_state.clear()
            st.session_state.leasing_service = demo
            st.rerun()
        confirmed = st.checkbox("确认清空当前库的客户及关联业务记录（先自动备份）")
        if st.button("重置客户与AI数据", disabled=not confirmed, help="同时清除客户、询盘、匹配、报价、审批及AI缓存；操作前自动备份SQLite。"):
            service.reset_demo_customers(confirmed=True)
            st.cache_data.clear()
            for state_key in list(st.session_state):
                if state_key != "leasing_service":
                    del st.session_state[state_key]
            st.rerun()
        if st.button("清除演示缓存"):
            service.clear_demo_cache()
            st.cache_data.clear()
            for state_key in list(st.session_state):
                if state_key not in {"leasing_service", "leasing_page"}:
                    del st.session_state[state_key]
            st.rerun()
    pages[page](service)
    quotes.show_pending_approval_alert()
    from src.ui.intake_review import render_pending_intake
    render_pending_intake(service)
except UIError as exc:
    st.error(str(exc))
