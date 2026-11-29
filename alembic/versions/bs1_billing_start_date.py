"""client_service.billing_start_date (doc 78, backdated services)

Revision ID: bs1_billing_start_date
Revises: ow1_onu_web
Create Date: 2026-11-29

Additive (models-utils 6.41.0):

client_service  + billing_start_date DATE NULL — the office-stated billing
                  start. NULL = today's rule (created_at anchor), so existing
                  rows behave exactly as before: no backfill UPDATE, no
                  default (metadata-only, no table rewrite).

Hand-written, house style: lock_timeout, IF [NOT] EXISTS.
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy.sql import text

revision: str = "bs1_billing_start_date"
down_revision: Union[str, Sequence[str], None] = "ow1_onu_web"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    c = op.get_bind()
    c.execute(text("SET lock_timeout = '5s'"))
    c.execute(text("ALTER TABLE client_service ADD COLUMN IF NOT EXISTS billing_start_date DATE"))


def downgrade() -> None:
    c = op.get_bind()
    c.execute(text("SET lock_timeout = '5s'"))
    c.execute(text("ALTER TABLE client_service DROP COLUMN IF EXISTS billing_start_date"))
