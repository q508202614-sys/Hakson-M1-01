"""The UI boundary. The integrator maps frozen contracts here via an injected adapter."""

import importlib
import logging
import os

import streamlit as st


class UIError(Exception):
    pass


def load_service():
    try:
        st.secrets.to_dict()
    except FileNotFoundError:
        pass
    from pathlib import Path
    from src.application.demo_configuration import configure_public_demo,PUBLIC_DEMO_GENERATION
    public_demo=configure_public_demo(Path(__file__).resolve().parents[2])
    cached=st.session_state.get("leasing_service")
    if public_demo and cached is not None and getattr(cached,"public_demo_generation",None)!=PUBLIC_DEMO_GENERATION:
        # Drop old deployment/session objects once; do not reuse old inquiry IDs in a fresh demo DB.
        for key in list(st.session_state):
            if key not in {"leasing_page","workbench_section","quote_section"}:del st.session_state[key]
    if "leasing_service" in st.session_state:return st.session_state.leasing_service
    path = os.getenv("M1_UI_SERVICE_FACTORY", "src.application.service:create_service")
    module, separator, name = path.partition(":")
    if not separator or not module or not name:
        raise UIError("尚未连接 Application Service。请配置 M1_UI_SERVICE_FACTORY，详见 README_UI.md。")
    try:
        from src.ui.service_adapter import ServiceAdapter

        service = ServiceAdapter(getattr(importlib.import_module(module), name)())
    except Exception as exc:
        logging.getLogger(__name__).exception("Application Service initialization failed")
        raise UIError(f"无法初始化 Application Service（{type(exc).__name__}）。请查看本地日志。") from exc
    st.session_state.leasing_service = service
    return service


def call(service, operation, *args):
    method = getattr(service, operation, None)
    if not callable(method):
        raise UIError(f"Application Service 尚未接入 {operation}。")
    try:
        return method(*args)
    except Exception as exc:
        from src.contracts import ServiceError
        from pydantic import ValidationError

        if isinstance(exc, ServiceError):
            raise UIError(f"{exc.code.value} · {exc.message}") from exc
        if isinstance(exc, ValidationError):
            fields = "；".join(f"{item['loc']} {item['msg']}" for item in exc.errors(include_input=False))
            raise UIError(f"输入校验失败 · {fields}") from exc
        logging.getLogger(__name__).exception("Application Service operation failed: %s", operation)
        raise UIError(f"{operation} 执行失败（{type(exc).__name__}）。请查看本地日志。") from exc


def saved(message):
    st.session_state.leasing_notice = message
    st.rerun()


def notice():
    message = st.session_state.pop("leasing_notice", None)
    if message:
        st.success(message)
