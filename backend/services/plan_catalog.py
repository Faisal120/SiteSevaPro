"""Authoritative commercial subscription catalogue.

The catalogue intentionally lives on the server.  React (and future mobile
clients) consume the safe public representation from ``/api/subscription/plans``
instead of deciding prices, limits, or feature access themselves.
"""
from __future__ import annotations

import os
import json
import re
from copy import deepcopy
from typing import Any


def _int(name: str, default: int) -> int:
    value = os.getenv(name, str(default)).strip()
    try:
        parsed = int(value)
    except ValueError:
        return default
    return parsed if parsed >= 0 else default


def _bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


UNLIMITED = None


def _plan(
    code: str,
    name: str,
    price: int,
    max_sites: int | None,
    max_supervisors: int | None,
    credits: int,
    storage_gb: int,
    support: str,
    features: dict[str, bool],
    *,
    trial_eligible: bool = False,
    promotional_eligible: bool = False,
) -> dict[str, Any]:
    return {
        "code": code,
        "plan_id": code,
        "name": name,
        "display_name": name,
        "price": price,
        "price_inr": price,
        "amount_paise": price * 100,
        "currency": "INR",
        "billing_interval": "MONTHLY",
        "billing_cycle": "MONTHLY",
        "max_sites": max_sites,
        "max_supervisors": max_supervisors,
        "storage_gb": storage_gb,
        "monthly_design_credits": credits,
        "support_level": support,
        "trial_eligible": trial_eligible,
        "promotional_eligible": promotional_eligible,
        "active": True,
        "features": features,
    }


_FREE_FEATURES = {
    "basic_estimates": True,
    "daily_reports": True,
    "basic_labour_tracking": True,
    "basic_material_tracking": True,
    "basic_expense_tracking": True,
    "standard_dashboard": True,
    "labour_wallet": False,
    "attendance_payments": False,
    "stock_management": False,
    "financial_reports": False,
    "standard_pdf_reports": False,
    "detailed_estimates": False,
    "boq_pdf_export": False,
    "floor_plan_2d": False,
    "client_portal": False,
    "branded_pdf_export": False,
    "floor_plan_3d": False,
    "technical_overlays": False,
    "ai_assistant": False,
    "ai_analytics": False,
}

_STARTER_FEATURES = {
    **_FREE_FEATURES,
    "labour_wallet": True,
    "attendance_payments": True,
    "stock_management": True,
    "expense_budget_tracking": True,
    "client_payment_tracking": True,
    "vendor_management": True,
    "financial_reports": True,
    "standard_pdf_reports": True,
}

_PREMIUM_FEATURES = {
    **_STARTER_FEATURES,
    "detailed_estimates": True,
    "boq_pdf_export": True,
    "floor_plan_2d": True,
    "advanced_financial_analytics": True,
    "client_portal": True,
    "advanced_material_vendor_tracking": True,
    "branded_pdf_export": True,
    "advanced_business_reports": True,
}

_ENTERPRISE_FEATURES = {
    **_PREMIUM_FEATURES,
    "floor_plan_3d": True,
    "technical_overlays": True,
    "ai_assistant": True,
    "ai_analytics": True,
    "ai_cost_overrun_prediction": True,
    "ai_consumption_analysis": True,
    "ai_daily_reports": True,
}


def build_plan_catalog() -> dict[str, dict[str, Any]]:
    """Build configurable commercial metadata without accepting client input."""
    return {
        "FREE": _plan(
            "FREE", "Free", 0,
            _int("FREE_MAX_SITES", 1), _int("FREE_MAX_SUPERVISORS", 2),
            _int("FREE_MONTHLY_DESIGN_CREDITS", 0), _int("FREE_STORAGE_GB", 2),
            "Community", _FREE_FEATURES,
        ),
        "STARTER": _plan(
            "STARTER", "Starter", _int("STARTER_MONTHLY_PRICE", 499),
            _int("STARTER_MAX_SITES", 3), _int("STARTER_MAX_SUPERVISORS", 5),
            _int("STARTER_MONTHLY_DESIGN_CREDITS", 0), _int("STARTER_STORAGE_GB", 10),
            "Standard", _STARTER_FEATURES,
        ),
        "PREMIUM": _plan(
            "PREMIUM", "Premium", _int("PREMIUM_MONTHLY_PRICE", 1499),
            UNLIMITED, UNLIMITED, _int("PREMIUM_MONTHLY_DESIGN_CREDITS", 250),
            _int("PREMIUM_STORAGE_GB", 20), "Priority", _PREMIUM_FEATURES,
            trial_eligible=True, promotional_eligible=True,
        ),
        "ENTERPRISE": _plan(
            "ENTERPRISE", "Enterprise", _int("ENTERPRISE_MONTHLY_PRICE", 4999),
            UNLIMITED, UNLIMITED, _int("ENTERPRISE_MONTHLY_DESIGN_CREDITS", 1000),
            _int("ENTERPRISE_STORAGE_GB", 100), "Priority", _ENTERPRISE_FEATURES,
        ),
    }


def plan_catalog() -> dict[str, dict[str, Any]]:
    return build_plan_catalog()


# Compatibility for existing imports.  Do not mutate this mapping at runtime.
PLAN_CATALOG = build_plan_catalog()


def canonical_plan(plan: str | None) -> str:
    """Normalise legacy PRO records without rewriting customer history."""
    value = str(plan or "FREE").upper()
    return "PREMIUM" if value == "PRO" else value


def plan_details(plan: str | None) -> dict[str, Any]:
    return deepcopy(plan_catalog().get(canonical_plan(plan), plan_catalog()["FREE"]))


def public_plan_catalog() -> list[dict[str, Any]]:
    """Safe ordered payload for public pricing surfaces."""
    return [plan_details(code) for code in ("FREE", "STARTER", "PREMIUM", "ENTERPRISE")]


def premium_trial_settings() -> dict[str, Any]:
    return {
        "enabled": _bool("PREMIUM_TRIAL_ENABLED", True),
        "days": _int("PREMIUM_TRIAL_DAYS", 15),
        "ai_credits": _int("PREMIUM_TRIAL_AI_CREDITS", plan_details("PREMIUM")["monthly_design_credits"]),
    }


def founding_offer_defaults() -> dict[str, Any]:
    return {
        "enabled": _bool("FOUNDING_OFFER_ENABLED", False),
        "max_redemptions": _int("FOUNDING_OFFER_MAX_REDEMPTIONS", 10),
        "price_inr": _int("FOUNDING_OFFER_PREMIUM_PRICE", 999),
        "billing_periods": _int("FOUNDING_OFFER_BILLING_PERIODS", 3),
        "reservation_minutes": _int("FOUNDING_OFFER_RESERVATION_MINUTES", 60),
    }


def ai_credit_packs() -> list[dict[str, Any]]:
    """Return owner-configured one-time credit packs.

    There is intentionally no guessed commercial default. Set
    ``AI_CREDIT_PACKS_JSON`` on the server after the owner approves credits and
    INR prices; malformed or absent configuration exposes no purchasable pack.
    """
    raw = os.getenv("AI_CREDIT_PACKS_JSON", "").strip()
    if not raw:
        return []
    try:
        configured = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(configured, list):
        return []
    packs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in configured:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").upper().strip()
        if not re.fullmatch(r"[A-Z0-9_]{3,40}", code) or code in seen:
            continue
        credits, price = item.get("credits"), item.get("price_inr")
        if not isinstance(credits, int) or not isinstance(price, int) or credits <= 0 or price <= 0:
            continue
        seen.add(code)
        packs.append({
            "code": code,
            "name": str(item.get("name") or f"{credits} AI design credits")[:80],
            "credits": credits,
            "price_inr": price,
            "amount_paise": price * 100,
            "currency": "INR",
            "active": bool(item.get("active", True)),
        })
    return packs


def ai_credit_pack(code: str | None) -> dict[str, Any] | None:
    target = str(code or "").upper().strip()
    return next((pack for pack in ai_credit_packs() if pack["code"] == target and pack["active"]), None)
