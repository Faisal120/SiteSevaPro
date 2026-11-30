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

        # The canonical catalog is also used by subscription fulfilment. This
        # keeps legacy PRO records compatible without silently giving Premium
        # customers free-plan credits.
        credits = plan_details(canonical_plan(plan))["monthly_design_credits"]

        wallet = await design_wallet_repository.create(
            {
                "company_id": company_id,
                "credits": credits,
            }
        )

        await design_transaction_repository.create(
            {
                "company_id": company_id,
                "type": "WELCOME",
                "credits": credits,
                "description": "Welcome Credits",
            }
        )

        return wallet

    # ==========================================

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
            **wallet,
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
