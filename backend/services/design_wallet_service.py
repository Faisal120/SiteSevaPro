from repositories.design_wallet_repository import (
    design_wallet_repository,
)

from repositories.design_transaction_repository import (
    design_transaction_repository,
)

from repositories.subscription_repository import (
    subscription_repository,
)

from repositories.design_transaction_repository import (
    design_transaction_repository,
)

from services.plan_catalog import canonical_plan, plan_details


class InsufficientCreditsError(Exception):
    """Raised when a billable design operation cannot be funded."""


class DesignWalletService:

    # ==========================================
    # INITIALIZE WALLET
    # ==========================================

    async def initialize(
        self,
        company_id: str,
        plan: str,
    ):

        wallet = await design_wallet_repository.get(
            company_id
        )

        if wallet:
            return wallet

        wallet = await design_wallet_repository.ensure_wallet(
            company_id
        )

        return wallet

    # ==========================================

    async def grant_welcome(self, company_id: str):
        from core import db
        from datetime import datetime, timezone
        from uuid import uuid4

        wallet = await design_wallet_repository.grant_welcome_credits(
            company_id
        )

        await db.design_transactions.update_one(
            {
                "_id": f"welcome-credit:{company_id}"
            },
            {
                "$setOnInsert": {
                    "id": str(uuid4()),
                    "company_id": company_id,
                    "type": "WELCOME",
                    "source": "PROMOTIONAL",
                    "credits": 25,
                    "description": "One-time Welcome Credits",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            },
            upsert=True,
        )

        return wallet

    async def balance(
        self,
        company_id: str,
    ):
        wallet = await design_wallet_repository.get(company_id)

        if wallet is None:
            plan = await subscription_repository.get_plan(company_id)
            wallet = await self.initialize(company_id, plan)

        # ``credits`` remains the compatibility field consumed by existing web
        # and mobile clients. Source balances are additive accounting metadata;
        # unclassified historical credits are explicitly labelled rather than
        # guessed as subscription or purchased credits.
        tracked = sum(max(0, int(wallet.get(key) or 0)) for key in (
            "subscription_credits", "purchased_credits", "trial_credits",
            "promotional_credits", "manual_credits",
        ))
        available = max(0, int(wallet.get("credits") or 0))
        return {
            **{
                key: wallet[key]
                for key in (
                    "company_id",
                    "credits",
                    "created_at",
                    "updated_at",
                )
                if key in wallet
            },
            "available_credits": available,
            "credit_breakdown": {
                "subscription": max(0, int(wallet.get("subscription_credits") or 0)),
                "purchased": max(0, int(wallet.get("purchased_credits") or 0)),
                "trial": max(0, int(wallet.get("trial_credits") or 0)),
                "promotional": max(0, int(wallet.get("promotional_credits") or 0)),
                "manual": max(0, int(wallet.get("manual_credits") or 0)),
                "legacy_unattributed": max(0, available - tracked),
            },
        }

    # ==========================================

    async def record_generation_transaction(
        self,
        company_id: str,
        operation_id: str,
        kind: str,
        credits: int,
        reason: str,
        allocation: dict,
    ):
        from core import db
        from datetime import datetime, timezone
        from uuid import uuid4

        await db.design_transactions.update_one(
            {
                "_id": f"generation:{company_id}:{operation_id}:{kind}"
            },
            {
                "$setOnInsert": {
                    "id": str(uuid4()),
                    "company_id": company_id,
                    "operation_id": operation_id,
                    "type": kind,
                    "credits": credits,
                    "description": reason,
                    "allocation": allocation,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            },
            upsert=True,
        )

    async def begin_generation(
        self,
        company_id: str,
        credits: int,
        reason: str,
        operation_id: str,
    ):
        await design_wallet_repository.ensure_wallet(company_id)

        allocation = await design_wallet_repository.deduct_with_allocation(
            company_id,
            credits,
            operation_id=operation_id,
        )

        if allocation is None:
            raise InsufficientCreditsError(
                "Insufficient AI credits. Please purchase additional credits."
            )

        try:
            await self.record_generation_transaction(
                company_id,
                operation_id,
                "USAGE",
                -credits,
                reason,
                allocation,
            )
        except Exception:
            await self.refund_generation(
                company_id,
                operation_id,
                "Refund after transaction recording failure",
            )
            raise

        return operation_id

    async def complete_generation(
        self,
        company_id: str,
        operation_id: str,
    ):
        return await design_wallet_repository.complete_operation(
            company_id,
            operation_id,
        )

    async def refund_generation(
        self,
        company_id: str,
        operation_id: str,
        reason: str,
    ):
        operation = await design_wallet_repository.refund_operation(
            company_id,
            operation_id,
        )

        await self.record_generation_transaction(
            company_id,
            operation_id,
            "USAGE",
            -operation["credits"],
            "AI generation debit",
            operation["allocation"],
        )

        await self.record_generation_transaction(
            company_id,
            operation_id,
            "REFUND",
            operation["credits"],
            reason,
            operation["allocation"],
        )

        return operation

    async def consume(
    self,
    company_id: str,
    credits: int,
    reason: str,
):

        wallet = await design_wallet_repository.get(
            company_id
        )

        # Auto-create wallet if missing
        if wallet is None:

            plan = await subscription_repository.get_plan(
                company_id
            )

            wallet = await self.initialize(
                company_id,
                plan,
            )

        result = await design_wallet_repository.deduct_credits(
            company_id,
            credits,
        )

        if result.modified_count == 0:
            raise InsufficientCreditsError(
                "Insufficient credits."
            )

        await design_transaction_repository.create(
            {
                "company_id": company_id,
                "credits": -credits,
                "type": "USAGE",
                "description": reason,
            }
        )

    # ==========================================

    async def add(
        self,
        company_id,
        credits,
        reason,
    ):

        await design_wallet_repository.add_credits(
            company_id,
            credits,
        )

        await design_transaction_repository.create(
            {
                "company_id": company_id,
                "credits": credits,
                "type": "PURCHASE",
                "description": reason,
            }
        )

    async def refund(
        self,
        company_id: str,
        credits: int,
        reason: str,
    ):
        await design_wallet_repository.add_credits(company_id, credits)
        await design_transaction_repository.create(
            {
                "company_id": company_id,
                "credits": credits,
                "type": "REFUND",
                "description": reason,
            }
        )

    async def transactions(
        self,
        company_id,
    ):

        return await design_transaction_repository.list(
            company_id
        )

design_wallet_service = DesignWalletService()
