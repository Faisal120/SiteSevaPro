#!/usr/bin/env python3
"""Safely classify pre-ledger wallet balances as legacy-unattributed credits.

Dry-run is the default. It never changes ``credits`` and never guesses whether
historical credits came from a subscription, promotion or purchase.
"""
from __future__ import annotations

import argparse
import asyncio
import os

from dotenv import load_dotenv
from motor.motor_asyncio import AsyncIOMotorClient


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
        "wallets_needing_ledger_marker": 0, "negative_wallets_needing_review": 0,
        "duplicate_wallet_companies": 0, "index_blockers": [],
        "indexes_to_create": [], "indexes_created": 0,
    }
    try:
        await client.admin.command("ping")
        # Detect the only destructive-index blocker before mutating any
        # wallet. This keeps an apply run fail-closed and repeatable.
        duplicate_wallets = await database.design_wallets.aggregate([
            {"$group": {"_id": "$company_id", "count": {"$sum": 1}}},
            {"$match": {"_id": {"$ne": None}, "count": {"$gt": 1}}},
            {"$limit": 20},
        ]).to_list(length=20)
        report["duplicate_wallet_companies"] = len(duplicate_wallets)
        if duplicate_wallets:
            report["index_blockers"].append(
                "design_wallets contains duplicate company_id documents; resolve them before creating the unique wallet index"
            )
            if apply:
                raise SystemExit("Refusing to apply unique wallet index while duplicate company wallets exist")
        async for wallet in database.design_wallets.find({"ledger_version": {"$exists": False}}, {"_id": 1, "credits": 1}):
            credits = int(wallet.get("credits") or 0)
            report["wallets_needing_ledger_marker"] += 1
            if credits < 0:
                report["negative_wallets_needing_review"] += 1
                continue
            if apply:
                await database.design_wallets.update_one(
                    {"_id": wallet["_id"], "ledger_version": {"$exists": False}},
                    {"$set": {"ledger_version": 1, "legacy_unattributed_credits": credits}},
                )
        report["indexes_to_create"] = [
            "design_wallets.company_id (unique)",
            "design_credit_packs.code (unique sparse)",
            "design_credit_settings.id (unique)",
            "design_credit_payments.id, razorpay_order_id and razorpay_payment_id (unique)",
            "design_credit_webhook_events.event_id (unique) and expires_at (TTL)",
            "design_credit_refunds.razorpay_refund_id (unique)",
            "design_credit_adjustments.idempotency_key and adjustment_id (unique)",
            "design_transactions.credit_purchase_payment_id and manual_adjustment_id (unique sparse)",
        ]
        if apply and not duplicate_wallets:
            await database.design_wallets.create_index("company_id", unique=True)
            await database.design_credit_packs.create_index("code", unique=True, sparse=True)
            await database.design_credit_packs.create_index([("active", 1), ("display_order", 1)])
            await database.design_credit_settings.create_index("id", unique=True)
            await database.design_credit_payments.create_index("id", unique=True)
            await database.design_credit_payments.create_index("razorpay_order_id", unique=True, sparse=True)
            await database.design_credit_payments.create_index("razorpay_payment_id", unique=True, sparse=True)
            await database.design_credit_webhook_events.create_index("event_id", unique=True)
            await database.design_credit_webhook_events.create_index("expires_at", expireAfterSeconds=0)
            await database.design_credit_refunds.create_index("razorpay_refund_id", unique=True)
            await database.design_credit_refunds.create_index([("razorpay_payment_id", 1), ("status", 1)])
            await database.design_credit_adjustments.create_index("idempotency_key", unique=True)
            await database.design_credit_adjustments.create_index("adjustment_id", unique=True)
            await database.design_transactions.create_index("credit_purchase_payment_id", unique=True, sparse=True)
            await database.design_transactions.create_index("manual_adjustment_id", unique=True, sparse=True)
            report["indexes_created"] = len(report["indexes_to_create"])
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
