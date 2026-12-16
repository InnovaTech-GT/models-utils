from sqlalchemy import (
    Column, String, Integer, BigInteger, Boolean, JSON, DateTime, Date, ForeignKey, Enum, text, Uuid, Float, SmallInteger, Text,
    Index, CheckConstraint, UniqueConstraint, func
)
from sqlalchemy.orm import relationship, Mapped, mapped_column

from database_utils.database import Base
from ..utils.timezone_utils import now_gt
from ..utils.client_code import generate_client_code

import enum
import uuid

class RecurrenceEnum(str, enum.Enum):
    DAILY = "DAILY"
    WEEKLY = "WEEKLY"
    MONTHLY = "MONTHLY"
    YEARLY = "YEARLY"


class RecurringOrderStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    INACTIVE = "INACTIVE"
    CANCELLED = "CANCELLED"


class OrderStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    CANCELLED = "CANCELLED"


class PaymentStatus(str, enum.Enum):
    """Stored payment state of an order. OVERDUE is never stored — it is
    computed (payment_status IN (PENDING, PARTIAL) AND due_date < today
    AND status = 'ACTIVE') and serialized as `is_overdue` on OrderOut."""
    PENDING = "PENDING"
    PARTIAL = "PARTIAL"
    PAID = "PAID"
    REFUNDED = "REFUNDED"


class OrderType(str, enum.Enum):
    RECURRING = "RECURRING"
    ONE_SHOT = "ONE_SHOT"
    INSTALLATION = "INSTALLATION"


class PaymentKind(str, enum.Enum):
    """Direction of a ledger row. amount_cents is always positive (unsigned);
    direction comes from the kind, never from the sign."""
    PAYMENT = "PAYMENT"
    REFUND = "REFUND"


class PaymentMethodType(str, enum.Enum):
    """Name avoids colliding with the existing PaymentMethod model (auth.py).
    LEGACY = money received outside Uplink: migration backfill
    (reference='LEGACY_BACKFILL', UI "Pago migrado / Migrated payment") and
    previous payments at a backdated create/back-fill (reference 'PREVIOUS',
    doc 78, UI "Pago previo"). Never user-pickable; reference immutable."""
    CASH = "CASH"
    TRANSFER = "TRANSFER"
    CARD = "CARD"
    DEPOSIT = "DEPOSIT"
    OTHER = "OTHER"
    LEGACY = "LEGACY"


class CustomFieldType(str, enum.Enum):
    TEXT = "TEXT"
    NUMBER = "NUMBER"
    EMAIL = "EMAIL"
    PHONE = "PHONE"
    URL = "URL"
    DATE = "DATE"
    BOOLEAN = "BOOLEAN"


class TaskJobKind(str, enum.Enum):
    """uplink-mobile tecnicos: what kind of field job a Task represents.
    Nullable — office/back-office tasks (not field jobs) leave it unset."""
    INSTALL = "INSTALL"
    FAULT = "FAULT"
    CHANGE = "CHANGE"
    REMOVE = "REMOVE"
    # tj1_task_job_kinds: the Figma "Tarea" chips have six types. SUSPEND and
    # REMOVE are pure work orders — they do NOT drive billing (that lives on
    # client_service), they only tell the technician what to go and do.
    SUSPEND = "SUSPEND"
    MAINTENANCE = "MAINTENANCE"
    # mi1_mobile_enum_labels: the tecnicos "Traslado" job (moving a client's
    # service to a new address).
    RELOCATION = "RELOCATION"
    # pa1 (doc 56): a technician reconnects a manual plan after payment.
    RECONNECT = "RECONNECT"
    # tt1 (doc 85, plan change orders): move a service to another plan. Set by
    # the backend plan-change builders only; a task_type may not carry it.
    PLAN_CHANGE = "PLAN_CHANGE"


class TaskLinkedObjectType(str, enum.Enum):
    CLIENT = "CLIENT"
    ORDER = "ORDER"
    # RECURRING_ORDER removed (ld1_legacy_drop): PG label stays, ld1 nulls rows using it.
    CLIENT_SERVICE = "CLIENT_SERVICE"
    INVENTORY_ITEM = "INVENTORY_ITEM"
    # NETWORK_NODE removed (Cycle 2 D6, revision c2d_graph_removal): the PG enum
    # VALUE is permanent (Postgres cannot DROP a enum label) but the Python
    # member is gone — c2d nulls every task/task_template row referencing it
    # BEFORE this member disappears, so no row is left unreadable.


class ServiceAvailability(str, enum.Enum):
    UNKNOWN = "UNKNOWN"
    SERVICEABLE = "SERVICEABLE"
    NOT_SERVICEABLE = "NOT_SERVICEABLE"
    SURVEY_REQUIRED = "SURVEY_REQUIRED"


# InstallationStatus enum + client.installation_status/installation_date
# REMOVED (revision cf1_drop_client_install_fields): a single stored
# per-client install state is ambiguous under multi-service and was a stale
# display cache — the truth lives on client_service.install_state (nc2a) and
# adoption attestation (ba1, doc 30). Clients list/detail now derive
# services_total/services_installed counts in backend-erp.


# Many-to-many link between Task and User (assignees), mapped as a model like the rest.
# tk2_task_links: the Figma edit form assigns a technician AND a collector to
# the same task, so the pair (task, user) needs a role. PK stays
# (task_id, user_id) — one user holds one role on a task. Legacy rows are NULL
# and are read as technicians.
TASK_ASSIGNEE_ROLES = ("TECHNICIAN", "COLLECTOR")

class TaskAssignee(Base):
    """One user on one task, with the role they hold there (see above)."""
    __tablename__ = "task_assignee"
    __table_args__ = (
        CheckConstraint(
            "role IS NULL OR role IN ('TECHNICIAN','COLLECTOR')",
            name="ck_task_assignee_role",
        ),
    )

    task_id = Column(Uuid, ForeignKey("task.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(Uuid, ForeignKey("user.id", ondelete="CASCADE"), primary_key=True)
    role = Column(String(20), nullable=True)


class ClientGroup(Base):
    """A tenant-defined client group (doc 68 §1, revision cg1_client_groups).
    One group per client (`client.client_group_id`). Its policy overrides the
    tenant's DunningSettings for its members: `auto_suspension_mode` NULL =
    the tenant's mode; `min_overdue_orders` NULL = the tenant's threshold, and
    a value only adds grace (backend-erp applies max(group, tenant)). The rule
    is evaluated in backend-erp services/dunning.py only. `color` is a palette
    key, never a hex value."""
    __tablename__ = "client_group"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now_gt, onupdate=now_gt)
    name = Column(String(60), nullable=False)
    color = Column(String(10), nullable=False, default="grey", server_default="grey")
    auto_suspension_mode = Column(String(10), nullable=True)  # OFF | REPORT | ON
    min_overdue_orders = Column(Integer, nullable=True)

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)

    __table_args__ = (
        UniqueConstraint("company_id", "name", name="uq_client_group_company_name"),
        CheckConstraint("color IN ('grey', 'blue', 'green', 'yellow', 'red')", name="ck_client_group_color"),
        CheckConstraint("auto_suspension_mode IN ('OFF', 'REPORT', 'ON')", name="ck_client_group_mode"),
        CheckConstraint("min_overdue_orders >= 1", name="ck_client_group_min"),
    )


class Client(Base):
    __tablename__ = "client"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    name = Column(String, nullable=False)
    tax_id = Column(String, nullable=True)
    address = Column(String, nullable=True)
    phone = Column(String, nullable=True)
    email = Column(String, nullable=True)
    contact = Column(String, nullable=True)
    observations = Column(String, nullable=True)

    # ISP fields (ADR-004): queried subscriber data promoted to columns.
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    gps_precision_m = Column(Float, nullable=True)
    service_availability = Column(
        Enum(ServiceAvailability), nullable=False,
        default=ServiceAvailability.UNKNOWN, server_default='UNKNOWN'
    )
    # pd1: the client's usual payment day of month (1..31); NULL = unknown.
    payment_day = Column(SmallInteger, nullable=True)
    # cc1: short per-company unique id (legacy "CO0648" or a random 6-char
    # code), overrideable by the office. The DB also defaults it
    # (client_code_generate(), Alembic-only) for writers that predate it.
    code = Column(String(16), nullable=False, default=generate_client_code)
    # installation_status/installation_date dropped (cf1): install truth is
    # per-service (client_service.install_state); lists derive count rollups.

    # Figma redesign PR 3 (cl1). `dpi` is the Guatemalan CUI — nullable, since
    # every legacy row has none and the xlsx import may leave it empty; the
    # unique index below is PARTIAL for exactly that reason (unlimited NULLs,
    # unique per company where set, same DPI allowed across companies).
    # deactivated_at NULL = active (Actuales tab), NOT NULL = Histórico and
    # the "Fecha de baja" column.
    dpi = Column(String, nullable=True)
    deactivated_at = Column(DateTime(timezone=True), nullable=True)
    deactivation_reason = Column(String, nullable=True)

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)
    advisor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    assigned_technician_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    # cg1 (doc 68 §1): NULL = no group = the tenant's dunning settings.
    client_group_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("client_group.id", ondelete="SET NULL"), nullable=True)

    # Relationships
    company = relationship("Company", back_populates="clients")
    # Viewonly and company-scoped (defence in depth): a client_group_id that
    # names another tenant's group reads as no group. Writes set client_group_id.
    client_group = relationship(
        "ClientGroup",
        primaryjoin="and_(foreign(Client.client_group_id) == ClientGroup.id, "
                    "Client.company_id == ClientGroup.company_id)",
        viewonly=True,
        lazy="select",
    )
    advisor = relationship("User", back_populates="clients", foreign_keys=[advisor_id])
    assigned_technician = relationship("User", foreign_keys=[assigned_technician_id])
    services = relationship("ClientService", back_populates="client", cascade="all, delete-orphan")
    equipment = relationship("InventoryItem", back_populates="client")
    # DATA-1: NO delete-orphan cascade on orders/recurring_orders. The FK is
    # ondelete=SET NULL by design (an order/recurring order outlives its client),
    # and delete_client blocks deletion while orders exist. A delete-orphan cascade
    # here would silently destroy a client's entire order + invoice history.
    orders = relationship("Order", back_populates="client")
    custom_field_values = relationship("ClientCustomFieldValue", back_populates="client", cascade="all, delete-orphan")

    __table_args__ = (
        # cl1. Partial so the (many) NULL-dpi rows never collide.
        Index("uq_client_company_dpi", "company_id", "dpi", unique=True,
              postgresql_where=text("dpi IS NOT NULL")),
        # Both list tabs filter company_id + deactivated_at IS [NOT] NULL.
        Index("ix_client_company_active", "company_id", "deactivated_at"),
        CheckConstraint("payment_day IS NULL OR (payment_day BETWEEN 1 AND 31)", name="ck_client_payment_day_range"),
        # cc1: case-insensitive unique per company (codes are stored upper).
        Index("uq_client_company_code", "company_id", text("upper(code)"), unique=True),
        Index("ix_client_client_group", "client_group_id"),
    )


class Order(Base):
    __tablename__ = "order"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    due_date = Column(DateTime(timezone=True), nullable=True)  # When the order is due (optional for regular orders, calculated for recurring)
    payment_date = Column(DateTime(timezone=True), nullable=True)  # When the order was paid (automatically set when paid=True)
    total = Column(Float, nullable=False)
    # Money-in-cents (Cycle 1 dual-write; Float `total` drops in Cycle 2).
    # Nullable, NO server_default (doc 16 §1 — a default would silently corrupt
    # revenue and defeat the IS NULL backfill guards). NOT NULL arrives in R4.
    total_cents = Column(BigInteger, nullable=True)
    paid = Column(Boolean, nullable=False)
    status = Column(Enum(OrderStatus), nullable=False, default=OrderStatus.ACTIVE, server_default='ACTIVE')
    order_type = Column(Enum(OrderType), nullable=False, default=OrderType.ONE_SHOT, server_default='ONE_SHOT')
    # Single writer: backend-erp services/payment_service.py. Nothing else ever
    # writes paid / payment_status / payment_date (workflow engine denylist).
    payment_status = Column(
        Enum(PaymentStatus), nullable=False,
        default=PaymentStatus.PENDING, server_default='PENDING'
    )

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("client.id", ondelete="SET NULL"), nullable=True)
    client_service_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("client_service.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # Relationships
    company = relationship("Company", back_populates="orders")
    client = relationship("Client", back_populates="orders")
    invoices = relationship("Invoice", back_populates="order", cascade="all, delete-orphan")
    order_items = relationship("OrderItem", back_populates="order", cascade="all, delete-orphan")
    # Append-only ledger — NO delete-orphan cascade, ever (doc 16 §2.2). The
    # payment.order_id FK is ondelete=RESTRICT: the DB refuses to delete an
    # order that has money history.
    payments = relationship("Payment", back_populates="order")

    __table_args__ = (
        # PERF-1: serves the hot "overdue / delayed-unpaid" dashboard query
        # (company_id + paid=false + status=ACTIVE + due_date).
        Index(
            "ix_order_company_overdue",
            "company_id",
            "due_date",
            postgresql_where=text("paid = false AND status = 'ACTIVE'"),
        ),
        # At most one live INSTALLATION order per client_service (workflow
        # CREATE_ORDER dedupe backstop). Created by revision R-I1
        # (c1e_install_actions, installation-flow branch) — declared here so
        # the model matches the DB post-compose and autogenerate never
        # proposes dropping it.
        Index(
            "uq_order_installation_per_service",
            "client_service_id",
            unique=True,
            postgresql_where=text("order_type = 'INSTALLATION' AND status <> 'CANCELLED'"),
        ),
        # At most one non-cancelled RECURRING order per (client_service_id,
        # due_date) — the client_service-native dedupe backstop that
        # is the sole recurring-billing dedupe backstop (the legacy
        # uq_order_active_recurring_due_date was dropped by ld1_legacy_drop).
        # Declared here so the model matches the DB post-compose and
        # autogenerate never proposes dropping it.
        Index(
            "uq_order_recurring_service_due",
            "client_service_id",
            "due_date",
            unique=True,
            postgresql_where=text("status <> 'CANCELLED' AND order_type = 'RECURRING' AND client_service_id IS NOT NULL"),
        ),
        # pm1: the Pagos client-account aggregate (GET /clients/{id}/account)
        # and the per-page `client_account` annotation on GET /orders/ group a
        # tenant's orders by client. company_id alone made that a full scan of
        # the company's ledger.
        Index("ix_order_company_client", "company_id", "client_id"),
        # mi2: the cobros "Pendientes" list (GET /collections/receivables) —
        # every open, unpaid or partly paid order of the company by due date.
        Index(
            "ix_order_open_receivables",
            "company_id",
            "due_date",
            postgresql_where=text("status = 'ACTIVE' AND payment_status IN ('PENDING','PARTIAL')"),
        ),
    )


class OrderItem(Base):
    __tablename__ = "order_item"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    order_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("order.id", ondelete="CASCADE"), nullable=False)
    # Cycle 2 D1 (entity merge): the ServicePlan this line bills. SET NULL —
    # deleting a plan must never destroy billed history.
    service_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("service_plan.id", ondelete="SET NULL"), nullable=True
    )
    quantity = Column(Integer, nullable=False)
    # Price/name snapshots at order time. Nullable so "missing snapshot"
    # (pre-backfill history) is distinguishable from "free item"; app-level
    # required for all new rows.
    unit_price_cents = Column(BigInteger, nullable=True)
    product_name = Column(String, nullable=True)

    # Relationships
    order = relationship("Order", back_populates="order_items")
    service_plan = relationship("ServicePlan")

    __table_args__ = (
        Index("ix_order_item_service_plan", "service_plan_id"),
        # sec1_quantity_checks (security audit #68): backstop for writers that
        # bypass the schemas (xlsx import, catalog_resolution).
        CheckConstraint("quantity >= 1", name="ck_order_item_quantity_positive"),
    )


class Invoice(Base):
    __tablename__ = "invoice"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    issue_date = Column(DateTime(timezone=True), nullable=False)
    subtotal = Column(Float, nullable=False)
    tax = Column(Float, nullable=False)
    total = Column(Float, nullable=False)
    # Money-in-cents shadow columns (Cycle 1 dual-write; Floats drop in Cycle 2).
    # Nullable, no server_default; NOT NULL arrives in R4. Identity invariant:
    # subtotal_cents + tax_cents == total_cents (backfill derives subtotal).
    subtotal_cents = Column(BigInteger, nullable=True)
    tax_cents = Column(BigInteger, nullable=True)
    total_cents = Column(BigInteger, nullable=True)
    details = Column(JSON, nullable=False)
    is_valid = Column(Boolean, nullable=False, default=True)

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)
    # NOTE (doc 16 §2.2): CASCADE -> RESTRICT and removal of Order.invoices
    # delete-orphan cascade are deferred to R4 (the app delete guard covers the
    # window).
    order_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("order.id", ondelete="CASCADE"), nullable=False)

    # Relationships
    company = relationship("Company", back_populates="invoices")
    order = relationship("Order", back_populates="invoices")

    __table_args__ = (
        # At most one valid invoice per order. Created in revision R3
        # (c1c_payment_ledger), after R2 remediates any historical duplicates.
        Index(
            "uq_invoice_order_valid",
            "order_id",
            unique=True,
            postgresql_where=text("is_valid"),
        ),
    )


class Payment(Base):
    """Append-only tenant-money ledger. Never UPDATE/DELETE; corrections are
    REFUND rows (reverses_payment_id -> the original PAYMENT). Doc 16 §2.1."""
    __tablename__ = "payment"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)

    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # RESTRICT: DB-level guard — an order with money history cannot be deleted.
    order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("order.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # Stamped on the settling payment (the one that transitions the order to PAID).
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("invoice.id", ondelete="SET NULL"), nullable=True
    )
    kind = Column(Enum(PaymentKind), nullable=False)
    amount_cents = Column(BigInteger, nullable=False)  # always positive (CHECK)
    method = Column(
        Enum(PaymentMethodType), nullable=False,
        default=PaymentMethodType.OTHER, server_default='OTHER'
    )
    reference = Column(String, nullable=True)  # receipt / transfer id / 'LEGACY_BACKFILL'
    paid_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    received_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    # REFUND -> original PAYMENT. RESTRICT: a refunded payment cannot vanish.
    reverses_payment_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("payment.id", ondelete="RESTRICT"), nullable=True
    )
    notes = Column(String, nullable=True)
    # pi1_payment_idem: offline-write safety for uplink-mobile cobros — the
    # client generates this once per collection attempt and retries send it
    # unchanged; PaymentService check-then-insert / catches the unique
    # violation on (company_id, idempotency_key) and returns the existing
    # row instead of double-recording money. `received_by` above already
    # covers "collected_by" for cash-cut aggregation — no new column needed.
    idempotency_key = Column(String, nullable=True)
    # mi2: one POST /collections/payments call spread across several unpaid
    # orders writes one row per order, all sharing this id (no batch table).
    allocation_id = Column(Uuid, nullable=True)
    # mi2: the collector's cash box this payment landed in, stamped
    # server-side — cash totals read this column, never a paid_at window
    # (offline payments sync late and would fall outside it).
    cash_session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("cash_session.id", ondelete="SET NULL"), nullable=True
    )

    # Relationships
    order = relationship("Order", back_populates="payments")
    invoice = relationship("Invoice")
    receiver = relationship("User", foreign_keys=[received_by])
    reverses_payment = relationship("Payment", remote_side=[id])

    __table_args__ = (
        CheckConstraint("amount_cents > 0", name="ck_payment_amount_positive"),
        CheckConstraint(
            "(kind = 'PAYMENT') = (reverses_payment_id IS NULL)",
            name="ck_payment_refund_link",
        ),
        Index("ix_payment_company_order", "company_id", "order_id"),
        Index("ix_payment_company_paid_at", "company_id", "paid_at"),
        Index("ix_payment_company_allocation", "company_id", "allocation_id"),
        Index("ix_payment_cash_session", "cash_session_id"),
        # cobros "Cobradas" tab: my payments, newest first.
        Index("ix_payment_company_received_paid", "company_id", "received_by", paid_at.desc()),
        Index(
            "uq_payment_company_idem",
            "company_id", "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )


# pv1_payment_void_request (CB-09): a collector/office asks to void a payment, an
# approver decides. Mirrored byte-for-byte by the revision
# (tests/test_payment_void_models.py).
VOID_REASON_CODES = ("WRONG_CLIENT", "WRONG_AMOUNT", "DUPLICATE", "OTHER")
VOID_STATUSES = ("PENDING", "APPROVED", "REJECTED", "CANCELLED")
VOID_CHANNELS = ("web", "mobile", "telegram")
VOID_REASON_LEN_CHECK = "length(trim(reason)) >= 3"


def _in_check(column, values):
    return f"{column} IN (" + ",".join(f"'{v}'" for v in values) + ")"


class PaymentVoidRequest(Base):
    """A request to void (refund in full) one PAYMENT row. The ledger stays
    append-only: approval writes the REFUND row (`refund_payment_id`). At most
    one PENDING request per payment (`uq_payment_void_request_pending`)."""
    __tablename__ = "payment_void_request"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)
    order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("order.id", ondelete="RESTRICT"), nullable=False)
    payment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("payment.id", ondelete="RESTRICT"), nullable=False)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    channel = Column(String(10), nullable=False, default="web", server_default="web")
    reason_code = Column(String(16), nullable=False)
    reason = Column(String(500), nullable=False)
    status = Column(String(10), nullable=False, default="PENDING", server_default="PENDING")
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    review_note = Column(String(500), nullable=True)
    refund_payment_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("payment.id", ondelete="SET NULL"), nullable=True)

    order = relationship("Order", foreign_keys=[order_id])
    payment = relationship("Payment", foreign_keys=[payment_id])
    requester = relationship("User", foreign_keys=[requested_by])
    reviewer = relationship("User", foreign_keys=[reviewed_by])
    refund_payment = relationship("Payment", foreign_keys=[refund_payment_id])

    __table_args__ = (
        CheckConstraint(_in_check("reason_code", VOID_REASON_CODES),
                        name="ck_payment_void_request_reason_code"),
        CheckConstraint(_in_check("status", VOID_STATUSES), name="ck_payment_void_request_status"),
        CheckConstraint(_in_check("channel", VOID_CHANNELS), name="ck_payment_void_request_channel"),
        CheckConstraint(VOID_REASON_LEN_CHECK, name="ck_payment_void_request_reason_len"),
        Index("uq_payment_void_request_pending", "payment_id", unique=True,
              postgresql_where=text("status = 'PENDING'"),
              sqlite_where=text("status = 'PENDING'")),
        Index("ix_payment_void_request_company_status", "company_id", "status", "created_at"),
    )


class CustomFieldDefinition(Base):
    __tablename__ = "custom_field_definition"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)

    field_name = Column(String, nullable=False)  # The human-readable label
    field_key = Column(String, nullable=False)  # The unique identifier (e.g., "ip_address")
    field_type = Column(Enum(CustomFieldType), nullable=False)
    is_required = Column(Boolean, nullable=False, default=False)
    display_order = Column(Integer, nullable=False, default=0)

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)

    # Relationships
    company = relationship("Company", back_populates="custom_field_definitions")
    client_values = relationship("ClientCustomFieldValue", back_populates="field_definition", cascade="all, delete-orphan")


class ClientCustomFieldValue(Base):
    __tablename__ = "client_custom_field_value"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)

    value = Column(String, nullable=True)  # All types stored as string

    client_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("client.id", ondelete="CASCADE"), nullable=False)
    field_definition_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("custom_field_definition.id", ondelete="CASCADE"), nullable=False)

    # Relationships
    client = relationship("Client", back_populates="custom_field_values")
    field_definition = relationship("CustomFieldDefinition", back_populates="client_values")


# ts1_task_status: the fixed task status that replaces the per-tenant columns.
# PENDING = no technician yet, ASSIGNED = has a technician (both derived from
# the assignment, see utils/task_status.py), IN_PROGRESS and DONE are set
# explicitly. Mirrored byte-for-byte by the revision; pinned by
# tests/test_task_status.py.
# tt1_task_types widens it with CANCELLED (closed like DONE, never reopened).
TASK_STATUSES = ("PENDING", "ASSIGNED", "IN_PROGRESS", "DONE", "CANCELLED")
_TASK_STATUS_CHECK = "status IN ('PENDING','ASSIGNED','IN_PROGRESS','DONE','CANCELLED')"

# nm1_network_managed (doc 71 §4.1): what an office task asks the back office
# to do on the network for an unmanaged service, or RUN_BY_HAND (a failed run
# closed by hand). A CHECK-constrained string, never a PG enum; the CHECK also
# forces job_kind NULL, so an office task can never reach dispatch or tecnicos.
# tt1 (doc 85): NETWORK_PLAN_CHANGE = a plan change the system lane could not run.
# ot1 (OT-03): TERMINATE_REQUESTED = a closed REMOVE order left a live service
# behind; the office terminates it.
OFFICE_ACTIONS = ("NETWORK_CUT", "NETWORK_RECONNECT", "NETWORK_REMOVE", "NETWORK_SWAP",
                  "RUN_BY_HAND", "NETWORK_PLAN_CHANGE", "TERMINATE_REQUESTED")
_OFFICE_ACTION_CHECK = (
    "office_action IS NULL OR (office_action IN ("
    + ",".join(f"'{a}'" for a in OFFICE_ACTIONS)
    + ") AND job_kind IS NULL)"
)

# tt1 (doc 85): a plan-change order carries its target plan. COALESCE: a bare
# `job_kind = 'PLAN_CHANGE' OR office_action = ...` is NULL (passes) when both are NULL.
_TASK_TARGET_PLAN_CHECK = (
    "target_service_plan_id IS NULL OR COALESCE(CAST(job_kind AS TEXT), '') = 'PLAN_CHANGE' "
    "OR COALESCE(office_action, '') = 'NETWORK_PLAN_CHANGE'"
)


class TaskType(Base):
    """tt1_task_types (doc 86d): a per-tenant subtype of a fixed TaskJobKind
    ("Falla de internet" under FAULT). `task.job_kind` stays equal to
    `job_kind` here (set by the backend from the type). job_kind is a plain
    string validated against TaskJobKind (CHECK in the revision); PLAN_CHANGE
    is refused by the schema."""
    __tablename__ = "task_type"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now_gt, onupdate=now_gt)
    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)
    key = Column(String(40), nullable=False)
    name = Column(String(80), nullable=False)
    job_kind = Column(String(20), nullable=False)
    requires_reason = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    active = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    position = Column(Integer, nullable=False, default=0, server_default="0")

    __table_args__ = (
        UniqueConstraint("company_id", "key", name="uq_task_type_company_key"),
        CheckConstraint(
            "job_kind IN (" + ",".join(
                f"'{k.value}'" for k in TaskJobKind if k is not TaskJobKind.PLAN_CHANGE) + ")",
            name="ck_task_type_job_kind"),
    )


class Task(Base):
    __tablename__ = "task"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now_gt, onupdate=now_gt)
    name = Column(String, nullable=False)
    description = Column(String, nullable=True)
    position = Column(Integer, nullable=False, default=0)
    due_date = Column(DateTime(timezone=True), nullable=True)
    time_spent_minutes = Column(Integer, nullable=True)
    linked_object_type = Column(Enum(TaskLinkedObjectType), nullable=True)
    linked_object_id = Column(Uuid, nullable=True)
    # uplink-mobile tecnicos (tc1_task_closeout): field-job scheduling.
    # Both nullable — office tasks never set them.
    scheduled_date = Column(Date, nullable=True)
    job_kind = Column(Enum(TaskJobKind), nullable=True)
    status = Column(String(20), nullable=False, default="PENDING", server_default="PENDING")
    # dr1_task_route_sequence: the stop's order in its technician's route for
    # scheduled_date, written by the dispatch ETL (POST /dispatch/routes).
    # NULL = not routed. Not the board order: that is `position`, which
    # move/reorder renumber. ix_task_company_scheduled_date covers the reads.
    route_sequence = Column(Integer, nullable=True)
    # tl1_task_location (doc 46): the task's own reference point (where the
    # technician drives to). NULL = derived (client, then device for
    # non-INSTALL, then the planned parent) — see backend-erp
    # utils/tasks.reference_point. Both or neither: ck_task_location lives in
    # the revision only (SQLite create_all in consumers).
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    # mi2_mobile_field_ops: field-job timestamps (set when the status becomes
    # IN_PROGRESS / DONE) and the technician's per-step progress, keyed by the
    # app's step id: {"pickupOnu": {"done": true, "at": "...", ...}, ...}.
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    step_progress = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    # nm1_network_managed (doc 71 §4.1). office_action: OFFICE_ACTIONS or NULL
    # (ck_task_office_action). provisioning_run_id: the run a RUN_BY_HAND task
    # closes. completed_by / completion_note: who closed the task and why
    # (stamped by backend task_status.on_status_change; generic, any task).
    # None of them is on a Create/Update schema here.
    office_action = Column(String(20), nullable=True)
    provisioning_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("provisioning_run.id", ondelete="SET NULL"), nullable=True, index=True)
    completed_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    completion_note = Column(String(500), nullable=True)
    # tt1_task_types: the tenant's subtype of job_kind, and the reason the type
    # (requires_reason) or a cancel asks for.
    task_type_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("task_type.id", ondelete="SET NULL"), nullable=True, index=True)
    reason = Column(String(500), nullable=True)
    # tt1 (doc 85): the plan a PLAN_CHANGE / NETWORK_PLAN_CHANGE order moves to.
    target_service_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("service_plan.id", ondelete="RESTRICT"), nullable=True, index=True)

    # tk2_task_links (doc 04 §2.3): the Figma form writes client + service +
    # device + parent node SIMULTANEOUSLY, which the single polymorphic
    # linked_object_type/linked_object_id pair cannot hold. These explicit FKs
    # are the source of truth for everything the Ordenes de Trabajo page
    # reads; linked_object_* is kept in sync as a derived compat field for the
    # mobile app, the xlsx export and existing consumers.
    #   address: written ONLY when "Utilizar la direccion principal del
    #   cliente" is unchecked — display is `task.address or client.address`.
    #   inventory_item_id: planning intent ("the technician should install
    #   THIS unit"), not the provisioning truth. NULL = pick from the warehouse.
    client_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("client.id", ondelete="SET NULL"), nullable=True)
    client_service_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("client_service.id", ondelete="SET NULL"), nullable=True)
    # RESTRICT: device_category is a platform-global, admin-curated table —
    # deleting a category out from under open work orders is a data bug, not a
    # cascade.
    device_category_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("device_category.id", ondelete="RESTRICT"), nullable=True)
    inventory_item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("inventory_item.id", ondelete="SET NULL"), nullable=True)
    parent_item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("inventory_item.id", ondelete="SET NULL"), nullable=True)
    # oa1_task_onu_auto_assigned (doc 45): True when inventory_item_id was
    # chosen by the server (custody-first / warehouse FIFO). Auto picks are
    # re-evaluated when the technician changes; manual picks (office, mobile
    # create, field swap) never are.
    onu_auto_assigned = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    address = Column(String, nullable=True)

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)

    # Relationships
    company = relationship("Company", back_populates="tasks")
    creator = relationship("User", foreign_keys=[created_by])
    assignees = relationship("User", secondary="task_assignee")
    closeout = relationship("TaskCloseout", back_populates="task", uselist=False, cascade="all, delete-orphan")
    # lazy select: list endpoints must joinedload it.
    task_type = relationship("TaskType", foreign_keys=[task_type_id])
    client = relationship("Client", foreign_keys=[client_id])
    client_service = relationship("ClientService", foreign_keys=[client_service_id])
    device_category = relationship("DeviceCategory", foreign_keys=[device_category_id])
    # Two FKs into the same table: foreign_keys= is mandatory or SQLAlchemy
    # cannot pick a join condition.
    inventory_item = relationship("InventoryItem", foreign_keys=[inventory_item_id])
    parent_item = relationship("InventoryItem", foreign_keys=[parent_item_id])
    materials = relationship("TaskMaterial", back_populates="task", cascade="all, delete-orphan")

    __table_args__ = (
        # tecnicos "today" screen filter (routers/tasks.py `assignee_id` +
        # `scheduled_date` query per doc). Partial: most tasks never set it.
        Index(
            "ix_task_company_scheduled_date",
            "company_id", "scheduled_date",
            postgresql_where=text("scheduled_date IS NOT NULL"),
        ),
        # tk2: the three predicates the redesigned list/KPI queries always add
        # on top of company_id — client search, the type chips, due-date sort.
        Index("ix_task_company_client", "company_id", "client_id"),
        Index("ix_task_company_job_kind", "company_id", "job_kind"),
        Index("ix_task_company_due_date", "company_id", "due_date"),
        Index("ix_task_company_status", "company_id", "status"),
        CheckConstraint(_TASK_STATUS_CHECK, name="ck_task_status"),
        CheckConstraint(_OFFICE_ACTION_CHECK, name="ck_task_office_action"),
        CheckConstraint(_TASK_TARGET_PLAN_CHECK, name="ck_task_target_plan"),
    )


class TaskMaterial(Base):
    """mi2: materials a technician reports for a task, one row per device
    type. `quantity` is in device_type.unit (integer metres for fiber).
    Consumption against the technician's lots happens once, when the task
    becomes DONE: consumed_quantity is what was actually taken from stock,
    shortfall is what the technician's stock could not cover."""
    __tablename__ = "task_material"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now_gt, onupdate=now_gt)
    quantity = Column(Integer, nullable=False)
    consumed_quantity = Column(Integer, nullable=False, default=0, server_default="0")
    shortfall = Column(Integer, nullable=False, default=0, server_default="0")
    consumed_at = Column(DateTime(timezone=True), nullable=True)

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False)
    task_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("task.id", ondelete="CASCADE"), nullable=False)
    device_type_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("device_type.id", ondelete="RESTRICT"), nullable=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)

    task = relationship("Task", back_populates="materials")
    device_type = relationship("DeviceType")

    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_task_material_quantity_positive"),
        UniqueConstraint("task_id", "device_type_id", name="uq_task_material_task_type"),
        Index("ix_task_material_company_task", "company_id", "task_id"),
    )


class TaskTemplate(Base):
    __tablename__ = "task_template"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now_gt, onupdate=now_gt)
    name = Column(String, nullable=False)
    task_name = Column(String, nullable=False)
    description = Column(String, nullable=True)
    due_date_offset_days = Column(Integer, nullable=True)
    default_assignee_ids = Column(JSON, nullable=True)
    linked_object_type = Column(Enum(TaskLinkedObjectType), nullable=True)

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)

    # Relationships
    company = relationship("Company", back_populates="task_templates")
    creator = relationship("User", foreign_keys=[created_by])


class IntegrationAuthType(str, enum.Enum):
    NONE = "NONE"
    API_KEY = "API_KEY"
    BEARER_TOKEN = "BEARER_TOKEN"
    BASIC_AUTH = "BASIC_AUTH"


class Integration(Base):
    __tablename__ = "integration"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now_gt, onupdate=now_gt)
    name = Column(String, nullable=False)
    description = Column(String, nullable=True)
    base_url = Column(String, nullable=False)
    auth_type = Column(Enum(IntegrationAuthType), nullable=False, default=IntegrationAuthType.NONE)
    credentials = Column(JSON, nullable=True)
    # Credentials format per auth_type:
    # API_KEY:       {"header_name": "X-API-Key", "api_key": "sk-..."}
    # BEARER_TOKEN:  {"token": "eyJ..."}
    # BASIC_AUTH:    {"username": "admin", "password": "..."}
    # fg1: disabled integrations keep their credentials but are refused by
    # every consumer (provisioning job create + worker). provider = optional
    # well-known tag for branded UI cards: "WHATSAPP_BUSINESS", "RECURRENTE"
    # or "TELEGRAM_BOT" (schemas.integration.IntegrationProvider).
    enabled = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    provider = Column(String, nullable=True)
    # ch1: menu_enabled=false keeps the channel silent for unsolicited messages
    # (doc 65 D38). is_default is only written by an explicit "use as default";
    # the backend computes the effective default (flagged enabled row, else the
    # oldest enabled one of the type).
    menu_enabled = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    is_default = Column(Boolean, nullable=False, default=False, server_default=text("false"))

    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # Relationships
    company = relationship("Company", back_populates="integrations")


class IntegrationInterest(Base):
    """ii1 (doc 65 D33): a tenant's "Me interesa" on a coming-soon provider, or a
    "Sugerir" (provider NULL + note). One row per (company, type, provider); a
    repeat click bumps updated_at and keeps created_at."""
    __tablename__ = "integration_interest"
    __table_args__ = (
        Index("uq_integration_interest", "company_id", "type", func.coalesce(text("provider"), ""), unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now_gt, onupdate=now_gt)
    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    provider = Column(String(32), nullable=True)
    type = Column(String(16), nullable=False)
    note = Column(String(500), nullable=True)


class ClientChat(Base):
    """ch1 (doc 65 §6.4): the chat (WhatsApp number / Telegram chat_id) a client
    verified from, per Conversation integration. A household chat may link to
    several clients, hence UNIQUE (client_id, integration_id, address)."""
    __tablename__ = "client_chat"
    __table_args__ = (
        Index("uq_client_chat", "client_id", "integration_id", "address", unique=True),
        Index("ix_client_chat_address", "integration_id", "address"),
        Index("ix_client_chat_company_client", "company_id", "client_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now_gt, onupdate=now_gt)
    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    client_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("client.id", ondelete="CASCADE"), nullable=False
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("integration.id", ondelete="CASCADE"), nullable=False
    )
    address = Column(String(64), nullable=False)
    username = Column(String(64), nullable=True)  # Telegram public @, for t.me links
    verified_at = Column(DateTime(timezone=True), nullable=True)
    last_inbound_at = Column(DateTime(timezone=True), nullable=True)


# --- uplink-mobile integration (2026-08-18) -------------------------------
# uf1_uploaded_file / rs1_route_cash / tc1_task_closeout. Backs `apps/cobros`
# (collection routes + cash cuts) and `apps/tecnicos` (task closeout
# evidence). See docs/superpowers/plans/2026-08-18-uplink-mobile-real-data-
# integration.md "Backend & DB Changes".

class UploadedFileOwnerType(str, enum.Enum):
    TASK_CLOSEOUT = "TASK_CLOSEOUT"
    COLLECTION_VISIT = "COLLECTION_VISIT"
    CASH_SESSION = "CASH_SESSION"
    # pm1: payment evidence ("Comprobante"). owner_id = payment.id, kind =
    # PHOTO (PDFs ride PHOTO too — a second kind buys the UI nothing).
    PAYMENT = "PAYMENT"
    # pl2: a transfer receipt a subscriber sent for an online payment link that
    # is not confirmed yet. owner_id = payment_link.id, kind = PHOTO (PDFs too).
    # Evidence for the office only: it never marks anything as paid.
    PAYMENT_LINK = "PAYMENT_LINK"


class UploadedFileKind(str, enum.Enum):
    PHOTO = "PHOTO"
    SIGNATURE = "SIGNATURE"


class UploadedFile(Base):
    """Shared polymorphic file store (photos/signatures) for mobile closeout
    evidence. Reuses the linked_object_type/linked_object_id pattern already
    established on Task (owner_type/owner_id here). Storage is a Railway
    volume — storage_key is a relative path, not a URL.
    `# ponytail: single-instance volume storage, not multi-replica-safe —
    move storage_key's backing implementation to S3-compatible object
    storage the moment backend-erp scales to >1 replica.`"""
    __tablename__ = "uploaded_file"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    owner_type = Column(Enum(UploadedFileOwnerType), nullable=False)
    owner_id = Column(Uuid, nullable=False)
    kind = Column(Enum(UploadedFileKind), nullable=False)
    storage_key = Column(String, nullable=False)
    content_type = Column(String, nullable=False)
    size_bytes = Column(Integer, nullable=False)
    # mi2: offline outbox replay key — a retried upload returns the row it
    # already created instead of storing the file twice.
    idempotency_key = Column(String(80), nullable=True)

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)

    # Relationships
    company = relationship("Company", back_populates="uploaded_files")
    uploader = relationship("User", foreign_keys=[uploaded_by])

    __table_args__ = (
        Index("ix_uploaded_file_owner", "owner_type", "owner_id"),
        Index(
            "uq_uploaded_file_company_idem",
            "company_id", "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )


class CollectionRouteStatus(str, enum.Enum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"


class RouteStopStatus(str, enum.Enum):
    PENDING = "PENDING"
    VISITED = "VISITED"
    NO_CONTACT = "NO_CONTACT"


class CollectionVisitOutcome(str, enum.Enum):
    PAID = "PAID"
    PARTIAL = "PARTIAL"
    NO_CONTACT = "NO_CONTACT"


class CollectionVisitCode(str, enum.Enum):
    """Values are the strings cobros sends as-is (camelCase): they match
    uplink-mobile apps/cobros/src/store/types.ts VISIT_REASONS (the outbox's
    RouteVisitCode plus 'promise', which goes by direct POST)."""
    NO_ONE_HOME = "noOneHome"
    NO_MONEY = "noMoney"
    PROMISE = "promise"
    REFUSED = "refused"
    COMPLAINT = "complaint"
    MOVED = "moved"


class CashSessionStatus(str, enum.Enum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    # mi1: the closed box's cash was handed in at the bank (slip photo in
    # deposit_slip_photo_id). Terminal — nothing is left on hand.
    DEPOSITED = "DEPOSITED"
    # cr1 (admin reviews the box): the collector SUBMITs counted cash + deposit
    # slip; an admin APPROVEs (terminal, "Cerrada") or REJECTs (back to the
    # collector, who re-submits). CLOSED/DEPOSITED stay readable for legacy rows.
    SUBMITTED = "SUBMITTED"
    REJECTED = "REJECTED"
    APPROVED = "APPROVED"


class CollectionRoute(Base):
    __tablename__ = "collection_route"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    route_date = Column(Date, nullable=False)
    status = Column(Enum(CollectionRouteStatus), nullable=False, default=CollectionRouteStatus.OPEN, server_default='OPEN')

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)
    collector_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("user.id", ondelete="RESTRICT"), nullable=False, index=True)

    # Relationships
    company = relationship("Company", back_populates="collection_routes")
    collector = relationship("User", foreign_keys=[collector_id])
    stops = relationship("RouteStop", back_populates="route", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_collection_route_company_date", "company_id", "route_date"),
    )


class RouteStop(Base):
    __tablename__ = "route_stop"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    sequence = Column(Integer, nullable=False, default=0)
    status = Column(Enum(RouteStopStatus), nullable=False, default=RouteStopStatus.PENDING, server_default='PENDING')

    route_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("collection_route.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("client.id", ondelete="CASCADE"), nullable=False, index=True)

    # Relationships
    route = relationship("CollectionRoute", back_populates="stops")
    client = relationship("Client")
    visits = relationship("CollectionVisit", back_populates="route_stop", cascade="all, delete-orphan")


class CollectionVisit(Base):
    __tablename__ = "collection_visit"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    outcome = Column(Enum(CollectionVisitOutcome), nullable=False)
    # values_callable required: CollectionVisitCode members are UPPER_SNAKE
    # but their .value is camelCase (must match the strings cobros sends,
    # VISIT_REASONS, verbatim) — without this SQLAlchemy binds .name and
    # every insert 500s against the postgres enum (which was correctly
    # created from .value in rs1_route_cash).
    visit_code = Column(Enum(CollectionVisitCode, values_callable=lambda e: [m.value for m in e]), nullable=True)
    promise_date = Column(Date, nullable=True)
    note = Column(String, nullable=True)

    route_stop_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("route_stop.id", ondelete="CASCADE"), nullable=False, index=True)
    payment_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payment.id", ondelete="SET NULL"), nullable=True)
    signature_file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("uploaded_file.id", ondelete="SET NULL"), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)

    # Relationships
    route_stop = relationship("RouteStop", back_populates="visits")
    payment = relationship("Payment")
    signature_file = relationship("UploadedFile", foreign_keys=[signature_file_id])
    creator = relationship("User", foreign_keys=[created_by])


class CollectionArea(Base):
    """A collector's area: a polygon drawn in the back-office (Configuración ->
    Áreas de cobro) with at most one collector. The collector ETL gives a client
    to the collector of the area that contains it, and by proximity when no area
    does. Revision ca1_collection_areas.

    `polygon` is one ring of [latitude, longitude] pairs, at least 3, not closed
    (the last point is not a repeat of the first); schemas.collection_area
    validates it. No PostGIS: point-in-polygon runs in the ETL.
    """
    __tablename__ = "collection_area"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now_gt, onupdate=now_gt)
    name = Column(String(80), nullable=False)
    # "#RRGGBB"; the format CHECK (ck_collection_area_color) lives in ca1 only:
    # SQLite create_all in the consumers cannot parse the PG regex operator.
    color = Column(String(7), nullable=False)
    polygon = Column(JSON, nullable=False)

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)
    # NULL = an area without a collector yet. SET NULL so deleting a user
    # leaves the area in place for another collector.
    collector_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)

    company = relationship("Company")
    collector = relationship("User", foreign_keys=[collector_id])

    __table_args__ = (
        UniqueConstraint("company_id", "name", name="uq_collection_area_company_name"),
        # One area per collector.
        Index(
            "uq_collection_area_collector", "collector_id", unique=True,
            postgresql_where=text("collector_id IS NOT NULL"),
            sqlite_where=text("collector_id IS NOT NULL"),
        ),
    )


class CashSession(Base):
    __tablename__ = "cash_session"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    opened_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    closed_at = Column(DateTime(timezone=True), nullable=True)
    counted_cash_cents = Column(BigInteger, nullable=True)
    status = Column(Enum(CashSessionStatus), nullable=False, default=CashSessionStatus.OPEN, server_default='OPEN')
    # --- mi2 (cobros "Efectivo en mano") ---
    # Float the collector started with; top-ups are cash_movement rows.
    opening_cents = Column(BigInteger, nullable=False, default=0, server_default="0")
    deposited_at = Column(DateTime(timezone=True), nullable=True)
    deposited_cents = Column(BigInteger, nullable=True)
    deposit_reference = Column(String(120), nullable=True)
    # Expected CASH (opening + top-ups + CASH payments) frozen at close, so a
    # later refund cannot rewrite the cut.
    closed_expected_cash_cents = Column(BigInteger, nullable=True)
    reopen_count = Column(Integer, nullable=False, default=0, server_default="0")
    # --- cr1 (admin review) ---
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    review_note = Column(Text, nullable=True)

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)
    collector_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("user.id", ondelete="RESTRICT"), nullable=False, index=True)
    route_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("collection_route.id", ondelete="SET NULL"), nullable=True)
    deposit_slip_photo_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("uploaded_file.id", ondelete="SET NULL"), nullable=True)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)

    # Relationships
    reviewer = relationship("User", foreign_keys=[reviewed_by])
    company = relationship("Company", back_populates="cash_sessions")
    collector = relationship("User", foreign_keys=[collector_id])
    route = relationship("CollectionRoute")
    deposit_slip_photo = relationship("UploadedFile", foreign_keys=[deposit_slip_photo_id])
    movements = relationship("CashMovement", back_populates="cash_session", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_cash_session_company_collector", "company_id", "collector_id"),
        Index("ix_cash_session_company_status", "company_id", "status"),
        CheckConstraint("opening_cents >= 0", name="ck_cash_session_opening_nonneg"),
    )


class CashMovement(Base):
    """mi2: a cash top-up into an open box. The id is client-generated and
    doubles as the idempotency key (a replay with the same id is a no-op)."""
    __tablename__ = "cash_movement"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    amount_cents = Column(BigInteger, nullable=False)
    note = Column(String(200), nullable=True)

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False)
    cash_session_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("cash_session.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)

    cash_session = relationship("CashSession", back_populates="movements")

    __table_args__ = (
        CheckConstraint("amount_cents > 0", name="ck_cash_movement_amount_positive"),
    )


class TaskCloseout(Base):
    """Extends Task, doesn't fork a parallel "Job" model (tc1_task_closeout).
    One-to-one with Task via the unique FK."""
    __tablename__ = "task_closeout"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    checklist_state = Column(JSON, nullable=True)  # {check_id: bool}
    serial_number = Column(String, nullable=True)
    device_match = Column(JSON, nullable=True)
    gps_lat = Column(Float, nullable=True)
    gps_lng = Column(Float, nullable=True)
    gps_accuracy_m = Column(Float, nullable=True)
    gps_captured_at = Column(DateTime(timezone=True), nullable=True)
    signer_name = Column(String, nullable=True)
    signer_id_number = Column(String, nullable=True)  # DPI
    submitted_at = Column(DateTime(timezone=True), nullable=True)

    task_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("task.id", ondelete="CASCADE"), nullable=False, unique=True)
    technician_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("user.id", ondelete="RESTRICT"), nullable=False, index=True)
    signature_file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("uploaded_file.id", ondelete="SET NULL"), nullable=True)

    # Relationships
    task = relationship("Task", back_populates="closeout")
    technician = relationship("User", foreign_keys=[technician_id])
    signature_file = relationship("UploadedFile", foreign_keys=[signature_file_id])