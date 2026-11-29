from services.plan_catalog import canonical_plan, plan_details, public_plan_catalog


def test_four_plan_catalogue_has_trusted_monthly_inr_and_paise_amounts():
    plans = {plan["code"]: plan for plan in public_plan_catalog()}
    assert list(plans) == ["FREE", "STARTER", "PREMIUM", "ENTERPRISE"]
    assert [(code, plans[code]["price_inr"], plans[code]["amount_paise"]) for code in plans] == [
        ("FREE", 0, 0), ("STARTER", 499, 49_900), ("PREMIUM", 1499, 149_900), ("ENTERPRISE", 4999, 499_900),
    ]
    assert plans["FREE"]["max_sites"] == 1
    assert plans["STARTER"]["max_sites"] == 3
    assert plans["STARTER"]["max_supervisors"] == 5
    assert plans["PREMIUM"]["monthly_design_credits"] == 250
    assert plans["ENTERPRISE"]["monthly_design_credits"] == 1000


def test_legacy_pro_identifier_is_read_compatibly_without_rewriting_history():
    assert canonical_plan("PRO") == "PREMIUM"
    assert plan_details("PRO")["price_inr"] == 1499
