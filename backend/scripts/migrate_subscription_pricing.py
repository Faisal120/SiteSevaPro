#!/usr/bin/env python3
"""Add subscription-pricing metadata without rewriting customer agreements.

This migration is deliberately additive and dry-run by default. It does not
reprice historical payments/invoices, rewrite legacy ``PRO`` plan identifiers,
or alter a paid subscription's expiry. It only supplies safe metadata needed
by the 2026 pricing catalogue and promotion durability code.
"""
from __future__ import annotations

import argparse
import asyncio
import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from motor.motor_asyncio import AsyncIOMotorClient
from pymongo.errors import DuplicateKeyError


CATALOG_VERSION = "2026-11-pricing"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _ensure_indexes(database, report: dict, *, apply: bool) -> None:
    """Create only additive indexes; report duplicate company claims safely."""
    duplicate_claims = await database.founding_offer_company_claims.aggregate([
        {"$group": {"_id": "$company_id", "count": {"$sum": 1}}},
        {"$match": {"_id": {"$ne": None}, "count": {"$gt": 1}}},
        {"$limit": 20},
    ]).to_list(length=20)
    report["duplicate_company_claims"] = len(duplicate_claims)
    duplicate_trial_claims = await database.premium_trial_claims.aggregate([
        {"$group": {"_id": "$company_id", "count": {"$sum": 1}}},
        {"$match": {"_id": {"$ne": None}, "count": {"$gt": 1}}},
        {"$limit": 20},
    ]).to_list(length=20)
    report["duplicate_premium_trial_claims"] = len(duplicate_trial_claims)
    if duplicate_claims:
        report["index_blockers"].append(
            "founding_offer_company_claims has duplicate company_id documents; review them before creating its unique index"
        )
    if duplicate_trial_claims:
        report["index_blockers"].append(
            "premium_trial_claims has duplicate company_id documents; review them before creating its unique index"
        )
    if duplicate_claims or duplicate_trial_claims:
        return
    report["indexes_to_create"] = [
        "founding_offer_company_claims.company_id (unique)",
        "founding_offer_company_claims.status + expires_at",
        "premium_trial_credit_grants.trial_marker (unique)",
        "premium_trial_credit_grants.status + lease_expires_at (non-TTL)",
        "premium_trial_claims.company_id (unique)",
        "premium_trial_claims.status + lease_expires_at",
        "design_transactions.premium_trial_marker (unique sparse)",
    ]
    if not apply:
        return
    await database.founding_offer_company_claims.create_index("company_id", unique=True)
    await database.founding_offer_company_claims.create_index([("status", 1), ("expires_at", 1)])
    await database.premium_trial_credit_grants.create_index("trial_marker", unique=True)
    # A former TTL index named lease_expires_at_1 can delete a PROCESSING
    # grant record before its wallet marker is reconciled. Remove only that
    # exact TTL index, then retain a non-expiring recovery lookup index.
    async for index in database.premium_trial_credit_grants.list_indexes():
        if index.get("key") == {"lease_expires_at": 1} and "expireAfterSeconds" in index:
            await database.premium_trial_credit_grants.drop_index(index["name"])
    await database.premium_trial_credit_grants.create_index([("status", 1), ("lease_expires_at", 1)])
    await database.premium_trial_claims.create_index("company_id", unique=True)
    await database.premium_trial_claims.create_index([("status", 1), ("lease_expires_at", 1)])
    await database.design_transactions.create_index("premium_trial_marker", unique=True, sparse=True)
    report["indexes_created"] = len(report["indexes_to_create"])


async def run(*, apply: bool, confirmed_database: str | None) -> dict:
    load_dotenv()
    uri = os.getenv("MONGO_URL") or os.getenv("MONGODB_URI")
    database_name = os.getenv("DB_NAME")
    if not uri or not database_name:
        raise SystemExit("MONGO_URL (or MONGODB_URI) and DB_NAME are required")
    if apply and confirmed_database != database_name:
        raise SystemExit("Refusing to apply: pass --confirm-db with the exact configured DB_NAME")

    client = AsyncIOMotorClient(uri)
    database = client[database_name]
    report = {
        "mode": "apply" if apply else "dry_run",
        "database": database_name,
        "subscriptions_catalogued": 0,
        "empty_catalog_versions": 0,
        "legacy_pro_records_preserved": 0,
        "duplicate_premium_trial_claims": 0,
        "trial_records_reviewed": 0,
        "trial_records_with_malformed_expiry": 0,
        "founding_slots_updated": 0,
        "ambiguous_founding_slots": 0,
        "index_blockers": [],
        "indexes_to_create": [],
        "indexes_created": 0,
    }
    try:
        await client.admin.command("ping")
        # Complete every preflight before any document or index mutation. The
        # report is deliberately useful in dry-run mode and blocks apply mode
        # if historic data needs human review.
        await _ensure_indexes(database, report, apply=False)
        async for subscription in database.subscriptions.find({}, {"_id": 1, "plan": 1, "catalog_version": 1, "trial": 1, "trial_type": 1, "trial_expiry": 1}):
            if str(subscription.get("plan", "")).upper() == "PRO":
                report["legacy_pro_records_preserved"] += 1
            if subscription.get("trial") is True or subscription.get("trial_type") == "PREMIUM":
                report["trial_records_reviewed"] += 1
                expiry = subscription.get("trial_expiry")
                try:
                    if not expiry:
                        raise ValueError("missing")
                    datetime.fromisoformat(str(expiry).replace("Z", "+00:00"))
                except (TypeError, ValueError):
                    report["trial_records_with_malformed_expiry"] += 1
            catalog_version = subscription.get("catalog_version")
            if isinstance(catalog_version, str) and catalog_version.strip():
                continue
            if catalog_version is not None:
                report["empty_catalog_versions"] += 1
            report["subscriptions_catalogued"] += 1

        # Legacy development/review slots may lack durable three-period terms.
        # Approved terms only fill missing fields; existing commitments win.
        async for slot in database.founding_offer_slots.find({"status": "REDEEMED"}):
            set_fields = {}
            if not isinstance(slot.get("price_inr"), int):
                set_fields["price_inr"] = 999
            if not isinstance(slot.get("regular_price_inr"), int):
                set_fields["regular_price_inr"] = 1499
            if not isinstance(slot.get("billing_periods"), int) or slot.get("billing_periods", 0) < 1:
                set_fields["billing_periods"] = 3
            if not isinstance(slot.get("promotion_periods_redeemed"), int) or slot.get("promotion_periods_redeemed", 0) < 1:
                set_fields["promotion_periods_redeemed"] = 1
            if not isinstance(slot.get("promotion_applied_payment_ids"), list):
                payment_id = slot.get("payment_id")
                if payment_id:
                    set_fields["promotion_applied_payment_ids"] = [payment_id]
                else:
                    report["ambiguous_founding_slots"] += 1
                    continue
            if not set_fields:
                continue
            report["founding_slots_updated"] += 1
        if report["trial_records_with_malformed_expiry"]:
            report["index_blockers"].append(
                "subscriptions contains Premium trial records with malformed or missing trial_expiry; review before applying"
            )
        if report["ambiguous_founding_slots"]:
            report["index_blockers"].append(
                "redeemed founding-offer slots without a durable payment marker require review before applying"
            )
        if apply and report["index_blockers"]:
            raise SystemExit("Refusing to apply while migration preflight reports blockers; run dry-run and resolve them first")
        if apply:
            await database.subscriptions.update_many(
                {"$or": [
                    {"catalog_version": {"$exists": False}},
                    {"catalog_version": None},
                    {"catalog_version": ""},
                ]},
                {"$set": {"catalog_version": CATALOG_VERSION}},
            )
            async for slot in database.founding_offer_slots.find({"status": "REDEEMED"}):
                set_fields = {}
                if not isinstance(slot.get("price_inr"), int): set_fields["price_inr"] = 999
                if not isinstance(slot.get("regular_price_inr"), int): set_fields["regular_price_inr"] = 1499
                if not isinstance(slot.get("billing_periods"), int) or slot.get("billing_periods", 0) < 1: set_fields["billing_periods"] = 3
                if not isinstance(slot.get("promotion_periods_redeemed"), int) or slot.get("promotion_periods_redeemed", 0) < 1: set_fields["promotion_periods_redeemed"] = 1
                if not isinstance(slot.get("promotion_applied_payment_ids"), list):
                    set_fields["promotion_applied_payment_ids"] = [slot["payment_id"]]
                if set_fields:
                    set_fields["migration_terms_snapshot_at"] = _now()
                    await database.founding_offer_slots.update_one({"_id": slot["_id"]}, {"$set": set_fields})
            await _ensure_indexes(database, report, apply=True)
    except DuplicateKeyError as error:
        raise SystemExit("Refusing to create a required unique index because existing records conflict; resolve the reported duplicates first") from error
    finally:
        client.close()
    print(report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="perform additive updates (default is dry-run)")
    parser.add_argument("--confirm-db", help="required with --apply; must exactly equal DB_NAME")
    arguments = parser.parse_args()
    asyncio.run(run(apply=arguments.apply, confirmed_database=arguments.confirm_db))
