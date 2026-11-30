from typing import Optional, Literal

from pydantic import BaseModel, Field


PaymentType = Literal[
    "CLIENT_RECEIVED",
    "EXPENSE",
    "LABOUR",
    "MATERIAL",
]


class PaymentIn(BaseModel):

    site_id: str

    type: PaymentType

    amount: float

    description: str

    date: str

    party: Optional[str] = None

    invoice_url: Optional[str] = None


class PaymentUpdateIn(BaseModel):
    """Contractor-editable transaction fields. Company and site ownership are server-owned."""
    type: Optional[PaymentType] = None
    amount: Optional[float] = Field(default=None, gt=0)
    description: Optional[str] = Field(default=None, min_length=1, max_length=500)
    date: Optional[str] = None
    party: Optional[str] = Field(default=None, max_length=160)
    invoice_url: Optional[str] = Field(default=None, max_length=2048)


class PaymentVoidIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)
