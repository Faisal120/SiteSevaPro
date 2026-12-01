"""Secure, one-time Razorpay checkout for administrator-configured AI credits."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from core import db, new_id, now_iso
from services.razorpay_service import razorpay_gateway
from repositories.audit_repository import audit_repository


LEASE_SECONDS = 300
CATALOG_ID = "design-credit-purchases"
SUGGESTED_PACKS = (
    ("DESIGN_50", "50 AI design credits", 50, 149, 10),
    ("DESIGN_100", "100 AI design credits", 100, 249, 20),
    ("DESIGN_250", "250 AI design credits", 250, 549, 30),
    ("DESIGN_500", "500 AI design credits", 500, 999, 40),
    ("DESIGN_1000", "1,000 AI design credits", 1000, 1799, 50),
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _safe_payment(row: dict) -> dict:
    fields = (
        "id", "pack_code", "credits", "amount", "amount_paise", "currency",
        "status", "created_at", "captured_at", "razorpay_order_id",
        "razorpay_payment_id", "payment_method", "refund_status", "refund_amount_paise",
        "refund_count", "receipt_number",
    )
    return {field: row[field] for field in fields if row.get(field) is not None}


class DesignCreditPaymentService:
    @staticmethod
    def _public_pack(pack: dict) -> dict:
        return {key: pack[key] for key in ("code", "name", "credits", "price_inr", "amount_paise", "currency", "active", "display_order") if key in pack}

    async def _settings(self) -> dict:
        return await db.design_credit_settings.find_one({"id": CATALOG_ID}, {"_id": 0}) or {
            "id": CATALOG_ID, "enabled": False,
        }

    async def catalog(self, *, include_inactive: bool = False) -> dict:
        settings = await self._settings()
        rows = settings.get("packs") if isinstance(settings.get("packs"), list) else None
        if rows is None:
            query = {} if include_inactive else {"active": True}
            rows = await db.design_credit_packs.find(query, {"_id": 0}).sort("display_order", 1).to_list(100)
        elif not include_inactive:
            rows = [row for row in rows if row.get("active")]
        rows = sorted(rows, key=lambda row: int(row.get("display_order") or 0))
        # Suggested values are visible only to Super Admin configuration UI.
        # They are never purchasable until saved and globally enabled.
        if include_inactive and not rows:
            rows = [{"code": code, "name": name, "credits": credits, "price_inr": price, "amount_paise": price * 100, "currency": "INR", "active": False, "display_order": order, "suggested": True} for code, name, credits, price, order in SUGGESTED_PACKS]
        return {
            "enabled": bool(settings.get("enabled")),
            "packs": [self._public_pack(row) for row in rows],
            "updated_at": settings.get("updated_at"),
        }

    async def packs(self) -> list[dict]:
        catalog = await self.catalog()
        return catalog["packs"] if catalog["enabled"] else []

    async def _active_pack(self, pack_code: str) -> dict | None:
        settings = await self._settings()
        if not settings.get("enabled"):
            raise HTTPException(503, "AI credit purchases are not enabled")
        target = str(pack_code or "").upper().strip()
        if isinstance(settings.get("packs"), list):
            return next((pack for pack in settings["packs"] if pack.get("code") == target and pack.get("active")), None)
        return await db.design_credit_packs.find_one({"code": target, "active": True}, {"_id": 0})

    async def update_catalog(self, *, enabled: bool | None, packs: list[dict] | None, actor_id: str) -> dict:
        # Validate every submitted pack before a single atomic settings write.
        # The live catalogue is held in this single document; interrupted
        # requests therefore expose either the old complete list or the new
        # complete list, never a partially-written collection.
        cleaned_packs: list[dict] | None = None
        if packs is not None:
            codes = set()
            cleaned_packs = []
            for raw in packs:
                if not isinstance(raw, dict):
                    raise HTTPException(422, "Each credit pack must be an object")
                code = str(raw.get("code") or "").upper().strip()
                name = str(raw.get("name") or "").strip()
                try:
                    credits = int(raw.get("credits"))
                    price_inr = int(raw.get("price_inr"))
                    display_order = int(raw.get("display_order", 0))
                except (TypeError, ValueError) as error:
                    raise HTTPException(422, "Credit pack credits, price and display order are invalid") from error
                if code in codes:
                    raise HTTPException(422, "Credit pack codes must be unique")
                codes.add(code)
                clean = {
                    "code": code, "name": name[:80],
                    "credits": credits, "price_inr": price_inr,
                    "amount_paise": price_inr * 100, "currency": "INR",
                    "active": bool(raw.get("active", True)), "display_order": display_order,
                    "updated_at": now_iso(), "updated_by": actor_id,
                }
                if not re.fullmatch(r"[A-Z0-9_]{3,40}", code) or not clean["name"] or clean["credits"] <= 0 or clean["price_inr"] <= 0 or clean["display_order"] < 0:
                    raise HTTPException(422, "Credit pack name, credits, price and display order are invalid")
                cleaned_packs.append(clean)
        settings_update = {"updated_at": now_iso(), "updated_by": actor_id}
        if enabled is not None:
            settings_update["enabled"] = enabled
        if cleaned_packs is not None:
            settings_update["packs"] = cleaned_packs
        if settings_update:
            await db.design_credit_settings.update_one(
                {"id": CATALOG_ID}, {"$set": settings_update, "$setOnInsert": {"id": CATALOG_ID}}, upsert=True,
            )
        await audit_repository.log("DESIGN_CREDIT_CATALOG_UPDATED", "AI credit purchase catalogue updated", actor_id=actor_id, outcome="SUCCESS")
        return await self.catalog(include_inactive=True)

    async def create_order(self, pack_code: str, user: dict) -> dict:
        razorpay_gateway.require_checkout_enabled(user)
        pack = await self._active_pack(pack_code)
        if not pack:
            raise HTTPException(404, "Selected AI credit pack is not available")
        payment = {
            "id": new_id(), "provider": "RAZORPAY", "kind": "AI_CREDIT_PURCHASE",
            "company_id": user["company_id"], "user_id": user["id"],
            "pack_code": pack["code"], "credits": pack["credits"],
            "amount": pack["price_inr"], "amount_paise": pack["amount_paise"],
            "currency": "INR", "razorpay_mode": razorpay_gateway.mode(), "status": "CREATED",
            "receipt_number": f"SSP-CR-{new_id().replace('-', '')[:14].upper()}", "created_at": now_iso(),
            "pack_snapshot": self._public_pack(pack),
        }
        await db.design_credit_payments.insert_one(dict(payment))
        try:
            provider_order = await razorpay_gateway.create_order({
                "amount": payment["amount_paise"], "currency": "INR", "receipt": payment["receipt_number"], "payment_capture": 1,
                "notes": {"site_seva_credit_payment_id": payment["id"], "company_id": user["company_id"], "pack": pack["code"], "mode": payment["razorpay_mode"]},
            })
        except HTTPException:
            await db.design_credit_payments.update_one({"id": payment["id"]}, {"$set": {"status": "FAILED", "failure_reason": "ORDER_CREATION_FAILED", "failed_at": now_iso()}})
            raise
        order_id = str(provider_order.get("id") or "")
        if not order_id:
            await db.design_credit_payments.update_one({"id": payment["id"]}, {"$set": {"status": "FAILED", "failure_reason": "INVALID_PROVIDER_ORDER", "failed_at": now_iso()}})
            raise HTTPException(502, "Payment provider returned an invalid order")
        await db.design_credit_payments.update_one({"id": payment["id"]}, {"$set": {"status": "PENDING", "razorpay_order_id": order_id, "provider_order_created_at": now_iso()}})
        return {"payment_id": payment["id"], "order_id": order_id, "amount": payment["amount_paise"], "currency": "INR", "key_id": razorpay_gateway.public_key_id(), "pack": {key: pack[key] for key in ("code", "name", "credits", "price_inr")}}

    async def _validate_provider(self, payment: dict, provider: dict, order_id: str) -> None:
        if payment.get("razorpay_mode") != razorpay_gateway.mode():
            raise HTTPException(409, "Payment environment does not match the current gateway mode")
        if str(provider.get("order_id") or "") != order_id:
            raise HTTPException(400, "Payment does not belong to this order")
        if int(provider.get("amount") or 0) != int(payment["amount_paise"]):
            raise HTTPException(400, "Payment amount verification failed")
        if str(provider.get("currency") or "").upper() != "INR":
            raise HTTPException(400, "Payment currency verification failed")
        if str(provider.get("status") or "").lower() != "captured":
            raise HTTPException(409, "Payment is awaiting capture")

    async def verify(self, order_id: str, provider_payment_id: str, signature: str, user: dict) -> dict:
        razorpay_gateway.mode()  # recovery remains available when checkout is off
        payment = await db.design_credit_payments.find_one({"razorpay_order_id": order_id, "company_id": user["company_id"]}, {"_id": 0})
        if not payment:
            raise HTTPException(404, "Credit payment order not found")
        if payment.get("user_id") != user["id"]:
            raise HTTPException(403, "Payment order does not belong to this account")
        if payment.get("status") in {"CAPTURED", "REFUND_REVIEW_REQUIRED"}:
            return {"status": payment["status"], "payment": _safe_payment(payment), "idempotent": True}
        razorpay_gateway.verify_payment_signature(order_id, provider_payment_id, signature)
        provider = await razorpay_gateway.fetch_payment(provider_payment_id)
        await self._validate_provider(payment, provider, order_id)
        return await self._record_and_fulfil(payment, provider, "BROWSER")

    async def _record_and_fulfil(self, payment: dict, provider: dict, source: str) -> dict:
        provider_id = str(provider.get("id") or "")
        if not provider_id:
            raise HTTPException(502, "Payment provider returned an invalid payment")
        current = await db.design_credit_payments.find_one({"id": payment["id"]}, {"_id": 0})
        if not current:
            raise HTTPException(404, "Credit payment order not found")
        if current.get("status") in {"CAPTURED", "REFUND_REVIEW_REQUIRED"}:
            return {"status": current["status"], "payment": _safe_payment(current), "idempotent": True}
        existing = current.get("razorpay_payment_id")
        if existing and existing != provider_id:
            raise HTTPException(409, "A different payment is already being processed for this order")
        try:
            claimed = await db.design_credit_payments.find_one_and_update(
                {"id": current["id"], "status": {"$in": ["CREATED", "PENDING", "AUTHORIZED", "FAILED", "FULFILLMENT_FAILED", "FULFILLING"]}, "$or": [{"razorpay_payment_id": {"$exists": False}}, {"razorpay_payment_id": provider_id}]},
                {"$set": {"razorpay_payment_id": provider_id, "payment_method": provider.get("method"), "status": "FULFILLING", "verified_at": now_iso(), "verification_source": source}},
                return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError as error:
            raise HTTPException(409, "Payment is already associated with another order") from error
        if not claimed:
            latest = await db.design_credit_payments.find_one({"id": current["id"]}, {"_id": 0}) or current
            return {"status": latest.get("status", "PENDING"), "payment": _safe_payment(latest), "idempotent": True}
        return await self._fulfil(claimed)

    async def _fulfil(self, payment: dict) -> dict:
        lease_id = new_id()
        claimed = await db.design_credit_payments.find_one_and_update(
            {"id": payment["id"], "status": "FULFILLING", "$or": [{"fulfilment_lease_expires_at": {"$exists": False}}, {"fulfilment_lease_expires_at": {"$lte": _now()}}]},
            {"$set": {"fulfilment_lease_id": lease_id, "fulfilment_lease_expires_at": _now() + timedelta(seconds=LEASE_SECONDS)}},
            return_document=ReturnDocument.AFTER,
        )
        if not claimed:
            latest = await db.design_credit_payments.find_one({"id": payment["id"]}, {"_id": 0}) or payment
            return {"status": latest.get("status", "FULFILLING"), "payment": _safe_payment(latest), "idempotent": True}
        try:
            # The marker is atomically coupled with the wallet increment. A
            # retry after a crash sees the marker and cannot issue credits twice.
            updated = await db.design_wallets.update_one(
                {"company_id": claimed["company_id"], "credit_purchase_payment_ids": {"$ne": claimed["id"]}},
                {"$inc": {"credits": claimed["credits"], "purchased_credits": claimed["credits"]}, "$addToSet": {"credit_purchase_payment_ids": claimed["id"]}, "$set": {"updated_at": now_iso()}},
            )
            if updated.matched_count != 1:
                existing = await db.design_wallets.find_one({"company_id": claimed["company_id"], "credit_purchase_payment_ids": claimed["id"]}, {"_id": 1})
                if not existing:
                    try:
                        await db.design_wallets.insert_one({"company_id": claimed["company_id"], "credits": claimed["credits"], "purchased_credits": claimed["credits"], "credit_purchase_payment_ids": [claimed["id"]], "created_at": now_iso(), "updated_at": now_iso()})
                    except DuplicateKeyError:
                        # A concurrent initializer won. Retry the same marker
                        # guarded increment once; it is still idempotent.
                        await db.design_wallets.update_one(
                            {"company_id": claimed["company_id"], "credit_purchase_payment_ids": {"$ne": claimed["id"]}},
                            {"$inc": {"credits": claimed["credits"], "purchased_credits": claimed["credits"]}, "$addToSet": {"credit_purchase_payment_ids": claimed["id"]}, "$set": {"updated_at": now_iso()}},
                        )
            await db.design_transactions.update_one(
                {"credit_purchase_payment_id": claimed["id"]},
                {"$setOnInsert": {"id": new_id(), "company_id": claimed["company_id"], "credits": claimed["credits"], "type": "PURCHASE", "description": f"AI credit pack · {claimed['pack_code']}", "credit_purchase_payment_id": claimed["id"], "created_at": now_iso()}},
                upsert=True,
            )
            final = await db.design_credit_payments.find_one_and_update(
                {"id": claimed["id"], "fulfilment_lease_id": lease_id, "status": "FULFILLING"},
                {"$set": {"status": "CAPTURED", "captured_at": now_iso()}, "$unset": {"fulfilment_lease_id": "", "fulfilment_lease_expires_at": ""}},
                return_document=ReturnDocument.AFTER,
            )
            final = final or await db.design_credit_payments.find_one({"id": claimed["id"]}, {"_id": 0}) or claimed
            # A refund may have arrived before/during credit fulfilment. It is
            # recorded durably and moved to review only after the captured
            # payment exists; credits are never silently reversed here.
            final = await self._apply_pending_refunds(final)
            return {"status": final.get("status", "FULFILLING"), "payment": _safe_payment(final), "idempotent": False}
        except Exception:
            await db.design_credit_payments.update_one(
                {"id": claimed["id"], "fulfilment_lease_id": lease_id, "status": "FULFILLING"},
                {"$set": {"status": "FULFILLMENT_FAILED", "fulfilment_failed_at": now_iso()}, "$unset": {"fulfilment_lease_id": "", "fulfilment_lease_expires_at": ""}},
            )
            raise

    async def history(self, user: dict) -> list[dict]:
        rows = await db.design_credit_payments.find({"company_id": user["company_id"]}, {"_id": 0, "provider_signature": 0, "provider_payload": 0}).sort("created_at", -1).limit(100).to_list(100)
        return [_safe_payment(row) for row in rows]

    async def receipt(self, payment_id: str, user: dict) -> dict:
        payment = await db.design_credit_payments.find_one(
            {"id": payment_id, "company_id": user["company_id"]}, {"_id": 0, "provider_signature": 0, "provider_payload": 0},
        )
        if not payment or payment.get("status") not in {"CAPTURED", "REFUND_REVIEW_REQUIRED", "REFUNDED"}:
            raise HTTPException(404, "Credit purchase receipt is not available")
        return _safe_payment(payment)

    async def manual_adjustment(self, company_id: str, credits: int, reason: str, actor_id: str, idempotency_key: str) -> dict:
        if not credits:
            raise HTTPException(422, "Credit adjustment cannot be zero")
        try:
            await db.design_credit_adjustments.insert_one({
                "adjustment_id": new_id(), "idempotency_key": idempotency_key,
                "company_id": company_id, "credits": credits, "reason": reason,
                "actor_id": actor_id, "status": "PENDING", "created_at": now_iso(),
            })
        except DuplicateKeyError:
            existing = await db.design_credit_adjustments.find_one({"idempotency_key": idempotency_key}, {"_id": 0})
            if (
                not existing
                or existing.get("company_id") != company_id
                or existing.get("actor_id") != actor_id
                or existing.get("credits") != credits
                or existing.get("reason") != reason
            ):
                raise HTTPException(409, "Adjustment idempotency key is already in use")
            if existing.get("status") == "APPLIED":
                wallet = await db.design_wallets.find_one({"company_id": company_id}, {"_id": 0})
                return wallet or {"company_id": company_id, "credits": 0}
        adjustment = await db.design_credit_adjustments.find_one({"idempotency_key": idempotency_key}, {"_id": 0})
        if not adjustment:
            raise HTTPException(503, "Credit adjustment could not be recorded")
        adjustment_id = adjustment["adjustment_id"]
        wallet = await db.design_wallets.find_one_and_update(
            {"company_id": company_id, "manual_adjustment_ids": {"$ne": adjustment_id}, **({"credits": {"$gte": abs(credits)}, "manual_credits": {"$gte": abs(credits)}} if credits < 0 else {})},
            {"$inc": {"credits": credits, "manual_credits": credits}, "$addToSet": {"manual_adjustment_ids": adjustment_id}, "$set": {"updated_at": now_iso()}},
            return_document=ReturnDocument.AFTER,
        )
        if not wallet:
            already_applied = await db.design_wallets.find_one(
                {"company_id": company_id, "manual_adjustment_ids": adjustment_id}, {"_id": 0},
            )
            if already_applied:
                wallet = already_applied
            elif credits < 0:
                raise HTTPException(409, "Wallet does not have enough credits for this adjustment")
        if not wallet:
            try:
                await db.design_wallets.insert_one({"company_id": company_id, "credits": credits, "manual_credits": credits, "manual_adjustment_ids": [adjustment_id], "created_at": now_iso(), "updated_at": now_iso()})
            except DuplicateKeyError:
                return await self.manual_adjustment(company_id, credits, reason, actor_id, idempotency_key)
            wallet = await db.design_wallets.find_one({"company_id": company_id}, {"_id": 0})
        await db.design_transactions.update_one(
            {"manual_adjustment_id": adjustment_id},
            {"$setOnInsert": {"id": new_id(), "company_id": company_id, "credits": credits, "type": "MANUAL_ADJUSTMENT", "source": "MANUAL", "reference": adjustment_id, "manual_adjustment_id": adjustment_id, "description": reason, "actor_id": actor_id, "created_at": now_iso()}},
            upsert=True,
        )
        await db.design_credit_adjustments.update_one({"adjustment_id": adjustment_id}, {"$set": {"status": "APPLIED", "applied_at": now_iso()}})
        # The adjustment record is the durable audit/idempotency evidence;
        # the central audit log is intentionally secondary and contains no
        # payment credentials or customer data.
        await audit_repository.log("DESIGN_CREDIT_MANUAL_ADJUSTMENT", "Manual design credit adjustment", actor_id=actor_id, company_id=company_id, account_id=adjustment_id, outcome="SUCCESS")
        return {key: value for key, value in wallet.items() if key != "_id"}

    async def status(self, payment_id: str, user: dict) -> dict:
        """Return a company-scoped status and recover a captured abandoned checkout."""
        payment = await db.design_credit_payments.find_one({"id": payment_id, "company_id": user["company_id"]}, {"_id": 0})
        if not payment:
            raise HTTPException(404, "Credit payment not found")
        if payment.get("user_id") != user["id"]:
            raise HTTPException(403, "Payment order does not belong to this account")
        if payment.get("status") in {"CREATED", "PENDING", "AUTHORIZED", "FAILED", "FULFILLMENT_FAILED", "FULFILLING"} and payment.get("razorpay_order_id"):
            # Browser completion is optional. Only a captured exact provider
            # payment can complete this durable, owner-scoped order.
            try:
                providers = await razorpay_gateway.fetch_order_payments(payment["razorpay_order_id"])
            except HTTPException:
                # Once a verified payment has entered FULFILLING, recovery of
                # a locally durable lease must not depend on a temporary
                # provider read succeeding.
                if payment.get("status") not in {"FULFILLING", "FULFILLMENT_FAILED"}:
                    raise
                providers = []
            for provider in reversed(providers):
                if str(provider.get("status") or "").lower() != "captured":
                    continue
                await self._validate_provider(payment, provider, payment["razorpay_order_id"])
                return await self._record_and_fulfil(payment, provider, "RECONCILIATION")
        # A crash after provider verification but before finalisation can
        # leave FULFILLING with an expired lease. Re-entering _fulfil resumes
        # the wallet-marker/transaction/final-status sequence safely.
        if payment.get("status") == "FULFILLING":
            return await self._fulfil(payment)
        if payment.get("status") == "FULFILLMENT_FAILED" and payment.get("razorpay_payment_id"):
            # This state is written only by _fulfil after an already-verified
            # provider capture. Resume its durable wallet-marker sequence;
            # never use this path for a CREATED/PENDING order.
            resumed = await db.design_credit_payments.find_one_and_update(
                {"id": payment["id"], "status": "FULFILLMENT_FAILED", "razorpay_payment_id": payment["razorpay_payment_id"]},
                {"$set": {"status": "FULFILLING", "fulfilment_recovery_at": now_iso()}},
                return_document=ReturnDocument.AFTER,
            )
            if resumed:
                return await self._fulfil(resumed)
        if payment.get("status") in {"CAPTURED", "REFUND_REVIEW_REQUIRED"}:
            payment = await self._apply_pending_refunds(payment)
        return {"status": payment.get("status"), "payment": _safe_payment(payment)}

    async def _record_refund(self, refund: dict, mode: str) -> None:
        refund_id = str(refund.get("id") or "")
        provider_payment_id = str(refund.get("payment_id") or "")
        if not refund_id or not provider_payment_id:
            raise HTTPException(400, "Invalid refund payload")
        amount = int(refund.get("amount") or 0)
        if amount <= 0 or str(refund.get("currency") or "").upper() != "INR":
            raise HTTPException(400, "Invalid refund payload")
        try:
            await db.design_credit_refunds.insert_one({
                "razorpay_refund_id": refund_id, "razorpay_payment_id": provider_payment_id,
                "amount_paise": amount, "currency": "INR", "razorpay_mode": mode,
                "status": "RECEIVED", "created_at": now_iso(),
            })
        except DuplicateKeyError:
            return
        payment = await db.design_credit_payments.find_one(
            {"razorpay_payment_id": provider_payment_id, "razorpay_mode": mode}, {"_id": 0},
        )
        if payment:
            await self._apply_pending_refunds(payment)

    async def _apply_pending_refunds(self, payment: dict) -> dict:
        if not payment.get("razorpay_payment_id") or payment.get("status") not in {"CAPTURED", "REFUND_REVIEW_REQUIRED"}:
            return payment
        refunds = await db.design_credit_refunds.find({
            "razorpay_payment_id": payment["razorpay_payment_id"], "razorpay_mode": payment.get("razorpay_mode"),
            "$or": [{"status": "RECEIVED"}, {"status": "PROCESSING", "processing_lease_expires_at": {"$lte": _now()}}],
        }, {"_id": 0}).to_list(100)
        current = payment
        for refund in refunds:
            refund_id = refund["razorpay_refund_id"]
            lease_id = new_id()
            claimed = await db.design_credit_refunds.find_one_and_update(
                {"razorpay_refund_id": refund_id, "$or": [{"status": "RECEIVED"}, {"status": "PROCESSING", "processing_lease_expires_at": {"$lte": _now()}}]},
                {"$set": {"status": "PROCESSING", "processing_lease_id": lease_id, "processing_lease_expires_at": _now() + timedelta(seconds=LEASE_SECONDS)}},
                return_document=ReturnDocument.AFTER,
            )
            if not claimed:
                continue
            amount = int(claimed["amount_paise"])
            # The payment document carries the applied-refund marker.  The
            # guarded $inc is the durable commit: a retry after a crash sees
            # the marker and only completes the refund audit row.
            updated = await db.design_credit_payments.find_one_and_update(
                {
                    "id": payment["id"], "razorpay_payment_id": payment["razorpay_payment_id"],
                    "refund_ids": {"$ne": refund_id},
                    "$or": [{"refund_amount_paise": {"$exists": False}}, {"refund_amount_paise": {"$lte": int(payment["amount_paise"]) - amount}}],
                },
                {"$set": {"status": "REFUND_REVIEW_REQUIRED", "refund_status": "REPORTED", "refund_review_at": now_iso()}, "$inc": {"refund_amount_paise": amount, "refund_count": 1}, "$addToSet": {"refund_ids": refund_id}},
                return_document=ReturnDocument.AFTER,
            )
            if updated:
                current = updated
                await db.design_credit_refunds.update_one(
                    {"razorpay_refund_id": refund_id, "processing_lease_id": lease_id},
                    {"$set": {"status": "REVIEW_REQUIRED", "reviewed_at": now_iso(), "payment_id": payment["id"]}, "$unset": {"processing_lease_id": "", "processing_lease_expires_at": ""}},
                )
                continue
            latest = await db.design_credit_payments.find_one({"id": payment["id"]}, {"_id": 0}) or payment
            if refund_id in (latest.get("refund_ids") or []):
                current = latest
                await db.design_credit_refunds.update_one(
                    {"razorpay_refund_id": refund_id, "processing_lease_id": lease_id},
                    {"$set": {"status": "REVIEW_REQUIRED", "reviewed_at": now_iso(), "payment_id": payment["id"]}, "$unset": {"processing_lease_id": "", "processing_lease_expires_at": ""}},
                )
            else:
                # Do not overstate a provider refund or revoke credits. Keep
                # the signed event for an administrator to reconcile.
                await db.design_credit_refunds.update_one(
                    {"razorpay_refund_id": refund_id, "processing_lease_id": lease_id},
                    {"$set": {"status": "REVIEW_REQUIRED", "review_reason": "REFUND_AMOUNT_EXCEEDS_CAPTURE", "payment_id": payment["id"], "reviewed_at": now_iso()}, "$unset": {"processing_lease_id": "", "processing_lease_expires_at": ""}},
                )
        return {key: value for key, value in current.items() if key != "_id"}

    async def _claim_webhook(self, event_id: str) -> tuple[dict | None, str]:
        lease_id, now = new_id(), _now()
        try:
            await db.design_credit_webhook_events.insert_one({"event_id": event_id, "status": "RECEIVED", "created_at": now, "expires_at": now + timedelta(days=180), "attempts": 0})
        except DuplicateKeyError:
            pass
        existing = await db.design_credit_webhook_events.find_one({"event_id": event_id}, {"_id": 0})
        if existing and existing.get("status") == "PROCESSED":
            return None, "PROCESSED"
        claimed = await db.design_credit_webhook_events.find_one_and_update(
            {"event_id": event_id, "$or": [{"status": {"$in": ["RECEIVED", "FAILED"]}}, {"status": "PROCESSING", "processing_lease_expires_at": {"$lte": now}}]},
            {"$set": {"status": "PROCESSING", "processing_lease_id": lease_id, "processing_lease_expires_at": now + timedelta(seconds=LEASE_SECONDS)}, "$inc": {"attempts": 1}},
            return_document=ReturnDocument.AFTER,
        )
        return claimed, lease_id

    async def _finish_webhook(self, event_id: str, lease_id: str, status: str) -> None:
        await db.design_credit_webhook_events.update_one(
            {"event_id": event_id, "processing_lease_id": lease_id},
            {"$set": {"status": status, "processed_at": _now() if status == "PROCESSED" else None}, "$unset": {"processing_lease_id": "", "processing_lease_expires_at": ""}},
        )

    async def matches_webhook(self, event_type: str, payload: dict) -> bool:
        entities = payload.get("payload") or {}
        payment = (entities.get("payment") or {}).get("entity") or {}
        refund = (entities.get("refund") or {}).get("entity") or {}
        mode = razorpay_gateway.mode()
        if event_type == "refund.processed":
            provider_id = str(refund.get("payment_id") or "")
            if await db.design_credit_payments.find_one({"razorpay_payment_id": provider_id, "razorpay_mode": mode}, {"_id": 1}):
                return True
            # Refunds can precede our capture callback. Resolve the signed
            # provider payment to its order before routing the event.
            if provider_id:
                try:
                    provider = await razorpay_gateway.fetch_payment(provider_id)
                except HTTPException:
                    return False
                return bool(await db.design_credit_payments.find_one({"razorpay_order_id": str(provider.get("order_id") or ""), "razorpay_mode": mode}, {"_id": 1}))
            return False
        return bool(await db.design_credit_payments.find_one({"razorpay_order_id": str(payment.get("order_id") or ""), "razorpay_mode": mode}, {"_id": 1}))

    async def handle_webhook(self, event_type: str, event_id: str, payload: dict) -> dict:
        mode = razorpay_gateway.mode()
        event, lease = await self._claim_webhook(event_id)
        if event is None:
            if lease == "PROCESSED":
                return {"ok": True, "duplicate": True}
            raise HTTPException(503, "Webhook event is already being processed")
        try:
            entities = payload.get("payload") or {}
            entity = (entities.get("payment") or {}).get("entity") or {}
            order_id, provider_id = str(entity.get("order_id") or ""), str(entity.get("id") or "")
            payment = await db.design_credit_payments.find_one({"razorpay_order_id": order_id, "razorpay_mode": mode}, {"_id": 0}) if order_id else None
            result = None
            if event_type == "payment.failed" and payment:
                await db.design_credit_payments.update_one({"id": payment["id"], "status": {"$in": ["CREATED", "PENDING", "AUTHORIZED", "FAILED"]}}, {"$set": {"status": "FAILED", "failed_at": now_iso(), "failure_reason": "PROVIDER_FAILED"}})
            elif event_type in {"payment.authorized", "payment.captured", "order.paid"} and payment and provider_id:
                provider = await razorpay_gateway.fetch_payment(provider_id)
                if str(provider.get("status") or "").lower() == "captured":
                    await self._validate_provider(payment, provider, order_id)
                    result = await self._record_and_fulfil(payment, provider, "WEBHOOK")
                else:
                    await db.design_credit_payments.update_one({"id": payment["id"], "status": {"$in": ["CREATED", "PENDING", "AUTHORIZED"]}}, {"$set": {"status": "AUTHORIZED", "razorpay_payment_id": provider_id, "authorized_at": now_iso()}})
            elif event_type == "refund.processed":
                refund = (entities.get("refund") or {}).get("entity") or {}
                await self._record_refund(refund, mode)
            await self._finish_webhook(event_id, lease, "PROCESSED")
            return {"ok": True, "duplicate": False, "payment_status": (result or {}).get("status")}
        except Exception:
            await self._finish_webhook(event_id, lease, "FAILED")
            raise


design_credit_payment_service = DesignCreditPaymentService()
