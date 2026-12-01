"""Offline AI credit recovery. Dry-run by default."""

import argparse
import asyncio
import json

from core import db
from design_core.design_status import DESIGN_COMPLETED
from services.design_wallet_service import design_wallet_service


async def recover(database, apply=False):

    counts = {
        "completed": 0,
        "refund_audit": 0,
        "manual_review": 0,
    }

    async for wallet in database.design_wallets.find(
        {"credit_operations": {"$exists": True}}
    ):

        company = wallet["company_id"]

        for operation_id, operation in (
            wallet.get("credit_operations") or {}
        ).items():

            status = operation.get("status")

            if status == "COMPLETED":
                continue

            if status == "REFUNDED":

                if apply:
                    await design_wallet_service.refund_generation(
                        company,
                        operation_id,
                        "Recovery of refunded operation",
                    )

                counts["refund_audit"] += 1
                continue

            if status != "DEBITED":
                counts["manual_review"] += 1
                continue

            matches = 0

            async for design in database.designs.find(
                {"company_id": company}
            ):

                outputs = design.get("outputs") or {}

                if (
                    design.get("credit_operation_id") == operation_id
                    and design.get("status") == DESIGN_COMPLETED
                    and outputs.get("svg")
                ):
                    matches += 1

                for group in ("three_d", "technical_drawings"):

                    for drawing in (
                        outputs.get(group) or {}
                    ).values():

                        if (
                            isinstance(drawing, dict)
                            and drawing.get("credit_operation_id")
                            == operation_id
                            and drawing.get("svg")
                        ):
                            matches += 1

            if matches == 1:

                if apply:

                    await design_wallet_service.record_generation_transaction(
                        company,
                        operation_id,
                        "USAGE",
                        -operation["credits"],
                        "Recovered generation debit",
                        operation["allocation"],
                    )

                    await design_wallet_service.complete_generation(
                        company,
                        operation_id,
                    )

                counts["completed"] += 1

            else:

                counts["manual_review"] += 1

                print(
                    "REVIEW REQUIRED:",
                    company,
                    operation_id,
                    "matches:",
                    matches,
                )

    return counts


async def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--apply",
        action="store_true",
    )

    parser.add_argument(
        "--offline-confirmed",
        action="store_true",
    )

    args = parser.parse_args()

    if args.apply and not args.offline_confirmed:
        parser.error(
            "Apply requires all generation workers stopped"
        )

    result = await recover(db, apply=args.apply)

    print(json.dumps(result, indent=2))

    print("MODE:", "APPLY" if args.apply else "DRY RUN")


if __name__ == "__main__":
    asyncio.run(main())
