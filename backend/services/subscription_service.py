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
        is_trial = subscription.get("trial") is True or subscription.get("trial_type") == "PREMIUM"
        expiry_value = subscription.get("trial_expiry") if is_trial else subscription.get("expires_at")
        expiry = _as_utc(expiry_value)
        # A malformed trial expiry must never leave a temporary Premium
        # entitlement alive forever. Paid subscriptions are preserved on an
        # unparseable legacy expiry because we cannot safely infer a date.
        if subscription.get("status") == "ACTIVE" and is_trial and (not expiry or expiry <= _now()):
            await self._downgrade_expired_trial(subscription, invalid_expiry=not bool(expiry))
            subscription = await db.subscriptions.find_one({"company_id": company_id}, {"_id": 0})
        elif subscription.get("status") == "ACTIVE" and expiry and expiry <= _now():
            if not is_trial:
                await db.subscriptions.update_one(
                    {"id": subscription.get("id"), "status": "ACTIVE"},
                    {"$set": {"status": "EXPIRED", "expired_at": now_iso()}},
                )
                subscription["status"] = "EXPIRED"
        return subscription

    async def _downgrade_expired_trial(self, subscription: dict, *, invalid_expiry: bool = False) -> None:
        """Atomically move an expired trial to Free without deleting data."""
        free = plan_details("FREE")
        update = {
            "$set": {
                "plan": "FREE", "status": "ACTIVE", "trial": False,
                "trial_expired_at": now_iso(), "expired_trial_plan": canonical_plan(subscription.get("plan")),
                "max_sites": free["max_sites"], "max_supervisors": free["max_supervisors"],
                "storage_gb": free["storage_gb"], "updated_at": now_iso(),
            },
            "$unset": {
                "expires_at": "",
                "trial_expiry": "",
                "trial_type": "",
            },
        }
        if invalid_expiry:
            update["$set"]["trial_expiry_invalid"] = True
        await db.subscriptions.update_one(
            # effective_subscription intentionally omits Mongo's internal id
            # from the returned document.  Company + active trial is the
            # durable public identity and keeps the expiry downgrade safe for
            # both legacy and new subscription records.
            {
                "company_id": subscription["company_id"], "status": "ACTIVE",
                "$or": [{"trial": True}, {"trial_type": "PREMIUM"}],
            }, update,
        )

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
        """Grant one recoverable Premium trial, with a company-unique claim.

        ``subscriptions`` intentionally has legacy records without a unique
        company index, so an upsert alone cannot serialise two first-time
        requests.  The dedicated claim has a unique company index and lease:
        it is the concurrency boundary for both a new trial and recovery of a
        process interrupted after subscription mutation or credit grant.
        """
        settings = premium_trial_settings()
        if not settings["enabled"]:
            raise HTTPException(409, "Premium trial is not currently available")
        existing = await self.effective_subscription(company_id)
        if existing and self._is_active_paid_subscription(existing):
            raise HTTPException(409, "An active paid subscription cannot be replaced with a trial")

        claim = await self._claim_premium_trial(company_id, actor_id)
        if not claim:
            raise HTTPException(409, "This company has already used its Premium trial")
        company_lock_owner = f"trial:{claim['lease_id']}"
        if not await self._acquire_subscription_company_lock(company_id, company_lock_owner):
            await db.premium_trial_claims.update_one(
                {"company_id": company_id, "claim_id": claim["claim_id"], "lease_id": claim["lease_id"], "status": "PROCESSING"},
                {"$set": {"status": "PENDING", "last_error_at": now_iso()}, "$unset": {"lease_expires_at": ""}},
            )
            raise HTTPException(409, "Subscription update is already in progress")

        now = _now()
        expires = now + timedelta(days=settings["days"])
        premium = plan_details("PREMIUM")
        record = {
            "id": (existing or {}).get("id") or f"subscription:{company_id}",
            "company_id": company_id, "plan": "PREMIUM", "status": "ACTIVE", "trial": True,
            "trial_type": "PREMIUM", "trial_started_at": now.isoformat(), "trial_expiry": expires.isoformat(),
            "expires_at": expires.isoformat(), "premium_trial_used_at": now_iso(), "trial_granted_by": actor_id,
            "premium_trial_claim_id": claim["claim_id"],
            "max_sites": premium["max_sites"], "max_supervisors": premium["max_supervisors"],
            "storage_gb": premium["storage_gb"], "amount": 0, "updated_at": now_iso(),
        }
        try:
            await self._assert_trial_claim_lease(claim)
            # Re-read after claiming. This closes the check/write window for
            # a paid or legacy-PRO entitlement that appeared concurrently.
            current = await self.effective_subscription(company_id)
            if current and self._is_active_paid_subscription(current):
                await self._finish_trial_claim(claim, "REJECTED", "ACTIVE_PAID_SUBSCRIPTION")
                raise HTTPException(409, "An active paid subscription cannot be replaced with a trial")

            raw = await db.subscriptions.find_one({"company_id": company_id})
            if raw and raw.get("premium_trial_used_at"):
                # Only the owner of a stale/expired lease may resume the
                # same in-flight trial. Historical used trials stay immutable.
                if raw.get("premium_trial_claim_id") != claim["claim_id"]:
                    await self._finish_trial_claim(claim, "REJECTED", "TRIAL_ALREADY_USED")
                    raise HTTPException(409, "This company has already used its Premium trial")
                result = raw
            elif raw:
                result = await db.subscriptions.find_one_and_update(
                    {
                        "_id": raw["_id"],
                        "premium_trial_used_at": {"$exists": False},
                        "$nor": [
                            {"status": "ACTIVE", "amount": {"$gt": 0}},
                            {"status": "ACTIVE", "trial": {"$ne": True}, "plan": {"$in": ["STARTER", "PREMIUM", "ENTERPRISE", "PRO"]}},
                        ],
                    },
                    {"$set": record}, return_document=ReturnDocument.AFTER,
                )
                if not result:
                    await self._finish_trial_claim(claim, "REJECTED", "SUBSCRIPTION_NOT_ELIGIBLE")
                    raise HTTPException(409, "An active paid subscription cannot be replaced with a trial")
            else:
                await self._assert_trial_claim_lease(claim)
                try:
                    await db.subscriptions.insert_one({**record, "created_at": now_iso()})
                except DuplicateKeyError:
                    # The deterministic subscription id is another durable
                    # guard. Only our own interrupted write is recoverable.
                    result = await db.subscriptions.find_one({"id": record["id"]})
                    if not result or result.get("premium_trial_claim_id") != claim["claim_id"]:
                        await self._finish_trial_claim(claim, "REJECTED", "SUBSCRIPTION_CREATE_CONFLICT")
                        raise HTTPException(409, "This company has already used its Premium trial")
                else:
                    result = await db.subscriptions.find_one({"id": record["id"]})

            await self._assert_trial_claim_lease(claim)
            await self._apply_trial_credits(result, settings)
            if not await self._finish_trial_claim(claim, "APPLIED"):
                raise HTTPException(409, "Trial activation is being recovered by another request")
            return {key: value for key, value in result.items() if key != "_id"}
        except HTTPException:
            # A business rejection above was finalized explicitly. A transient
            # grant failure remains recoverable by a later call, while an
            # active request retains its lease and cannot be raced.
            await db.premium_trial_claims.update_one(
                {"company_id": company_id, "claim_id": claim["claim_id"], "lease_id": claim["lease_id"], "status": "PROCESSING"},
                {"$set": {"status": "PENDING", "last_error_at": now_iso()}, "$unset": {"lease_expires_at": ""}},
            )
            raise
        except Exception:
            await db.premium_trial_claims.update_one(
                {"company_id": company_id, "claim_id": claim["claim_id"], "lease_id": claim["lease_id"], "status": "PROCESSING"},
                {"$set": {"status": "PENDING", "last_error_at": now_iso()}, "$unset": {"lease_expires_at": ""}},
            )
            raise
        finally:
            await self._release_subscription_company_lock(company_id, company_lock_owner)

    async def _claim_premium_trial(self, company_id: str, actor_id: str) -> dict | None:
        """Acquire the single company trial claim or resume an expired lease."""
        now = _now()
        claim_id = new_id()
        lease_id = new_id()
        try:
            await db.premium_trial_claims.insert_one({
                "company_id": company_id, "claim_id": claim_id, "lease_id": lease_id, "actor_id": actor_id,
                "status": "PROCESSING", "created_at": now_iso(),
                "lease_expires_at": now + timedelta(seconds=300),
            })
            return {"company_id": company_id, "claim_id": claim_id, "lease_id": lease_id}
        except DuplicateKeyError:
            pass
        resumed = await db.premium_trial_claims.find_one_and_update(
            {
                "company_id": company_id,
                "$or": [
                    {"status": {"$in": ["PENDING", "FAILED"]}},
                    {"status": "PROCESSING", "lease_expires_at": {"$lte": now}},
                ],
            },
            {"$set": {"status": "PROCESSING", "lease_id": lease_id, "actor_id": actor_id, "recovered_at": now_iso(), "lease_expires_at": now + timedelta(seconds=300)}},
            return_document=ReturnDocument.AFTER,
        )
        if not resumed:
            return None
        return {"company_id": company_id, "claim_id": resumed["claim_id"], "lease_id": lease_id}

    async def _assert_trial_claim_lease(self, claim: dict) -> None:
        owner = await db.premium_trial_claims.find_one({
            "company_id": claim["company_id"], "claim_id": claim["claim_id"],
            "lease_id": claim["lease_id"], "status": "PROCESSING",
            "lease_expires_at": {"$gt": _now()},
        }, {"_id": 1})
        if not owner:
            raise HTTPException(409, "Trial activation is being recovered by another request")

    async def _finish_trial_claim(self, claim: dict, status: str, reason: str | None = None) -> bool:
        update = {"status": status, "updated_at": now_iso()}
        if reason:
            update["reason"] = reason
        result = await db.premium_trial_claims.update_one(
            {"company_id": claim["company_id"], "claim_id": claim["claim_id"], "lease_id": claim["lease_id"], "status": "PROCESSING"},
            {"$set": update, "$unset": {"lease_expires_at": ""}},
        )
        return result.modified_count == 1

    async def _acquire_subscription_company_lock(self, company_id: str, owner: str) -> bool:
        """Use the same lock collection as paid fulfilment to avoid races."""
        now = _now()
        try:
            await db.subscription_fulfilment_locks.insert_one({
                "company_id": company_id, "lease_id": owner,
                "lease_expires_at": now + timedelta(seconds=300), "updated_at": now_iso(),
            })
            return True
        except DuplicateKeyError:
            pass
        claimed = await db.subscription_fulfilment_locks.find_one_and_update(
            {"company_id": company_id, "$or": [{"lease_id": owner}, {"lease_expires_at": {"$lte": now}}]},
            {"$set": {"lease_id": owner, "lease_expires_at": now + timedelta(seconds=300), "updated_at": now_iso()}},
            return_document=ReturnDocument.AFTER,
        )
        return claimed is not None

    async def _release_subscription_company_lock(self, company_id: str, owner: str) -> None:
        await db.subscription_fulfilment_locks.update_one(
            {"company_id": company_id, "lease_id": owner},
            {"$set": {"lease_expires_at": _now() - timedelta(seconds=1), "released_at": now_iso()}},
        )

    @staticmethod
    def _is_active_paid_subscription(subscription: dict) -> bool:
        if subscription.get("status") != "ACTIVE":
            return False
        # A legacy record may have a stale trial flag. A positive amount is
        # authoritative evidence of a paid agreement and must not be replaced.
        if int(subscription.get("amount") or 0) > 0:
            return True
        if subscription.get("trial") is True:
            return False
        return canonical_plan(subscription.get("plan")) in {"STARTER", "PREMIUM", "ENTERPRISE"}

    async def _apply_trial_credits(self, subscription: dict, settings: dict) -> None:
        """Recoverable, payment-style exactly-once trial credit grant."""
        marker = f"premium-trial:{subscription['company_id']}"
        grants = db.premium_trial_credit_grants
        try:
            await grants.insert_one({"trial_marker": marker, "company_id": subscription["company_id"], "credits": settings["ai_credits"], "status": "PENDING", "created_at": now_iso()})
        except DuplicateKeyError:
            pass
        grant = await grants.find_one_and_update(
            {"trial_marker": marker, "$or": [{"status": {"$in": ["PENDING", "FAILED"]}}, {"status": "PROCESSING", "lease_expires_at": {"$lte": _now()}}]},
            {"$set": {"status": "PROCESSING", "lease_expires_at": _now() + timedelta(seconds=300), "processing_at": now_iso()}},
            return_document=ReturnDocument.AFTER,
        )
        if not grant:
            current = await grants.find_one({"trial_marker": marker}, {"_id": 0}) or {}
            if current.get("status") == "APPLIED":
                return
            raise HTTPException(503, "Premium trial credit grant is in progress")
        try:
            wallet_result = await db.design_wallets.update_one(
                {"company_id": subscription["company_id"], "subscription_credit_grant_ids": {"$ne": marker}},
                {"$inc": {"credits": settings["ai_credits"], "trial_credits": settings["ai_credits"]}, "$addToSet": {"subscription_credit_grant_ids": marker}, "$set": {"updated_at": now_iso()}},
            )
            if wallet_result.matched_count != 1:
                wallet = await db.design_wallets.find_one({"company_id": subscription["company_id"], "subscription_credit_grant_ids": marker}, {"_id": 1})
                if not wallet:
                    try:
                        await db.design_wallets.insert_one({"company_id": subscription["company_id"], "credits": settings["ai_credits"], "trial_credits": settings["ai_credits"], "subscription_credit_grant_ids": [marker], "created_at": now_iso(), "updated_at": now_iso()})
                    except DuplicateKeyError:
                        # Retry once with the same durable marker after an
                        # independent wallet initializer wins the race.
                        await db.design_wallets.update_one(
                            {"company_id": subscription["company_id"], "subscription_credit_grant_ids": {"$ne": marker}},
                            {"$inc": {"credits": settings["ai_credits"], "trial_credits": settings["ai_credits"]}, "$addToSet": {"subscription_credit_grant_ids": marker}, "$set": {"updated_at": now_iso()}},
                        )
            await db.design_transactions.update_one(
                {"premium_trial_marker": marker},
                {"$setOnInsert": {"id": new_id(), "company_id": subscription["company_id"], "credits": settings["ai_credits"], "type": "TRIAL", "description": "Premium trial design credits", "premium_trial_marker": marker, "created_at": now_iso()}},
                upsert=True,
            )
            await grants.update_one({"trial_marker": marker}, {"$set": {"status": "APPLIED", "applied_at": now_iso()}, "$unset": {"lease_expires_at": ""}})
        except Exception:
            await grants.update_one({"trial_marker": marker, "status": "PROCESSING"}, {"$set": {"status": "FAILED", "failed_at": now_iso()}, "$unset": {"lease_expires_at": ""}})
            raise

    async def reserve_founding_offer(self, company_id: str, payment_id: str, *, requested: bool) -> dict[str, Any] | None:
        """Reserve a specific promotional billing period for a company.

        A redeemed slot is a durable company commitment. Its snapshotted terms
        remain valid even if an administrator later disables or edits the
        public offer. A pending period can be replaced after checkout expiry;
        a delayed capture for that replaced payment is explicitly sent to
        refund review by the fulfiller rather than silently lost.
        """
        settings = (await self.commercial_settings())["founding_offer"]
        now = _now()
        membership = await db.founding_offer_slots.find_one(
            {"company_id": company_id, "status": "REDEEMED"},
        )
        if membership:
            total_periods = int(membership.get("billing_periods") or 3)
            redeemed_periods = int(membership.get("promotion_periods_redeemed") or 1)
            if redeemed_periods >= total_periods:
                return None
            pending_id = membership.get("pending_payment_id")
            pending_expiry = membership.get("pending_expires_at")
            if pending_id and pending_id != payment_id and isinstance(pending_expiry, datetime) and pending_expiry > now:
                return None
            # Claim the next paid period. The conditional query prevents two
            # browser tabs from reserving the same company-period.
            claimed = await db.founding_offer_slots.find_one_and_update(
                {
                    "_id": membership["_id"], "status": "REDEEMED",
                    "promotion_periods_redeemed": redeemed_periods,
                    "$or": [
                        {"pending_payment_id": {"$exists": False}},
                        {"pending_payment_id": payment_id},
                        {"pending_expires_at": {"$lte": now}},
                    ],
                },
                {"$set": {
                    "pending_payment_id": payment_id,
                    "pending_period": redeemed_periods + 1,
                    "pending_expires_at": now + timedelta(minutes=int(membership.get("reservation_minutes") or settings["reservation_minutes"])),
                    "updated_at": now_iso(),
                }},
                return_document=ReturnDocument.AFTER,
            )
            if not claimed:
                return None
            return {
                "slot_id": claimed["id"], "price_inr": int(claimed.get("price_inr") or 999),
                "billing_periods": total_periods, "period": redeemed_periods + 1,
                "membership": True,
            }

        # First-period eligibility is never inferred from the UI. Only an
        # explicit Claim Launch Offer request can create a new membership.
        if not requested or not settings["enabled"] or not settings["max_redemptions"]:
            return None
        if await db.founding_offer_slots.find_one(
            {"company_id": company_id, "status": "RESERVED", "expires_at": {"$gt": now}}, {"_id": 1},
        ):
            return None
        if await db.subscription_payments.find_one(
            {"company_id": company_id, "status": {"$in": ["CAPTURED", "REFUNDED", "REFUND_REVIEW_REQUIRED"]}},
            {"_id": 1},
        ):
            # The launch offer is for a company's first paid subscription,
            # never a discounted renewal or retry after an older purchase.
            return None
        expiry = now + timedelta(minutes=settings["reservation_minutes"])
        # A separate company claim has a unique index. It closes the race
        # where two simultaneous first-offer requests could otherwise each
        # acquire a different numbered slot before either slot is visible.
        try:
            company_claim = await db.founding_offer_company_claims.find_one_and_update(
                {"company_id": company_id, "$or": [
                    {"status": {"$exists": False}}, {"status": "AVAILABLE"},
                    {"status": "RESERVED", "expires_at": {"$lte": now}},
                ]},
                {"$set": {"company_id": company_id, "payment_id": payment_id, "status": "RESERVED", "expires_at": expiry, "updated_at": now_iso()}},
                upsert=True, return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError:
            return None
        if not company_claim or company_claim.get("payment_id") != payment_id:
            return None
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
                    {"$set": {
                        "id": slot_id, "slot_number": slot_number, "status": "RESERVED",
                        "company_id": company_id, "payment_id": payment_id, "reserved_at": now,
                        "expires_at": expiry, "updated_at": now_iso(),
                        # Snapshot commercial terms so later admin edits do
                        # not alter already-reserved/redeemed commitments.
                        "price_inr": int(settings["price_inr"]), "billing_periods": int(settings["billing_periods"]),
                        "reservation_minutes": int(settings["reservation_minutes"]),
                        "regular_price_inr": plan_details("PREMIUM")["price_inr"],
                    }},
                    upsert=True, return_document=ReturnDocument.AFTER,
                )
            except DuplicateKeyError:
                # A non-matching occupied deterministic slot makes an upsert
                # attempt collide with its unique id. It simply is not ours;
                # continue to the next bounded slot.
                continue
            if slot and slot.get("company_id") == company_id and slot.get("payment_id") == payment_id:
                await db.founding_offer_company_claims.update_one(
                    {"company_id": company_id, "payment_id": payment_id},
                    {"$set": {"slot_id": slot_id, "updated_at": now_iso()}},
                )
                return {"slot_id": slot_id, "price_inr": settings["price_inr"], "billing_periods": settings["billing_periods"], "period": 1, "membership": False}
        await db.founding_offer_company_claims.update_one(
            {"company_id": company_id, "payment_id": payment_id, "status": "RESERVED"},
            {"$set": {"status": "AVAILABLE", "updated_at": now_iso()}, "$unset": {"payment_id": "", "expires_at": ""}},
        )
        return None

    async def release_founding_offer(self, promotion: dict | None, payment_id: str) -> None:
        if not promotion or not promotion.get("slot_id"):
            return
        if promotion.get("membership"):
            await db.founding_offer_slots.update_one(
                {"id": promotion["slot_id"], "pending_payment_id": payment_id, "status": "REDEEMED"},
                {"$unset": {"pending_payment_id": "", "pending_period": "", "pending_expires_at": ""}, "$set": {"updated_at": now_iso()}},
            )
        else:
            await db.founding_offer_slots.update_one(
                {"id": promotion["slot_id"], "payment_id": payment_id, "status": "RESERVED"},
                {"$set": {"status": "AVAILABLE", "released_at": now_iso()}, "$unset": {"company_id": "", "payment_id": "", "expires_at": ""}},
            )
            await db.founding_offer_company_claims.update_one(
                {"payment_id": payment_id, "status": "RESERVED"},
                {"$set": {"status": "AVAILABLE", "updated_at": now_iso()}, "$unset": {"payment_id": "", "expires_at": ""}},
            )

    async def redeem_founding_offer(self, payment: dict) -> bool:
        promotion = payment.get("promotion") or {}
        slot_id = promotion.get("slot_id")
        if not slot_id:
            return False
        if promotion.get("membership"):
            updated = await db.founding_offer_slots.find_one_and_update(
                {
                    "id": slot_id, "company_id": payment["company_id"], "status": "REDEEMED",
                    "pending_payment_id": payment["id"], "promotion_applied_payment_ids": {"$ne": payment["id"]},
                    "$expr": {"$lt": [{"$ifNull": ["$promotion_periods_redeemed", 1]}, {"$ifNull": ["$billing_periods", 3]}]},
                },
                {"$inc": {"promotion_periods_redeemed": 1}, "$addToSet": {"promotion_applied_payment_ids": payment["id"]}, "$set": {"updated_at": now_iso(), "last_redeemed_at": now_iso()}, "$unset": {"pending_payment_id": "", "pending_period": "", "pending_expires_at": ""}},
                return_document=ReturnDocument.AFTER,
            )
        else:
            updated = await db.founding_offer_slots.find_one_and_update(
                {"id": slot_id, "company_id": payment["company_id"], "payment_id": payment["id"], "status": "RESERVED"},
                {"$set": {"status": "REDEEMED", "redeemed_at": now_iso(), "expires_at": None, "promotion_periods_redeemed": 1, "promotion_applied_payment_ids": [payment["id"]], "membership_started_at": now_iso()}},
                return_document=ReturnDocument.AFTER,
            )
            if updated:
                await db.founding_offer_company_claims.update_one(
                    {"company_id": payment["company_id"], "payment_id": payment["id"], "status": "RESERVED"},
                    {"$set": {"status": "REDEEMED", "slot_id": slot_id, "updated_at": now_iso()}, "$unset": {"expires_at": ""}},
                )
        if updated:
            return True
        existing = await db.founding_offer_slots.find_one({"id": slot_id}, {"_id": 0})
        if existing and existing.get("status") == "REDEEMED" and payment["id"] in existing.get("promotion_applied_payment_ids", []):
            return True
        raise HTTPException(409, "Founding offer reservation expired or was replaced; captured payment requires refund review")


subscription_service = SubscriptionService()
