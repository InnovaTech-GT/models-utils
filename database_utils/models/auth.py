from sqlalchemy import (
    Column, String, Integer, Float, Boolean, DateTime, ForeignKey, Index, Table, Text, JSON, Uuid,
    CheckConstraint, UniqueConstraint, text,
)
from sqlalchemy.orm import relationship, Mapped, mapped_column

from database_utils.database import Base
from ..utils.timezone_utils import now_gt

from typing import Optional
import uuid

# Association table for many-to-many relationship between Role and Permission
role_permission = Table(
    'role_permission',
    Base.metadata,
    Column('role_id', Uuid, ForeignKey('role.id', ondelete='CASCADE'), primary_key=True),
    Column('permission_id', Uuid, ForeignKey('permission.id', ondelete='CASCADE'), primary_key=True)
)

# Association table for many-to-many relationship between User and Role
user_role = Table(
    'user_role',
    Base.metadata,
    Column('user_id', Uuid, ForeignKey('user.id', ondelete='CASCADE'), primary_key=True),
    Column('role_id', Uuid, ForeignKey('role.id', ondelete='CASCADE'), primary_key=True)
)

# Association table for many-to-many relationship between UserInvitation and Role
user_invitation_role = Table(
    'user_invitation_role',
    Base.metadata,
    Column('invitation_id', Uuid, ForeignKey('user_invitation.id', ondelete='CASCADE'), primary_key=True),
    Column('role_id', Uuid, ForeignKey('role.id', ondelete='CASCADE'), primary_key=True)
)

class Tier(Base):
    __tablename__ = "tier"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    name = Column(String, nullable=False, unique=True)

    # Billing fields
    price = Column(Float, nullable=False, default=0.0)  # Monthly price in GTQ (e.g. 299.00)
    price_yearly = Column(Float, nullable=True)  # Yearly price in GTQ (None = yearly not available)
    billing_cycle = Column(String, nullable=False, default="MONTHLY")  # MONTHLY, YEARLY (tier default)
    features = Column(JSON, nullable=True)  # {"max_users": 10, "max_products": 100, "support": "basic"}
    modules = Column(JSON, nullable=True)  # ["core", "admin", "management", "automations"]
    stripe_price_id = Column(String, nullable=True)  # Stripe Price ID for future integration
    # Recurrente integration (tenant-pays-Uplink checkout). NULL price id =
    # tier not purchasable online yet (frontend shows it as coming soon).
    recurrente_product_id = Column(String, nullable=True)
    recurrente_price_id = Column(String, nullable=True)          # monthly price
    recurrente_price_yearly_id = Column(String, nullable=True)   # yearly price
    # Usage pricing (doc 61): price covers included_clients; each billable
    # client above it costs extra_client_price (GTQ). NULL = flat tier.
    # quote_above_clients is informational (superadmin "needs quote").
    included_clients = Column(Integer, nullable=True)
    extra_client_price = Column(Float, nullable=True)
    quote_above_clients = Column(Integer, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)  # Can be assigned to new companies

    # Relationships
    companies = relationship("Company", back_populates="tier")
    subscriptions = relationship("Subscription", back_populates="tier")


class Company(Base):
    __tablename__ = "company"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    name = Column(String, nullable=False, unique=True)
    email = Column(String, nullable=True)
    phone = Column(String, nullable=True)
    active = Column(Boolean, default=True)
    start_date = Column(DateTime(timezone=True), nullable=True)
    tier_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tier.id"), nullable=False)
    tax_id = Column(String, nullable=True)
    address = Column(String, nullable=True)
    # Recurrente customer id — created lazily on the company's first checkout.
    recurrente_customer_id = Column(String, nullable=True)
    # mi2: field-app settings, edited from Configuración > Empresa:
    # {bank_account: {holder, bank, account, type, currency} | null,
    #  collector_daily_goal: int | null, technician_daily_goal: int | null}.
    # Validated by schemas.company.MobileSettings; NULL = nothing configured.
    mobile_settings = Column(JSON, nullable=True)
    # cp1 (doc 52 §2.1): {auto_suspension_mode OFF|REPORT|ON, min_overdue_orders,
    # captive_portal_enabled, portal_contact{}, promise_window_days,
    # promise_capacity_pct, promise_reconnect_enabled}. Validated by
    # schemas.company.DunningSettings; NULL = everything off.
    dunning_settings = Column(JSON, nullable=True)
    # sm1 (SNMP traffic): {saturation_pct, saturation_minutes_per_day,
    # retention_5m_days, retention_1h_days, retention_1d_days}. Validated by
    # schemas.company.TrafficSettings; NULL = models.traffic.TRAFFIC_SETTINGS_DEFAULTS.
    traffic_settings = Column(JSON, nullable=True)
    # mpb1 (doc 70 §7.1): the playbook self-management request
    # {status PENDING|APPROVED|DENIED|CANCELLED|REVOKED, reason, requested_by,
    #  requested_at, ack_version, decided_by, decided_at, note}, validated by
    # schemas.company.PlaybookManagement. NULL = Uplink-managed, never asked.
    # Self-managed exactly when status == "APPROVED"; read only through
    # utils.provisioning_gates.playbooks_self_managed (junk fails closed).
    # Written only by auth-erp services/playbook_management.transition, never
    # through CompanyUpdate.
    playbook_management = Column(JSON, nullable=True)
    # pz1: which provisioning worker serves this tenant. NULL = the default
    # (Railway) worker; a value = only the worker started with that
    # PROVISIONING_ZONE (e.g. a DigitalOcean droplet inside the tenant's
    # ZeroTier netns). Set by SQL; read through
    # utils.provisioning_jobs.company_in_zone.
    provisioning_zone = Column(String(64), nullable=True)
    # wf1 (doc 63-workflow-engine C5): the tenant's daily cap on workflow
    # messages. NULL = the default (500). Set by superadmin only (API).
    workflow_daily_message_cap = Column(Integer, nullable=True)
    # rf1 (doc 69 §4.1): the code this company hands out, 6 chars generated
    # lazily by auth-erp referrals.code_for. NULL until first asked for.
    # Referral tables carry NO relationship here: their DB ON DELETE rules govern.
    referral_code = Column(String(12), nullable=True)

    __table_args__ = (UniqueConstraint("referral_code", name="uq_company_referral_code"),)

    # Relationships
    tier = relationship("Tier", back_populates="companies")
    users = relationship("User", back_populates="company", cascade="all, delete-orphan")
    clients = relationship("Client", back_populates="company", cascade="all, delete-orphan")
    orders = relationship("Order", back_populates="company", cascade="all, delete-orphan")
    invoices = relationship("Invoice", back_populates="company", cascade="all, delete-orphan")
    custom_field_definitions = relationship("CustomFieldDefinition", back_populates="company", cascade="all, delete-orphan")
    notifications = relationship("Notification", back_populates="company", cascade="all, delete-orphan")
    subscription = relationship("Subscription", back_populates="company", uselist=False, cascade="all, delete-orphan")
    payment_methods = relationship("PaymentMethod", back_populates="company", cascade="all, delete-orphan")
    tasks = relationship("Task", back_populates="company", cascade="all, delete-orphan")
    # uplink-mobile integration (uf1/rs1)
    uploaded_files = relationship("UploadedFile", back_populates="company", cascade="all, delete-orphan")
    collection_routes = relationship("CollectionRoute", back_populates="company", cascade="all, delete-orphan")
    cash_sessions = relationship("CashSession", back_populates="company", cascade="all, delete-orphan")
    task_templates = relationship("TaskTemplate", back_populates="company", cascade="all, delete-orphan")
    workflows = relationship("Workflow", back_populates="company", cascade="all, delete-orphan")
    integrations = relationship("Integration", back_populates="company", cascade="all, delete-orphan")
    roles = relationship("Role", back_populates="company", cascade="all, delete-orphan")
    # ISP modules
    service_plans = relationship("ServicePlan", back_populates="company", cascade="all, delete-orphan")
    client_services = relationship("ClientService", back_populates="company", cascade="all, delete-orphan")
    device_types = relationship("DeviceType", back_populates="company", cascade="all, delete-orphan")
    warehouses = relationship("Warehouse", back_populates="company", cascade="all, delete-orphan")
    inventory_items = relationship("InventoryItem", back_populates="company", cascade="all, delete-orphan")
    # Cycle 2 D6: network_node_types/network_nodes rels removed with the graph
    # (revision c2d_graph_removal); topologies (D5) is the replacement.
    playbooks = relationship("Playbook", back_populates="company", cascade="all, delete-orphan")
    provisioning_jobs = relationship("ProvisioningJob", back_populates="company", cascade="all, delete-orphan")
    # Cycle 4: insights dashboards.
    insight_dashboards = relationship("InsightDashboard", back_populates="company", cascade="all, delete-orphan")
    # Cycle 5 Phase 1: network configuration (TR-069 / GenieACS).
    device_credentials = relationship("DeviceCredential", back_populates="company", cascade="all, delete-orphan")
    acs_device_registrations = relationship("AcsDeviceRegistration", back_populates="company", cascade="all, delete-orphan")
    provisioning_settings = relationship("ProvisioningSettings", back_populates="company", uselist=False, cascade="all, delete-orphan")
    device_action_logs = relationship("DeviceActionLog", back_populates="company", cascade="all, delete-orphan")


class Permission(Base):
    __tablename__ = "permission"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    name = Column(String, nullable=False, unique=True)  # e.g., "clients.read", "orders.create"
    resource = Column(String, nullable=False)  # e.g., "clients", "orders", "products"
    action = Column(String, nullable=False)  # e.g., "create", "read", "update", "delete"
    description = Column(Text, nullable=True)

    # Relationships
    roles = relationship("Role", secondary=role_permission, back_populates="permissions")


class Role(Base):
    __tablename__ = "role"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    name = Column(String, nullable=False)  # e.g., "ADMIN", "MANAGER", "SALES"; uniqueness enforced in app logic
    description = Column(Text, nullable=True)
    is_system = Column(Boolean, default=False)  # System roles (ADMIN, USER) cannot be deleted
    # NULL = global base role (managed by superadmin); non-NULL = company-specific custom role
    company_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=True, index=True)

    # Relationships
    permissions = relationship("Permission", secondary=role_permission, back_populates="roles")
    users = relationship("User", secondary=user_role, back_populates="roles")
    company = relationship("Company", back_populates="roles")


class User(Base):
    __tablename__ = "user"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    name = Column(String, nullable=False)
    email = Column(String, nullable=False, unique=True)
    age = Column(Integer, nullable=False)
    password_hash = Column(String, nullable=False)
    active = Column(Boolean, default=True, nullable=False)  # User activation/deactivation
    email_verified = Column(Boolean, default=False, nullable=False)  # Gates login until confirmed
    # cfg1: Perfil / Empleados. No format validation here — Guatemalan
    # (5698-5824) and international numbers must both fit.
    phone = Column(String, nullable=True)
    # ponytail: plain URL, no file table — promote to an uploaded_file FK the
    # day avatar uploads actually ship.
    photo_url = Column(String, nullable=True)
    # ca1: where a collector lives, the start point the back-office uses to
    # suggest each collector's area. Both or neither: ck_user_home_location
    # lives in the revision only (SQLite create_all in consumers).
    home_latitude = Column(Float, nullable=True)
    home_longitude = Column(Float, nullable=True)

    company_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=True)
    is_super_admin = Column(Boolean, default=False, nullable=False)
    # pl2: a machine account, e.g. the per-company "Bot de WhatsApp" that
    # receives online payments. Never counted against the tier's max_users
    # (utils/tier_limits.py) and NEVER allowed to log in (auth-erp refuses it).
    # Not on any user-facing create/update schema on purpose: only backend
    # code creates one. ck_user_system_not_super_admin lives in the revision.
    is_system = Column(Boolean, default=False, nullable=False)

    # Relationships
    company = relationship("Company", back_populates="users")
    clients = relationship(
        "Client", back_populates="advisor", cascade="all, delete-orphan",
        foreign_keys="Client.advisor_id",
    )
    notifications = relationship("Notification", back_populates="user", cascade="all, delete-orphan")
    roles = relationship("Role", secondary=user_role, back_populates="users")


class Notification(Base):
    __tablename__ = "notification"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    status = Column(String, nullable=False, default="PENDING")  # PENDING, ACCEPTED, REJECTED

    # --- [INIT] Possible User data: Add User Fields ---
    # Note: Notifications store user invitation data, not actual user records
    # For role assignments, use the UserInvitation model with its role relationship
    name = Column(String, nullable=False)
    email = Column(String, nullable=False, unique=True)
    age = Column(Integer, nullable=False)
    password_hash = Column(String, nullable=False)
    pending_role_ids: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    # --- [END] Possible User data: Add User Fields ---

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("user.id", ondelete="CASCADE"), nullable=True)

    # Relationships
    user = relationship("User", back_populates="notifications")
    company = relationship("Company", back_populates="notifications")


# mi2: the field apps' notification feed. Not `notification` — that table
# holds user invitations. The three legacy kinds are produced lazily by
# backend-erp when the feed is read; the ZTP_* kinds (zt1, doc 43 §6.8) are
# written eagerly by the run-event consumer; ZTP_MANUAL_STEP (zm1, doc 42d §9)
# by the worker's manual park, technicians only. dedupe_key makes each event insert
# at most once per user.
USER_NOTIFICATION_KINDS = (
    "TASK_ASSIGNED", "TASK_OVERDUE", "PAYMENTS_OVERDUE",
    "ZTP_SUCCEEDED", "ZTP_FAILED", "ZTP_NEEDS_ATTENTION", "ZTP_ROLLBACK_INCOMPLETE",
    "ZTP_MANUAL_STEP",
)
_USER_NOTIFICATION_KIND_CHECK = (
    "kind IN ('TASK_ASSIGNED','TASK_OVERDUE','PAYMENTS_OVERDUE',"
    "'ZTP_SUCCEEDED','ZTP_FAILED','ZTP_NEEDS_ATTENTION','ZTP_ROLLBACK_INCOMPLETE',"
    "'ZTP_MANUAL_STEP')"
)
# zt1: user_notification doubles as the push outbox (doc 43 §6.9). NULL = no
# push; the worker's sender moves PENDING to one of the others. No CHECK.
PUSH_STATES = ("PENDING", "SENT", "NO_TOKEN", "FAILED", "EXPIRED")
_PUSH_PENDING_WHERE = "push_state = 'PENDING'"
PUSH_PLATFORMS = ("android", "ios")
_PUSH_PLATFORM_CHECK = "platform IN ('android','ios')"
PUSH_APPS = ("tecnicos",)
_PUSH_APP_CHECK = "app IN ('tecnicos')"


class UserNotification(Base):
    __tablename__ = "user_notification"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    kind = Column(String(32), nullable=False)
    entity_type = Column(String(32), nullable=True)
    entity_id = Column(Uuid, nullable=True)
    dedupe_key = Column(String(160), nullable=False)
    payload = Column(JSON, nullable=True)
    read_at = Column(DateTime(timezone=True), nullable=True)
    # zt1: one of PUSH_STATES, or NULL for a row that is never pushed.
    push_state = Column(String(12), nullable=True)

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("user.id", ondelete="CASCADE"), nullable=False)

    __table_args__ = (
        CheckConstraint(_USER_NOTIFICATION_KIND_CHECK, name="ck_user_notification_kind"),
        UniqueConstraint("user_id", "dedupe_key", name="uq_user_notification_dedupe"),
        Index("ix_user_notification_feed", "user_id", "read_at", created_at.desc()),
        Index("ix_user_notification_push_pending", "created_at",
              postgresql_where=text(_PUSH_PENDING_WHERE)),
    )


class UserPushToken(Base):
    """zt1 (doc 43 §4): one Expo push token per device. `token` is unique, so a
    phone that signs in as another user moves its token to that user (upsert)."""
    __tablename__ = "user_push_token"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now_gt, onupdate=now_gt)
    token = Column(String(255), nullable=False, unique=True)
    platform = Column(String(8), nullable=False)
    app = Column(String(16), nullable=False)

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)

    __table_args__ = (
        CheckConstraint(_PUSH_PLATFORM_CHECK, name="ck_user_push_token_platform"),
        CheckConstraint(_PUSH_APP_CHECK, name="ck_user_push_token_app"),
    )


class AuditLog(Base):
    """Audit log for tracking super admin actions"""
    __tablename__ = "audit_log"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    action = Column(String, nullable=False)  # e.g., "company.disable", "tier.create"
    resource_type = Column(String, nullable=False)  # e.g., "company", "tier", "user"
    resource_id = Column(String, nullable=True)  # Changed to String to store UUID as text
    details = Column(JSON, nullable=True)  # Store before/after state, additional context
    ip_address = Column(String, nullable=True)

    # Relationships
    user = relationship("User")

    __table_args__ = (
        # al1: the activity timeline (07-registro-actividad) reads this table
        # newest-first with skip/limit on every page load. Tenant scoping is an
        # IN-subquery on user_id applied on top of this scan — see the
        # revision for why there is no (user_id, created_at) composite.
        Index("ix_audit_log_created_at", created_at.desc()),
    )


class UserInvitation(Base):
    """User invitation system for admin-initiated user enrollment"""
    __tablename__ = "user_invitation"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    expires_at = Column(DateTime(timezone=True), nullable=False)  # 7 days from creation
    email = Column(String, nullable=False)
    token = Column(String, nullable=False, unique=True)  # UUID for invitation link
    status = Column(String, nullable=False, default="PENDING")  # PENDING, ACCEPTED, EXPIRED, REVOKED
    name = Column(String, nullable=True)  # Optional pre-fill by admin
    phone = Column(String, nullable=True)  # cfg1: copied onto the User on accept

    # Foreign keys
    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)
    invited_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    accepted_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)

    # Relationships
    company = relationship("Company")
    invited_by = relationship("User", foreign_keys=[invited_by_user_id])
    accepted_user = relationship("User", foreign_keys=[accepted_user_id])
    roles = relationship("Role", secondary=user_invitation_role)


class EmailVerificationToken(Base):
    """One-time token sent by email to confirm a newly-created account before it can log in."""
    __tablename__ = "email_verification_token"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    token = Column(String, nullable=False, unique=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)
    last_sent_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("user.id", ondelete="CASCADE"), nullable=False)

    user = relationship("User")


class PasswordResetToken(Base):
    """One-time token sent by email to authorize a password change."""
    __tablename__ = "password_reset_token"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    token = Column(String, nullable=False, unique=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)
    last_sent_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("user.id", ondelete="CASCADE"), nullable=False)

    user = relationship("User")


# ak1_api_keys: byte-for-byte what the revision installs.
REFRESH_CLIENT_TYPES = ("web", "mobile", "api", "bot")
API_KEY_CLIENT_TYPE_CHECK = "client_type IN ('web','mobile','api','bot')"


class RefreshToken(Base):
    """Server-side record of an issued refresh token (bug-fix/refresh-token-reuse).

    One row per token, keyed by its `jti` claim. A login starts a new
    `family_id`; each /refresh marks the presented row `rotated_at` +
    `replaced_by` and inserts the successor in the same family. Presenting a
    rotated token again is reuse: the whole family gets `revoked_at`.
    auth-erp owns the logic (routers/auth.py); rows past `expires_at` are dead
    and may be deleted.

    ak1_api_keys (SG-03): `client_type` also takes `api` and `bot`. An `api`
    row is a personal API key (the MCP's `upk_` bearer): it never rotates,
    `jti = sha256(key)` hex, `expires_at = now + 100 years`, `name` is the
    label. `bot` rows are the Telegram link families (SG-06, ul1).
    """
    __tablename__ = "auth_refresh_token"
    __table_args__ = (
        CheckConstraint(API_KEY_CLIENT_TYPE_CHECK, name="ck_auth_refresh_token_client_type"),
        Index("ix_auth_refresh_token_family_id", "family_id"),
        Index("ix_auth_refresh_token_user_id", "user_id"),
        Index("ix_auth_refresh_token_expires_at", "expires_at"),
    )

    jti = Column(String(64), primary_key=True)
    family_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    company_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=True)
    client_type = Column(String(10), nullable=False, default="web")
    # ak1: the label of an `api` key; NULL for every other row.
    name = Column(String(60), nullable=True)
    issued_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    rotated_at = Column(DateTime(timezone=True), nullable=True)
    replaced_by = Column(String(64), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)


# ul1_user_channel_link (SG-06): a staff member's chat account linked to their
# Uplink user. Mirrored byte-for-byte by the revision (tests/test_ul1_*).
LINK_CHANNELS = ("telegram",)
LINK_STATUSES = ("CODE", "PENDING", "ACTIVE", "REVOKED")


class UserChannelLink(Base):
    """A Telegram account linked to an Uplink user: web issues a code (CODE),
    the account claims it in a DM (PENDING), an admin approves (ACTIVE, a `bot`
    refresh-token family is created: `family_id`) or the link is REVOKED. The
    gateway then mints 15-minute delegated JWTs for that family. At most one
    live link per external account and per user and channel."""
    __tablename__ = "user_channel_link"
    __table_args__ = (
        CheckConstraint("channel IN ('telegram')", name="ck_user_channel_link_channel"),
        CheckConstraint("status IN ('CODE','PENDING','ACTIVE','REVOKED')", name="ck_user_channel_link_status"),
        Index("uq_user_channel_link_external_live", "company_id", "channel", "external_id", unique=True,
              postgresql_where=text("status IN ('PENDING','ACTIVE')"),
              sqlite_where=text("status IN ('PENDING','ACTIVE')")),
        Index("uq_user_channel_link_user_live", "user_id", "channel", unique=True,
              postgresql_where=text("status IN ('CODE','PENDING','ACTIVE')"),
              sqlite_where=text("status IN ('CODE','PENDING','ACTIVE')")),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    channel = Column(String(12), nullable=False)
    # Telegram from.id / @handle, set when the code is claimed.
    external_id = Column(String(40), nullable=True)
    external_username = Column(String(64), nullable=True)
    status = Column(String(10), nullable=False)
    # sha256 of the 8-character code (10-minute TTL); never the code itself.
    code_hash = Column(String(64), nullable=True)
    code_expires_at = Column(DateTime(timezone=True), nullable=True)
    # The contact phone Telegram verified matched user.phone (informational).
    phone_match = Column(Boolean, nullable=True)
    # The `bot` auth_refresh_token family created on approval.
    family_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)


class Subscription(Base):
    """Subscription billing for companies"""
    __tablename__ = "subscription"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now_gt, onupdate=now_gt)

    # Subscription details
    status = Column(String, nullable=False, default="ACTIVE")  # ACTIVE, PAST_DUE, CANCELED, TRIALING
    billing_type = Column(String, nullable=False, default="AUTOMATIC")  # AUTOMATIC (Stripe), MANUAL (cash/wire)
    billing_cycle = Column(String, nullable=False, default="MONTHLY", server_default="MONTHLY")  # Company's chosen cycle: MONTHLY, YEARLY
    current_period_start = Column(DateTime(timezone=True), nullable=False)
    current_period_end = Column(DateTime(timezone=True), nullable=False)
    cancel_at_period_end = Column(Boolean, default=False, nullable=False)
    canceled_at = Column(DateTime(timezone=True), nullable=True)
    trial_end = Column(DateTime(timezone=True), nullable=True)

    # Foreign keys
    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, unique=True)
    tier_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tier.id"), nullable=False)

    # Stripe integration
    stripe_subscription_id = Column(String, nullable=True, unique=True)
    stripe_customer_id = Column(String, nullable=True)

    # Recurrente integration — set by the subscription.create webhook.
    recurrente_subscription_id = Column(String, nullable=True, unique=True)
    recurrente_checkout_id = Column(String, nullable=True)
    card_last4 = Column(String, nullable=True)
    card_brand = Column(String, nullable=True)

    # Per-tenant billing exceptions (doc 60, sb1), set by the superadmin.
    # discount_percent applies to the tier list price on every invoice for a
    # period starting before discount_until (NULL = indefinite); 100 = complimentary
    # (partner — no invoices at all). billing_note is superadmin-only.
    discount_percent = Column(Integer, nullable=False, default=0, server_default="0")
    discount_until = Column(DateTime(timezone=True), nullable=True)
    billing_note = Column(Text, nullable=True)
    # Doc 61: highest billable client count (clients with an ACTIVE service)
    # seen this period, sampled nightly; billed in arrears when the period ends.
    period_peak_clients = Column(Integer, nullable=False, default=0, server_default="0")
    # Quoted monthly price (GTQ) replacing the tier formula; the discount still applies.
    custom_monthly_price = Column(Float, nullable=True)
    # Doc 61 §7: per-tenant limit overrides ({"max_users": 80, ...}) winning
    # over tier.features (utils/tier_limits.effective_limit). Superadmin-set.
    limit_overrides = Column(JSON, nullable=True)
    # Doc 61 §8: card saved at signup (Recurrente setup checkout); every
    # monthly invoice is charged to it (POST /one_time_payments).
    recurrente_payment_method_id = Column(String, nullable=True)
    # rf1 (doc 69 §4.8): set while the tenant is a partner (permanent discount).
    partner_since = Column(DateTime(timezone=True), nullable=True)
    # rf1 (doc 69 §4.3/§4.7): clawbacks + sub-Q5 remainders, added to the next bill.
    balance_due_cents = Column(Integer, nullable=False, default=0, server_default="0")

    __table_args__ = (
        CheckConstraint("discount_percent >= 0 AND discount_percent <= 100", name="ck_subscription_discount_percent"),
        CheckConstraint("balance_due_cents >= 0", name="ck_subscription_balance_due_nonneg"),
    )

    # Relationships
    company = relationship("Company", back_populates="subscription")
    tier = relationship("Tier", back_populates="subscriptions")
    invoices = relationship("BillingInvoice", back_populates="subscription", cascade="all, delete-orphan")


class PaymentMethod(Base):
    """Payment methods for company billing"""
    __tablename__ = "payment_method"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now_gt, onupdate=now_gt)

    # Payment method details
    type = Column(String, nullable=False)  # "card", "bank_account"
    last4 = Column(String, nullable=False)
    expiry_month = Column(Integer, nullable=True)
    expiry_year = Column(Integer, nullable=True)
    brand = Column(String, nullable=True)  # "visa", "mastercard", etc.
    is_default = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)

    # Foreign keys
    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)

    # Stripe integration
    stripe_payment_method_id = Column(String, nullable=True, unique=True)

    # Relationships
    company = relationship("Company", back_populates="payment_methods")


class BillingInvoice(Base):
    """Subscription billing invoices (different from CRM invoices for customer orders)"""
    __tablename__ = "billing_invoice"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)

    # Invoice details
    invoice_number = Column(String, nullable=False, unique=True)
    invoice_date = Column(DateTime(timezone=True), nullable=False)
    due_date = Column(DateTime(timezone=True), nullable=False)
    paid_at = Column(DateTime(timezone=True), nullable=True)

    # Amounts in cents
    subtotal = Column(Integer, nullable=False)
    tax = Column(Integer, nullable=False, default=0)
    total = Column(Integer, nullable=False)

    # Status
    status = Column(String, nullable=False, default="PENDING")  # PENDING, PAID, FAILED, REFUNDED, VOID (doc 60)
    payment_type = Column(String, default="AUTOMATIC")  # AUTOMATIC, MANUAL

    # Manual payment tracking
    manual_payment_method = Column(String, nullable=True)  # "Wire Transfer", "Check", "Cash"
    manual_payment_note = Column(Text, nullable=True)
    marked_paid_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("user.id"), nullable=True)

    # Foreign keys
    subscription_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("subscription.id", ondelete="CASCADE"), nullable=False)
    payment_method_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("payment_method.id", ondelete="SET NULL"), nullable=True)

    # Stripe integration
    stripe_invoice_id = Column(String, nullable=True, unique=True)
    stripe_payment_intent_id = Column(String, nullable=True)

    # Recurrente integration — second idempotency layer for webhook-recorded
    # charges (one invoice per Recurrente payment intent).
    recurrente_intent_id = Column(String, nullable=True, unique=True)
    # Latest pay-this-invoice hosted checkout (doc 60 §4); the intent webhook
    # matches its checkout.id back to the invoice.
    recurrente_checkout_id = Column(String, nullable=True, index=True)

    # Additional details
    billing_reason = Column(String, nullable=True)  # "subscription_cycle", "subscription_create", "manual"
    notes = Column(Text, nullable=True)
    # Doc 61: the period this invoice bills (NULL on pre-61 invoices) and the
    # client peak it was priced at.
    period_start = Column(DateTime(timezone=True), nullable=True)
    period_end = Column(DateTime(timezone=True), nullable=True)
    billed_clients = Column(Integer, nullable=True)
    # rf1 (doc 69 §5). Invariant:
    # total = net + previous_balance_cents - credit_cents - carried_out_cents
    # (all 0 on pre-rf1 invoices, so net = total there).
    credit_cents = Column(Integer, nullable=False, default=0, server_default="0")  # credits applied (free month incl.)
    previous_balance_cents = Column(Integer, nullable=False, default=0, server_default="0")  # balance carried in
    carried_out_cents = Column(Integer, nullable=False, default=0, server_default="0")  # sub-Q5 remainder moved out
    credit_detail = Column(JSON(none_as_null=True), nullable=True)  # [{reward_id, cents}], read by void
    refunded_cents = Column(Integer, nullable=False, default=0, server_default="0")  # sum of applied refunds
    recurrente_payment_id = Column(String, nullable=True, index=True)  # on_... of a saved-card charge

    __table_args__ = tuple(
        CheckConstraint(f"{col} >= 0", name=f"ck_billing_invoice_{col}_nonneg")
        for col in ("credit_cents", "previous_balance_cents", "carried_out_cents", "refunded_cents")
    )

    # Relationships
    subscription = relationship("Subscription", back_populates="invoices")
    payment_method = relationship("PaymentMethod")
    marked_paid_by = relationship("User", foreign_keys=[marked_paid_by_user_id])


class BillingWebhookEvent(Base):
    """Idempotency log for Recurrente webhook deliveries — PK is the svix-id
    delivery header, so a redelivered event is a no-op (oficina precedent)."""
    __tablename__ = "billing_webhook_event"

    svix_id = Column(String, primary_key=True)
    event_type = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)


# --- rf1 (doc 69 §5): referral and partner programs --------------------------
# Statuses are VARCHAR + CHECK (no PG enum). None of these models has an ORM
# relationship, and Company has none to them: the DB ON DELETE rules govern,
# so a company delete keeps the history it should. "Company gone" is a join
# that finds no company row, never a NULL FK alone.

REWARD_KINDS = ("FREE_MONTH", "REFERRER_CREDIT")
REWARD_STATUSES = ("PENDING_APPROVAL", "APPROVED", "AVAILABLE", "USED", "REJECTED",
                   "INELIGIBLE", "EXPIRED", "FORFEITED", "REVERSED")
REVERSAL_KINDS = ("REFUND", "DISPUTE")
IDENTITY_KINDS = ("NIT", "EMAIL", "PHONE")
REFERRAL_IDENTITY_KINDS = IDENTITY_KINDS + ("CARD",)


def _in(col, values):
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


class Referral(Base):
    """One referred company, captured at signup (doc 69 §4.1)."""
    __tablename__ = "referral"
    __table_args__ = (
        CheckConstraint("referrer_company_id IS NULL OR referrer_company_id <> referred_company_id",
                        name="ck_referral_not_self"),
        UniqueConstraint("referred_company_id", name="uq_referral_referred_company_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    referrer_company_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("company.id", ondelete="SET NULL"), nullable=True, index=True)
    referred_company_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("company.id", ondelete="SET NULL"), nullable=True)
    code = Column(String(12), nullable=False)  # code used (snapshot)
    referred_nit = Column(String, nullable=False)  # normalised snapshots
    referred_email = Column(String, nullable=False)
    referred_phone = Column(String, nullable=False)
    nit_seen_before = Column(Boolean, nullable=False)
    free_period_start = Column(DateTime(timezone=True), nullable=True)
    referrer_paid_at = Column(DateTime(timezone=True), nullable=True)  # set by delete_company (§4.1)


class ReferralReward(Base):
    """FREE_MONTH (referred) or REFERRER_CREDIT (referrer); one per kind per referral (§4.2)."""
    __tablename__ = "referral_reward"
    __table_args__ = (
        CheckConstraint(_in("kind", REWARD_KINDS), name="ck_referral_reward_kind"),
        CheckConstraint(_in("status", REWARD_STATUSES), name="ck_referral_reward_status"),
        CheckConstraint("amount_cents IS NULL OR amount_cents >= 0", name="ck_referral_reward_amount_nonneg"),
        CheckConstraint("remaining_cents >= 0 AND remaining_cents <= COALESCE(amount_cents, 0)",
                        name="ck_referral_reward_remaining"),
        CheckConstraint("clawed_cents >= 0", name="ck_referral_reward_clawed_nonneg"),
        UniqueConstraint("referral_id", "kind", name="uq_referral_reward_referral_kind"),
        # Leading company_id also serves the plain company_id lookups.
        Index("ix_referral_reward_company_status_expires", "company_id", "status", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now_gt, onupdate=now_gt)
    referral_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("referral.id", ondelete="CASCADE"), nullable=False)
    company_id: Mapped[uuid.UUID] = mapped_column(  # beneficiary
        Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(16), nullable=False)
    status = Column(String(20), nullable=False)
    amount_cents = Column(Integer, nullable=True)
    remaining_cents = Column(Integer, nullable=False, default=0, server_default="0")
    source_invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("billing_invoice.id", ondelete="SET NULL"), nullable=True)
    unlock_invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("billing_invoice.id", ondelete="SET NULL"), nullable=True)
    ineligible_reasons = Column(JSON, nullable=True)
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    decision_note = Column(Text, nullable=True)
    unlocked_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    reversal_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("billing_reversal.id", ondelete="SET NULL"), nullable=True)
    reversed_at = Column(DateTime(timezone=True), nullable=True)
    forfeited_at = Column(DateTime(timezone=True), nullable=True)
    clawed_cents = Column(Integer, nullable=False, default=0, server_default="0")


class BillingReversal(Base):
    """A Recurrente refund (re_...) or dispute (di_...) (§4.7). payload holds
    customer email/name: superadmin-only."""
    __tablename__ = "billing_reversal"
    __table_args__ = (
        CheckConstraint(_in("kind", REVERSAL_KINDS), name="ck_billing_reversal_kind"),
        UniqueConstraint("gateway_id", name="uq_billing_reversal_gateway_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now_gt, onupdate=now_gt)
    kind = Column(String(8), nullable=False)
    gateway_id = Column(String, nullable=False)
    status = Column(String, nullable=True)
    reason = Column(String, nullable=True)
    amount_cents = Column(Integer, nullable=True)  # refunds only
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("billing_invoice.id", ondelete="SET NULL"), nullable=True)
    linked_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    payload = Column(JSON, nullable=True)
    applied_at = Column(DateTime(timezone=True), nullable=True)


class BillingCard(Base):
    """Every card a company saved (card history, §4.5 CARD_SHARED)."""
    __tablename__ = "billing_card"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True)
    payment_method_id = Column(String, nullable=False)
    card_key = Column(String(64), nullable=False, index=True)


class CompanyIdentity(Base):
    """Append-only identity history (NIT / EMAIL / PHONE, normalised); outlives the company (§4.1)."""
    __tablename__ = "company_identity"
    __table_args__ = (
        CheckConstraint(_in("kind", IDENTITY_KINDS), name="ck_company_identity_kind"),
        UniqueConstraint("company_id", "kind", "value", name="uq_company_identity_company_kind_value"),
        Index("ix_company_identity_kind_value", "kind", "value"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    company_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("company.id", ondelete="SET NULL"), nullable=True, index=True)
    kind = Column(String(8), nullable=False)
    value = Column(String(255), nullable=False)


class ReferralIdentity(Base):
    """Referrer identity snapshot at signup (+ CARD keys); outlives the referrer (§4.1)."""
    __tablename__ = "referral_identity"
    __table_args__ = (
        CheckConstraint(_in("kind", REFERRAL_IDENTITY_KINDS), name="ck_referral_identity_kind"),
        UniqueConstraint("referral_id", "kind", "value", name="uq_referral_identity_referral_kind_value"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now_gt)
    referral_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("referral.id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(8), nullable=False)
    value = Column(String(255), nullable=False)
