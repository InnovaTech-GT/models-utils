"""inventory_item.tr069_serial (acs-tr069-serial)

Revision ID: ts1_inventory_tr069_serial
Revises: bs1_billing_start_date
Create Date: 2026-11-29

Additive (models-utils 6.42.0):

inventory_item  + tr069_serial VARCHAR NULL — the serial the CPE informs
                  GenieACS with when it differs from serial_number (MAC-based
                  informs). NULL = informs its serial_number. No backfill.

Hand-written, house style: lock_timeout, IF [NOT] EXISTS.
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy.sql import text

revision: str = "ts1_inventory_tr069_serial"
down_revision: Union[str, Sequence[str], None] = "bs1_billing_start_date"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    c = op.get_bind()
    c.execute(text("SET lock_timeout = '5s'"))
    c.execute(text("ALTER TABLE inventory_item ADD COLUMN IF NOT EXISTS tr069_serial VARCHAR"))


def downgrade() -> None:
    c = op.get_bind()
    c.execute(text("SET lock_timeout = '5s'"))
    c.execute(text("ALTER TABLE inventory_item DROP COLUMN IF EXISTS tr069_serial"))
