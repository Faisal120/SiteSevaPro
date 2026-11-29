"""Subscription lifecycle, plan entitlement and launch-offer operations.

All mutating methods are server-side and use company/payment markers so a
retry, webhook replay, or concurrent request cannot grant an entitlement twice.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from core import db, new_id, now_iso
from services.plan_catalog import (
    canonical_plan,
    founding_offer_defaults,
    plan_details,
    premium_trial_settings,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


class SubscriptionService:
    SETTINGS_ID = "commercial"

    async def commercial_settings(self) -> dict[str, Any]:
        defaults = founding_offer_defaults()
        saved = await db.subscription_settings.find_one({"id": self.SETTINGS_ID}, {"_id": 0})
        if saved:
            for key in ("enabled", "max_redemptions", "price_inr", "billing_periods", "reservation_minutes"):
                if key in saved.get("founding_offer", {}):
                    defaults[key] = saved["founding_offer"][key]
        defaults["max_redemptions"] = max(0, int(defaults["max_redemptions"]))
        defaults["price_inr"] = max(0, int(defaults["price_inr"]))
        defaults["billing_periods"] = max(1, int(defaults["billing_periods"]))
        defaults["reservation_minutes"] = max(5, int(defaults["reservation_minutes"]))
        return {"founding_offer": defaults, "updated_at": (saved or {}).get("updated_at")}

    async def update_commercial_settings(self, founding_offer: dict, actor_id: str) -> dict:
        permitted = {"enabled", "max_redemptions", "price_inr", "billing_periods", "reservation_minutes"}
        clean = {key: value for key, value in founding_offer.items() if key in permitted}
        if "enabled" in clean and not isinstance(clean["enabled"], bool):
            raise HTTPException(422, "Founding offer enabled must be a boolean")
        for key in ("max_redemptions", "price_inr", "billing_periods", "reservation_minutes"):
            if key in clean and (not isinstance(clean[key], int) or clean[key] < 0):
                raise HTTPException(422, f"Founding offer {key} must be a non-negative integer")
        await db.subscription_settings.update_one(
            {"id": self.SETTINGS_ID},
            {"$set": {"founding_offer": clean, "updated_at": now_iso(), "updated_by": actor_id}, "$setOnInsert": {"id": self.SETTINGS_ID}},
            upsert=True,
        )
        return await self.commercial_settings()

    async def public_catalog(self) -> dict[str, Any]:
        settings = await self.commercial_settings()
        offer = settings["founding_offer"]
        redeemed = await db.founding_offer_slots.count_documents({"status": "REDEEMED"})
        reserved = await db.founding_offer_slots.count_documents({"status": "RESERVED", "expires_at": {"$gt": _now()}})
        # Never advertise an unavailable slot as claimable.  The exact
        # remaining value is derived from durable slot records, not the UI.
        remaining = max(0, int(offer["max_redemptions"]) - redeemed - reserved) if offer["enabled"] else 0
        return {
            "plans": [plan_details(code) for code in ("FREE", "STARTER", "PREMIUM", "ENTERPRISE")],
            "founding_offer": {
                "enabled": bool(offer["enabled"]),
                "plan": "PREMIUM",
                "price_inr": int(offer["price_inr"]),
                "amount_paise": int(offer["price_inr"]) * 100,
                "billing_periods": int(offer["billing_periods"]),
                "regular_price_inr": plan_details("PREMIUM")["price_inr"],
                "remaining": remaining,
            },
        }

    async def effective_subscription(self, company_id: str) -> dict[str, Any] | None:
        subscription = await db.subscriptions.find_one({"company_id": company_id}, {"_id": 0})
        if not subscription:
            return None
        expiry = _as_utc(subscription.get("expires_at") or subscription.get("trial_expiry"))
        if subscription.get("status") == "ACTIVE" and expiry and expiry <= _now():
            if subscription.get("trial") is True or subscription.get("trial_type") == "PREMIUM":
                # Trial expiry is a downgrade, not deletion. Project data
                # remains in place; future creates are constrained by Free.
                free = plan_details("FREE")
                await db.subscriptions.update_one(
                    {"id": subscription.get("id"), "status": "ACTIVE", "trial": True},
                    {"$set": {
                        "plan": "FREE", "status": "ACTIVE", "trial": False,
                        "trial_expired_at": now_iso(), "expired_trial_plan": "PREMIUM",
                        "max_sites": free["max_sites"], "max_supervisors": free["max_supervisors"],
                        "storage_gb": free["storage_gb"], "updated_at": now_iso(),
                    }, "$unset": {"expires_at": "", "trial_expiry": ""}},
                )
                subscription = await db.subscriptions.find_one({"company_id": company_id}, {"_id": 0})
            else:
                await db.subscriptions.update_one(
                    {"id": subscription.get("id"), "status": "ACTIVE"},
                    {"$set": {"status": "EXPIRED", "expired_at": now_iso()}},
                )
                subscription["status"] = "EXPIRED"
        return subscription

    async def plan_for_company(self, company_id: str) -> str:
        subscription = await self.effective_subscription(company_id)
        if not subscription or subscription.get("status") != "ACTIVE":
            return "FREE"
        return canonical_plan(subscription.get("plan"))

    async def entitlements(self, company_id: str) -> dict[str, Any]:
        subscription = await self.effective_subscription(company_id)
        plan = canonical_plan((subscription or {}).get("plan")) if subscription and subscription.get("status") == "ACTIVE" else "FREE"
        details = plan_details(plan)
        if subscription and subscription.get("status") == "ACTIVE":
            for key in ("max_sites", "max_supervisors", "storage_gb"):
                if key in subscription:
                    details[key] = subscription[key]
        details["plan"] = plan
        details["subscription_status"] = (subscription or {}).get("status", "ACTIVE" if plan == "FREE" else "EXPIRED")
        details["trial"] = bool((subscription or {}).get("trial"))
        details["trial_started_at"] = (subscription or {}).get("trial_started_at")
        details["trial_expires_at"] = (subscription or {}).get("trial_expiry")
        if details["trial_expires_at"]:
            remaining = max(0, (_as_utc(details["trial_expires_at"]) - _now()).days + 1)
            details["trial_days_remaining"] = remaining
        else:
            details["trial_days_remaining"] = 0
        return details

    async def require_feature(self, company_id: str, feature: str) -> dict[str, Any]:
        entitlements = await self.entitlements(company_id)
        if not entitlements.get("features", {}).get(feature, False):
            raise HTTPException(402, "This feature is not included in your current plan. Upgrade required.")
        return entitlements

    async def require_supervisor_capacity(self, company_id: str) -> None:
        entitlements = await self.entitlements(company_id)
        limit = entitlements.get("max_supervisors")
        if limit is None:
            return
        count = await db.users.count_documents({
            "company_id": company_id, "role": "SUPERVISOR", "archived_at": {"$exists": False},
        })
        if count >= limit:
            raise HTTPException(402, f"{entitlements['display_name']} plan allows only {limit} supervisor account(s). Upgrade your subscription.")

    async def activate_premium_trial(self, company_id: str, actor_id: str) -> dict[str, Any]:
        settings = premium_trial_settings()
        if not settings["enabled"]:
            raise HTTPException(409, "Premium trial is not currently available")
        existing = await self.effective_subscription(company_id)
        if existing and existing.get("premium_trial_used_at"):
            raise HTTPException(409, "This company has already used its Premium trial")
        if existing and canonical_plan(existing.get("plan")) not in {"FREE", "PREMIUM"}:
            raise HTTPException(409, "A paid subscription cannot be replaced with a trial")
        now = _now()
        expires = now + timedelta(days=settings["days"])
        premium = plan_details("PREMIUM")
        record = {
            "id": (existing or {}).get("id") or f"subscription:{company_id}",
            "company_id": company_id, "plan": "PREMIUM", "status": "ACTIVE", "trial": True,
            "trial_type": "PREMIUM", "trial_started_at": now.isoformat(), "trial_expiry": expires.isoformat(),
            "expires_at": expires.isoformat(), "premium_trial_used_at": now_iso(), "trial_granted_by": actor_id,
            "max_sites": premium["max_sites"], "max_supervisors": premium["max_supervisors"],
            "storage_gb": premium["storage_gb"], "amount": 0, "updated_at": now_iso(),
        }
        filter_query = {"company_id": company_id, "premium_trial_used_at": {"$exists": False}}
        try:
            result = await db.subscriptions.find_one_and_update(
                filter_query, {"$set": record, "$setOnInsert": {"created_at": now_iso()}},
                upsert=True, return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError as error:
            raise HTTPException(409, "This company has already used its Premium trial") from error
        if not result:
            raise HTTPException(409, "This company has already used its Premium trial")
        # Trial design credits have their own durable marker and never reset an
        # existing wallet balance.
        marker = f"premium-trial:{company_id}"
        wallet = await db.design_wallets.find_one_and_update(
            {"company_id": company_id, "subscription_credit_grant_ids": {"$ne": marker}},
            {"$inc": {"credits": settings["ai_credits"]}, "$addToSet": {"subscription_credit_grant_ids": marker}, "$set": {"updated_at": now_iso()}},
            return_document=ReturnDocument.AFTER,
        )
        if wallet is None:
            try:
                await db.design_wallets.insert_one({"company_id": company_id, "credits": settings["ai_credits"], "subscription_credit_grant_ids": [marker], "created_at": now_iso(), "updated_at": now_iso()})
            except DuplicateKeyError:
                # Another worker created the wallet.  The durable marker is
                # checked before incrementing so this cannot double-grant.
                await db.design_wallets.update_one(
                    {"company_id": company_id, "subscription_credit_grant_ids": {"$ne": marker}},
                    {"$inc": {"credits": settings["ai_credits"]}, "$addToSet": {"subscription_credit_grant_ids": marker}, "$set": {"updated_at": now_iso()}},
                )
        return {key: value for key, value in result.items() if key != "_id"}

    async def reserve_founding_offer(self, company_id: str, payment_id: str) -> dict[str, Any] | None:
        settings = (await self.commercial_settings())["founding_offer"]
        if not settings["enabled"] or not settings["max_redemptions"]:
            return None
        if await db.founding_offer_slots.find_one({"company_id": company_id, "status": "REDEEMED"}, {"_id": 1}):
            return None
        if await db.founding_offer_slots.find_one(
            {"company_id": company_id, "status": "RESERVED", "expires_at": {"$gt": _now()}},
            {"_id": 1},
        ):
            return None
        if await db.subscription_payments.find_one(
            {"company_id": company_id, "status": {"$in": ["CAPTURED", "REFUNDED", "REFUND_REVIEW_REQUIRED"]}},
            {"_id": 1},
        ):
            # The launch offer is for a company's first paid subscription,
            # never a discounted renewal or retry after an older purchase.
            return None
        now = _now()
        expiry = now + timedelta(minutes=settings["reservation_minutes"])
        # A bounded number of deterministic slots gives us an atomic capacity
        # guard even on standalone Mongo deployments without transactions.
        for slot_number in range(1, settings["max_redemptions"] + 1):
            slot_id = f"founding-premium:{slot_number}"
            try:
                slot = await db.founding_offer_slots.find_one_and_update(
                    {"id": slot_id, "$or": [
                        {"status": {"$exists": False}}, {"status": "AVAILABLE"},
                        {"status": "RESERVED", "expires_at": {"$lte": now}},
                    ]},
                    {"$set": {"id": slot_id, "slot_number": slot_number, "status": "RESERVED", "company_id": company_id, "payment_id": payment_id, "reserved_at": now, "expires_at": expiry, "updated_at": now_iso()}},
                    upsert=True, return_document=ReturnDocument.AFTER,
                )
            except DuplicateKeyError:
                # A non-matching occupied deterministic slot makes an upsert
                # attempt collide with its unique id. It simply is not ours;
                # continue to the next bounded slot.
                continue
            if slot and slot.get("company_id") == company_id and slot.get("payment_id") == payment_id:
                return {"slot_id": slot_id, "price_inr": settings["price_inr"], "billing_periods": settings["billing_periods"]}
        return None

    async def release_founding_offer(self, promotion: dict | None, payment_id: str) -> None:
        if not promotion or not promotion.get("slot_id"):
            return
        await db.founding_offer_slots.update_one(
            {"id": promotion["slot_id"], "payment_id": payment_id, "status": "RESERVED"},
            {"$set": {"status": "AVAILABLE", "released_at": now_iso()}, "$unset": {"company_id": "", "payment_id": "", "expires_at": ""}},
        )

    async def redeem_founding_offer(self, payment: dict) -> bool:
        promotion = payment.get("promotion") or {}
        slot_id = promotion.get("slot_id")
        if not slot_id:
            return False
        updated = await db.founding_offer_slots.find_one_and_update(
            {"id": slot_id, "company_id": payment["company_id"], "payment_id": payment["id"], "status": "RESERVED"},
            {"$set": {"status": "REDEEMED", "redeemed_at": now_iso(), "expires_at": None}},
            return_document=ReturnDocument.AFTER,
        )
        if updated:
            return True
        existing = await db.founding_offer_slots.find_one({"id": slot_id}, {"_id": 0})
        if existing and existing.get("status") == "REDEEMED" and existing.get("payment_id") == payment["id"]:
            return True
        raise HTTPException(409, "Founding offer reservation is no longer available")


subscription_service = SubscriptionService()
