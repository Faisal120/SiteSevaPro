from repositories.subscription_repository import (
    subscription_repository,
)


class DesignSubscriptionHelper:

    async def plan(
        self,
        company_id,
    ):

        return await subscription_repository.get_plan(
            company_id
        )

    async def is_free(
        self,
        company_id,
    ):

        return (
            await self.plan(company_id)
        ) == "FREE"

    async def is_pro(
        self,
        company_id,
    ):

        # ``PRO`` was the legacy name for Premium. Keep the helper for older
        # callers while using the canonical entitlement tier.
        return (await self.plan(company_id)) == "PREMIUM"

    async def is_starter(self, company_id):
        return (await self.plan(company_id)) == "STARTER"

    async def is_premium_or_higher(self, company_id):
        return (await self.plan(company_id)) in {"PREMIUM", "ENTERPRISE"}

    async def is_enterprise(
        self,
        company_id,
    ):

        return (
            await self.plan(company_id)
        ) == "ENTERPRISE"


design_subscription_helper = DesignSubscriptionHelper()
