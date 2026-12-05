"""Session-scoped demo gate for customer and inventory management pages."""
import streamlit as st
from src.ui.gateway import call


def require_management_access(service):
    if st.session_state.get("management_access_granted", False):
        return
    st.warning("管理页面已锁定，请输入管理员密码后查看。", icon="🔒")
    hint = call(service, "management_password_hint")
    placeholder = f"演示密码：{hint}" if hint else "请输入管理员密码"
    if hint:
        st.caption(placeholder)
    with st.form("management_unlock", clear_on_submit=True):
        password = st.text_input("管理员密码", type="password", placeholder=placeholder)
        submitted = st.form_submit_button("解锁管理页面", type="primary")
    if submitted:
        if call(service, "authenticate_management_access", password):
            st.session_state.management_access_granted = True
            st.rerun()
        st.error("密码错误，请重新输入。")
    st.stop()
