"""API keys (SG-03, T6a): auth_refresh_token.client_type += api, bot; name

Revision ID: ak1_api_keys
Revises: pv1_payment_void_request
Create Date: 2026-12-16

Additive (models-utils 6.50.0). `auth_refresh_token` also holds personal API
keys (`client_type='api'`, never rotated, `jti = sha256(key)`, 100-year expiry,
labelled by the new `name` VARCHAR(60)) and the Telegram link families
(`client_type='bot'`, ul1). The CHECK `ck_auth_refresh_token_client_type` is
re-created NOT VALID and VALIDATEd in its own autocommit step (is1 pattern), so
reads and writes continue during the scan; it is never left NOT VALID.

Downgrade deletes the `api` and `bot` rows (their keys stop working), restores
the ('web','mobile') CHECK and drops `name`. Note for operators: a bulk
"revoke every refresh token" runbook now also kills API keys and Telegram links.

Hand-written, house style: lock_timeout, IF [NOT] EXISTS.
"""
from collections.abc import Sequence

from sqlalchemy.sql import text

from alembic import op

revision: str = "ak1_api_keys"
down_revision: str | Sequence[str] | None = "pv1_payment_void_request"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_auth_refresh_token_client_type"
# Pinned against models.auth by tests/test_refresh_token_model.py.
CHECK = "client_type IN ('web','mobile','api','bot')"
OLD_CHECK = "client_type IN ('web','mobile')"


def upgrade() -> None:
    c = op.get_bind()
    c.execute(text("SET lock_timeout = '5s'"))
    c.execute(text("ALTER TABLE auth_refresh_token ADD COLUMN IF NOT EXISTS name VARCHAR(60)"))
    c.execute(text(f"ALTER TABLE auth_refresh_token DROP CONSTRAINT IF EXISTS {NAME}"))
    c.execute(text(f"ALTER TABLE auth_refresh_token ADD CONSTRAINT {NAME} CHECK ({CHECK}) NOT VALID"))
    # Commits the ADD (releasing ACCESS EXCLUSIVE) before the scan.
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '5s'")
        op.execute(f"ALTER TABLE auth_refresh_token VALIDATE CONSTRAINT {NAME}")
    if c.execute(text(
        "SELECT convalidated FROM pg_constraint WHERE conname = :n"), {"n": NAME}).scalar() is not True:
        raise RuntimeError(f"[ak1] {NAME} missing or not validated after upgrade")


def downgrade() -> None:
    c = op.get_bind()
    c.execute(text("SET lock_timeout = '5s'"))
    c.execute(text("DELETE FROM auth_refresh_token WHERE client_type IN ('api','bot')"))
    c.execute(text(f"ALTER TABLE auth_refresh_token DROP CONSTRAINT IF EXISTS {NAME}"))
    c.execute(text(f"ALTER TABLE auth_refresh_token ADD CONSTRAINT {NAME} CHECK ({OLD_CHECK})"))
    c.execute(text("ALTER TABLE auth_refresh_token DROP COLUMN IF EXISTS name"))
