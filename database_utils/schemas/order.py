from typing import List, Optional
from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, computed_field, ConfigDict
from .order_item import OrderItemInput, OrderItemOut
from .client import ClientAccountOut, ClientOut

# Single source of truth — reuse the model enums (doc 16 §1 contract).
from database_utils.models.crm import (
    OrderStatus, OrderType, PaymentMethodType, PaymentStatus,
)
from database_utils.utils.timezone_utils import make_aware_gt, today_gt

class OrderBase(BaseModel):
    client_id: Optional[UUID]

class OrderCreate(OrderBase):
    order_items: List[OrderItemInput]
    due_date: Optional[datetime] = None  # Optional due date for manually created orders

class OrderUpdate(BaseModel):
    # `paid` removed (doc 16 §3.2): payment state is written ONLY by the
    # payment ledger (PaymentService). extra='forbid' makes a payload that
    # still sends `paid` fail with 422 instead of being silently ignored.
    model_config = ConfigDict(extra="forbid")

    total: Optional[float] = None
    client_id: Optional[UUID] = None
    order_items: Optional[List[OrderItemInput]] = None
    due_date: Optional[datetime] = None
    status: Optional[OrderStatus] = None

class OrderLastPaymentOut(BaseModel):
    """The "Fecha pagado / Método usado / Cobrador" columns of the Pagos table
    (05-pagos §3.1). The latest kind=PAYMENT row of the order, resolved by one
    grouped DISTINCT ON per page — never a relationship traversal, the ledger
    can be long. Deliberately NOT PaymentOut: the table renders four values and
    shipping the whole ledger row on every order is pure payload."""
    id: UUID
    paid_at: datetime
    method: PaymentMethodType
    received_by: Optional[UUID] = None
    received_by_name: Optional[str] = None
    # doc 78: tells the two LEGACY kinds apart ('LEGACY_BACKFILL' | 'PREVIOUS').
    reference: Optional[str] = None


class OrderOut(OrderBase):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    created_at: datetime
    due_date: Optional[datetime] = None
    payment_date: Optional[datetime] = None
    total: float
    paid: bool  # kept through Cycle 1 (dual-write); drops in Cycle 2
    status: OrderStatus
    # --- Cycle 1 billing additions (doc 16 §3.3, additive) ---
    order_type: OrderType = OrderType.ONE_SHOT
    payment_status: PaymentStatus = PaymentStatus.PENDING
    total_cents: Optional[int] = None
    # Ledger-derived; populated by the backend (not ORM columns).
    amount_paid_cents: Optional[int] = None
    balance_cents: Optional[int] = None
    client_service_id: Optional[UUID] = None
    client_id: UUID
    client: Optional[ClientOut]
    company_id: UUID
    order_items: List[OrderItemOut]
    # --- Figma redesign PR 5 (05-pagos §3.1). All three are COMPUTED by
    # backend-erp's list/detail endpoints (grouped per page, no N+1) and are
    # None when the endpoint did not annotate them — "not computed", not
    # "no data". None of them is an ORM attribute.
    last_payment: Optional[OrderLastPaymentOut] = None
    # "Agosto 2026" — the billed period, derived from due_date +
    # client_service.recurrence with the Spanish month names that live in
    # backend-erp (utils/dates). NOT a computed_field: models-utils has no
    # localized month table and inventing one here would fork it.
    period_label: Optional[str] = None
    # Pay-ahead (doc 62): True when this is an unpaid-or-paid RECURRING charge whose period
    # has not started yet. Set by backend-erp annotation; None = not computed.
    is_future: Optional[bool] = None
    # The owning client's account rollup, reusing PR 3's ClientAccountOut
    # (master plan §2.2: extend the one account shape, never declare a
    # second). The Pagos table reads .state and .overdue_cents for the
    # "Cuenta" badge; pending_orders / oldest_due_date come along free.
    client_account: Optional[ClientAccountOut] = None

    @computed_field
    @property
    def is_overdue(self) -> bool:
        """OVERDUE is never stored (doc 16 §1): computed as payment_status in
        (PENDING, PARTIAL) AND due_date < today_gt() (Guatemala calendar date)
        AND status ACTIVE — matches the backend's server-side overdue filter
        (Order.due_date < today_gt()) so badges and tab membership agree."""
        if self.status != OrderStatus.ACTIVE:
            return False
        if self.payment_status not in (PaymentStatus.PENDING, PaymentStatus.PARTIAL):
            return False
        return bool(
            self.due_date is not None
            and make_aware_gt(self.due_date).date() < today_gt()
        )
