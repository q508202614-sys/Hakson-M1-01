from decimal import Decimal as D

import pytest

from src import contracts as c
from src.business.pricing import price, validate_benefits


@pytest.mark.parametrize(("months", "expected"), [(12, 27300), (24, 25935), (36, 24570), (60, 24570), (18, None)])
def test_d01(months, expected):
    profile = c.PropertyPricingProfile(property_id="F05", rent_min_monthly=25600, rent_max_monthly=29000)
    result = price(profile, c.PricingRuleSet(), c.RequirementProfile(inquiry_id="i"), months=months)
    assert result.standard_monthly_rent == expected
    if months >= 36:
        assert result.approval_triggers[0].code == "BELOW_REFERENCE_MIN"
    if expected is None:
        assert result.approval_triggers[0].code == "DISCOUNT_RULE_NOT_FOUND"


def test_discount_and_authority_thresholds():
    profile = c.PropertyPricingProfile(property_id="p", rent_min_monthly=80, rent_max_monthly=120)
    req, rules = c.RequirementProfile(inquiry_id="i"), c.PricingRuleSet()
    result = price(profile, rules, req, months=12, proposed=D("85.00"))
    assert [trigger.code for trigger in result.approval_triggers] == ["AUTHORITY_NOT_CONFIGURED"]
    benefits = tuple(c.SelectedBenefit(benefit_id=str(i)) for i in range(4))
    result = price(profile, rules, req, months=12, proposed=D("84.99"), benefits=benefits)
    assert {trigger.code for trigger in result.approval_triggers} == {
        "AUTHORITY_NOT_CONFIGURED", "EFFECTIVE_DISCOUNT_BELOW_85", "FREE_BENEFITS_OVER_3",
    }
    assert not price(profile, rules, req, months=12, benefits=benefits[:3]).approval_triggers


def test_benefit_catalog_and_double_count():
    prop = c.PropertyRecord(property_id="p", property_code="P", building_location="A",
                            area_sqm=100, workstations=10, space_type="办公")
    req = c.RequirementProfile(inquiry_id="i", headcount=8)
    catalog = [c.BenefitCatalogItem(benefit_id="seat", name="工位补贴", unit_value=100)]
    item = c.SelectedBenefit(benefit_id="seat", free=False)
    validated, snapshot = validate_benefits(catalog, [item], prop, req, per_workstation_ids=frozenset({"seat"}))
    assert validated[0].free and validated[0].quantity == 8
    assert snapshot[0]["computed_value"] == "800.00"
    with pytest.raises(c.ServiceError):
        validate_benefits(catalog, [item, item], prop, req)
