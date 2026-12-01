#!/usr/bin/env python3
"""Add source-aware design-credit metadata without changing balances.

This migration is additive and dry-run-first. Any unsafe wallet or unique-index
condition is a blocker: apply mode makes no document or index write until the
complete preflight is clean.
"""
from __future__ import annotations

import argparse
import asyncio
import os

from dotenv import load_dotenv
from motor.motor_asyncio import AsyncIOMotorClient


WALLET_SOURCE_FIELDS = (
    "legacy_unattributed_credits", "subscription_credits", "purchased_credits",
    "trial_credits", "promotional_credits", "manual_credits",
)
UNIQUE_INDEXES = (
    ("design_wallets", "company_id", False),
    ("design_credit_packs", "code", True),
    ("design_credit_settings", "id", False),
    ("design_credit_payments", "id", False),
    ("design_credit_payments", "razorpay_order_id", True),
    ("design_credit_payments", "razorpay_payment_id", True),
    ("design_credit_webhook_events", "event_id", False),
    ("design_credit_refunds", "razorpay_refund_id", False),
    ("design_credit_adjustments", "idempotency_key", False),
    ("design_credit_adjustments", "adjustment_id", False),
    ("design_transactions", "credit_purchase_payment_id", True),
    ("design_transactions", "manual_adjustment_id", True),
)


def _is_nonnegative_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


async def _index_preflight(database, report: dict) -> None:
    for collection_name, field, sparse in UNIQUE_INDEXES:
        collection = database[collection_name]
        missing_or_null = await collection.count_documents({"$or": [{field: {"$exists": False}}, {field: None}]})
        duplicates = await collection.aggregate([
            {"$match": {field: {"$exists": True, "$ne": None}}},
            {"$group": {"_id": f"${field}", "count": {"$sum": 1}}},
            {"$match": {"count": {"$gt": 1}}}, {"$limit": 20},
        ]).to_list(20)
        report["index_preflight"][f"{collection_name}.{field}"] = {
            "missing_or_null": missing_or_null, "duplicate_values": len(duplicates), "sparse": sparse,
        }
        if missing_or_null and not sparse:
            report["blockers"].append(f"{collection_name}.{field} has missing or null values")
        if sparse and await collection.count_documents({field: {"$type": "null"}}):
            report["blockers"].append(f"{collection_name}.{field} has explicit null values")
        if duplicates:
            report["blockers"].append(f"{collection_name}.{field} has duplicate values")
        indexes = await collection.index_information()
        desired_key = [(field, 1)]
        for name, spec in indexes.items():
            if spec.get("key") == desired_key and (bool(spec.get("unique")) is not True or bool(spec.get("sparse")) != sparse):
                report["blockers"].append(f"{collection_name}.{name} has incompatible options for required unique {field} index")


async def _wallet_preflight(database, report: dict) -> None:
    async for wallet in database.design_wallets.find({}, {"credits": 1, "ledger_version": 1, **{field: 1 for field in WALLET_SOURCE_FIELDS}}):
        credits = wallet.get("credits")
        if not _is_nonnegative_int(credits):
            report["unsafe_wallet_records"] += 1
            continue
        if "ledger_version" in wallet and wallet["ledger_version"] != 1:
            report["invalid_ledger_metadata"] += 1
            continue
        if any(field in wallet and not _is_nonnegative_int(wallet[field]) for field in WALLET_SOURCE_FIELDS):
            report["invalid_ledger_metadata"] += 1
            continue
        if "ledger_version" not in wallet:
            report["wallets_needing_ledger_marker"] += 1
    if report["unsafe_wallet_records"]:
        report["blockers"].append("wallet credits contain missing, negative, fractional, boolean, or unsupported values")
    if report["invalid_ledger_metadata"]:
        report["blockers"].append("wallet ledger metadata is invalid or unsupported")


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
    created += await ensure("design_wallets", "company_id", unique=True)
    created += await ensure("design_credit_packs", "code", unique=True, sparse=True)
    created += await ensure("design_credit_settings", "id", unique=True)
    created += await ensure("design_credit_payments", "id", unique=True)
    created += await ensure("design_credit_payments", "razorpay_order_id", unique=True, sparse=True)
    created += await ensure("design_credit_payments", "razorpay_payment_id", unique=True, sparse=True)
    created += await ensure("design_credit_webhook_events", "event_id", unique=True)
    created += await ensure("design_credit_webhook_events", "expires_at", expireAfterSeconds=0)
    created += await ensure("design_credit_refunds", "razorpay_refund_id", unique=True)
    created += await ensure("design_credit_adjustments", "idempotency_key", unique=True)
    created += await ensure("design_credit_adjustments", "adjustment_id", unique=True)
    created += await ensure("design_transactions", "credit_purchase_payment_id", unique=True, sparse=True)
    created += await ensure("design_transactions", "manual_adjustment_id", unique=True, sparse=True)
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
        "wallets_needing_ledger_marker": 0, "wallets_matched": 0,
        "wallets_modified": 0, "unsafe_wallet_records": 0,
        "invalid_ledger_metadata": 0, "blockers": [], "index_preflight": {},
        "indexes_created": 0,
    }
    try:
        await client.admin.command("ping")
        await _index_preflight(database, report)
        await _wallet_preflight(database, report)
        if apply and report["blockers"]:
            raise SystemExit("Refusing to apply while design-credit migration preflight reports blockers")
        if apply:
            report["indexes_created"] = await _create_indexes(database)
            # Mark only wallets selected by the identical preflight candidate
            # query. Existing v1 wallets are intentionally untouched: their
            # source split is already application data, not something this
            # migration is permitted to infer.
            async for wallet in database.design_wallets.find(
                {"ledger_version": {"$exists": False}}, {"_id": 1, "credits": 1}
            ):
                result = await database.design_wallets.update_one(
                    {
                        "_id": wallet["_id"],
                        "ledger_version": {"$exists": False},
                        "credits": wallet["credits"],
                    },
                    {"$set": {
                        "ledger_version": 1,
                        # The old total remains exactly as stored. It is
                        # deliberately classified as unattributed rather than
                        # guessed to be subscription, trial, or purchased.
                        "legacy_unattributed_credits": wallet["credits"],
                    }},
                )
                report["wallets_matched"] += result.matched_count
                report["wallets_modified"] += result.modified_count
    finally:
        client.close()
    print(report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm-db")
    args = parser.parse_args()
    asyncio.run(run(apply=args.apply, confirmed_database=args.confirm_db))
