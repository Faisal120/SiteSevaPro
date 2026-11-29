import uuid

from datetime import datetime, timezone

from core import db
from services.plan_catalog import canonical_plan, plan_details
from services.subscription_service import subscription_service


class SubscriptionRepository:

    async def create_free(
        self,
        company_id:str,
    ):

        document={

            "id":str(uuid.uuid4()),

            "company_id":company_id,

            "plan":"FREE",

            "status":"ACTIVE",

            "max_sites": plan_details("FREE")["max_sites"],

            "max_supervisors": plan_details("FREE")["max_supervisors"],

            "storage_gb": plan_details("FREE")["storage_gb"],

            # Free access is an actual free plan.  A separately administered
            # Premium trial must never be confused with a time-limited Free
            # subscription.
            "trial": False,

            "created_at":datetime.utcnow().isoformat()

        }

        await db.subscriptions.insert_one(
            document.copy()
        )

        return document
    
    async def get_active(
        self,
        company_id: str,
    ):

        subscription = await subscription_service.effective_subscription(company_id)
        if not subscription or subscription.get("status") != "ACTIVE":
            return None
        subscription["plan"] = canonical_plan(subscription.get("plan"))
        return subscription

    async def get_plan(
        self,
        company_id: str,
    ):

        subscription = await self.get_active(
            company_id
        )

        if subscription:

            return subscription["plan"]

        return "FREE"
    
    


subscription_repository=SubscriptionRepository()
