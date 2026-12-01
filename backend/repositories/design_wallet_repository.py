"""
Design Wallet Repository
"""

from datetime import datetime
from pymongo import ReturnDocument

from core import db


CREDIT_SOURCE_FIELDS = (
    "trial_credits",
    "promotional_credits",
    "subscription_credits",
    "legacy_unattributed_credits",
    "manual_credits",
    "purchased_credits",
)


class DesignWalletRepository:

    async def get(
        self,
        company_id: str,
    ):

        return await db.design_wallets.find_one(

            {
                "company_id": company_id,
            },

            {
                "_id": 0,
            },

        )

    async def ensure_wallet(self, company_id: str):
        from pymongo.errors import DuplicateKeyError

        now = datetime.utcnow().isoformat()

        document = {
            "company_id": company_id,
            "credits": 0,
            "ledger_version": 1,
            "created_at": now,
            "updated_at": now,
            **{key: 0 for key in CREDIT_SOURCE_FIELDS},
        }

        try:
            await db.design_wallets.update_one(
                {"company_id": company_id},
                {"$setOnInsert": document},
                upsert=True,
            )
        except DuplicateKeyError:
            pass

        wallet = await self.get(company_id)

        if wallet is None:
            raise RuntimeError("Wallet initialization failed")

        return wallet

    async def grant_welcome_credits(
        self,
        company_id: str,
    ):
        await self.ensure_wallet(company_id)

        now = datetime.utcnow().isoformat()

        updated = await db.design_wallets.find_one_and_update(
            {
                "company_id": company_id,
                "welcome_credit_granted": {"$ne": True},
            },
            {
                "$inc": {
                    "credits": 25,
                    "promotional_credits": 25,
                },
                "$set": {
                    "welcome_credit_granted": True,
                    "welcome_credit_granted_at": now,
                    "welcome_credit_amount": 25,
                    "updated_at": now,
                },
            },
            return_document=ReturnDocument.AFTER,
        )

        if updated is not None:
            return updated

        wallet = await self.get(company_id)

        if wallet and wallet.get("welcome_credit_granted") is True:
            return wallet

        raise RuntimeError("Welcome credit grant failed")

    async def create(
        self,
        document: dict,
    ):

        document["created_at"] = datetime.utcnow().isoformat()

        document["updated_at"] = datetime.utcnow().isoformat()

        await db.design_wallets.insert_one(document)

        return document

    async def update(
        self,
        company_id: str,
        payload: dict,
    ):

        payload["updated_at"] = datetime.utcnow().isoformat()

        await db.design_wallets.update_one(

            {
                "company_id": company_id,
            },

            {
                "$set": payload,
            },

        )

    async def add_credits(
        self,
        company_id: str,
        credits: int,
    ):

        await db.design_wallets.update_one(

            {
                "company_id": company_id,
            },

            {
                "$inc": {
                    "credits": credits,
                },

                "$set": {

                    "updated_at": datetime.utcnow().isoformat()

                }

            }

        )

    async def deduct_with_allocation(
        self,
        company_id: str,
        credits: int,
        purchased_only: bool = False,
        operation_id: str | None = None,
    ):
        if type(credits) is not int or credits <= 0:
            raise ValueError("Credits must be a positive integer")

        if not operation_id or not operation_id.isalnum():
            raise ValueError("Valid operation ID required")

        operation_path = f"credit_operations.{operation_id}"

        fields = CREDIT_SOURCE_FIELDS
        eligible = (
            ("purchased_credits",)
            if purchased_only else fields
        )

        for attempt in range(20):
            wallet = await self.get(company_id)

            if not wallet:
                return None

            previous = (wallet.get("credit_operations") or {}).get(operation_id)

            if previous is not None:
                if (
                    previous.get("credits") != credits
                    or previous.get("purchased_only") != purchased_only
                    or previous.get("status") != "DEBITED"
                ):
                    raise RuntimeError("Credit operation conflict")

                return previous["allocation"]

            total = wallet.get("credits", 0)
            balances = {
                key: wallet.get(key, 0)
                for key in fields
            }

            values = [total, *balances.values()]

            if any(
                type(value) is not int or value < 0
                for value in values
            ):
                raise RuntimeError(
                    "Invalid credit wallet balance"
                )

            if total != sum(balances.values()):
                raise RuntimeError(
                    "Credit wallet requires reconciliation"
                )

            if sum(balances[key] for key in eligible) < credits:
                return None

            remaining = credits
            allocation = {}

            for key in eligible:
                used = min(balances[key], remaining)

                if used:
                    allocation[key] = used
                    remaining -= used

                if remaining == 0:
                    break

            if remaining:
                return None

            query = {
                "company_id": company_id,
                "credits": total,
                operation_path: {"$exists": False},
            }

            for key in fields:
                query[key] = (
                    wallet[key] if key in wallet
                    else {"$exists": False}
                )

            increments = {"credits": -credits}

            increments.update({
                key: -value
                for key, value in allocation.items()
            })

            updated = await db.design_wallets.find_one_and_update(
                query,
                {
                    "$inc": increments,
                    "$set": {
                        "updated_at": datetime.utcnow().isoformat(),
                        operation_path: {
                            "status": "DEBITED",
                            "credits": credits,
                            "allocation": allocation,
                            "purchased_only": purchased_only,
                            "created_at": datetime.utcnow().isoformat(),
                        },
                    },
                },
                return_document=ReturnDocument.AFTER,
            )

            if updated is not None:
                return allocation

        raise RuntimeError(
            "Concurrent wallet update; retry the operation"
        )

    async def complete_operation(
        self,
        company_id: str,
        operation_id: str,
    ):
        if not operation_id or not operation_id.isalnum():
            raise ValueError("Invalid operation ID")

        path = f"credit_operations.{operation_id}"

        updated = await db.design_wallets.find_one_and_update(
            {
                "company_id": company_id,
                f"{path}.status": "DEBITED",
            },
            {
                "$set": {
                    f"{path}.status": "COMPLETED",
                    f"{path}.completed_at": datetime.utcnow().isoformat(),
                    "updated_at": datetime.utcnow().isoformat(),
                },
            },
            return_document=ReturnDocument.AFTER,
        )

        if updated is not None:
            return updated["credit_operations"][operation_id]

        wallet = await self.get(company_id)

        operation = (
            (wallet or {}).get("credit_operations") or {}
        ).get(operation_id)

        if operation and operation.get("status") == "COMPLETED":
            return operation

        raise RuntimeError(
            "Credit operation cannot be completed"
        )

    async def refund_operation(
        self,
        company_id: str,
        operation_id: str,
    ):
        if not operation_id or not operation_id.isalnum():
            raise ValueError("Invalid operation ID")

        path = f"credit_operations.{operation_id}"

        wallet = await self.get(company_id)

        if not wallet:
            raise RuntimeError("Wallet not found")

        operation = (
            wallet.get("credit_operations") or {}
        ).get(operation_id)

        if not operation:
            raise RuntimeError("Credit operation not found")

        if operation.get("status") == "REFUNDED":
            return operation

        if operation.get("status") != "DEBITED":
            raise RuntimeError("Invalid operation status")

        allocation = operation["allocation"]
        credits = operation["credits"]

        if (
            type(credits) is not int
            or credits <= 0
            or any(
                key not in CREDIT_SOURCE_FIELDS
                or type(value) is not int
                or value <= 0
                for key, value in allocation.items()
            )
            or sum(allocation.values()) != credits
        ):
            raise RuntimeError("Invalid refund allocation")

        increments = {"credits": credits, **allocation}

        updated = await db.design_wallets.find_one_and_update(
            {
                "company_id": company_id,
                f"{path}.status": "DEBITED",
            },
            {
                "$inc": increments,
                "$set": {
                    f"{path}.status": "REFUNDED",
                    f"{path}.refunded_at": datetime.utcnow().isoformat(),
                    "updated_at": datetime.utcnow().isoformat(),
                },
            },
            return_document=ReturnDocument.AFTER,
        )

        if updated is not None:
            return updated["credit_operations"][operation_id]

        latest = await self.get(company_id)
        current = (
            (latest or {}).get("credit_operations") or {}
        ).get(operation_id)

        if current and current.get("status") == "REFUNDED":
            return current

        raise RuntimeError("Credit refund could not be completed")

    async def deduct_credits(
        self,
        company_id: str,
        credits: int,
    ):

        return await db.design_wallets.update_one(

            {
                "company_id": company_id,
                "credits": {"$gte": credits},
            },

            {
                "$inc": {

                    "credits": -credits,

                },

                "$set": {

                    "updated_at": datetime.utcnow().isoformat()

                }

            }

        )


design_wallet_repository = DesignWalletRepository()
