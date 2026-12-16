"""Payment void requests (CB-09, T5): payment_void_request + 2 permissions

Revision ID: pv1_payment_void_request
Revises: tt1_task_types
Create Date: 2026-12-16

Additive (models-utils 6.49.0). New table `payment_void_request` (a request to
void one PAYMENT; approval writes the REFUND row, so the ledger stays
append-only) with four CHECKs, the partial unique
`uq_payment_void_request_pending` (one PENDING request per payment) and
`ix_payment_void_request_company_status`. Permissions `payments.void.request`
(global ADMIN and COLLECTOR) and `payments.void.approve` (global ADMIN).

Downgrade drops the table and deletes the two permissions. Hand-written, house
style: lock_timeout, IF NOT EXISTS, post-upgrade asserts.
"""
from collections.abc import Sequence

from sqlalchemy.sql import text

from alembic import op

revision: str = "pv1_payment_void_request"
down_revision: str | Sequence[str] | None = "tt1_task_types"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Pinned against models.crm by tests/test_payment_void_models.py.
VOID_REASON_CODES = ("WRONG_CLIENT", "WRONG_AMOUNT", "DUPLICATE", "OTHER")
VOID_STATUSES = ("PENDING", "APPROVED", "REJECTED", "CANCELLED")
VOID_CHANNELS = ("web", "mobile", "telegram")
REASON_LEN_CHECK = "length(trim(reason)) >= 3"

# Pinned against rbac_seed.PERMISSIONS_DATA.
PERMISSIONS = (
    {"name": "payments.void.request", "resource": "payments", "action": "void.request",
     "description": "Pedir la anulación de un pago propio"},
    {"name": "payments.void.approve", "resource": "payments", "action": "void.approve",
     "description": "Aprobar o rechazar anulaciones de pagos"},
)
# role name (global, company_id IS NULL) -> permissions granted
GRANTS = {
    "ADMIN": ("payments.void.request", "payments.void.approve"),
    "COLLECTOR": ("payments.void.request",),
}


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN (" + ",".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    c = op.get_bind()
    c.execute(text("SET lock_timeout = '5s'"))
    c.execute(text(f"""
        CREATE TABLE IF NOT EXISTS payment_void_request (
            id UUID PRIMARY KEY,
            created_at TIMESTAMPTZ NOT NULL,
            company_id UUID NOT NULL REFERENCES company(id) ON DELETE CASCADE,
            order_id UUID NOT NULL REFERENCES "order"(id) ON DELETE RESTRICT,
            payment_id UUID NOT NULL REFERENCES payment(id) ON DELETE RESTRICT,
            requested_by UUID REFERENCES "user"(id) ON DELETE SET NULL,
            channel VARCHAR(10) NOT NULL DEFAULT 'web',
            reason_code VARCHAR(16) NOT NULL,
            reason VARCHAR(500) NOT NULL,
            status VARCHAR(10) NOT NULL DEFAULT 'PENDING',
            reviewed_by UUID REFERENCES "user"(id) ON DELETE SET NULL,
            reviewed_at TIMESTAMPTZ,
            review_note VARCHAR(500),
            refund_payment_id UUID REFERENCES payment(id) ON DELETE SET NULL,
            CONSTRAINT ck_payment_void_request_reason_code CHECK ({_in("reason_code", VOID_REASON_CODES)}),
            CONSTRAINT ck_payment_void_request_status CHECK ({_in("status", VOID_STATUSES)}),
            CONSTRAINT ck_payment_void_request_channel CHECK ({_in("channel", VOID_CHANNELS)}),
            CONSTRAINT ck_payment_void_request_reason_len CHECK ({REASON_LEN_CHECK})
        )
    """))
    c.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_payment_void_request_company_id "
        "ON payment_void_request (company_id)"))
    c.execute(text(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_payment_void_request_pending "
        "ON payment_void_request (payment_id) WHERE status = 'PENDING'"))
    c.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_payment_void_request_company_status "
        "ON payment_void_request (company_id, status, created_at)"))

    for perm in PERMISSIONS:
        c.execute(text(
            "INSERT INTO permission (id, created_at, name, resource, action, description) "
            "VALUES (gen_random_uuid(), NOW(), :name, :resource, :action, :description) "
            "ON CONFLICT (name) DO NOTHING"), perm)
    for role, names in GRANTS.items():
        for name in names:
            c.execute(text(
                "INSERT INTO role_permission (role_id, permission_id) "
                "SELECT r.id, p.id FROM role r, permission p "
                "WHERE r.name = :role AND r.company_id IS NULL AND p.name = :perm "
                "ON CONFLICT DO NOTHING"), {"role": role, "perm": name})

    if c.execute(text("SELECT to_regclass('payment_void_request')")).scalar() is None:
        raise RuntimeError("[pv1] payment_void_request missing after upgrade")
    for perm in PERMISSIONS:
        if c.execute(text("SELECT 1 FROM permission WHERE name = :n"), {"n": perm["name"]}).scalar() is None:
            raise RuntimeError(f"[pv1] permission {perm['name']} missing after upgrade")


def downgrade() -> None:
    c = op.get_bind()
    c.execute(text("SET lock_timeout = '5s'"))
    c.execute(text("DROP TABLE IF EXISTS payment_void_request"))
    for perm in PERMISSIONS:
        c.execute(text(
            "DELETE FROM role_permission WHERE permission_id IN "
            "(SELECT id FROM permission WHERE name = :n)"), {"n": perm["name"]})
        c.execute(text("DELETE FROM permission WHERE name = :n"), {"n": perm["name"]})
