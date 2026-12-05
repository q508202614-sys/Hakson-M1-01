"""Visible, password-protected reset of the current demo customer data."""
import streamlit as st
from .gateway import call


def render_demo_reset(service):
    if not hasattr(service,"reset_demo_with_password"):return
    notice=st.session_state.pop("demo_reset_notice",None)
    if notice:st.sidebar.success(notice)
    with st.sidebar.expander("演示重置｜清空客户记录",expanded=True):
        st.caption("清空当前演示库的客户、AI结果、匹配、报价和审批；保留房源、招商规则与8条官方样本。清空前自动备份。")
        hint=call(service,"management_password_hint")
        password=st.text_input("重置管理员密码",type="password",placeholder="演示密码："+hint if hint else "请输入管理员密码",key="demo_reset_password")
        confirmed=st.checkbox("确认清空本次演示的客户及业务记录",key="demo_reset_confirmed")
        if st.button("清空演示数据",type="primary",disabled=not confirmed,help="不是只清缓存；清空后可从新客户重新演示。"):
            call(service,"reset_demo_with_password",password,True)
            st.cache_data.clear()
            for key in list(st.session_state):
                if key!="leasing_service":del st.session_state[key]
            st.session_state.leasing_navigation=("招商工作台","询盘处理")
            st.session_state.demo_reset_notice="已清空客户和AI业务记录，可重新从L01开始演示；房源、规则和官方样本已保留。"
            st.rerun()

