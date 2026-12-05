"""Explicit public-demo settings, applied only when no local .env exists."""
import os
from pathlib import Path
import tomllib

PUBLIC_DEMO_GENERATION="public-demo-reset-20261205"


def configure_public_demo(root):
    root=Path(root)
    config=root/".streamlit"/"demo.toml"
    if (root/".env").is_file() or not config.is_file():return False
    settings=tomllib.loads(config.read_text(encoding="utf-8")).get("public_demo",{})
    if settings.get("enabled") is not True:return False
    password=settings.get("password")
    if not isinstance(password,str) or not password.strip():raise ValueError("Public demo passcode is missing")
    # Override only demo UI gates, never the LLM/API secrets.
    os.environ["ADMIN_PASSWORD"]=password
    os.environ["DEMO_MANAGEMENT_PASSWORD"]=password
    os.environ["SHOW_DEMO_PASSWORD_HINT"]="true"
    os.environ["M1_PUBLIC_DEMO_AUTH"]="true"
    os.environ["M1_DEMO_MODE"]="true"
    return True
