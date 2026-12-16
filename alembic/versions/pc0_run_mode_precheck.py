"""T3 (PB-09): ProvisioningRunMode.PRECHECK — no schema change

Revision ID: pc0_run_mode_precheck
Revises: is1_inventory_stock_unassigned
Create Date: 2026-12-16

`provisioning_run.mode` is VARCHAR(16) with no CHECK constraint, so the new
enum value "PRECHECK" (8 chars) needs no DDL. This revision exists so the
schema history records the change (and the model-change migration guard
holds). Upgrade and downgrade are no-ops.
"""
from collections.abc import Sequence

revision: str = "pc0_run_mode_precheck"
down_revision: str | Sequence[str] | None = "is1_inventory_stock_unassigned"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
