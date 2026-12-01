from services.plan_catalog import ai_credit_pack, ai_credit_packs, canonical_plan, plan_details, public_plan_catalog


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


def test_ai_credit_packs_require_explicit_valid_server_configuration(monkeypatch):
    monkeypatch.delenv("AI_CREDIT_PACKS_JSON", raising=False)
    assert ai_credit_packs() == []
    monkeypatch.setenv("AI_CREDIT_PACKS_JSON", '[{"code":"DESIGN_50","name":"50 credits","credits":50,"price_inr":499,"active":true},{"code":"BAD","credits":0,"price_inr":1}]')
    assert ai_credit_pack("design_50") == {
        "code": "DESIGN_50", "name": "50 credits", "credits": 50,
        "price_inr": 499, "amount_paise": 49_900, "currency": "INR", "active": True,
    }
    assert ai_credit_pack("BAD") is None


def test_public_catalog_route_has_no_auth_dependency(monkeypatch):
    # This is deliberately a route-contract check: the marketing pricing page
    # must be usable before login, while /subscription/plans remains protected
    # for compatibility. The route module configures Cloudinary at import
    # time, so provide inert values locally rather than relying on a developer
    # or VPS environment file. No provider operation is invoked by this test.
    monkeypatch.setenv("CLOUDINARY_CLOUD_NAME", "test-cloud")
    monkeypatch.setenv("CLOUDINARY_API_KEY", "test-key")
    monkeypatch.setenv("CLOUDINARY_API_SECRET", "test-secret")
    from main import api

    catalog = next(route for route in api.routes if getattr(route, "path", None) == "/api/subscription/catalog")
    plans = next(route for route in api.routes if getattr(route, "path", None) == "/api/subscription/plans")
    assert len(catalog.dependant.dependencies) == 0
    assert len(plans.dependant.dependencies) == 1
