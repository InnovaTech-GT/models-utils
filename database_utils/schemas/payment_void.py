"""pv1_payment_void_request (CB-09): payment void requests."""
from datetime import datetime
from typing import Annotated, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

VoidReasonCode = Literal["WRONG_CLIENT", "WRONG_AMOUNT", "DUPLICATE", "OTHER"]
VoidStatus = Literal["PENDING", "APPROVED", "REJECTED", "CANCELLED"]
# "telegram" is set server-side only (T6), never accepted on create.
VoidCreateChannel = Literal["web", "mobile"]

_Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
_Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
_RejectNote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class PaymentVoidRequestCreate(BaseModel):
    reason_code: VoidReasonCode
    reason: _Reason
    channel: VoidCreateChannel = "web"


class PaymentVoidReviewIn(BaseModel):
    """Approve: the note is optional."""
    note: Optional[_Note] = None


class PaymentVoidRejectIn(BaseModel):
    """Reject: the note is the answer the requester reads, so it is required."""
    note: _RejectNote


class PaymentVoidRequestOut(BaseModel):
    id: UUID
    status: VoidStatus
    reason_code: VoidReasonCode
    reason: str
    channel: str
    created_at: datetime
    order_id: UUID
    payment_id: UUID
    # Filled by backend-erp from the payment / order / client rows.
    amount_cents: Optional[int] = None
    method: Optional[str] = None
    paid_at: Optional[datetime] = None
    client_id: Optional[UUID] = None
    client_name: Optional[str] = None
    client_code: Optional[str] = None
    requested_by: Optional[UUID] = None
    requested_by_name: Optional[str] = None
    reviewed_by_name: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    review_note: Optional[str] = None
    refund_payment_id: Optional[UUID] = None

    model_config = ConfigDict(from_attributes=True)
