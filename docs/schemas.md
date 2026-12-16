# Pydantic Schemas

## Description

Pydantic v2 request/response schemas for all models — 38 modules in
`database_utils/schemas/`, shared between auth-erp and backend-erp to keep API
contracts consistent (frontend-erp consumes the resulting JSON shapes via the
backend proxies).

## Goal

Validate API inputs and serialize API outputs with a single shared schema
definition across services.

## Schema Modules (in `database_utils/schemas/`)

One module per entity. `schemas/__init__.py` star-imports all modules and runs
`model_rebuild()` to resolve circular Order/billing_due forward references.

| Domain | Modules |
|---|---|
| Auth / tenancy | `user`, `company`, `role`, `permission`, `invitation`, `notification`, `audit_log`, `requests` (Login + flat company-only Signup), `email_verification`, `password_reset` |
| SaaS billing | `tier`, `subscription`, `payment_method`, `billing_invoice`, `referral` (doc 69) — rb1 extends `tier` and `subscription` (see below) |
| CRM | `client`, `custom_field`, `order`, `order_item`, `payment`, `invoice`, `billing_due` (cron due-billing + generation/gap DTOs), `task`, `task_template`, `integration`, `whatsapp_bot` (wb1, see below) |
| Field ops (uplink-mobile) | `mobile_integration` (`UploadedFileOut`, `CollectionRouteOut`, `RouteStopOut`, `CollectionVisitCreate`/`Out` — `idempotency_key` forwarded to the payment for PAID/PARTIAL, `CashSessionOut`, `CashSessionClose` {`counted_cash_cents`, `deposit_slip_photo_id`}, `TaskCloseoutCreate`/`Out`), `collection_area` (ca1: `CollectionAreaCreate`/`Update`/`Out` — `name` 1..80 stripped, `color` `#RRGGBB` upper-cased, `polygon` through `normalize_polygon`: `[lat, lng]` pairs in range, a closing repeat dropped, 3..1000 distinct points; `Update` takes `collector_id: null` to unassign; `CollectorHomeUpdate` {`home_latitude`, `home_longitude`}, both or neither) |
| ISP | `service_plan`, `client_service`, `inventory`, `playbook`, `device_category`, `insight` (Cycle 4; v2 since 1.33.0) |
| Network config (Cycle 5) | `acs_registration`, `device_credential`, `device_action_log` (`DeviceActionLogOut` only — rows are append-only, no write schemas), `provisioning_settings` (the transport axis + ACS config live here since `tr1_transport_axis`; no ZTP switch: ZTP is always on, `zt1`'s `ztp_enabled` was removed in 6.7.0 / `zt3_ztp_always_on` (a stale `ztp_enabled` key in a PATCH is ignored). `ProvisioningSettingsUpdate` rejects an explicit `null` for every NOT NULL column — `enabled`, `dial_target`, `proxy_kind`, `acs_auth_required` — with a 422 instead of the router's 500; omitted fields stay omitted) |
| Workflow | `workflow` |
| Generic | `pagination` — `PaginatedResponse[T]` wrapper |

Two modules have been deleted over the life of this repo, and the distinction
matters when reading `__init__.py`:

- `schemas/network.py` — deleted with the free-form network-graph removal
- `schemas/network_access.py` — deleted by `tr1_transport_axis` with the
  `network_access` table; its two surviving fields (`acs_base_url`,
  `acs_auth_required`) are on `schemas/provisioning_settings.py`
  (Cycle 2 `c2d_graph_removal`); a comment in `__init__.py` still records it.
- `schemas/topology.py` — deleted in **Cycle 10** (doc 35) together with the
  `Topology` / `TopologyDeviceType` / `TopologyPlaybook` models. Its one
  still-needed export, **`normalize_purpose`**, moved to
  [`schemas/playbook.py`](#cycle-10-network-graph-doc-35--schema-changes) —
  purposes now key playbook *bindings*, not topologies.

### Device metrics (6.38.0, revision `dm1_device_metrics`, doc 75)

`schemas/device_metric.py`: `DeviceMetricCreate` (exactly one of `device_type_id` /
`inventory_item_id`, else `SCOPE_REQUIRED: ...`), `DeviceMetricUpdate` (partial, `extra=forbid`:
the scope cannot change), `DeviceMetricOut`. `normalize_oid` strips one leading dot and refuses
anything but a numeric dotted OID of 4+ arcs and at most 200 chars (`INVALID_OID: ...`); it runs on
`oid`, `label_oid` and `subtract_from_oid`. `instances` are trimmed, de-duplicated, at most 64 of
128 chars; `scale` finite, non-zero, |scale| ≤ 1e9.

## Connections to Other Components

- **auth-erp** and **backend-erp** import schemas directly from this package
- **Models** ([auth-models.md](auth-models.md), [crm-models.md](crm-models.md),
  [isp-models.md](isp-models.md), [workflow-models.md](workflow-models.md)):
  schemas mirror model fields
- **frontend-erp**: no direct dependency; its API responses are shaped by
  these schemas via the backends

## Key Implementation Details

- `Out` schemas use `from_attributes=True` for ORM compatibility
- Sensitive fields are excluded from `Out` schemas (e.g. `password_hash`);
  integration `credentials` are returned masked (`IntegrationOut.from_orm_masked`,
  `api_key`/`token`/`password`/`app_secret`/`webhook_secret` → `***`; `app_secret` = the tenant's Meta App Secret that signs its WhatsApp Business webhooks; `webhook_secret` = the Recurrente webhook signing secret, server-set by backend-erp)
- `integration` (fg1): `IntegrationCreate` gains `provider:
  Optional[Literal["WHATSAPP_BUSINESS", "RECURRENTE", "TELEGRAM_BOT"]] = None` and `enabled: bool = True`;
  `IntegrationUpdate` gains both as Optional (None = unchanged — so `provider`
  can't be cleared via PATCH); `IntegrationOut` exposes `provider`/`enabled`
- doc 65 integration types (6.25.0): `IntegrationType = Literal[CONVERSATION, PAYMENTS, EMAIL, HTTP]`; `IntegrationOut` + `menu_enabled: bool = True` and `is_default: bool = False` (raw flag); `IntegrationUpdate` + `menu_enabled`/`is_default` (Optional); `IntegrationCreate` + `menu_enabled` (None = true); `IntegrationInterestIn` (extra=forbid; `type`, free `provider` <= 32, `note` <= 500; needs a provider or a non-blank note), `IntegrationInterestOut` (flat superadmin rows with `company_name`/`user_name`), `ClientChatOut` (`integration_id`, `provider`, `username`, `verified_at`, `last_inbound_at`; no address)
- doc 65 workflow v2 edits: `WorkflowDefinition.schema` is `Literal[1, 2]` (default 1); `DefinitionProblem.severity` `error|warning` (default error); `TestRunIn.channel` `whatsapp|telegram|None`; `TemplateOut.requires` dict (default `{}`)
- `PaginatedResponse[T]`: generic paginated wrapper
- `order_item.product_id` is gone (`ld1_legacy_drop`); `OrderItemBase.service_plan_id`
  is required
- UUID fields serialize as strings in JSON responses

### Cycle 7 (core config, doc 25) — extensions to existing modules

- `device_category`: `tier` on Base/Update with a normalizing validator
  (strip/upper, must be in `DEVICE_CATEGORY_TIERS`, empty → None) so the DB
  CHECK never fires as a raw 500
- `inventory`: `DeviceType*.cli_platform` (free string); `InventoryItem*`
  mgmt surface — `mgmt_host`/`mgmt_port`/`cli_protocol` (normalizing validator
  against `CLI_PROTOCOLS`) PATCHable via the existing inventory update; the
  worker-stamped `mgmt_last_check_at`/`mgmt_last_check_ok` appear **only** on
  `InventoryItemOut` (read-only)
- ~~`topology`~~: the pinned-chain write shapes (`TopologyChainEntryIn/Out`,
  `TopologyCreate`/`TopologyUpdate`) went with the module in Cycle 10
- `playbook`: `PLAYBOOK_DRIVERS` gains `ping`; `PlaybookStep.target_item_id`
  (and the same on `PlaybookPrecondition`) — an inventory_item id or a
  `{{variable}}` rendered by the executor, declared so it round-trips through
  `model_dump()` instead of being silently dropped
- `client_service`: `ClientServiceOut.install_state`/`installed_at` — read-only
  (deliberately absent from `ClientServiceUpdate`; written only by backend-erp's
  `recompute_install_state`)

### Network-managed services and office tasks (doc 71, `nm1`, 6.32.0)

- `ClientServiceOut` gains `network_managed: bool = False` (the column) and
  two backend-COMPUTED fields: `network_run: Optional[ServiceNetworkRun]`
  (the latest non-dry run) and `open_office_tasks: List[OfficeTaskRef] = []`.
  Filled on detail, single-service responses and the list filtered by
  `client_id`; None / `[]` elsewhere means "not computed".
- `ServiceNetworkRun` `{id, purpose, status, error_code, outcome, created_at,
  finished_at, unresolved=False}`; `OfficeTaskRef` `{id, office_action, name,
  created_at}`.
- `TaskOut` gains `office_action`, `provisioning_run_id`, `completed_by`,
  `completed_by_name` (filled by backend-erp) and `completion_note`. Output
  only: no Create/Update schema here carries any of them (`completion_note`
  is written through the backend's own `TaskUpdateIn`).

### Brownfield adoption (doc 30) — `client_service` schema changes

- `ClientServiceOut` gains `adopted_at`/`adopted_by_user_id`/`adoption_note`
  (Out-only, never on Create/Update — `migration_source` precedent) and
  `activation_evidence` (Out-only, backend-COMPUTED — not a DB column; values
  from `isp.ACTIVATION_EVIDENCE_VALUES`: `'provisioned'` | `'attested'` |
  `None`; populated only on list/detail/adopt/un-adopt responses — `None`
  elsewhere means "not computed", not "no evidence")
- `ClientServiceAdoptIn` — `POST /client-services/{id}/adopt` body: `note`
  required non-empty (stripping validator), `installed_at` optional historical
  install date (applied only while the service's `installed_at` is NULL). The
  service-lifecycle cycle's `topology_id` field was removed again in Cycle 10 —
  where the CPE sits in the plant is stated by attaching the node, not by the
  attestation. Inherited by `ClientServiceAdoptBulkItem`, so the bulk campaign
  path accepts the same shape
- `ClientServiceAdoptBulkItem` (AdoptIn + `client_service_id`) and
  `ClientServiceAdoptBulkIn` (`items`, 1–500) — `POST /client-services/adopt-bulk`
  body
- `ClientServiceAdoptBulkRowResult` (`status` `'adopted'`|`'error'`; `error`
  `'NOT_FOUND'`|`'ALREADY_ADOPTED'`) and `ClientServiceAdoptBulkOut`
  (`results` + `adopted_count`/`error_count`) — the bulk response (per-row,
  never all-or-nothing)

### Admin-set passwords need 8 characters (6.39.0, security audit #94)

- `UserCreate.password`, `UserUpdate.password` and `SuperAdminCreate.password`
  are `constr(min_length=8)` (was 6), matching invitation, reset and signup.
  Existing 6- and 7-character passwords still log in (only the hash is
  stored); UI copy should say "at least 8 characters".

### TR-069 serial (6.42.0, revision `ts1_inventory_tr069_serial`)

`InventoryItemBase` / `InventoryItemUpdate` gain optional `tr069_serial`
(strip + uppercase, blank → None, same `_normalize_serial` as
`schemas/acs_registration.py`); `InventoryItemOut` returns it.

### Backdated services (6.41.0, revision `bs1_billing_start_date`, doc 78)

- `ClientServiceCreate` gains `start_date` (date), `network_managed` (bool,
  honoured only for a past start), `cpe_device_type_id`, `cpe_serial`
  (max 64, stripped, blank → None), `paid_period_dates` (list of dates) and
  `installation_fee_paid`. All defaulted, so an old payload is unchanged.
- `ClientServiceOut` gains `billing_start_date` (the column) and
  `billing_start` (the model property: the column, else the GT date of
  `created_at`).
- `OrderLastPaymentOut.reference` tells the two LEGACY kinds apart
  (`LEGACY_BACKFILL` / `PREVIOUS`).
- `billing_due.py`: `RegeneratePeriodRequest.paid_period_dates`,
  `RegeneratePeriodResponse.paid_order_ids`, new `BillingStartIn`
  (`billing_start_date`, `note` max 500) and `BackdatePreviewOut` (`periods`,
  `period_amount_cents`, `installation_fee_cents`, `next_generation_date`,
  `billing_day`).

### Quantity and price bounds (6.39.0, security audit #68)

- `OrderItemBase.quantity` / `OrderItemUpdate.quantity`, `ClientServiceCreate.quantity`
  and `ClientServiceBillingUpdate.quantity`: `ge=1` (DB backstop: the
  `sec1_quantity_checks` CHECKs).
- `ServicePlanCreate` / `ServicePlanUpdate` refuse a negative `price`,
  `price_cents` or `installation_price_cents` (`NEGATIVE_PRICE: ...`); zero
  stays allowed (free plans). Not on `ServicePlanBase`, so `ServicePlanOut`
  still reads a legacy negative row.

### Inventory hardening (6.39.0, security audit #69, #70, #12/#13)

- `is_safe_probe_command(cmd) -> bool`: one line of at most 100 characters, no
  control characters and no `;` `[` `]` `{` `}` `$` `` ` `` `|` `>` (command
  separators / substitution, and pipes/redirects such as IOS `| redirect`,
  `| append`, Junos `| save` that write files), whose first word (lower-cased) is one of
  `PROBE_COMMAND_VERBS = ("show", "display", "get")` (founder D7), or exactly
  one bare word from `PROBE_COMMAND_BARE = ("help", "list")` (Fiberhome AN5516
  has no show/display at its top level; CSR's OLT probes with `help`), or a
  RouterOS path command (starts with `/`) whose last word is `print`.
  `DeviceTypeCreate` / `DeviceTypeUpdate` refuse a `default_attributes`
  whose `probe_command` fails it with `PROBE_COMMAND_UNSAFE: ...`. Not on
  `DeviceTypeBase`, so `DeviceTypeOut` still reads an old row;
  `connectivity.enqueue_connectivity_check` falls back to
  `DEFAULT_PROBE_COMMAND` (and logs a warning) for a stored unsafe value.
- `INVENTORY_MGMT_FIELDS = frozenset({"mgmt_host", "mgmt_port", "cli_protocol", "nat_port"})`:
  the one list backend-erp uses to require `provisioning_settings.update` on a
  PATCH / xlsx import that touches the dial target (founder D4; models-utils
  adds no permission).
- `EquipmentEventBase` holds every event field; `EquipmentEventCreate(Base)`
  refuses `event_metadata` with a `swap` key (`RESERVED_METADATA_KEY: swap` —
  only backend-erp's CPE swap writes it, building the row directly);
  `EquipmentEventOut(Base)` reads real swap events unchanged.

### ClientUpdate has no `company_id` (6.39.0, security audit #6)

- `ClientUpdate.company_id` is removed: a client PATCH can never move the row to
  another tenant. Pydantic's default `extra="ignore"` drops the key, so an old
  caller that still sends it keeps working and the row stays put. backend-erp
  `routers/clients.py` must drop its `client_in.company_id` branch in the same
  pin bump (it would raise `AttributeError`).

### Client groups (6.29.0 `cg1`, doc 68 §1) — `client` schema changes

- `ClientGroupColor = Literal["grey", "blue", "green", "yellow", "red"]` — a
  palette key, never hex.
- `ClientGroupRef {id, name, color}` (`from_attributes`).
- `ClientBase`, `ClientCreate`, `ClientUpdate` gain `client_group_id:
  Optional[UUID] = None`. On update an explicit `null` (kept by
  `exclude_unset`) removes the client from its group.
- `ClientOut.client_group: Optional[ClientGroupRef]`, read from the
  company-scoped viewonly `Client.client_group`.
- The group CRUD wire schemas live in backend-erp (`schemas/client_groups.py`).

### Client codes and payment day (4.5.0 `cc1`, 4.2.0 `pd1`) — `client` schema changes

- `ClientCreate.code` / `ClientUpdate.code` (`Optional[str]`): trimmed and
  uppercased by `utils/client_code.normalize_client_code` (`^[A-Z0-9-]{1,16}$`,
  else `ValueError`); `None`/blank means "generate one" on create and "leave
  unchanged" on update. `ClientOut.code` is typed optional but the column is NOT
  NULL, so a read always carries it. Per-company uniqueness
  (case-insensitive) is the DB's `uq_client_company_code`; callers retry on it.
- `ClientBase`/`ClientUpdate.payment_day`: optional, 1..31.

### Client install-field removal (doc 31) — `client` schema changes

- `ClientBase`/`ClientUpdate` (and thus `ClientCreate`/`ClientOut`) drop
  `installation_status`/`installation_date` — the columns and the
  `InstallationStatus` enum were removed by `cf1_drop_client_install_fields`
  (install truth is `client_service.install_state`)
- `ClientOut` gains `services_total`/`services_installed` (`int`, default
  `0`) — the services-summary rollup, Out-only and backend-COMPUTED by
  backend-erp's clients list/detail endpoints from `client_service` rows
  (`install_state='INSTALLED'` for the second count); never stored, never on
  Create/Update (`activation_evidence` precedent)

### Recurrente tenant billing (rb1) — `tier` / `subscription` schema changes

- `SubscriptionOut` gains `recurrente_subscription_id`/`card_last4`/`card_brand`
  (Optional, mirror the rb1 columns)
- `TierOut` gains `recurrente_product_id`/`recurrente_price_id`/
  `recurrente_price_yearly_id` (Optional — admin-facing)
- **sb1 (6.21.0, doc 60)**: `SubscriptionOut` gains `discount_percent`/`discount_until`
(never `billing_note`); new `SubscriptionExceptionUpdate` (superadmin PATCH:
`discount_percent` 0–100, `discount_until`, `billing_note`, `activate_manual`);
`BillingInvoiceOut` gains `notes`.
- **up1 (6.22.0, doc 61)**: tier schemas + `included_clients`/`extra_client_price`/
`quote_above_clients`; `SubscriptionOut` + `period_peak_clients`/`custom_monthly_price`;
`SubscriptionWithTier` + the tier pricing fields, `billable_clients`, `estimate_total` (cents, set by
auth-erp), `billing_access`, `has_card`; `SubscriptionExceptionUpdate.custom_monthly_price` /
`limit_overrides`; `BillingInvoiceOut` +
`period_start`/`period_end`/`billed_clients`.
- `TierPublic` gains `purchasable: bool = False` — stamped by the endpoint from
  `recurrente_price_id` presence; the raw price id is never exposed publicly

### Cycle 8 (network UX, doc 26) — `playbook` schema changes

- `PlaybookBase` drops `target_vendor` and `target_category`; `PlaybookCreate`
  drops them from its optional overrides too. **This half stands.**
- `PlaybookOut` drops `target_category_id`. Cycle 8 also added
  `topology_id: Optional[UUID]` and `PlaybookStep.target_position`; **both were
  removed again in Cycle 10** — see below.
- `PlaybookDefinition` is otherwise unchanged (steps still carry `target_item_id`)

### Cycle 10 (network graph, doc 35) — schema changes

`schemas/topology.py` is **deleted** along with its models.

`schemas/playbook.py`:

- **hosts `normalize_purpose(v)`** now — strip → upper → replace `' '`/`'-'`
  with `'_'` → regex-validate against `PLAYBOOK_PURPOSE_PATTERN` (renamed from
  `TOPOLOGY_PURPOSE_PATTERN`, `models/isp.py`). Deliberately module-level and
  importable: the provision endpoint body schema
  (`ClientServiceProvisionIn`), the binding endpoints and the engine's
  `ENQUEUE_PROVISIONING` config path all share this exact normalization, so a
  tenant typing `'Activation'` or `'activation '` always matches the seeded
  `ACTIVATION` binding.
- `PlaybookBase` carries **no ownership field at all** — a playbook row is again
  a plain company-scoped library entry. `topology_id` is gone from `PlaybookOut`;
  ownership lives in the `device_type_playbook` / `inventory_item_playbook`
  tables ([network-models.md](network-models.md)).
- `PlaybookStep.target_position` is **deleted**. A playbook binds to one device
  type and therefore runs on exactly one device, so there is no chain slot left
  to address: the executor defaults the step target to `{{device.item_id}}` and
  `target_item_id` remains the power-user override.

`schemas/client_service.py`:

- `ClientServiceBase` drops `topology_id` and gains the **two network inputs**:
  - `cpe_item_id: Optional[UUID]` — the subscriber's edge device. Nullable,
    because a brownfield service attested from the field legitimately has no
    equipment record.
  - `cpe_parent_id: Optional[UUID]` — **write-only**. It attaches the CPE under
    that node in the same request so the two inputs land together or not at all,
    but it is a property of the *item*, not of the service, and is never echoed
    back on `ClientServiceOut`.
- `ClientServiceUpdate` swaps `topology_id` for the same two fields.
- `ClientServiceOut` gains `path_changed_at: Optional[datetime]` —
  machine-written, never accepted on an Update schema.
- `ClientServiceAdoptIn` **drops `topology_id`**: attestation records that a
  service was *already installed*, while where its CPE sits in the plant is a
  separate physical fact stated by attaching the node.

> **Known drift — two vestigial topology surfaces remain.**
> `ServicePlanBase`/`ServicePlanUpdate.default_topology_id` is still declared in
> `schemas/service_plan.py`, and `utils/workflow_fields.py` still lists
> `client_service.topology_id` (`fk_to: "topology"`) as a trigger-context field.
> The backing **column and table are gone** (`ng2_topology_drop`), so the first
> is an accepted-but-ignored request field that can never round-trip and the
> second is a trigger field that can never match. Nothing reads them; they are
> inert rather than dangerous, but they are not intended and should be removed in
> a follow-up. Recorded here so the wiki does not claim a cleanliness the code
> does not have.
>
> No Pydantic schema exists for `ProvisioningRun` — backend-erp shapes the
> `/automations/runs` response itself (so it, not models-utils, exposes the
> run's `mode` / `guided_timeout_seconds`).
>
> **Guided runs (6.8.0, doc 50):** `ClientServiceProvisionIn` (the
> `/provision` body) carries `mode: Literal["AUTOMATIC","GUIDED"] = "AUTOMATIC"`
> and `guided_timeout_seconds: Optional[int]` (300–14400, `None` = the run
> default 1800). backend-erp's `ClientServiceLifecycleIn` lives in its own
> router and adds the same two fields there.

### Port-level topology (4.4.0, doc 40, revision `pt1_port_topology`)

`schemas/inventory.py`:

- `PortTemplateGroup` (`name`, `slots?`, `start` = 1, `count`, `medium`,
  `direction`), `PortSpec`, `expand_port_template(groups)` (accepts models or
  the raw stored dicts), `validate_port_template` (list rules; `[]` → `None`).
  See [network-models.md](network-models.md) for every limit.
- `DeviceTypeCreate`/`DeviceTypeUpdate`/`DeviceTypeOut` gain `port_template` and
  `path_role`. A template on a lot type is a 422
  `PORT_TEMPLATE_REQUIRES_SERIALIZED` (on Update only when both fields are sent;
  the backend checks a lone template against the stored flag). `path_role` goes
  through `normalize_path_role` (strip, blank → `None`, `PATH_ROLE_PATTERN`, not
  secret-named); `path_role_shadows_category(db, role)` is the DB check behind
  the backend's `PATH_ROLE_SHADOWS_CATEGORY`. On Update an explicit `null`
  clears the template (`model_fields_set`).
- No port/link response schemas here: backend-erp owns `PortOut`/`UplinkOut`
  (`schemas/network_graph.py`).

`schemas/playbook.py`:

- `ComputedVar` (`key`, `expr`, `min?`, `max?` as strict ints) and
  `PlaybookDefinition.computed: List[ComputedVar] = []`. Declared because the
  library routes store `model_dump()`, which drops unknown keys. The validator
  parses every `expr` (`utils/playbook_expr.py`), refuses secret-named keys and
  operands, `input.*`, forward/self references, more than 16 entries, and any
  `{{computed.x}}` token (templates, requests, preconditions, `on_failure`,
  rollback) whose key is not declared — matched on each raw step string's
  token bodies with the renderer's `[ \t]*` head rule, never on a JSON dump
  (which escapes a tab).
  Since 4.5.2 (review F1) a `computed` token must be exactly
  `{{computed.<key>}}` (plus filters): `{{computed.onu.y}}` or
  `{{computed[0].x}}` is refused with `COMPUTE_NAME`, because `evaluate_all`
  never produces such a name and only a caller-supplied value could fill it.

### Engine v2 (6.3.0, doc 42, revision `pe1_playbook_phases`) — `playbook` format

`schemas/playbook.py` — one playbook is still one purpose on one device type;
the definition now holds the phases at the top level (the founder's layout):

| Key | Meaning |
|---|---|
| `variables`, `computed` | unchanged (`input.*`, `computed.*`) |
| `session` | `PlaybookSession`, ssh/telnet only: `enable` (`command` "enable", `password_prompt` "ssword", `enabled_prompt` "#" — the password is a `CLI_ENABLE` credential), `config_command` (required by a `config_mode` step), `exit_command` "exit", `error_patterns` (None = platform default in backend-erp; a match = `COMMAND_REJECTED`), `busy_patterns` (a match = `DEVICE_BUSY`) |
| `secrets` | `[PlaybookSecret{key, length 8..63 (12), stable (false), visible (retired)}]`, generated once per RUN, or once per SERVICE when `stable` (6.45.0, PB-07: `create_run` reuses the service's value, see utilities.md `provisioning_runs`; refused on `wifi_*` with `SECRET_STABLE_WIFI`; omitted from dumps when false), read as `{{secret.<key>}}`; `visible` is retired (6.44.1): still accepted, ignored, never dumped, stripped by `normalize_definition`; a secret output is always `sensitive`. |
| `preconditions` / `configuration` / `verification` / `rollback` | `[PlaybookStep]`; `configuration` ≥ 1 step; names unique across all four; `__session__` reserved |
| `outputs` | `[PlaybookOutput{key, label, value, unit?, audience ⊆ {technician, office, customer}, shareable, sensitive}]`, ≤ 16 |

`PlaybookStep` gains `label` (≤ 80, static) / `hint` (≤ 200, static),
`idempotent` (was silently dropped — bug §3.2.2), `config_mode`, `capture`
(`PlaybookCapture{key, regex with exactly one group, type number|text, label,
unit, min/max (number, literal or ONE token), equals (text), all (text only: EVERY match joined by newlines, ≤ 50, no threshold, readable from an output only)}`, ≤ 8 per step,
≤ 32 per playbook, never secret-named), `wait_until`
(`PlaybookWaitUntil{tries 2..30, interval_seconds 1..60}`, tries × interval
≤ 600) and `undoes`. `on_failure` is **retired**. `PlaybookStepValidation` gains
`expect_regex` / `expect_not_regex` (every string is rendered before
comparing).

**Save-time rules** (`PlaybookDefinition.validate_definition`; the error code is
the prefix of the message): `PHASE_FIELD_NOT_ALLOWED` (`undoes` outside
rollback, `capture` in rollback, `wait_until` outside preconditions/verification
except on a tr069 configuration step, `config_mode` outside ssh/telnet
configuration/rollback, the step guard `precondition` and `idempotent` outside
configuration), `CONFIG_COMMAND_REQUIRED`, `UNDOES_UNKNOWN_STEP`,
`CAPTURE_UNDECLARED` (a step reads only captures of EARLIER steps, in
preconditions → configuration → verification order; rollback and outputs may
read any), `CAPTURE_SECRET_NAME`, `REGEX_UNSUPPORTED` (`check_regex`: ≤ 256
chars, no lookaround, backreference or named group, compiled with tokens as a
literal; escaped text such as `\(?=` or `\\1` is not mistaken for a
construct; a leading `(?i)`/`(?m)`/`(?s)` is fine — backend-erp's `re2.compile`
is the authority), `SECRET_UNDECLARED`, `OUTPUT_SECRET_MIXED` (a secret output
is exactly `{{secret.<key>}}`; it is always `sensitive`, refused as false),
`OUTPUT_SHARE_AUDIENCE` (`shareable` needs `technician`), `OUTPUT_CUSTOMER_SENSITIVE` (a `customer` output is never sensitive), and the `computed`
checks across every phase, validation/threshold strings and output values.
No `extra="forbid"` (the editor round-trips unmodelled keys).

**Legacy shape.** `normalize_definition(d)` (a `mode="before"` validator, so
every save stores v2; also used by every reader) converts `{steps, rollback}`:
`configuration = steps` (on_failure stripped); per-step `on_failure` becomes
rollback steps with `undoes` in reverse order, else the legacy `rollback` is
kept without `undoes`; rollback names that collide get a ` (rollback)` suffix.
Precedence: `configuration` wins over an empty or identical `steps` (the
mirror round-tripping); differing `steps` next to `configuration` is
`LEGACY_STEPS_CONFLICT`. `PlaybookDefinition.steps` is never stored;
`PlaybookOut.definition` is `PlaybookDefinitionOut`, which returns a read-only
`steps` mirror (= `configuration`) for the pre-doc-48 editor (removed in `pe2`).
frontend-erp's `lib/playbookPhases.ts` ports this function; both sides run the
same golden cases from a byte-identical, hash-locked fixture
(`tests/fixtures/playbook_normalize.json` here,
`test_playbook_normalize_fixture.py`), so a change to either fails CI until
the fixture, the port and both hash pins move together.

Helpers: `job_steps(definition, phase, probe=False)` (a phase's list, the
`__session__` probe prepended; `phase=None` = standalone, preconditions +
configuration + verification flattened), `shared_device_wait_errors(definition)`
(`WAIT_TOO_LONG_FOR_SHARED_DEVICE` above 120 s — the router calls it for a
non-CPE binding), `playbook_warnings(definition, category_tier=, purpose=)`
(`ROLLBACK_EMPTY`, `ROLLBACK_WITHOUT_UNDOES`, `ENABLE_WITHOUT_SESSION`,
`NOT_RESEND_SAFE`, `CPE_NETWORK_PRECONDITION` — warnings, never errors),
`is_resend_safe(step)`, `output_secret_ref(value)`,
`mask_sensitive_outputs(outputs)` / `mask_log_outputs(log)` (`value: null` on
every `sensitive` or `secret` output entry, doc 42 §10.1; `mask_log_outputs`
also blanks the captures named in `log.sensitive_captures` in `log.captures`
and in each step entry's `captures`), `sensitive_capture_keys(definition)`
(capture keys read by a non-secret `sensitive` output — the executor masks
them in `display`/`checks` and writes them to `log.sensitive_captures`); constants `PHASE_KEYS`,
`SESSION_PROBE_STEP`, `SECRET_ALPHABET`, `SHARED_DEVICE_WAIT_MAX_SECONDS`.

**Manual steps (6.5.0, doc 42d).** `PLAYBOOK_DRIVERS` gains `manual`
(`MANUAL_DRIVER`): a step a person performs. `PlaybookStep.manual` is a
`PlaybookManualSpec` — `instructions` (template, 1–2000 chars), `fields`
(≤ 12 `PlaybookManualField` `{key, label (static ≤ 80), value (template ≤ 512),
copyable = true, secret = false}`, keys unique) and `checklist` (≤ 8
`PlaybookManualCheck` `{key, label (static ≤ 120)}`, keys unique). A manual
step takes only `name, label, hint, driver, timeout_seconds, manual` (+ `undoes`
in rollback); its `timeout_seconds` is the confirm deadline, default
`MANUAL_TIMEOUT_DEFAULT` 1800, range `MANUAL_TIMEOUT_MIN`–`MAX` 300–3600.
Save-time codes: `MANUAL_PHASE_NOT_ALLOWED` (only configuration and
rollback), `MANUAL_SPEC_REQUIRED`, `MANUAL_FIELD_NOT_ALLOWED` (a refused step
field, a `manual` block on another driver, or fields/checklist on a rollback
step — a rollback manual step is a non-blocking notice),
`MANUAL_SECRET_IN_TEXT` (instructions reading `secret.*`, `acs.inform_password`
or any secret-named token), `MANUAL_SECRET_MIXED` (a field reading a secret is
exactly one token with no filter; it is forced `secret: true`, and `false` is
refused; a field hand-marked `secret: true` is held to the same one-token rule). `CAPTURE_UNDECLARED` / `SECRET_UNDECLARED` / `COMPUTE_NAME` and the
resolver's up-front token refusal also scan the `manual` block.
`is_resend_safe` is true for a manual step. `playbook_warnings` adds
`MANUAL_UNVERIFIED` (manual configuration step, empty verification) and
`MANUAL_OUTSIDE_ACTIVATION` (binding purpose other than ACTIVATION);
`ROLLBACK_EMPTY` fires for a manual step with no rollback. Execution (park,
confirm, reveal, expiry) lives in backend-erp.

`ProvisioningJobOut.log` is serialized through `mask_log_outputs`, so a
sensitive output a child job wrote into `log.outputs` (before `advance_run`
merged it into `run.outputs`), or the capture behind it, is never returned by
any job endpoint; the stored log keeps the value (later children render it).
`ProvisioningJobOut.variables` (6.25.2) goes through `mask_secrets`, so a
secret-named input such as `input.wifi_password` is returned as `***`.

**Playbook inputs (6.25.2).** `PlaybookVariable` gains optional `min_length`
/ `max_length` (TEXT only, `1 <= min <= max <= 64`, `MAX_INPUT_LENGTH`).
Enforcement and dry-run stand-ins: [playbook-language.md](playbook-language.md#6252-playbook-inputs).

### Insights v2 (1.33.0, revision `iv1_insights_v2`) — `insight` schema changes

- **`InsightChartSpec` is deleted.** Chart `spec` is an opaque `Dict[str, Any]`.
  backend-erp owns query-spec v2 (`insights/spec.py`), validates it on every
  write, and stores the normalized dump. Reads never re-validate, so a stale
  spec cannot 500 a dashboard GET.
- `viz: Optional[Dict[str, Any]]` on `InsightChartBase`/`InsightChartUpdate`,
  and `default_time_range: Optional[Dict[str, Any]]` on
  `InsightDashboardBase`/`InsightDashboardUpdate`. Both are opaque, and
  backend-erp validates them.
- `ordering` left `InsightChartBase`. It is `Optional[int] = None` on
  `InsightChartCreate` (None means the backend assigns `max+1`, or the list index
  for inline charts), optional on `InsightChartUpdate`, and a required `int` on
  `InsightChartOut`.
- PATCH semantics depend on `exclude_unset`: an explicit `viz: null` or
  `default_time_range: null` is distinguishable from "not sent", and clears
  the value. Pinned by `tests/test_insight_schemas_v2.py`.
- The read wrappers that add `accessible` (`InsightChartView`,
  `InsightDashboardView`) live in backend-erp, not here.

### Inventory intake (6.1.0, doc 47, revision `ri1_inventory_received_at`)

`schemas/inventory.py`:

- `InventoryItemOut.received_at: datetime` (read-only). Deliberately **not** on
  `InventoryItemBase`/`Create` (backend-erp's `create_item` does
  `InventoryItem(**item_in.dict())`, so an explicit `None` would be written as
  NULL) nor on `InventoryItemUpdate` (xlsx is the only edit path).
- `InventoryReceiveIn` — `device_type_id`, exactly one of `warehouse_id?` /
  `custodian_user_id?` (enforced by backend-erp, not the schema; doc 55),
  `serials` (1..100),
  `condition` (default NEW), `received_at?` (naive → America/Guatemala via
  `make_aware_gt`), `purchase_date?`, `cost_cents?` (≥0, per unit),
  `supplier?`/`reference?` (≤120), `notes?`, `receipt_id?` (client-generated
  idempotency key).
- `InventoryReceiveRow` — `serial_number`, `result`
  `CREATED|DUPLICATE|INVALID`, `code?` (`SERIAL_EMPTY|SERIAL_TOO_LONG`),
  `warning?` (`SERIAL_PATTERN_MISMATCH`), `item?: InventoryItemOut`.
- `InventoryReceiveOut` — `receipt_id`, `created`, `warnings`, `duplicates`,
  `invalid`, `rows`.

Pinned by `tests/test_inventory_received_at.py`.

### Mobile integration (mi1/mi2, 2026-09-29)

- `payment.py`: `PaymentCreate` / `FullPaymentCreate` gain
  `idempotency_key: Optional[str]` (max 64). `PaymentOut` gains
  `allocation_id` and `cash_session_id`.
- `inventory.py`: `InventoryItemUpdate` gains `latitude` (−90..90),
  `longitude` (−180..180), `gps_precision_m` (≥0); `InventoryItemOut` returns
  them. Warehouse Create/Update/Out gain `latitude`/`longitude`.
- `company.py`: `BankAccount` (`holder`, `bank`, `account`, `type`,
  `currency` default GTQ) and `MobileSettings` (`bank_account`,
  `collector_daily_goal`, `technician_daily_goal`), both `extra="forbid"`.
  `CompanyUpdate` and `CompanyOut` gain `mobile_settings`.
  `merge_settings(stored, patch, Model)` deep-merges a partial `CompanyUpdate.mobile_settings`/`dunning_settings` patch (set keys only) over the stored JSON and re-validates; auth-erp's PATCH must use it instead of `setattr`-replacing the column. `MobileSettings` gains `working_days` (cp1: unique ints 0..6, Mon=0, sorted,
  non-empty; `None` = `DEFAULT_WORKING_DAYS` Mon-Sat). `DunningSettings`
  (cp1, doc 52 §2.1, `extra="forbid"`): `auto_suspension_mode` OFF/REPORT/ON,
  `min_overdue_orders` (>=1, default 2), `captive_portal_enabled`,
  `portal_contact` (`PortalContact`: whatsapp/phone/hours/message),
  `promise_window_days` (>=0, default 3), `promise_capacity_pct` (0..100,
  default 20), `promise_reconnect_enabled` (only with mode ON). `CompanyUpdate`
  and `CompanyOut` gain `dunning_settings`.
- `requests.py`: `LoginRequest.client_type: Literal["web","mobile"] = "web"`.

### WhatsApp bot menu (6.12.0, revision `wb1_whatsapp_bot_config`)

New module `whatsapp_bot.py`, the contract shared by backend-erp (backoffice
GET/PUT and the gateway's `whatsapp-config`), whatsapp-bot-gateway and
frontend-erp:

- `WhatsAppBotConfigIn` (`extra="forbid"`): `enabled` (default true),
  `welcome_text` (1..1024), `menu_button_text` (1..20, default
  `"Ver opciones"`), `options` (1..10, ids unique).
- Options, discriminated by `type`; common fields `id`
  (`^[a-z0-9_]{1,40}$`), `title` (1..24), `description` (≤ 72):
  - `INFO` — `text` (1..4096): replies a fixed text.
  - `CREATE_TASK` — `job_kind` (`TaskJobKind`), `task_name` (1..120),
    `requires_client` (default true), `confirmation_text` (≤ 1024).
  - `BUILTIN` — `flow` in `BUILTIN_FLOWS` (`aumento`, `falla`, `factura`,
    `instalacion`, `agente`, `resincronizar`): an existing bot flow,
    renamed or reordered.
- `WhatsAppBotConfigOut` adds `id`, `company_id`, `updated_at`, all `None`
  for the built-in menu (no saved row).
- `default_whatsapp_bot_config()` — the bot's current menu (six `BUILTIN`
  options), used when a company has no row or `enabled` is false, and for
  "restore defaults".

  - `PURPOSE` — `purpose` (a tenant purpose; the canonical ones, incl.
    `BOOST`/`BOOST_END`, are refused).
  - `WORKFLOW` (6.23.0, doc 63-workflow-engine §8) — `workflow_id` (UUID): runs
    a v2 workflow with a `bot.option` trigger for the client's verified
    service. backend-erp checks ownership/trigger on save and again on every run.

Later phases add option types (F3 `CHANGE_PLAN`) to the union.
Pinned by `tests/test_whatsapp_bot_config.py`.

### Workflow engine v2 (6.23.0, revision `wf1_workflow_engine_v2`)

New module `workflow_v2.py` (doc 63-workflow-engine), shared by backend-erp
(`/automations` API and the WorkflowWorker), the bot endpoints and the MCP docs:

- **Definition (schema 1)**: `WorkflowDefinition` (`schema` alias, `trigger`,
  `start`, `nodes`, `edges`, `params`, `customer_reply` ≤ 2000), `TriggerDef`
  (`type` event/date/bot, `key`, `config`), `NodeDef` (`key`
  `^[a-z][a-z0-9_]{0,31}$`, `action`, `name?`, `config`), `EdgeDef` (`from`
  alias, `to`, `on` completed/always, `branch` yes/no). All `extra="forbid"`.
  Structure only: graph and catalog rules are backend-erp
  `workflows/definition.validate`, returned as `DefinitionProblem{path, code, message}`
  so drafts save with problems. Dump with `by_alias=True`.
- **API I/O**: `WorkflowV2Out` / `WorkflowV2Detail` (+ `TriggerRef`,
  `VersionRef`, `DraftRef`, `SourceTemplateRef`, `LastRunRef`, `RunCounts`),
  `WorkflowV2CreateIn`, `WorkflowV2PatchIn`, `WorkflowVersionOut` /
  `WorkflowVersionDetail`, `WorkflowRunOut` / `WorkflowRunDetail` /
  `WorkflowStepRunOut`, `TemplateOut`, `TemplatePreviewIn`, `InstallIn`
  (`activate` default false), `DraftIn`, `ParamsIn`, `TestRunIn`,
  `MessageCapIn` (`daily_cap` 0..100000 or null).
- **Conversational workflows (6.24.0, revision `wf2_conversational`, doc 64 /
  plan 64a §2.3-2.4)**:
  - `EdgeDef.branch` is any `NODE_KEY_PATTERN` name (was yes/no): ask option
    ids, `answered`/`invalid`/`timeout`, `verified`/`not_verified`, …; which
    names a step has is the backend catalog's rule.
  - `NodeDef.locked` (bool, default false): a protected core step (D21). A
    model serializer drops it from every dump when false, so a phase 1
    definition (and `templates.canonical` of the phase 1 templates) dumps
    exactly as before. No `schema` bump.
  - `WorkflowStepRunOut` + `branch` (from `result.branch`) and
    `messages_sent`; `WorkflowRunDetail` + `conversation:
    list[ConversationEntry]` and `awaiting`.
  - `ConversationEntry {seq, dir out|in, node_key?, kind text|options|buttons,
    text, options?: [ChatOption], at, redacted}`; `ChatOption {id, title,
    description?}`.
  - `BotMessage {type text|options|buttons, text, button?, options?}` — one
    outbound chat message for the gateway.
  - `RunTurnOut {handled, run_id?, status?, finished, ok, awaiting,
    wait_seconds?, pending, seq, messages, hand_off?: HandOff{receipt_link_id?,
    flow? ya_pague|menu|agente}}` — the bot turn endpoints and the test-reply
    endpoint. `handled=False` (nothing waits on the chat) carries no run; `seq`
    is the highest out-entry seq in `messages`, acked by the gateway next call.
  - `RunReplyIn {text? 1..1000, option_id? ≤65}`, exactly one set (65 fits the rendered interactive id `{node_key}.{option_id}`, 32+1+32).

Pinned by `tests/test_workflow_v2_models.py` and `tests/test_workflow_v2_schema.py`.

### Payment links (6.20.0, revision `pl1_payment_link`)

`schemas/payment_link.py`:

- `RecurrenteSettings` — the non-secret settings of a `RECURRENTE` integration, stored in its `credentials` next to `header_name` (`X-SECRET-KEY`) and `api_key` (masked by `IntegrationOut.from_orm_masked`, it is in `SENSITIVE_KEYS`). `payment_methods`: a non-empty list without duplicates of `bank_transfer` / `card`, default `["bank_transfer", "card"]` (founder Q3, doc 59; the company chooses what it accepts). backend-erp also stores the server-set `webhook_endpoint_id` and `webhook_secret` (masked) there; clients never set them; `link_hours` 1..720, default 120 (five days, the window the gateway gives to match a transfer by hand). Unknown keys refused.
- `PaymentLinkOut` — the office view of a `payment_link` row; nothing secret. Carries `notified_at`; never `wa_to` (PII) or `wa_integration_id`.

Pinned by `tests/test_payment_link.py`.

### Uplink-managed playbooks (6.30.0, revision `mpb1_managed_playbooks`, doc 70)

`schemas/company.py`:

- `PlaybookManagementStatus` = `PENDING` / `APPROVED` / `DENIED` / `CANCELLED` / `REVOKED`.
- `PlaybookManagement` (`extra="forbid"`) — the stored `company.playbook_management`: `status`, `reason` (1..1000), `requested_by`, `requested_at`, `ack_version`, `decided_by`, `decided_at`, `note` (≤1000).
- `PlaybookManagementOut` — the tenant view: `self_managed` plus the optional `status`, `reason`, `requested_at`, `decided_at`, `note`.
- `PlaybookManagementRequestIn` — `reason` (stripped, 1..1000) and `accept_responsibility: Literal[True]` (missing or false → 422).
- `PlaybookManagementDecisionIn` — `decision` APPROVE / DENY / REVOKE, `note` ≤1000.
- `AdminCompanyOut(CompanyOut)` — the superadmin company view: `playbook_management_status` (UPLINK / PENDING / SELF_MANAGED, derived by auth-erp from the raw column), `playbooks_unsimulated`, `playbook_management` (a value `PlaybookManagement` rejects — partial, junk — reads as `None`, never raises) and the requester/decider names (detail only).
- **`CompanyUpdate` and `CompanyOut` get no `playbook_management` field**: both company PATCHes `setattr` every `CompanyUpdate` field, so a tenant could otherwise approve itself.

`schemas/playbook.py`: `PlaybookRevisionOut` (a revision row, no definition; `actor_name`, `actor_staff`), `PlaybookRevisionDetailOut` (+ `definition`, `previous_definition`), `PlaybookSimulateIn` (`client_service_id`, `purpose` default ACTIVATION through `normalize_purpose`), `DeclaredInputOut` (`key`, `label`, `type`, `required`, `min_length`, `max_length`).

Pinned by `tests/test_mpb1_managed_playbooks.py`.

`ProvisioningJobOut` gains `playbook_name` and `error_cause` (doc 70 §6.1), filled by one
`model_validator(mode="after")` **only while each is `None`**: `playbook_name` from the loaded
`playbook`, `error_cause` = `provisioning_jobs.job_error_cause(error, log)`. Why only while
`None`: FastAPI dumps a returned model and validates it again against the response model, so the
validator runs a second time on backend-erp's projected values (readable `error`, whitelisted
`log`, `playbook=None`); an unconditional assignment would turn every tenant cause into
`PROVISIONING_FAILED` and wipe the name. Pinned by `tests/test_error_cause.py`.
### Referral and partner programs (6.31.0, revision `rf1_referral_programs`)

Doc 69. Every stage, amount, expiry, hold and flag below is computed by
auth-erp (`services/referrals.py`); the frontend only renders it.

- `requests.py` `SignupCompanyRequest` gains `referral_code` (≤ 12), `tax_id`
  (≤ 32), `phone` (≤ 32), all optional. auth-erp normalises the code
  (`strip().upper()`) and requires `tax_id` + `phone` when a code is sent.
- `subscription.py`: `SubscriptionWithTier` gains `credit_balance_cents`,
  `balance_due_cents` (0), `discount_active`, `is_partner` (false),
  `partner_since`; `SubscriptionExceptionUpdate` gains `partner: Optional[bool]`
  (true grants, false revokes, omitted = unchanged).
- `billing_invoice.py`: `BillingInvoiceOut` (and `BillingInvoiceWithCompany`)
  gains `credit_cents`, `previous_balance_cents`, `carried_out_cents`,
  `refunded_cents` (default 0) and the computed `discounted: bool` =
  `net < subtotal` with `net = total + credit_cents + carried_out_cents −
  previous_balance_cents` (the §5 invariant). Pre-rf1 invoices have the three
  at 0, so a discounted old invoice stays `discounted` and a full-price one does
  not; a credit or a carried balance never reads as a discount.
- `referral.py` (new, not star-imported; import it by module):
  `REFERRAL_STAGES` (`REGISTERED`, `ACTIVE`, `CREDIT_PENDING`,
  `CREDIT_AVAILABLE`, `NOT_ELIGIBLE`, `REVERSED`, `EXPIRED`); `RewardOut`
  (from_attributes, plus computed `holds`); `PartyOut`, `MatchOut` (redacted
  value), `ReferralAdminOut` (superadmin queue row); `TenantReferralRow`
  (`company_name` None once the referred company is deleted, `stage`; **no
  amounts or reasons**), `ReferredByOut`, `TenantReferralsOut` (tenant card);
  `RewardDecision {note ≤ 500}`; `ReversalOut` (no `payload`);
  `ReversalLink {invoice_number 1..64}`.

Pinned by `tests/test_referral_schemas.py`.

### Client account state (6.25.1, no DB migration)

`schemas/client.py`: `ClientAccountOut.state` (computed by backend-erp, never stored) is one of `CURRENT` («Al día»), `OVERDUE` («Pago pendiente»), `SUSPENSION_RISK` («Riesgo de suspensión»: auto-suspension ON and an ACTIVE service at the dunning `min_overdue_orders` threshold, same predicate as backend-erp `services/dunning`) and `SUSPENDED` («Suspendido»). `suspended_reason: Optional[str]` carries the `SuspensionReason` value of the open suspension, set only for `SUSPENDED`. Pinned by `tests/test_client_dpi_deactivation.py`.

### Auth overhaul — request-schema changes (no DB migration)

Company-only signup with locale-aware transactional email:

- `requests.py`: `SignupCompanyRequest` is now **flat and minimal** —
  `company_name` (2..255), `name` (2..255), `email` (EmailStr), `password`
  (min 8), `locale` (`Literal["es","en"]`, default `"es"`). The old nested
  `{company: CompanyCreate, user: UserCreate}` shape and **`SignupUserRequest`
  are deleted** (users are invitation-only; no self-serve user signup).
- `email_verification.py`: `ResendConfirmationRequest` gains `locale`
  (es/en, default es).
- `password_reset.py`: `PasswordResetRequestSchema` gains `locale`;
  `PasswordResetConfirmSchema.new_password` min length raised 6 → 8 (all
  password minimums aligned at 8).
- `invitation.py`: `InvitationCreate` gains `locale` (used for the invitation
  email language); `InvitationAccept` is now `{token, name, password}` with
  `password` min length 8 — the `age` field was **removed** (the accept
  handler passes `age=0` explicitly; no model change).

The `locale` values feed the localized email templates/subjects — see
[email-service.md](email-service.md).

## Environment Variables

None — schemas are pure Python/Pydantic.

## MU-1 (6.45.0)

- `client.py` / `company.py`: the nullable fields of `ClientBase` and `CompanyBase` default to `None`
  (`tests/test_mu1_errors_and_schemas.py` walks every `*Base/*Create/*Update` and fails on a required
  field that admits `None`; allowlist `OrderBase.client_id`).
- `inventory.py`: `InventoryItemUpdate.device_type_id` (optional UUID, the IN-05 retype; `extra` stays
  `ignore`).
- `playbook.py`: `PlaybookSecret.stable`; `wait_seconds(step)` is public (`_wait_seconds` is an alias).


### Task types (tt1, 6.48.0)

`schemas/task.py`: `TaskStatus` += CANCELLED; `TaskTypeIn {key (^[a-z0-9][a-z0-9_-]*$, <=40), name (<=80), job_kind (any TaskJobKind except PLAN_CHANGE), requires_reason, active, position}`, `TaskTypePatch {name, requires_reason, active, position}`, `TaskTypeOut {id,key,name,job_kind,requires_reason,active,position}`, `TaskTypeLite {id,key,name}`; `TaskOut` += `task_type`, `reason`, `target_service_plan_id`, `target_plan_name`, `current_plan_name` (all default None; the two names are filled by backend-erp). `schemas/whatsapp_bot.CreateTaskOption` += optional `task_type_key`.


### Payment void requests (pv1, 6.49.0)

`schemas/payment_void.py`: `PaymentVoidRequestCreate {reason_code, reason (stripped, 3..500), channel web|mobile = web}` (telegram is set server-side only), `PaymentVoidReviewIn {note?}` (approve), `PaymentVoidRejectIn {note}` (required, 1..500), `PaymentVoidRequestOut` (row fields plus backend-filled `amount_cents`, `method`, `paid_at`, `client_id/name/code`, `requested_by_name`, `reviewed_by_name`). `schemas/client_service.py`: `ClientServiceCreate` += `override_overdue: bool = False`, `override_note` (CO-08); `ClientServiceUpdate` += `cancelled_at: date`, `cancel_note` (CO-07). Blank notes become None; the note-required rules (`OVERRIDE_NOTE_REQUIRED`, `CANCEL_NOTE_REQUIRED`) live in backend-erp.
