import asyncio
import uuid
import importlib
import core

from fastapi import HTTPException
from motor.motor_asyncio import AsyncIOMotorClient
from main import MapRequestIn
from services.design_wallet_service import design_wallet_service

async def main():

    client = AsyncIOMotorClient(
        "mongodb://127.0.0.1:27019",
        serverSelectionTimeoutMS=3000,
    )

    name = "release_final_" + uuid.uuid4().hex
    db = client[name]

    core.db = db

    for module in (
        "repositories.design_wallet_repository",
        "repositories.design_repository",
        "services.design_service",
        "services.subscription_service",
        "services.razorpay_payment_service",
    ):
        importlib.import_module(module).db = db

    from repositories.design_wallet_repository import (
        design_wallet_repository as repo
    )

    from services.design_service import design_service

    company = "release-test-company"

    user = {
        "id": "test-contractor",
        "company_id": company,
        "role": "CONTRACTOR",
        "plan": "FREE",
    }

    try:

        await db.design_wallets.create_index(
            "company_id", unique=True
        )

        await design_wallet_service.grant_welcome(company)

        await db.design_wallets.update_one(
            {"company_id": company},
            {"$inc": {
                "credits": 50,
                "purchased_credits": 50,
            }},
        )

        await db.sites.insert_many([
            {
                "id": "own-site",
                "company_id": company,
            },
            {
                "id": "other-site",
                "company_id": "another-company",
            },
        ])

        body = MapRequestIn(
            site_id="own-site",
            project_name="Final Release Test",
            plot_width=30,
            plot_length=50,
            facing="NORTH",
            bedrooms=2,
            bathrooms=2,
            floors=1,
            type="2D",
        )

        for site in ("other-site", "missing-site"):

            invalid = body.model_copy(
                update={"site_id": site}
            )

            try:
                await design_service.create(user, invalid)
            except HTTPException as error:
                assert error.status_code == 404
            else:
                raise AssertionError(
                    "Unauthorized site accepted"
                )

            assert (await repo.get(company))["credits"] == 75

            print(site, "access rejected without debit: PASS")

        design = await design_service.create(user, body)

        assert design["outputs"]["svg"]
        assert (await repo.get(company))["credits"] == 65

        print("Authorized real 2D generation: PASS")

        design_id = design["id"]

        design = await design_service.generate_3d(
            user, design_id, 1
        )

        assert design["outputs"]["three_d"]["1"]["svg"]
        assert (await repo.get(company))["credits"] == 40

        print("Real 3D generation: PASS")

        for drawing_type in (
            "DOOR_WINDOW",
            "FOUNDATION",
            "STRUCTURAL",
            "ELECTRICAL",
            "PLUMBING",
            "COLUMN",
        ):

            design = await design_service.create_technical_drawing(
                user, design_id, drawing_type
            )

            assert design["outputs"]["technical_drawings"][
                drawing_type
            ]["svg"]

            print(drawing_type, "generation: PASS")

        wallet = await repo.get(company)

        assert wallet["credits"] == 10

        assert all(
            op["status"] == "COMPLETED"
            for op in wallet["credit_operations"].values()
        )

        print("Final balance: 10 credits — PASS")
        print("All operations completed: PASS")

        print("===== FINAL GENERATION TEST PASSED =====")

    finally:
        await client.drop_database(name)
        client.close()

if __name__ == "__main__":
    asyncio.run(main())
