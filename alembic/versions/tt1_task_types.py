"""Task types, CANCELLED status, plan-change orders (T4 / doc 86d + doc 85)

Revision ID: tt1_task_types
Revises: is1_inventory_stock_unassigned
Create Date: 2026-12-16

Additive (models-utils 6.48.0), one revision for the whole T4 task model:

- table `task_type` (per-tenant subtype of a fixed job kind), UNIQUE
  (company_id, key), `ck_task_type_job_kind` (the eight field kinds, never
  PLAN_CHANGE). No seed: an empty table is today's behaviour.
- `task.task_type_id` (FK task_type SET NULL, indexed), `task.reason`
  VARCHAR(500).
- `ck_task_status` widened with CANCELLED.
- doc 85: `taskjobkind` += PLAN_CHANGE; `ck_task_office_action` re-created once
  with NETWORK_PLAN_CHANGE; `task.target_service_plan_id` (FK service_plan
  RESTRICT, indexed) + `ck_task_target_plan`; permission
  `client_services.downgrade`, granted to the global ADMIN role only.

The three CHECKs are added NOT VALID in the transaction and VALIDATEd in their
own autocommit step (SHARE UPDATE EXCLUSIVE: reads and writes continue), as is1
does; none is left NOT VALID.

Downgrade refuses while a `task.status = 'CANCELLED'` or a `NETWORK_PLAN_CHANGE`
office task exists (reopen or delete them first), then restores the previous
CHECKs and drops the columns, table and permission. The enum label stays (PG
cannot drop one). Hand-written, house style: lock_timeout, IF [NOT] EXISTS,
post-upgrade asserts.
"""
from collections.abc import Sequence

from sqlalchemy.sql import text

from alembic import op

revision: str = "tt1_task_types"
down_revision: str | Sequence[str] | None = "is1_inventory_stock_unassigned"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Mirrored byte-for-byte by models.crm (tests/test_tt1_task_types.py).
TASK_STATUS_CHECK = "status IN ('PENDING','ASSIGNED','IN_PROGRESS','DONE','CANCELLED')"
OLD_TASK_STATUS_CHECK = "status IN ('PENDING','ASSIGNED','IN_PROGRESS','DONE')"
OFFICE_ACTION_CHECK = (
    "office_action IS NULL OR (office_action IN ('NETWORK_CUT','NETWORK_RECONNECT',"
    "'NETWORK_REMOVE','NETWORK_SWAP','RUN_BY_HAND','NETWORK_PLAN_CHANGE') AND job_kind IS NULL)"
)
OLD_OFFICE_ACTION_CHECK = (
    "office_action IS NULL OR (office_action IN ('NETWORK_CUT','NETWORK_RECONNECT',"
    "'NETWORK_REMOVE','NETWORK_SWAP','RUN_BY_HAND') AND job_kind IS NULL)"
)
TARGET_PLAN_CHECK = (
    "target_service_plan_id IS NULL OR COALESCE(CAST(job_kind AS TEXT), '') = 'PLAN_CHANGE' "
    "OR COALESCE(office_action, '') = 'NETWORK_PLAN_CHANGE'"
)
TASK_TYPE_JOB_KIND_CHECK = (
    "job_kind IN ('INSTALL','FAULT','CHANGE','REMOVE','SUSPEND','MAINTENANCE',"
    "'RELOCATION','RECONNECT')"
)

# Pinned against isp_seed.ISP_PERMISSIONS by tests/test_tt1_task_types.py.
DOWNGRADE_PERMISSION = {
    "name": "client_services.downgrade",
    "resource": "client_services",
    "action": "downgrade",
    "description": "Move a service to a cheaper or same-price plan",
}

_VALIDATED = (
    ("ck_task_status", TASK_STATUS_CHECK),
    ("ck_task_office_action", OFFICE_ACTION_CHECK),
    ("ck_task_target_plan", TARGET_PLAN_CHECK),
)


def upgrade() -> None:
    c = op.get_bind()
    c.execute(text("SET lock_timeout = '5s'"))

    # ADD VALUE must commit before anything can name the label (pa1 precedent).
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE taskjobkind ADD VALUE IF NOT EXISTS 'PLAN_CHANGE'")

    c.execute(text(f"""
        CREATE TABLE IF NOT EXISTS task_type (
            id UUID PRIMARY KEY,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            company_id UUID NOT NULL REFERENCES company(id) ON DELETE CASCADE,
            key VARCHAR(40) NOT NULL,
            name VARCHAR(80) NOT NULL,
            job_kind VARCHAR(20) NOT NULL,
            requires_reason BOOLEAN NOT NULL DEFAULT false,
            active BOOLEAN NOT NULL DEFAULT true,
            position INTEGER NOT NULL DEFAULT 0,
            CONSTRAINT uq_task_type_company_key UNIQUE (company_id, key),
            CONSTRAINT ck_task_type_job_kind CHECK ({TASK_TYPE_JOB_KIND_CHECK})
        )
    """))
    c.execute(text("CREATE INDEX IF NOT EXISTS ix_task_type_company_id ON task_type (company_id)"))

    c.execute(text(
        "ALTER TABLE task ADD COLUMN IF NOT EXISTS task_type_id UUID "
        "REFERENCES task_type(id) ON DELETE SET NULL"))
    c.execute(text("ALTER TABLE task ADD COLUMN IF NOT EXISTS reason VARCHAR(500)"))
    c.execute(text(
        "ALTER TABLE task ADD COLUMN IF NOT EXISTS target_service_plan_id UUID "
        "REFERENCES service_plan(id) ON DELETE RESTRICT"))
    c.execute(text("CREATE INDEX IF NOT EXISTS ix_task_task_type_id ON task (task_type_id)"))
    c.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_task_target_service_plan_id ON task (target_service_plan_id)"))

    for name, check in _VALIDATED:
        c.execute(text(f"ALTER TABLE task DROP CONSTRAINT IF EXISTS {name}"))
        c.execute(text(f"ALTER TABLE task ADD CONSTRAINT {name} CHECK ({check}) NOT VALID"))

    c.execute(text(
        "INSERT INTO permission (id, created_at, name, resource, action, description) "
        "VALUES (gen_random_uuid(), NOW(), :name, :resource, :action, :description) "
        "ON CONFLICT (name) DO NOTHING"), DOWNGRADE_PERMISSION)
    c.execute(text(
        "INSERT INTO role_permission (role_id, permission_id) "
        "SELECT r.id, p.id FROM role r, permission p "
        "WHERE r.name = 'ADMIN' AND r.company_id IS NULL AND p.name = :perm "
        "ON CONFLICT DO NOTHING"), {"perm": DOWNGRADE_PERMISSION["name"]})

    # Commits the NOT VALID adds (releasing ACCESS EXCLUSIVE) before the scans.
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '5s'")
        for name, _ in _VALIDATED:
            op.execute(f"ALTER TABLE task VALIDATE CONSTRAINT {name}")

    if c.execute(text(
        "SELECT 1 FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
        "WHERE t.typname = 'taskjobkind' AND e.enumlabel = 'PLAN_CHANGE'")).scalar() is None:
        raise RuntimeError("[tt1] taskjobkind PLAN_CHANGE missing after upgrade")
    for name, _ in _VALIDATED:
        if c.execute(text(
            "SELECT convalidated FROM pg_constraint WHERE conname = :n AND conrelid = 'task'::regclass"),
            {"n": name}).scalar() is not True:
            raise RuntimeError(f"[tt1] {name} missing or not validated after upgrade")
    if c.execute(text("SELECT to_regclass('task_type')")).scalar() is None:
        raise RuntimeError("[tt1] task_type missing after upgrade")
    if c.execute(text(
        "SELECT 1 FROM permission WHERE name = :n"), {"n": DOWNGRADE_PERMISSION["name"]}).scalar() is None:
        raise RuntimeError("[tt1] client_services.downgrade missing after upgrade")


def downgrade() -> None:
    c = op.get_bind()
    c.execute(text("SET lock_timeout = '5s'"))
    cancelled = c.execute(text("SELECT count(*) FROM task WHERE status = 'CANCELLED'")).scalar()
    if cancelled:
        raise RuntimeError(
            f"tt1_task_types: {cancelled} CANCELLED task(s) exist; reopen or delete them "
            "before downgrading")
    orders = c.execute(text(
        "SELECT count(*) FROM task WHERE office_action = 'NETWORK_PLAN_CHANGE'")).scalar()
    if orders:
        raise RuntimeError(
            f"tt1_task_types: {orders} NETWORK_PLAN_CHANGE task(s) exist; close or delete "
            "them before downgrading")
    plan_changes = c.execute(text(
        "SELECT count(*) FROM task WHERE CAST(job_kind AS TEXT) = 'PLAN_CHANGE'")).scalar()
    if plan_changes:
        raise RuntimeError(
            f"tt1_task_types: {plan_changes} PLAN_CHANGE task(s) exist; close or delete "
            "them before downgrading")
    for name in ("ck_task_target_plan", "ck_task_office_action", "ck_task_status"):
        c.execute(text(f"ALTER TABLE task DROP CONSTRAINT IF EXISTS {name}"))
    c.execute(text(
        f"ALTER TABLE task ADD CONSTRAINT ck_task_status CHECK ({OLD_TASK_STATUS_CHECK})"))
    c.execute(text(
        f"ALTER TABLE task ADD CONSTRAINT ck_task_office_action CHECK ({OLD_OFFICE_ACTION_CHECK})"))
    c.execute(text("DROP INDEX IF EXISTS ix_task_target_service_plan_id"))
    c.execute(text("DROP INDEX IF EXISTS ix_task_task_type_id"))
    for column in ("target_service_plan_id", "reason", "task_type_id"):
        c.execute(text(f"ALTER TABLE task DROP COLUMN IF EXISTS {column}"))
    c.execute(text("DROP TABLE IF EXISTS task_type"))
    c.execute(text(
        "DELETE FROM role_permission WHERE permission_id IN "
        "(SELECT id FROM permission WHERE name = :n)"), {"n": DOWNGRADE_PERMISSION["name"]})
    c.execute(text("DELETE FROM permission WHERE name = :n"), {"n": DOWNGRADE_PERMISSION["name"]})
