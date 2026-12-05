import streamlit as st

from src.ui.gateway import call, notice, saved


def render(service):
    notice()
    overview = call(service, "get_rule_overview")
    version = overview["version"]
    st.badge(f"生效版本 v{version}")
    st.caption(f'更新时间：{overview["updated_at"]}')
    hint=call(service,"rule_password_hint") if hasattr(service,"rule_password_hint") else None
    if hint:st.caption("公网演示管理员密码："+hint)
    password = st.text_input("管理员密码", type="password", key="rule_admin_password",placeholder="演示密码："+hint if hint else "请输入管理员密码")
    if st.button("解锁规则"):
        st.session_state.rule_admin_unlocked = call(service, "authenticate_rule_admin", password)
        if not st.session_state.rule_admin_unlocked:
            st.error("管理员密码错误或尚未配置。")
    unlocked = st.session_state.get("rule_admin_unlocked", False) and call(
        service, "authenticate_rule_admin", password
    )
    st.subheader("AI 招商策略")
    with st.form(f"rules_{version}"):
        strategy = st.text_area("用于推荐解释的策略", overview["strategy"], height=175, disabled=not unlocked)
        st.subheader("预算探索范围")
        left, right = st.columns(2)
        up = left.text_input("上浮（元/月）", overview["budget_up"], disabled=not unlocked)
        down = right.text_input("下浮（元/月）", overview["budget_down"], disabled=not unlocked)
        if st.form_submit_button("保存并启用新版本", disabled=not unlocked, type="primary"):
            result = call(service, "publish_rules", password, version, strategy, up, down)
            saved(f"规则 v{result.rule_version} 已生效。")
    if st.button("恢复上一版本", disabled=not unlocked or version < 2):
        result = call(service, "restore_rules", password, version)
        saved(f"已按上一版本内容发布 v{result.rule_version}。")
    st.subheader("Python 硬性规则")
    st.write("基准报价为参考月租区间中值。")
    st.dataframe(overview["discounts"], hide_index=True)
    st.dataframe(overview["benefits"], hide_index=True)
    st.write(overview["constraints"])

