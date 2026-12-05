from pathlib import Path
from types import SimpleNamespace
import os
import sqlite3
import pytest
from src import contracts as c
from src.application.service import LeasingService
from src.application.demo_configuration import configure_public_demo,PUBLIC_DEMO_GENERATION
from src.data import repositories as data
from test_quote_acceptance import ready_quote

ENV_KEYS=("ADMIN_PASSWORD","DEMO_MANAGEMENT_PASSWORD","SHOW_DEMO_PASSWORD_HINT","M1_PUBLIC_DEMO_AUTH","M1_DEMO_MODE")


def public_config(tmp_path):
    folder=tmp_path/".streamlit";folder.mkdir(parents=True)
    (folder/"demo.toml").write_text(Path(".streamlit/demo.toml").read_text(encoding="utf-8"),encoding="utf-8")


def test_public_demo_uses_one_passcode_despite_old_cloud_secrets(tmp_path,monkeypatch):
    public_config(tmp_path)
    for key in ENV_KEYS:monkeypatch.setenv(key,"old-config")
    monkeypatch.setenv("LLM_API_KEY","test-key-must-not-change")
    assert configure_public_demo(tmp_path)
    s=LeasingService(tmp_path/"unused.db")
    assert s.authenticate_management_access("123456") and s.authenticate_rule_admin("123456")
    assert not s.authenticate_rule_admin("old-config")
    assert s.management_password_hint()==s.rule_password_hint()=="123456"
    assert s.public_demo_generation==PUBLIC_DEMO_GENERATION
    assert os.environ["M1_DEMO_MODE"]=="true" and os.environ["LLM_API_KEY"]=="test-key-must-not-change"
    assert not s.database.exists() # Password configuration never writes SQLite.


def test_local_env_and_disabled_public_demo_never_override_passwords(tmp_path,monkeypatch):
    public_config(tmp_path)
    monkeypatch.setenv("ADMIN_PASSWORD","local-only")
    (tmp_path/".env").write_text("ADMIN_PASSWORD=local-only",encoding="utf-8")
    assert not configure_public_demo(tmp_path) and os.environ["ADMIN_PASSWORD"]=="local-only"
    other=tmp_path/"production";public_config(other)
    p=other/".streamlit"/"demo.toml";p.write_text(p.read_text().replace("enabled = true","enabled = false"))
    assert not configure_public_demo(other) and os.environ["ADMIN_PASSWORD"]=="local-only"


def test_reset_rejects_wrong_password_and_missing_confirmation(ready_quote,monkeypatch):
    s,q,_=ready_quote;monkeypatch.setenv("DEMO_MANAGEMENT_PASSWORD","123456")
    monkeypatch.setenv("ADMIN_PASSWORD","123456")
    with pytest.raises(c.ServiceError):s.reset_demo_with_password("wrong",confirmed=True)
    with pytest.raises(c.ServiceError):s.reset_demo_with_password("123456",confirmed=False)
    assert s.quotes.get(q.quote_id) and len(s.list_customers())==1


def test_reset_clears_customers_quotes_ai_and_pending_dedup_but_preserves_inventory(ready_quote,monkeypatch):
    s,q,_=ready_quote;monkeypatch.setenv("DEMO_MANAGEMENT_PASSWORD","123456")
    rules=data.active_leasing_rules(s.database).model_dump(mode="json")
    samples=s.list_samples();inventory=s.list_properties({})
    s.results["cached-result"]=None
    data.save_intake_review(s.database,"pending-test",{"analysis_complete":True,"customer":{"company_name":"待查重"},"source_channel":"测试"})
    result=s.reset_demo_with_password("123456",confirmed=True)
    assert result["backup_created"] and result["counts"]["customers"]==1
    assert not s.results and not s.list_customers() and not s.list_pending_intakes()
    assert s.quotes.get(q.quote_id) is None and s.list_samples()==samples
    assert s.list_properties({})==inventory and data.active_leasing_rules(s.database).model_dump(mode="json")==rules
    with sqlite3.connect(s.database) as conn:
        for table in ("customers","requirements","match_runs","advisor_decisions","quotes","approvals","quote_reviews","quote_review_reports","intake_duplicate_reviews"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]==0
        assert conn.execute("SELECT COUNT(*) FROM properties").fetchone()[0]==8
    assert list((Path(s.database).parent/"backups").glob("*.db"))


def test_first_l01_after_reset_has_no_remaining_customer_to_match(ready_quote,monkeypatch):
    from test_intake_dedup import Extractor,DuplicateAI
    s,_,_=ready_quote;monkeypatch.setenv("DEMO_MANAGEMENT_PASSWORD","123456")
    s.reset_demo_with_password("123456",confirmed=True)
    ai=DuplicateAI();s.crm_extractor=SimpleNamespace(extractor=Extractor());s.advisor=SimpleNamespace(provider=ai)
    result=s.analyze_intake({"raw_text":s.list_samples()["L01"],"source_channel":"新一轮演示"})
    assert not result.get("pending_duplicate_review") and len(s.list_customers())==1 and not ai.calls


def test_reset_button_is_visible_on_locked_page_and_clears_session(ready_quote,monkeypatch):
    from streamlit.testing.v1 import AppTest
    from src.ui.service_adapter import ServiceAdapter
    s,q,_=ready_quote
    monkeypatch.setenv("DEMO_MANAGEMENT_PASSWORD","123456");monkeypatch.setenv("SHOW_DEMO_PASSWORD_HINT","true")
    app=AppTest.from_file(Path("app.py").resolve(),default_timeout=30)
    app.session_state["leasing_service"]=ServiceAdapter(s)
    app.session_state["leasing_page"]="房源管理"
    app.session_state["leasing_quote"]=q.quote_id
    app.session_state["generated_quote_pdf"]=(q.quote_id,b"cached-pdf")
    app.run()
    assert not app.exception
    button=next(x for x in app.button if x.label=="清空演示数据")
    assert button.disabled
    next(x for x in app.checkbox if x.label=="确认清空本次演示的客户及业务记录").check().run()
    next(x for x in app.text_input if x.label=="重置管理员密码").set_value("wrong")
    next(x for x in app.button if x.label=="清空演示数据").click().run()
    assert not app.exception and any("密码错误" in x.value for x in app.error) and s.quotes.get(q.quote_id)
    next(x for x in app.text_input if x.label=="重置管理员密码").set_value("123456")
    next(x for x in app.button if x.label=="清空演示数据").click().run()
    assert not app.exception and app.sidebar.radio[0].value=="招商工作台"
    assert not s.list_customers() and "generated_quote_pdf" not in app.session_state
    assert any("已清空" in x.value for x in app.success)
