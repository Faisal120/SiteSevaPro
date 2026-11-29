#!/usr/bin/env python3
"""Add catalogue metadata without changing existing subscription agreements.

Dry-run is the default. The script deliberately does not normalise legacy PRO
documents, amounts, expiry dates, payment history, or invoices.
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
    changed = 0
    legacy_pro = 0
    try:
        async for subscription in database.subscriptions.find({}, {"_id": 1, "plan": 1, "catalog_version": 1}):
            if str(subscription.get("plan", "")).upper() == "PRO":
                legacy_pro += 1
            if subscription.get("catalog_version"):
                continue
            changed += 1
            if apply:
                await database.subscriptions.update_one(
                    {"_id": subscription["_id"], "catalog_version": {"$exists": False}},
                    {"$set": {"catalog_version": "2026-11-pricing"}},
                )
    finally:
        client.close()
    result = {"mode": "apply" if apply else "dry_run", "database": database_name, "would_update": changed, "legacy_pro_records_preserved": legacy_pro}
    print(result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="perform additive updates (default is dry-run)")
    parser.add_argument("--confirm-db", help="required with --apply; must exactly equal DB_NAME")
    arguments = parser.parse_args()
    asyncio.run(run(apply=arguments.apply, confirmed_database=arguments.confirm_db))
