"""Office action TERMINATE_REQUESTED (OT-03, T6a)

Revision ID: ot1_office_terminate
Revises: ak1_api_keys
Create Date: 2026-12-16

Additive (models-utils 6.50.0). `ck_task_office_action` is re-created with the
seven office actions (tt1's six plus TERMINATE_REQUESTED, 19 chars, fits
`office_action VARCHAR(20)`), NOT VALID in the transaction and VALIDATEd in its
own autocommit step (is1 pattern). An office action still forces job_kind NULL.

Downgrade refuses while a TERMINATE_REQUESTED task exists (delete or re-type
those tasks first), then restores tt1's six-value CHECK.

Hand-written, house style: lock_timeout, IF EXISTS.
"""
from collections.abc import Sequence

from sqlalchemy.sql import text

from alembic import op

revision: str = "ot1_office_terminate"
down_revision: str | Sequence[str] | None = "ak1_api_keys"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_task_office_action"
# Mirrored byte-for-byte by models.crm._OFFICE_ACTION_CHECK
# (tests/test_ot1_office_terminate.py).
CHECK = (
    "office_action IS NULL OR (office_action IN ('NETWORK_CUT','NETWORK_RECONNECT',"
    "'NETWORK_REMOVE','NETWORK_SWAP','RUN_BY_HAND','NETWORK_PLAN_CHANGE','TERMINATE_REQUESTED') "
    "AND job_kind IS NULL)"
)
OLD_CHECK = (
    "office_action IS NULL OR (office_action IN ('NETWORK_CUT','NETWORK_RECONNECT',"
    "'NETWORK_REMOVE','NETWORK_SWAP','RUN_BY_HAND','NETWORK_PLAN_CHANGE') AND job_kind IS NULL)"
)


def upgrade() -> None:
    c = op.get_bind()
    c.execute(text("SET lock_timeout = '5s'"))
    c.execute(text(f"ALTER TABLE task DROP CONSTRAINT IF EXISTS {NAME}"))
    c.execute(text(f"ALTER TABLE task ADD CONSTRAINT {NAME} CHECK ({CHECK}) NOT VALID"))
    # Commits the ADD (releasing ACCESS EXCLUSIVE) before the scan.
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '5s'")
        op.execute(f"ALTER TABLE task VALIDATE CONSTRAINT {NAME}")
    if c.execute(text(
        "SELECT convalidated FROM pg_constraint WHERE conname = :n AND conrelid = 'task'::regclass"),
        {"n": NAME}).scalar() is not True:
        raise RuntimeError(f"[ot1] {NAME} missing or not validated after upgrade")


def downgrade() -> None:
    c = op.get_bind()
    c.execute(text("SET lock_timeout = '5s'"))
    n = c.execute(text("SELECT count(*) FROM task WHERE office_action = 'TERMINATE_REQUESTED'")).scalar()
    if n:
        raise RuntimeError(
            f"ot1_office_terminate: {n} TERMINATE_REQUESTED task(s) exist; delete or re-type "
            "those tasks first")
    c.execute(text(f"ALTER TABLE task DROP CONSTRAINT IF EXISTS {NAME}"))
    c.execute(text(f"ALTER TABLE task ADD CONSTRAINT {NAME} CHECK ({OLD_CHECK})"))
