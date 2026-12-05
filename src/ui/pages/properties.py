import json

import streamlit as st

from src.contracts import PropertyStatus
from src.ui.gateway import call, notice, saved

BASIC = {
    "property_code": "房源编号", "location": "楼宇位置",
    "area_sqm": "面积（㎡）", "workstations": "工位", "space_type": "空间类型",
}
PRICE = {"rent_min_monthly": "参考月租下限", "rent_max_monthly": "参考月租上限"}
CONFIG = {
    "industry_focus": "产业定位列表", "features": "已确认配套",
    "discount_rules": "租期折扣规则",
    "adjustment_authority": "自主调价权限",
    "benefits": "赠送权益",
}


def render(service):
    notice()
    rows = call(service, "list_properties", {"include_inactive": True})
    records = {row["property_id"]: row for row in rows}
    if rows:
        st.dataframe([
            {"编号": r["property_code"], "位置": r.get("location"),
             "面积（㎡）": r.get("area_sqm"), "工位": r.get("workstations"),
             "状态": r.get("status"), "版本": r.get("version")}
            for r in rows
        ], hide_index=True)
    selected = st.selectbox("选择房源", [None, *records],
                            format_func=lambda key: "新增房源" if key is None else records[key]["property_code"])
    record = records.get(selected, {})
    editable = call(service, "get_property_editor", selected) if selected is not None else {}
    with st.form(f"property_{selected}_{record.get('version')}"):
        fields = {}
        columns = st.columns(2)
        for index, (field, label) in enumerate((BASIC | PRICE).items()):
            value = editable.get(field, "")
            fields[field] = columns[index % 2].text_input(label, "" if value is None else str(value))
        statuses = list(PropertyStatus)
        fields["status"] = st.selectbox("房源状态", statuses,
                                       index=statuses.index(PropertyStatus(editable.get("status", "ACTIVE"))))
        configs = {
            field: st.text_area(f"{label}（JSON）", json.dumps(editable.get(field, {} if field == "features" else None), ensure_ascii=False, indent=2))
            for field, label in CONFIG.items()
        }
        reason = st.text_input("修改原因")
        submitted = st.form_submit_button("保存房源", type="primary")
    if submitted:
        try:
            fields.update({key: json.loads(raw) for key, raw in configs.items()})
        except json.JSONDecodeError as exc:
            st.error(f"配置 JSON 格式无效，第 {exc.lineno} 行第 {exc.colno} 列。")
        else:
            call(service, "upsert_property", {
                **editable, **fields, "property_id": selected,
                "expected_version": record.get("version"), "reason": reason,
            })
            saved("房源已保存。")
    if selected is not None:
        if st.checkbox("查看版本历史"):
            versions = call(service, "list_property_versions", selected)
            if versions:
                st.json(versions)
            else:
                st.info("暂无版本记录。")
        if record.get("status") != "INACTIVE":
            with st.form(f"deactivate_{selected}"):
                reason = st.text_input("停用原因")
                confirm = st.checkbox("确认停用所选房源")
                submitted = st.form_submit_button("停用房源")
            if submitted:
                if not confirm or not reason.strip():
                    st.warning("请确认停用并填写原因。")
                else:
                    call(service, "deactivate_property", selected, reason)
                    saved("房源已停用。")

