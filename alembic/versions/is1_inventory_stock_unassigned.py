"""IN-14 (CSR cluster 07, M2): an IN_STOCK inventory item is unassigned

Revision ID: is1_inventory_stock_unassigned
Revises: ts1_inventory_tr069_serial
Create Date: 2026-12-08

Additive (models-utils 6.46.0). CHECK `ck_inventory_item_stock_unassigned`:
status <> 'IN_STOCK' OR (client_id IS NULL AND client_service_id IS NULL).
Only IN_STOCK: the other statuses' writers have not been audited.

The upgrade first counts dirty rows and refuses while any exists (fix them
with backend-erp scripts/backfill/inventory_integrity.py --apply S). Then
ADD ... NOT VALID (brief ACCESS EXCLUSIVE, no scan) is committed, and
VALIDATE runs in its own autocommit step under SHARE UPDATE EXCLUSIVE, so
reads and writes continue during the scan. Never left NOT VALID: that would
reject every later UPDATE of a dirty row. Downgrade drops the CHECK.

Hand-written, house style: lock_timeout, IF EXISTS.
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "is1_inventory_stock_unassigned"
down_revision: str | Sequence[str] | None = "ts1_inventory_tr069_serial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_inventory_item_stock_unassigned"
CHECK = "status <> 'IN_STOCK' OR (client_id IS NULL AND client_service_id IS NULL)"


def upgrade() -> None:
    bind = op.get_bind()
    dirty = bind.execute(sa.text(
        "SELECT count(*) FROM inventory_item WHERE status = 'IN_STOCK' "
        "AND (client_id IS NOT NULL OR client_service_id IS NOT NULL)"
    )).scalar()
    if dirty:
        raise RuntimeError(
            f"is1_inventory_stock_unassigned: {dirty} IN_STOCK inventory_item row(s) still "
            "hold a client/client_service: run backend-erp "
            "scripts/backfill/inventory_integrity.py --apply S first"
        )
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"ALTER TABLE inventory_item DROP CONSTRAINT IF EXISTS {NAME}")
    op.execute(f"ALTER TABLE inventory_item ADD CONSTRAINT {NAME} CHECK ({CHECK}) NOT VALID")
    # Commits the ADD (releasing ACCESS EXCLUSIVE) before the scan.
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '5s'")
        op.execute(f"ALTER TABLE inventory_item VALIDATE CONSTRAINT {NAME}")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"ALTER TABLE inventory_item DROP CONSTRAINT IF EXISTS {NAME}")
