from core import db
from pymongo import ReturnDocument
from services.notification_service import (
    notification_service,
)

class PaymentRepository:

    async def list(
        self,
        query: dict,
    ):

        return await (

            db.payments

            .find(
                query,
                {
                    "_id": 0
                }
            )

            .sort(
                "date",
                -1
            )

            .limit(500)

            .to_list(500)

        )


    async def create(
        self,
        document: dict,
    ):

        db_document = document.copy()

        await db.payments.insert_one(db_document)

        return document

    async def get(self, payment_id: str, company_id: str):
        return await db.payments.find_one(
            {"id": payment_id, "company_id": company_id}, {"_id": 0},
        )

    async def update(self, payment_id: str, company_id: str, payload: dict):
        return await db.payments.find_one_and_update(
            {"id": payment_id, "company_id": company_id, "voided_at": {"$exists": False}},
            {"$set": payload},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )

    async def void(self, payment_id: str, company_id: str, payload: dict):
        return await db.payments.find_one_and_update(
            {"id": payment_id, "company_id": company_id, "voided_at": {"$exists": False}},
            {"$set": payload},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )


    async def get_client_sites(
        self,
        email: str,
        company_id: str,
    ):

        return await db.sites.find(

            {
                "client_email": email,
                "company_id": company_id,
            },

            {
                "_id": 0,
                "id": 1,
            }

        ).to_list(100)


payment_repository = PaymentRepository()
