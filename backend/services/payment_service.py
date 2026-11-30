from fastapi import HTTPException

from repositories.payment_repository import payment_repository

from core import (
    new_id,
    now_iso,
)

from services.notification_service import (
    notification_service,
)
from services.access_control import require_site_access
from repositories.audit_repository import audit_repository

class PaymentService:

    async def list_payments(
        self,
        site_id,
        user,
    ):

        query = {"company_id": user.get("company_id")}

        if user["role"] == "CONTRACTOR":

            pass

        elif user["role"] == "CLIENT":

            sites = await payment_repository.get_client_sites(
                user["email"],
                user["company_id"],
            )

            query["site_id"] = {
                "$in": [
                    site["id"]
                    for site in sites
                ]
            }

            query["type"] = "CLIENT_RECEIVED"

        elif user["role"] == "SUPERVISOR":

            query["site_id"] = {
                "$in": user.get(
                    "site_ids",
                    []
                )
            }

        else:
            raise HTTPException(status_code=403, detail="Forbidden")

        if site_id:

            await require_site_access(site_id, user)

            query["site_id"] = site_id

        return await payment_repository.list(
            query
        )


    async def create_payment(
        self,
        body,
        user,
    ):

        await require_site_access(body.site_id, user, write=True)

        document = {

            "id": new_id(),

            "company_id": user["company_id"],

            "created_by": user["id"],

            "created_at": now_iso(),

            **body.model_dump(),

        }

        await payment_repository.create(
            document
        )
        
        await notification_service.notify_payment(

            company_id=user["company_id"],

            site_id=body.site_id,

            amount=body.amount,

        )

        return document

    async def update_payment(self, payment_id: str, body, user: dict):
        if user.get("role") != "CONTRACTOR":
            raise HTTPException(status_code=403, detail="Only contractors can edit transactions")
        existing = await payment_repository.get(payment_id, user["company_id"])
        if not existing:
            raise HTTPException(status_code=404, detail="Transaction not found")
        await require_site_access(existing["site_id"], user, write=True)
        changes = body.model_dump(exclude_none=True)
        if not changes:
            raise HTTPException(status_code=422, detail="No transaction changes supplied")
        changes["updated_at"] = now_iso()
        changes["updated_by"] = user["id"]
        updated = await payment_repository.update(payment_id, user["company_id"], changes)
        if not updated:
            raise HTTPException(status_code=409, detail="This transaction has already been voided")
        await audit_repository.log(
            "PAYMENT_UPDATED", "Financial transaction updated", actor_id=user["id"],
            company_id=user["company_id"], account_id=payment_id, outcome="SUCCESS",
        )
        return updated

    async def void_payment(self, payment_id: str, reason: str, user: dict):
        if user.get("role") != "CONTRACTOR":
            raise HTTPException(status_code=403, detail="Only contractors can void transactions")
        existing = await payment_repository.get(payment_id, user["company_id"])
        if not existing:
            raise HTTPException(status_code=404, detail="Transaction not found")
        await require_site_access(existing["site_id"], user, write=True)
        voided = await payment_repository.void(payment_id, user["company_id"], {
            "status": "VOIDED", "voided_at": now_iso(), "voided_by": user["id"], "void_reason": reason,
        })
        if not voided:
            raise HTTPException(status_code=409, detail="This transaction has already been voided")
        await audit_repository.log(
            "PAYMENT_VOIDED", "Financial transaction voided", actor_id=user["id"],
            company_id=user["company_id"], account_id=payment_id, outcome="SUCCESS",
        )
        return voided


payment_service = PaymentService()
