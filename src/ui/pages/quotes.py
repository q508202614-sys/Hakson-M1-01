import streamlit as st

from src.export.quote_exporter import customer_quote_rows, export_quote_pdf
from src.ui.gateway import UIError, call, notice, saved
from src.ui.pages.matching import current_run


def render(service):
    notice()
    internal = st.segmented_control(
        "报价视图", ["内部招商视图", "客户报价视图"], default="内部招商视图"
    ) == "内部招商视图"
    if internal:
        workflow = current_run(service)
        run = workflow.get("match_run") or {}
        candidates = {
            item["candidate_id"]: item for item in run.get("candidates", [])
            if run.get("status") == "CURRENT" and item.get("can_quote") is True
        }
        if candidates:
            candidate = st.selectbox("推荐方案", list(candidates),
                                     format_func=lambda key: candidates[key]["property_code"])
            options = call(service, "quote_benefit_options", workflow["inquiry_id"], candidate)
            with st.form("create_quote"):
                benefits = st.multiselect("报价权益", list(options["catalog"]), default=options["suggested"],
                                          format_func=options["catalog"].get, key=f"benefits_{candidate}")
                proposed = st.text_input("拟调整月租（元/月，留空使用标准价）")
                adjustment_reason = st.text_input("调价原因")
                special_terms = st.text_area("特殊商业条件（每行一项）")
                submitted = st.form_submit_button("生成报价单", type="primary")
            if submitted:
                quote = call(service, "create_quote", {
                    "inquiry_id": workflow["inquiry_id"], "candidate_id": candidate,
                    "lease_months": candidates[candidate]["lease_months"], "adjustment_reason": adjustment_reason.strip() or None,
                    "special_terms": [line.strip() for line in special_terms.splitlines() if line.strip()],
                    "proposed_monthly": proposed.strip() or None,
                    "benefit_ids": benefits,
                })
                st.session_state.leasing_quote = quote["quote_id"]
                saved("报价快照已生成。")
        else:
            st.caption("当前没有服务确认可报价的推荐方案。")
    view = "INTERNAL" if internal else "CUSTOMER"
    rows = call(service, "list_quotes", {"view": view})
    quotes = {item["quote_id"]: item for item in rows}
    if not quotes:
        st.info("暂无报价历史。")
        return
    selected = st.session_state.get("leasing_quote")
    ids = list(quotes)
    quote_id = st.selectbox("报价历史", ids, index=ids.index(selected) if selected in quotes else 0,
                           key=f"quote_history_{view}")
    detail = call(service, "get_quote", quote_id, view)
    if internal:
        st.json(detail)
        if detail.get("can_submit_for_approval") is True:
            with st.form(f"submit_{quote_id}"):
                comment = st.text_area("提审备注")
                submitted = st.form_submit_button("提交审批")
            if submitted:
                call(service, "submit_for_approval", quote_id, comment or None)
                saved("报价已提交审批。")
        return
    try:
        rows = customer_quote_rows(detail)
        st.table([{"项目": label, "内容": value} for label, value in rows])
        pdf = export_quote_pdf(detail)
    except (ValueError, TypeError, ImportError, OSError) as exc:
        raise UIError(f"客户报价展示或导出失败（{type(exc).__name__}）。请检查报价状态和 PDF 依赖。") from exc
    st.download_button("导出 PDF", pdf, file_name="客户报价单.pdf", mime="application/pdf")

