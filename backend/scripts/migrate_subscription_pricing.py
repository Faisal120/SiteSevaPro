#!/usr/bin/env python3
"""Safely add pricing metadata without rewriting customer agreements.

Dry-run is the default. Apply mode uses the same candidate selection after a
complete read-only preflight. Ambiguous historical promotion data is a blocker:
this script never invents a price, payment marker, expiry, or offer period.
"""
from __future__ import annotations

import argparse
import asyncio
import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from motor.motor_asyncio import AsyncIOMotorClient


CATALOG_VERSION = "2026-11-pricing"
CATALOG_CANDIDATE_QUERY = {
    "$or": [
        {"catalog_version": {"$exists": False}},
        {"catalog_version": None},
        {"catalog_version": {"$type": "string", "$regex": r"^\s*$"}},
    ]
}
UNIQUE_INDEXES = (
    ("founding_offer_company_claims", "company_id", False),
    ("premium_trial_claims", "company_id", False),
    ("premium_trial_credit_grants", "trial_marker", False),
    ("design_transactions", "premium_trial_marker", True),
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _positive_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


async def _index_preflight(database, report: dict) -> None:
    """Validate required unique data and index options before any write."""
    for collection_name, field, sparse in UNIQUE_INDEXES:
        collection = database[collection_name]
        invalid = await collection.count_documents({"$or": [{field: {"$exists": False}}, {field: None}]})
        duplicates = await collection.aggregate([
            {"$match": {field: {"$exists": True, "$ne": None}}},
            {"$group": {"_id": f"${field}", "count": {"$sum": 1}}},
            {"$match": {"count": {"$gt": 1}}}, {"$limit": 20},
        ]).to_list(20)
        report["index_preflight"][f"{collection_name}.{field}"] = {
            "missing_or_null": invalid, "duplicate_values": len(duplicates), "sparse": sparse,
        }
        if invalid and not sparse:
            report["blockers"].append(f"{collection_name}.{field} has missing or null values")
        if invalid and sparse and await collection.count_documents({field: {"$type": "null"}}):
            report["blockers"].append(f"{collection_name}.{field} has explicit null values")
        if duplicates:
            report["blockers"].append(f"{collection_name}.{field} has duplicate values")
        indexes = await collection.index_information()
        desired_key = [(field, 1)]
        for name, spec in indexes.items():
            if spec.get("key") == desired_key and (bool(spec.get("unique")) is not True or bool(spec.get("sparse")) != sparse):
                report["blockers"].append(f"{collection_name}.{name} has incompatible options for required unique {field} index")


async def _promotion_preflight(database, report: dict) -> None:
    async for slot in database.founding_offer_slots.find({"status": "REDEEMED"}):
        fields = ("price_inr", "regular_price_inr", "billing_periods", "promotion_periods_redeemed")
        if not all(_positive_int(slot.get(field)) for field in fields):
            report["malformed_founding_slots"] += 1
            continue
        if slot["promotion_periods_redeemed"] > slot["billing_periods"]:
            report["malformed_founding_slots"] += 1
            continue
        markers = slot.get("promotion_applied_payment_ids")
        if not isinstance(markers, list) or not markers or any(not isinstance(item, str) or not item.strip() for item in markers):
            report["malformed_founding_slots"] += 1
            continue
        matched = await database.subscription_payments.count_documents({"id": {"$in": markers}})
        if matched != len(set(markers)):
            report["malformed_founding_slots"] += 1
    if report["malformed_founding_slots"]:
        report["blockers"].append("redeemed founding-offer slots have malformed or unverifiable promotion metadata")


async def _preflight(database, report: dict) -> None:
    await _index_preflight(database, report)
    async for subscription in database.subscriptions.find({}, {"plan": 1, "catalog_version": 1, "trial": 1, "trial_type": 1, "trial_expiry": 1}):
        if str(subscription.get("plan", "")).upper() == "PRO":
            report["legacy_pro_records_preserved"] += 1
        version = subscription.get("catalog_version")
        if version is not None and not isinstance(version, str):
            report["unexpected_catalog_version_types"] += 1
        elif isinstance(version, str) and not version.strip():
            report["empty_catalog_versions"] += 1
        if subscription.get("trial") is True or subscription.get("trial_type") == "PREMIUM":
            report["trial_records_reviewed"] += 1
            try:
                expiry = subscription.get("trial_expiry")
                if not isinstance(expiry, str) or not expiry.strip():
                    raise ValueError("missing")
                datetime.fromisoformat(expiry.replace("Z", "+00:00"))
            except (TypeError, ValueError):
                report["trial_records_with_malformed_expiry"] += 1
    report["catalog_versions_matched"] = await database.subscriptions.count_documents(CATALOG_CANDIDATE_QUERY)
    if report["unexpected_catalog_version_types"]:
        report["blockers"].append("subscriptions contains non-string catalog_version values")
    if report["trial_records_with_malformed_expiry"]:
        report["blockers"].append("subscriptions contains Premium trial records with malformed or missing trial_expiry")
    await _promotion_preflight(database, report)


async def _create_indexes(database) -> int:
    async def ensure(collection_name: str, key, **options) -> bool:
        collection = database[collection_name]
        wanted_key = list(key) if isinstance(key, list) else [(key, 1)]
        for spec in (await collection.index_information()).values():
            if list(spec.get("key", ())) != wanted_key:
                continue
            if all(
                (bool(spec.get(name)) == value) if isinstance(value, bool) else spec.get(name) == value
                for name, value in options.items()
            ):
                return False
        await collection.create_index(key, **options)
        return True

    created = 0
    created += await ensure("founding_offer_company_claims", "company_id", unique=True)
    created += await ensure("premium_trial_claims", "company_id", unique=True)
    created += await ensure("premium_trial_credit_grants", "trial_marker", unique=True)
    # Grant records are durable idempotency evidence. Remove only the legacy
    # one-field TTL lease index and retain a non-expiring recovery lookup.
    async for index in database.premium_trial_credit_grants.list_indexes():
        if dict(index.get("key", {})) == {"lease_expires_at": 1} and "expireAfterSeconds" in index:
            await database.premium_trial_credit_grants.drop_index(index["name"])
    created += await ensure("premium_trial_credit_grants", [("status", 1), ("lease_expires_at", 1)])
    created += await ensure("premium_trial_claims", [("status", 1), ("lease_expires_at", 1)])
    created += await ensure("design_transactions", "premium_trial_marker", unique=True, sparse=True)
    return int(created)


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
        "mode": "apply" if apply else "dry_run", "database": database_name,
        "catalog_versions_matched": 0, "catalog_versions_modified": 0,
        "empty_catalog_versions": 0, "unexpected_catalog_version_types": 0,
        "legacy_pro_records_preserved": 0, "trial_records_reviewed": 0,
        "trial_records_with_malformed_expiry": 0, "malformed_founding_slots": 0,
        "blockers": [], "index_preflight": {}, "indexes_created": 0,
    }
    try:
        await client.admin.command("ping")
        await _preflight(database, report)
        if apply and report["blockers"]:
            raise SystemExit("Refusing to apply while migration preflight reports blockers")
        if apply:
            # Install constraints before changing documents, so a racing
            # duplicate cannot leave a partial migration behind.
            report["indexes_created"] = await _create_indexes(database)
            result = await database.subscriptions.update_many(
                CATALOG_CANDIDATE_QUERY,
                {"$set": {"catalog_version": CATALOG_VERSION, "catalog_migrated_at": _now()}},
            )
            report["catalog_versions_matched"] = result.matched_count
            report["catalog_versions_modified"] = result.modified_count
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
