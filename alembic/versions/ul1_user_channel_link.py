"""Telegram staff links (SG-06, T6b): user_channel_link

Revision ID: ul1_user_channel_link
Revises: ot1_office_terminate
Create Date: 2026-12-16

Additive (models-utils 6.51.0). New table `user_channel_link` (a staff member's
chat account linked to their Uplink user: CODE -> PENDING -> ACTIVE / REVOKED)
with two CHECKs and two partial uniques: one live (PENDING/ACTIVE) link per
(company, channel, external_id), one live (CODE/PENDING/ACTIVE) link per
(user, channel). No change to `auth_refresh_token`: ak1 already allows 'bot'.

Downgrade deletes the `bot` refresh-token families (they are the links'
sessions) and drops the table. Hand-written, house style: lock_timeout,
IF [NOT] EXISTS, post-upgrade assert.
"""
from collections.abc import Sequence

from sqlalchemy.sql import text

from alembic import op

revision: str = "ul1_user_channel_link"
down_revision: str | Sequence[str] | None = "ot1_office_terminate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Pinned against models.auth by tests/test_ul1_user_channel_link.py.
LINK_CHANNELS = ("telegram",)
LINK_STATUSES = ("CODE", "PENDING", "ACTIVE", "REVOKED")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN (" + ",".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    c = op.get_bind()
    c.execute(text("SET lock_timeout = '5s'"))
    c.execute(text(f"""
        CREATE TABLE IF NOT EXISTS user_channel_link (
            id UUID PRIMARY KEY,
            created_at TIMESTAMPTZ NOT NULL,
            company_id UUID NOT NULL REFERENCES company(id) ON DELETE CASCADE,
            user_id UUID NOT NULL REFERENCES "user"(id) ON DELETE CASCADE,
            channel VARCHAR(12) NOT NULL,
            external_id VARCHAR(40),
            external_username VARCHAR(64),
            status VARCHAR(10) NOT NULL,
            code_hash VARCHAR(64),
            code_expires_at TIMESTAMPTZ,
            phone_match BOOLEAN,
            family_id UUID,
            approved_by UUID REFERENCES "user"(id) ON DELETE SET NULL,
            approved_at TIMESTAMPTZ,
            revoked_by UUID REFERENCES "user"(id) ON DELETE SET NULL,
            revoked_at TIMESTAMPTZ,
            CONSTRAINT ck_user_channel_link_channel CHECK ({_in("channel", LINK_CHANNELS)}),
            CONSTRAINT ck_user_channel_link_status CHECK ({_in("status", LINK_STATUSES)})
        )
    """))
    c.execute(text("CREATE INDEX IF NOT EXISTS ix_user_channel_link_company_id ON user_channel_link (company_id)"))
    c.execute(text("CREATE INDEX IF NOT EXISTS ix_user_channel_link_user_id ON user_channel_link (user_id)"))
    c.execute(text(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_user_channel_link_external_live "
        "ON user_channel_link (company_id, channel, external_id) WHERE status IN ('PENDING','ACTIVE')"))
    c.execute(text(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_user_channel_link_user_live "
        "ON user_channel_link (user_id, channel) WHERE status IN ('CODE','PENDING','ACTIVE')"))
    if c.execute(text("SELECT to_regclass('user_channel_link')")).scalar() is None:
        raise RuntimeError("[ul1] user_channel_link missing after upgrade")


def downgrade() -> None:
    c = op.get_bind()
    c.execute(text("SET lock_timeout = '5s'"))
    c.execute(text("DELETE FROM auth_refresh_token WHERE client_type = 'bot'"))
    c.execute(text("DROP TABLE IF EXISTS user_channel_link"))
