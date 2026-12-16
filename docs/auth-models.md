# Auth Models

## Description

SQLAlchemy ORM models for authentication, authorization, tenancy, email/password
token flows, and the SaaS billing plane (`database_utils/models/auth.py`).

## Goal

Provide a single shared definition for auth-related database tables consumed by
both auth-erp (primary) and backend-erp (token/permission validation).

## Models (in `database_utils/models/auth.py`; table names in parens)

| Model | Purpose |
|-------|---------|
| `Tier` (tier) | SaaS subscription plans (features/modules JSON) |
| `Company` (company) | Multi-tenant ISP company. `mobile_settings` JSON (mi2): `{bank_account, collector_daily_goal, technician_daily_goal}`, validated by `schemas.company.MobileSettings`. `dunning_settings` JSON (cp1, doc 52): auto-suspension mode/threshold, captive-portal switch + contact, promise window/capacity/reconnection, validated by `schemas.company.DunningSettings`, NULL = everything off. `provisioning_zone` (pz1, String(64), NULL = default worker): which provisioning worker serves the tenant, see `utils.provisioning_jobs.company_in_zone`. `workflow_daily_message_cap` (6.23.0, `wf1`): the tenant's daily cap on workflow messages, NULL = the default 500, set by superadmin only. `playbook_management` JSON (6.30.0, `mpb1`, doc 70 §7.1): the playbook self-management request `{status PENDING/APPROVED/DENIED/CANCELLED/REVOKED, reason, requested_by, requested_at, ack_version, decided_by, decided_at, note}`, validated by `schemas.company.PlaybookManagement`; NULL = Uplink-managed, never asked; self-managed exactly when `status == "APPROVED"` (read through `utils.provisioning_gates.playbooks_self_managed`, junk fails closed). Written only by auth-erp's transition service, never through `CompanyUpdate` |
| `User` (user) | Authenticated user (incl. super-admin flag). `home_latitude` / `home_longitude` (ca1, FLOAT NULL, both or neither by `ck_user_home_location` in the revision): where a collector lives, used by the back-office to suggest collection areas |
| `Role` (role) | Permission group |
| `Permission` (permission) | Single access right (resource + action) |
| `Notification` (notification) | Pending user **invitation** (despite the name) |
| `UserNotification` (user_notification) | Notification feed (mi2): `kind` in `USER_NOTIFICATION_KINDS` (TASK_ASSIGNED/TASK_OVERDUE/PAYMENTS_OVERDUE, produced lazily by backend-erp when the feed is read; since `zt1` also ZTP_SUCCEEDED/ZTP_FAILED/ZTP_NEEDS_ATTENTION/ZTP_ROLLBACK_INCOMPLETE, written eagerly by backend-erp's run-event consumer, doc 43 §6.8; since `zm1` also ZTP_MANUAL_STEP, written by the worker when a run child parks on a manual step, technicians only, doc 42d §9; CHECK), `dedupe_key` unique per user, `payload` JSON, `read_at`, `push_state` (zt1: NULL = never pushed, else one of `PUSH_STATES` PENDING/SENT/NO_TOKEN/FAILED/EXPIRED — the table is its own push outbox, partial index `ix_user_notification_push_pending`) |
| `UserPushToken` (user_push_token) | zt1 (doc 43 §4): one Expo push token per device — `token` UNIQUE (a phone signing in as another user moves its token by upsert), `platform` in `PUSH_PLATFORMS` (android/ios), `app` in `PUSH_APPS` (tecnicos), company/user FKs CASCADE |
| `AuditLog` (audit_log) | Immutable audit trail (see `utils/audit_utils.py`) |
| `UserInvitation` (user_invitation) | Invitation flow |
| `EmailVerificationToken` (email_verification_token) | Email verification flow — existing users were grandfathered by the `c1f_verify_grandfather` migration |
| `PasswordResetToken` (password_reset_token) | Password reset flow |
| `RefreshToken` (auth_refresh_token) | Server-side record of every issued refresh token (rt1), PK = the JWT `jti` claim. `family_id` groups a login's rotation chain; `/refresh` sets `rotated_at` + `replaced_by` on the presented row and inserts the successor; presenting a rotated token again (reuse) sets `revoked_at` on the whole family; logout revokes the family. Also `user_id` (FK CASCADE), `company_id` (FK CASCADE, nullable), `client_type` (`web`/`mobile`/`api`/`bot`, CHECK `ck_auth_refresh_token_client_type`, ak1), `name` VARCHAR(60) NULL (ak1: the label of an `api` key; an `api` row is a personal API key: never rotates, `jti = sha256(key)` hex, `expires_at` = now + 100 years; `bot` rows are the Telegram link families, SG-06), `issued_at`, `expires_at` (indexed; expired rows are dead and deletable). Logic lives in auth-erp `routers/auth.py` |
| `UserChannelLink` (user_channel_link) | ul1, SG-06: a staff member's Telegram account linked to their Uplink user. `status` CODE (web issued a code: `code_hash` sha256 of the 8-char code, `code_expires_at` 10 min) -> PENDING (the account claimed it in a DM: `external_id`, `external_username`, `phone_match`) -> ACTIVE (admin approved: `approved_by/at`, `family_id` = the `bot` refresh-token family whose revocation kills the link) or REVOKED (`revoked_by/at`). `channel` CHECK `telegram` (`LINK_CHANNELS`), `status` CHECK `LINK_STATUSES`. Partial uniques: one live (PENDING/ACTIVE) link per `(company_id, channel, external_id)`, one live (CODE/PENDING/ACTIVE) link per `(user_id, channel)`; REVOKED rows never block a relink. `company_id`/`user_id` CASCADE, `approved_by`/`revoked_by` SET NULL |
| `Subscription` (subscription) | Company's SaaS subscription |
| `PaymentMethod` (payment_method) | SaaS billing payment method |
| `BillingInvoice` (billing_invoice) | SaaS subscription invoice |
| `BillingWebhookEvent` (billing_webhook_event) | Recurrente webhook delivery idempotency log — `svix_id` string PK + `event_type`/`created_at` (rb1) |
| `Referral` (referral) | rf1 (doc 69): one referred company, captured at signup. `referrer_company_id` / `referred_company_id` FK company **SET NULL** (`referred_company_id` UNIQUE, `ck_referral_not_self`), `code` snapshot, normalised `referred_nit`/`referred_email`/`referred_phone` snapshots, `nit_seen_before`, `free_period_start`, `referrer_paid_at` |
| `ReferralReward` (referral_reward) | rf1: `FREE_MONTH` (referred) or `REFERRER_CREDIT` (referrer), `UNIQUE (referral_id, kind)`; `status` in `REWARD_STATUSES`; `amount_cents` / `remaining_cents` (`≤ COALESCE(amount_cents, 0)`) / `clawed_cents`; `source_invoice_id` / `unlock_invoice_id` / `reversal_id` SET NULL; `company_id` (beneficiary) and `referral_id` CASCADE; index `(company_id, status, expires_at)` |
| `BillingReversal` (billing_reversal) | rf1: a Recurrente refund (`re_…`) or dispute (`di_…`), `kind` REFUND/DISPUTE, `gateway_id` UNIQUE, `invoice_id` SET NULL, `payload` (superadmin-only: holds customer email/name) |
| `BillingCard` (billing_card) | rf1: card history, one row per saved card (`payment_method_id`, `card_key` indexed); company CASCADE |
| `CompanyIdentity` (company_identity) | rf1: append-only identity history (`kind` NIT/EMAIL/PHONE, normalised `value`), `UNIQUE (company_id, kind, value)`, index `(kind, value)`; company **SET NULL** so it outlives the company |
| `ReferralIdentity` (referral_identity) | rf1: the referrer's identity snapshot per referral (`kind` NIT/EMAIL/PHONE/CARD), `UNIQUE (referral_id, kind, value)`, referral CASCADE, no FK to company |

Note the two billing domains: these SaaS-billing models cover ISP companies
paying Uplink; **subscriber** billing (ISP end-customers) lives in the CRM/ISP
models ([crm-models.md](crm-models.md), [isp-models.md](isp-models.md)).

`TierChangeRequest` (the manual tier-change approval workflow) was removed —
superseded by Recurrente self-serve checkout/cancel. Its physical
`tier_change_request` table is still present pending a later destructive-change
release (drop-after-prod rule); see [limitations.md](limitations.md).

## Connections to Other Components

- **auth-erp**: primary consumer of all auth models; drives the email flows
  via the shared [email service](email-service.md)
- **backend-erp**: reads User, Company, Role, Permission for auth validation
  (`utils/jwt_utils.py`, `utils/permission_utils.py`)
- **cron-erp**: hits auth-erp's billing endpoints that operate on
  Subscription/BillingInvoice
- **Seeds**: `alembic/seeds/rbac_seed.py` (permissions/roles), `alembic/seeds/tier_seed.py` (importable as `seeds.*` because `env.py` adds the alembic dir to `sys.path`)
- **Auth schemas** ([schemas.md](schemas.md)): Pydantic representations
  (admin-set passwords on `UserCreate` / `UserUpdate` / `SuperAdminCreate`
  need 8+ characters since 6.39.0)

## Key Implementation Details

- All models use UUID v4 `id` primary keys with `created_at` /
  `updated_at` timestamps
- Foreign keys use `ondelete="CASCADE"` or `SET NULL` as appropriate
- Many-to-many: User ↔ Role and Role ↔ Permission via association tables
- Billing/status fields are **not** Python enums — they are plain
  `Column(String)` fields whose allowed values are documented in inline comments:
  `Subscription.status` (ACTIVE/PAST_DUE/CANCELED/TRIALING),
  `Subscription.billing_type` (AUTOMATIC/MANUAL),
  `Subscription.billing_cycle` (MONTHLY/YEARLY),
  `BillingInvoice.status` (PENDING/PAID/FAILED/REFUNDED). The only enum in this
  area, `NotificationStatus`, is defined in `schemas/notification.py` (a schema),
  not in the auth model.
- System role names live in `constants/roles.py` (`Roles`:
  ADMIN/VIEWER/COLLECTOR/TECHNICIAN — the human-facing global built-ins since
  `rr1_four_builtin_roles` — plus `CAPTIVE_PORTAL` (`cp1_dunning`: holds only
  `captive_portal.access`, the captive portal's per-tenant service user, never
  granted to humans); tenants add custom roles with `company_id` set and
  may not reuse these names). Only the **global** ADMIN role (`company_id IS
  NULL`) gets the `*` wildcard (`PermissionChecker`) or passes
  `get_admin_user` / `require_roles` — name matches on tenant roles never count.
  `web.access` gates the web dashboard (VIEWER + custom roles hold it;
  COLLECTOR/TECHNICIAN are mobile-only). VIEWER holds every `read` permission
  except `device_credentials.read` (`vw1_viewer_no_credential_read`,
  `rbac_seed.VIEWER_PERMISSION_FILTER`)
- **Recurrente gateway columns** (`rb1_recurrente_billing`, additive):
  `Tier.recurrente_product_id`/`recurrente_price_id` (monthly)/
  `recurrente_price_yearly_id` — a NULL price id means the tier is not
  purchasable online; `Company.recurrente_customer_id` — created lazily on
  first checkout; `Subscription.recurrente_subscription_id` (unique),
  `recurrente_checkout_id`, `card_last4`, `card_brand` (display fields);
  `BillingInvoice.recurrente_intent_id` (unique) — webhook charge idempotency.
  `BillingWebhookEvent` provides the second idempotency layer: one row per
  svix delivery id.
- **Billing exceptions + pay-by-invoice** (`sb1_billing_exceptions`, 6.21.0, doc 60,
  additive): `Subscription.discount_percent` (int, default 0, CHECK 0–100; 100 =
  complimentary), `discount_until` (NULL = indefinite; applies to periods starting
  before it), `billing_note` (superadmin-only text);
  `BillingInvoice.recurrente_checkout_id` (indexed) — latest pay-this-invoice
  checkout, matched by the intent webhook. `BillingInvoice.status` also takes `VOID`.
- **Referral and partner programs** (`rf1_referral_programs`, 6.31.0, doc 69,
  purely additive): `Company.referral_code` (VARCHAR(12), UNIQUE, generated lazily by
  auth-erp); `Subscription.partner_since` (partner flag) and `balance_due_cents`
  (clawbacks + sub-Q5 remainders added to the next bill, CHECK ≥ 0);
  `BillingInvoice.credit_cents` / `previous_balance_cents` / `carried_out_cents` /
  `refunded_cents` (int, default 0, each CHECK ≥ 0), `credit_detail` (JSON
  `[{reward_id, cents}]`, read by void) and `recurrente_payment_id` (indexed, the
  `on_…` of a saved-card charge). Invariant: `total = net + previous_balance_cents −
  credit_cents − carried_out_cents`, so pre-rf1 invoices (all 0) have `net = total`.
  Statuses are VARCHAR + CHECK built from `REWARD_KINDS`, `REWARD_STATUSES`,
  `REVERSAL_KINDS`, `IDENTITY_KINDS`, `REFERRAL_IDENTITY_KINDS`. **No ORM relationship
  on `Company` (nor on the six tables): the DB `ON DELETE` rules govern**, so a
  company delete keeps the referral history it should; in code "company gone" is a
  join that finds no `company` row, never a NULL FK alone. SQLite applies those rules
  only with `PRAGMA foreign_keys=ON`, so company-delete behaviour is tested in
  `tests/pg/test_rf1_pg.py`.

## Environment Variables

- **Usage-based pricing** (`up1_usage_pricing`, 6.22.0, doc 61): `Tier.included_clients`,
  `extra_client_price` (GTQ/client above the included count), `quote_above_clients`
  (informational) — NULL = flat tier; `Subscription.period_peak_clients` (highest count of
  clients with an ACTIVE service this period, billed in arrears) and `custom_monthly_price`
  (quoted price replacing the formula), `limit_overrides` (per-tenant caps over `tier.features`,
see `utils/tier_limits.py`) and `recurrente_payment_method_id` (card saved at signup, charged
monthly); `BillingInvoice.period_start`/`period_end`/
  `billed_clients`. The revision moves every tenant onto the single tier `Uplink`.
- `POSTGRES_*` / `DATABASE_URL` / `DB_URL` — database connection (via `database.py`)
