# CRM Models

## Description

SQLAlchemy ORM models for the CRM domain (`database_utils/models/crm.py`):
clients, orders + the payment ledger, invoices, custom fields, the task board,
integrations, and the uplink-mobile field records (uploaded files, collection
routes/visits, cash sessions, collection areas, task closeouts). The
per-company WhatsApp bot menu lives in its own module, `models/whatsapp_bot.py`
(see below).

## Goal

Provide a single shared definition for CRM database tables consumed primarily
by backend-erp (cron-erp reaches them only through backend-erp's HTTP API).

## Models (in `database_utils/models/crm.py`; table names in parens)

| Model | Purpose |
|-------|---------|
| `Client` (client) | Tenant's subscriber/customer. `payment_day` (SMALLINT NULL, CHECK 1..31, pd1) is the client's usual payment day of month. `code` (VARCHAR(16) NOT NULL, cc1) is a short per-company client id — the legacy id from `[LEGACY_ID:…]` where one existed, otherwise a random 6-char code (`utils/client_code.py`, DB default `client_code_generate()`); overrideable, unique per company case-insensitively (`uq_client_company_code`), format CHECK `ck_client_code_format`, and exposed to playbooks as `{{client.code}}`. `installation_status`/`installation_date` (and the `InstallationStatus` enum) were DROPPED by `cf1_drop_client_install_fields` — a single stored install state is ambiguous under multi-service; install truth is `client_service.install_state` ([isp-models.md](isp-models.md)) and the clients list/detail derive `services_total`/`services_installed` rollups in backend-erp. `client_group_id` (cg1, doc 68 §1: UUID NULL, FK `client_group` ON DELETE SET NULL, index `ix_client_client_group`) puts the client in at most one group; relationship `client_group` is **viewonly and company-scoped** (`client_group.company_id = client.company_id` in the join), so an id naming another tenant's group reads as no group — writes always set `client_group_id`, and backend-erp gates and ownership-checks every assignment |
| `ClientGroup` (client_group) | cg1 (doc 68 §1): a tenant-defined client group. `name` VARCHAR(60), unique per company (`uq_client_group_company_name`); `color` a palette key `grey`/`blue`/`green`/`yellow`/`red` (default `grey`, CHECK `ck_client_group_color`, never hex); `auto_suspension_mode` NULL/`OFF`/`REPORT`/`ON` (CHECK `ck_client_group_mode`) and `min_overdue_orders` NULL or ≥ 1 (CHECK `ck_client_group_min`). NULL = the tenant's `DunningSettings` value; the group's threshold only adds grace (`max(group, tenant)`). The rule is evaluated only in backend-erp `services/dunning.py`. `company_id` FK CASCADE |
| `Order` (order) | Customer order — enums include `OrderStatus`, `OrderType`, `PaymentStatus` |
| `OrderItem` (order_item) | Order line item; bills a `ServicePlan` (`service_plan_id`) with `unit_price_cents`/`product_name` snapshots. The legacy `product_id` column was dropped by `ld1_legacy_drop`. `quantity >= 1` (`ck_order_item_quantity_positive`, `sec1_quantity_checks`, 6.39.0; `OrderItem*` schemas `ge=1`) |
| `Invoice` (invoice) | Customer invoice |
| `Payment` (payment) | **Cycle 1 payment ledger** — `PaymentKind`, `PaymentMethodType` (`LEGACY` = money received outside Uplink: reference `LEGACY_BACKFILL` for the migration backfill, `PREVIOUS` for a previous payment at a doc 78 backdated create/back-fill; never user-pickable, reference immutable in backend-erp); `idempotency_key` (pi1); `allocation_id` (rows of one multi-order collection share it) and `cash_session_id` (FK, the collector box it landed in) since mi2 |
| `UploadedFile` (uploaded_file) | Polymorphic evidence store (`UploadedFileOwnerType` TASK_CLOSEOUT/COLLECTION_VISIT/CASH_SESSION/PAYMENT); `idempotency_key` + partial unique per company since mi2 |
| `CashSession` (cash_session) | Collector cash box, `CashSessionStatus` OPEN/CLOSED/DEPOSITED (DEPOSITED since mi1) + SUBMITTED/REJECTED/APPROVED (cr1: collector submits, admin with `cash_sessions.review` approves/rejects; `submitted_at`, `reviewed_at`, `reviewed_by`, `review_note`); mi2 adds `opening_cents`, `deposited_at`/`deposited_cents`/`deposit_reference`, `closed_expected_cash_cents` (frozen at close), `reopen_count`, `movements` |
| `CashMovement` (cash_movement) | Cash top-up into a box; client-generated id = idempotency key (mi2) |
| `CollectionArea` (collection_area) | ca1: a collector's area drawn in the back-office (Configuración -> Áreas de cobro). `polygon` JSON ring of `[lat, lng]` pairs (open, at least 3 distinct points, validated by `schemas.collection_area.normalize_polygon`), `color` `#RRGGBB`, `name` unique per company, `collector_id` FK user SET NULL with at most one area per collector. CHECKs on color and polygon live in the revision only |
| `CollectionRoute` (collection_route) | A collector's day route (rs1): `route_date`, `status` `CollectionRouteStatus` OPEN/CLOSED, `collector_id` FK user RESTRICT; `stops` → `RouteStop` |
| `RouteStop` (route_stop) | One client on a route: `sequence`, `status` `RouteStopStatus` PENDING/VISITED/NO_CONTACT; `visits` → `CollectionVisit` |
| `CollectionVisit` (collection_visit) | Outcome of a stop: `outcome` `CollectionVisitOutcome` PAID/PARTIAL/NO_CONTACT, `visit_code` `CollectionVisitCode` (camelCase values `noOneHome`/`noMoney`/`promise`/`refused`/`complaint`/`moved`, the strings cobros sends verbatim (`VISIT_REASONS`) — mapped with `values_callable`; `noMoney` added by vn1, 6.28.0, doc 68 §2), `promise_date`, `note`, optional `payment_id` / `signature_file_id` |
| `TaskCloseout` (task_closeout) | One-to-one technician closeout of a `Task` (tc1): checklist state, serial number / device match, GPS fix, signer |
| `PaymentVoidRequest` (payment_void_request) | pv1, CB-09: a request to void one PAYMENT (approval writes the REFUND row; the ledger stays append-only). `order_id`/`payment_id` RESTRICT, `requested_by`/`reviewed_by` SET NULL, `channel` web/mobile/telegram (`VOID_CHANNELS`), `reason_code` WRONG_CLIENT/WRONG_AMOUNT/DUPLICATE/OTHER (`VOID_REASON_CODES`), `reason` (>= 3 chars after trim), `status` PENDING/APPROVED/REJECTED/CANCELLED (`VOID_STATUSES`), `reviewed_at`, `review_note`, `refund_payment_id` (SET NULL). CHECKs and `uq_payment_void_request_pending` (one PENDING per payment, partial unique) are on the model too, so consumers' SQLite tests enforce them. Permissions `Permissions.PAYMENTS_VOID_REQUEST` / `PAYMENTS_VOID_APPROVE` |
| `CustomFieldDefinition` / `ClientCustomFieldValue` | Dynamic per-tenant client fields. Also a **provisioning input**: each value is emitted as the playbook variable `client.<field_key>` (doc 33 follow-up), so a subscriber's static IP or VLAN can be templated into device config. Values are stored as strings and coerced by `field_type` at resolution |
| `Task` (task) | Work item; `status` PENDING/ASSIGNED/IN_PROGRESS/DONE/CANCELLED (`TASK_STATUSES`, `ck_task_status`; CANCELLED, tt1, is closed like DONE: sticky, in neither `OPEN_STATUSES` nor `ASSIGNMENT_STATUSES`), PENDING and ASSIGNED derived from the technician assignment (`utils/task_status.py`); `route_sequence` = order in the technician's route for `scheduled_date` (dispatch ETL, `dr1_task_route_sequence`); `latitude`/`longitude` = the task's own reference point, both or neither (`ck_task_location`, `tl1_task_location`, doc 46; NULL = derived in backend-erp `utils/tasks.reference_point`; output-only on `TaskOut`, inputs on the backend's `TaskCreateIn`/`TaskUpdateIn`); `onu_auto_assigned` BOOLEAN NOT NULL false = the server picked `inventory_item_id` (custody-first / warehouse FIFO, backend-erp `services/onu_assignment.py`; auto picks are re-evaluated on technician change, manual ones never; output-only on `TaskOut`; `oa1_task_onu_auto_assigned`, doc 45); `started_at`/`completed_at` + `step_progress` JSON (per-step field progress, mi2); `materials` → `TaskMaterial`; `job_kind` `TaskJobKind` INSTALL/FAULT/CHANGE/REMOVE/SUSPEND/MAINTENANCE/RELOCATION (mi1) / RECONNECT (pa1) / PLAN_CHANGE (tt1, doc 85); assignees via the `TaskAssignee` model (`task_assignee`, M2M with a `role`); `TaskLinkedObjectType` CLIENT/ORDER/CLIENT_SERVICE/INVENTORY_ITEM (RECURRING_ORDER removed by `ld1`). **`nm1_network_managed` (doc 71 §4.1):** `office_action` VARCHAR(20) NULL, one of `OFFICE_ACTIONS` (NETWORK_CUT / NETWORK_RECONNECT / NETWORK_REMOVE / NETWORK_SWAP / RUN_BY_HAND / NETWORK_PLAN_CHANGE / TERMINATE_REQUESTED (ot1, OT-03: a closed REMOVE order left the service live, the office terminates it)): an office task asking the back office to act on the network for an unmanaged service, or the record that closes a failed run by hand; `ck_task_office_action` (`office_action IS NULL OR (office_action IN (…) AND job_kind IS NULL)`, declared on the model too) keeps every office task out of dispatch and tecnicos. `provisioning_run_id` (FK `provisioning_run`, SET NULL, `ix_task_provisioning_run_id`) = the run a RUN_BY_HAND task closes; `completed_by` (FK `user`, SET NULL) + `completion_note` VARCHAR(500) = who closed any task and why (stamped by backend-erp). None is on a Create/Update schema here. **`tt1_task_types`:** `task_type_id` (FK `task_type`, SET NULL, indexed; relationship `Task.task_type`, lazy select, list endpoints joinedload) + `reason` VARCHAR(500) (what a `requires_reason` type or a cancel records); `target_service_plan_id` (FK `service_plan`, RESTRICT, indexed) = the plan a plan-change order moves to, allowed only on a PLAN_CHANGE job or a NETWORK_PLAN_CHANGE office task (`ck_task_target_plan`, COALESCE-guarded because a bare OR of two NULLs passes a CHECK) |
| `TaskType` (task_type) | tt1: per-tenant subtype of a fixed job kind: `key` (unique per company, `uq_task_type_company_key`), `name`, `job_kind` (plain string, `ck_task_type_job_kind`: the eight field kinds, never PLAN_CHANGE), `requires_reason`, `active`, `position`. No seed; an empty table is today's behaviour. Schemas `TaskTypeIn`/`TaskTypePatch` (key and job_kind immutable)/`TaskTypeOut`/`TaskTypeLite` |
| `TaskMaterial` (task_material) | Materials reported on a task, one row per device type (`uq_task_material_task_type`); `quantity` in `device_type.unit`, `consumed_quantity`/`shortfall`/`consumed_at` stamped when the task becomes DONE (mi2) |
| `TaskTemplate` (task_template) | Task blueprint |
| `Integration` (integration) | External API connection — `IntegrationAuthType` NONE/API_KEY/BEARER_TOKEN/BASIC_AUTH; `enabled` (bool, default true — disabled = kept but refused by consumers) and `provider` (nullable tag, `WHATSAPP_BUSINESS`, `RECURRENTE` (pl1) or `TELEGRAM_BOT` (6.23.0, no migration: the column has no CHECK); schemas type it as a `Literal`) since fg1; `is_default` (bool, default false: explicit "use as default", the backend computes the effective default) and `menu_enabled` (bool, default true: false = silent for unsolicited messages) since ch1 |
| `IntegrationInterest` (integration_interest) | ii1 (6.25.0, doc 65 D33): a tenant's "Me interesa" on a coming-soon provider or a "Sugerir" (provider NULL + note). `company_id`, `user_id` (SET NULL), `provider` VARCHAR(32), `type` VARCHAR(16), `note` VARCHAR(500); unique `(company_id, type, COALESCE(provider,''))`; a repeat click bumps `updated_at` |
| `ClientChat` (client_chat) | ch1 (6.25.0, doc 65 §6.4): the chat a client verified from, per Conversation integration. `address` (WhatsApp digits / Telegram chat_id), `username` (Telegram @), `verified_at`, `last_inbound_at`; unique `(client_id, integration_id, address)` so a household chat links to several clients; indexes `(integration_id, address)`, `(company_id, client_id)` |

## WhatsApp bot menu (`models/whatsapp_bot.py`)

| Model | Purpose |
|-------|---------|
| `WhatsAppBotConfig` (whatsapp_bot_config) | wb1: the WhatsApp bot (Nova) menu, one row per company (`uq_whatsapp_bot_config_company`). `enabled` (false = the bot uses its built-in menu), `welcome_text`, `menu_button_text` (default `Ver opciones`), `options` JSON validated on every write by `schemas.whatsapp_bot` ([schemas.md](schemas.md)); the gateway reads it through backend-erp's whatsapp-config endpoint |
| `PaymentLink` (payment_link) | pl1: one online payment link asked of a gateway (today only Recurrente) for one order (`models/payment_link.py`). `status` CREATING/PENDING/PAID/EXPIRED/REVIEW/FAILED (`PaymentLinkStatus`; `ACTIVE_PAYMENT_LINK_STATUSES` = CREATING, PENDING), `amount_cents`, `currency`, `payment_methods`, `expires_at`, `checkout_id`/`checkout_url`/`live_mode`, `last_checked_at`/`checks`, `intent_id` (unique), `payment_id` → payment, `paid_at`, `review_reason`, `wa_integration_id` (FK integration SET NULL) / `wa_to` (VARCHAR(32), the client's WhatsApp number, PII: never in `PaymentLinkOut` nor the workflow engine) / `notified_at` (doc 59 §6: where and whether the client was told the payment landed). One live link per order. Never the source of truth for "paid": backend-erp confirms with the gateway and records through `PaymentService` |

## Connections to Other Components

- **backend-erp**: primary consumer of all CRM models
- **cron-erp**: calls backend-erp's `/recurring-orders/process-all-due` URLs (billing runs off `ClientService`)
- **ISP models** ([isp-models.md](isp-models.md)): `ServicePlan` replaced the
  legacy `Product`; `ClientService` carries the recurring billing that
  `RecurringOrder` used to (both legacy tables dropped by `ld1_legacy_drop`)
- **Workflow engine** ([workflow-engine.md](workflow-engine.md)): fires on CRM
  entity events; `CREATE_ORDER`/`CREATE_TASK` steps create these rows;
  `HTTP_REQUEST` steps use `Integration` credentials
- **CRM schemas** ([schemas.md](schemas.md)): Pydantic representations

## Key Implementation Details

- All models: UUID v4 primary key + `created_at`/`updated_at` timestamps
- `ld1_legacy_drop` (4.0.0) removed `Product`, `RecurringOrder`/`RecurringOrderItem`
  and `TaskState` (tables + `order.recurring_order_id`, `order_item.product_id`,
  `task.task_state_id`); the `RecurrenceEnum`/`RecurringOrderStatus` enums stay
  (`ClientService` uses them)
- Enums: `OrderStatus`, `OrderType`, `PaymentStatus`, `PaymentKind`,
  `PaymentMethodType`, `RecurrenceEnum`, `RecurringOrderStatus`,
  `ServiceAvailability`, `CustomFieldType` (TEXT/NUMBER/EMAIL/PHONE/URL/DATE/BOOLEAN),
  `TaskJobKind` (INSTALL/FAULT/CHANGE/REMOVE/SUSPEND/MAINTENANCE/RELOCATION/RECONNECT — RECONNECT since pa1, doc 56), `TaskLinkedObjectType` (CLIENT/ORDER/CLIENT_SERVICE/INVENTORY_ITEM),
  `IntegrationAuthType`, `UploadedFileOwnerType`, `UploadedFileKind` (PHOTO/SIGNATURE),
  `CollectionRouteStatus`, `RouteStopStatus`, `CollectionVisitOutcome`,
  `CollectionVisitCode`, `CashSessionStatus`
  (`InstallationStatus` removed by `cf1_drop_client_install_fields`)
- Task assignees: many-to-many with `User` via the `task_assignee` table

## Environment Variables

- `POSTGRES_*` / `DATABASE_URL` / `DB_URL` — database connection (via `database.py`)
