import streamlit as st

from src.ui.gateway import load_service, UIError
from src.ui.pages import approvals, home, matching, properties, quotes

st.set_page_config(page_title="M1-01 园区招商工作台", layout="wide")
pages = {
    "招商工作台": home.render,
    "智能匹配": matching.render,
    "房源管理": properties.render,
    "报价审批": approvals.render,
    "报价管理": quotes.render,
}
st.sidebar.title("M1-01 园区招商")
st.sidebar.caption("D01 为脱敏模拟数据")
page = st.sidebar.radio("工作区", list(pages))
st.title(page)
try:
    pages[page](load_service())
except UIError as exc:
    st.error(str(exc))
