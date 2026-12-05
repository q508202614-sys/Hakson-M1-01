from decimal import Decimal as D

from src import contracts as c
from src.business.matcher import match_score, refresh_status, run_matching


def test_tiers_and_unknowns():
    req = c.RequirementProfile(inquiry_id="i", intent="LEASING", area_min_sqm=80,
                               headcount=10, lease_months=12, budget_monthly=6000)
    inventory = []
    for code, area, seats, rent, status in [
        ("F01", 90, 12, 5900, "ACTIVE"), ("F02", 90, 12, 6500, "ACTIVE"),
        ("F03", 90, 12, 6800, "ACTIVE"), ("F04", 60, 8, 4200, "ACTIVE"),
        ("F05", 90, 12, 5900, "LEASED"),
    ]:
        inventory.append((
            c.PropertyRecord(property_id=code, property_code=code, building_location="A栋",
                             area_sqm=area, workstations=seats, space_type="共享办公", status=status),
            c.PropertyPricingProfile(property_id=code, rent_min_monthly=rent, rent_max_monthly=rent),
        ))
    command = c.RunMatchingCommand(inquiry_id="i", budget_flex_amount=D(500))
    run = run_matching(command, req, inventory, c.PricingRuleSet(), 1)
    assert [item.tier for item in run.candidates] == [
        "WITHIN_BUDGET", "BUDGET_UPGRADE", "OUT_OF_BUDGET", "NOT_FEASIBLE",
    ]
    assert "交通" in run.candidates[0].unknown_attributes
    assert match_score(run.candidates[0]) == 100
    assert not run.candidates[-1].can_create_quote
    assert refresh_status(run, 2).status == "STALE"
    inventory[0][0].area_sqm = D(100)
    assert run.candidates[0].property.area_sqm == 90
    updated = run_matching(command, req, inventory, c.PricingRuleSet(), 2)
    assert updated.candidates[0].property.area_sqm == 100
