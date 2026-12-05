import pytest

from src import contracts as c
from src.application.service import LeasingService
from src.data.importer import import_workbook


def test_rule_admin_publish_restore_and_frozen_history(tmp_path, monkeypatch):
    db = tmp_path / "rules.db"
    import_workbook("data/source/official_D01.xlsx", db)
    service = LeasingService(db)
    initial = service.get_rule_overview()
    assert initial["version"] == 1 and initial["budget_up"] == initial["budget_down"] == "1000"
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    with pytest.raises(c.ServiceError):
        service.publish_rules("", 1, "无权限", 100, 100)
    monkeypatch.setenv("ADMIN_PASSWORD", "test-rule-password")
    assert service.authenticate_rule_admin("test-rule-password")
    with pytest.raises(c.ServiceError):
        service.publish_rules("wrong", 1, "无权限", 100, 100)
    with pytest.raises(c.ServiceError):
        service.restore_rules("wrong", 1)
    run = service.confirm_requirement("L02", dict(headcount=8, area_target_sqm=60, budget_monthly=5000,
                                                 lease_months=12, space_types=["共享办公"]), 0)
    candidate = next(item for item in run.candidates if item.property.property_code == "F04")
    command = c.CreateQuoteCommand(inquiry_id="L02", candidate_id=candidate.candidate_id, lease_months=12)
    original = service.create_quote(command)
    updated = service.publish_rules("test-rule-password", 1, "优先介绍工位配套", 1500, 750)
    assert updated.rule_version == updated.pricing.version == 2
    assert updated.budget_up == 1500 and updated.budget_down == 750
    with pytest.raises(c.ServiceError):
        service.publish_rules("test-rule-password", 1, "过期编辑", 100, 100)
    old_run = LeasingService(db).get_workflow("L02").match_run
    assert old_run.rule_version == 1 and old_run.status == c.MatchRunStatus.STALE
    assert old_run.candidates == run.candidates
    assert service.quotes.get(original.quote_id).snapshot == original.snapshot
    with pytest.raises(c.ServiceError):
        service.create_quote(command)
    restored = service.restore_rules("test-rule-password", 2)
    assert restored.rule_version == restored.pricing.version == 3
    assert restored.strategy == initial["strategy"] and restored.budget_up == restored.budget_down == 1000
    assert service.run_matching(c.RunMatchingCommand(inquiry_id="L02")).rule_version == 3
    assert b"test-rule-password" not in db.read_bytes()
