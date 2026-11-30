from fastapi import APIRouter, Depends, HTTPException

from core import db, get_current_user, require_roles

from services.design_wallet_service import (
    design_wallet_service,
)
from services.design_credit_payment_service import design_credit_payment_service
from pydantic import BaseModel, Field, model_validator

router = APIRouter(

    prefix="/api/design-wallet",

    tags=["Design Wallet"],

)


class CreditOrderIn(BaseModel):
    pack_code: str = Field(min_length=3, max_length=40)


class CreditVerifyIn(BaseModel):
    razorpay_order_id: str = Field(min_length=6, max_length=128)
    razorpay_payment_id: str = Field(min_length=6, max_length=128)
    razorpay_signature: str = Field(min_length=16, max_length=512)


class CreditPackIn(BaseModel):
    code: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9_]+$")
    name: str = Field(min_length=1, max_length=80)
    credits: int = Field(gt=0, le=100_000)
    price_inr: int = Field(gt=0, le=1_000_000)
    active: bool = True
    display_order: int = Field(default=0, ge=0, le=10_000)


class CreditCatalogUpdateIn(BaseModel):
    enabled: bool | None = None
    packs: list[CreditPackIn] | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def requires_a_change(self):
        if self.enabled is None and self.packs is None:
            raise ValueError("At least one catalogue setting is required")
        return self


class ManualCreditAdjustmentIn(BaseModel):
    credits: int = Field(ge=-100_000, le=100_000)
    reason: str = Field(min_length=3, max_length=500)
    idempotency_key: str = Field(min_length=16, max_length=128)

    @model_validator(mode="after")
    def non_zero_credits(self):
        if self.credits == 0:
            raise ValueError("Credit adjustment cannot be zero")
        return self


@router.get("")
async def wallet(

    user=Depends(get_current_user),

):

    return await design_wallet_service.balance(

        user["company_id"]

    )


@router.get("/transactions")
async def transactions(

    user=Depends(get_current_user),

):

    return await design_wallet_service.transactions(

        user["company_id"]

    )


@router.get("/purchase/packs")
async def credit_packs(user=Depends(require_roles("CONTRACTOR"))):
    _ = user
    return await design_credit_payment_service.packs()


@router.get("/purchase/catalog")
async def credit_purchase_catalog(user=Depends(get_current_user)):
    _ = user
    return await design_credit_payment_service.catalog()


@router.post("/purchase/orders")
async def create_credit_order(body: CreditOrderIn, user=Depends(require_roles("CONTRACTOR"))):
    return await design_credit_payment_service.create_order(body.pack_code, user)


@router.post("/purchase/verify")
async def verify_credit_order(body: CreditVerifyIn, user=Depends(require_roles("CONTRACTOR"))):
    return await design_credit_payment_service.verify(
        body.razorpay_order_id, body.razorpay_payment_id, body.razorpay_signature, user,
    )


@router.get("/purchase/history")
async def credit_purchase_history(user=Depends(require_roles("CONTRACTOR"))):
    return await design_credit_payment_service.history(user)


@router.get("/purchase/{payment_id}")
async def credit_purchase_status(payment_id: str, user=Depends(require_roles("CONTRACTOR"))):
    return await design_credit_payment_service.status(payment_id, user)


@router.get("/purchase/{payment_id}/receipt")
async def credit_purchase_receipt(payment_id: str, user=Depends(require_roles("CONTRACTOR"))):
    return await design_credit_payment_service.receipt(payment_id, user)


@router.get("/admin/catalog")
async def admin_credit_catalog(_: dict = Depends(require_roles("SUPER_ADMIN"))):
    return await design_credit_payment_service.catalog(include_inactive=True)


@router.put("/admin/catalog")
async def update_admin_credit_catalog(
    body: CreditCatalogUpdateIn,
    user=Depends(require_roles("SUPER_ADMIN")),
):
    packs = [item.model_dump() for item in body.packs] if body.packs is not None else None
    return await design_credit_payment_service.update_catalog(enabled=body.enabled, packs=packs, actor_id=user["id"])


@router.post("/admin/wallets/{company_id}/adjustments")
async def manual_credit_adjustment(
    company_id: str,
    body: ManualCreditAdjustmentIn,
    user=Depends(require_roles("SUPER_ADMIN")),
):
    return await design_credit_payment_service.manual_adjustment(company_id, body.credits, body.reason, user["id"], body.idempotency_key)


@router.get("/admin/wallets/{company_id}/transactions")
async def admin_wallet_transactions(company_id: str, _: dict = Depends(require_roles("SUPER_ADMIN"))):
    return await design_wallet_service.transactions(company_id)


@router.post("/purchase/request")
async def request_purchase(_: dict = Depends(require_roles("CONTRACTOR"))):
    """Manual credit-pack purchases are retired; plan credits remain intact."""
    raise HTTPException(410, "Manual credit purchases are retired. Online credit purchases are not available.")


@router.get("/purchase/my")
async def my_purchase_requests(user=Depends(require_roles("CONTRACTOR"))):
    return await db.design_credit_requests.find(
        {"company_id": user["company_id"]}, {"_id": 0, "utr": 0, "note": 0}
    ).sort("created_at", -1).limit(30).to_list(30)


@router.get("/purchase/admin")
async def admin_purchase_requests(
    status: str | None = None,
    user=Depends(require_roles("SUPER_ADMIN")),
):
    query = {"status": status} if status else {}
    return await db.design_credit_requests.find(query, {"_id": 0, "utr": 0, "note": 0}).sort("created_at", -1).limit(300).to_list(300)


@router.post("/purchase/{request_id}/approve")
async def approve_purchase(
    request_id: str,
    _: dict = Depends(require_roles("SUPER_ADMIN")),
):
    raise HTTPException(410, "Manual credit-request approval has been retired; historical requests are read-only.")


@router.post("/purchase/{request_id}/reject")
async def reject_purchase(
    request_id: str,
    _: dict = Depends(require_roles("SUPER_ADMIN")),
):
    raise HTTPException(410, "Manual credit-request approval has been retired; historical requests are read-only.")
