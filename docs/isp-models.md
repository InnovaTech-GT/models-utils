# ISP Models

## Description

SQLAlchemy ORM models for the ISP vertical (`database_utils/models/isp.py` —
the largest model module): service catalog, subscriber services, the network
plant, and provisioning. Built across Cycles 2–3 of the Uplink ISP pivot
(platform ADRs 002/003/005/006); Cycle 7 (core config, doc 25, revision
`nc2a_core_config`) added the CORE/EDGE tier axis, the device management surface
and the subscriber install state machine — detailed in
[network-models.md](network-models.md). Cycle 8 (network UX, doc 26, revision
`c8a_playbook_topology`) dropped the old
`Playbook.target_vendor`/`target_category_id` targeting columns. The
service-lifecycle cycle added the **service status machine**
(`PURPOSE_TO_STATUS`, `ALLOWED_TRANSITIONS`, `purpose_allowed_for_status`) that
backs the per-purpose lifecycle actions.

**Cycle 10 (the company network graph, doc 35, revisions `ng1_network_graph` +
`ng2_topology_drop`) is the largest change to this module since the Cycle 2
entity merge.** `Topology`, `TopologyDeviceType` and `TopologyPlaybook` are
**deleted**. The plant is now one company-wide tree of `InventoryItem` rows, a
service names one CPE, playbooks bind to device types (overridable per node), and
a provisioning run spans several devices. The structural detail lives in
[network-models.md](network-models.md); this page records what changed *here*.

## Models (in `database_utils/models/isp.py`; table names in parens)

### Catalog

| Model | Purpose |
|---|---|
| `Service` (service) | sv1 (doc 58): what the tenant sells. `name` (unique per company), `service_type` (`ServicePlanType`), `network_automation` (default false), allowed CPE categories (`service_device_category`). Derived `is_active` (any plan active), `plan_count`. Owns its `plans`. |
| `ServicePlan` (service_plan) | Merged catalog item. **sv1 (doc 58):** `service_id` (NULL only for non-SERVICE kinds); `network_automation` / `allowed_device_category_ids` are read-only properties from the service (True / [] without one); `service_group` is a deprecated copy of the service name. `ServicePlanType`; `CatalogKind` is the **hybrid kind** introduced when the legacy CRM `Product` was absorbed by the Cycle 2 catalog merge (revision `c2a_catalog_merge`). `provisioning_params` (JSON) holds the plan's playbook parameters as `[{key, value, description, scope}]` — `scope` is `plan` (one shared value) or `service` (declared here, valued on each `ClientService`); a row without `scope` is plan-scoped, so pre-feature rows keep their behaviour. `network_automation` (pa1, doc 56; NOT NULL, `server_default true` — pre-pa1 plans stay automated, new plans default false at the schema): false = suspend/reconnect/cancel become technician work orders instead of provisioning. `allowed_device_categories` (association table `service_plan_device_category`, plan CASCADE / category RESTRICT, no company_id because `DeviceCategory` is global; pa1 backfilled ONU on every SERVICE plan) = the CPE categories installable on the plan; `allowed_device_category_ids` is a read-only property serialized by `ServicePlanOut` |

### Subscriber services

| Model | Purpose |
|---|---|
| `ClientService` (client_service) | A client's subscription to a plan; `ClientServiceStatus`. Absorbed recurring-order billing in `c2b_service_billing`; the legacy `recurring_order` link (`recurring_order_id`) and table were dropped by `ld1_legacy_drop`. Cycle 7 (`nc2a`): `install_state` (`INSTALL_STATES` CHECK: NOT_INSTALLED/IN_PROGRESS/INSTALLED, separate from billing `status`, written only by backend-erp's `recompute_install_state`) + `installed_at` (stamped on first INSTALLED, never cleared). Brownfield adoption (doc 30, `ba1_attested_adoption`): `adopted_at` (TIMESTAMPTZ NULL) + `adopted_by_user_id` (UUID FK → `user`, SET NULL, `adopted_by` relationship) + `adoption_note` (VARCHAR NULL) + partial index `ix_client_service_adopted` (`company_id` WHERE `adopted_at IS NOT NULL`) — a persistent attestation FACT substituting for a missing SUCCEEDED activation job inside backend-erp's install_state derivation (never a state, never writes `install_state`, the CHECK is unchanged); writable only via the adopt/un-adopt endpoints behind the ADMIN-only `client_services.adopt` permission; historical `installed_at` may be pre-set at adopt time only when still NULL. `ACTIVATION_EVIDENCE_*` module constants back the backend-computed `activation_evidence` field. Per-service provisioning parameters (`sp1_service_params`): `provisioning_params` (JSON NULL, `[{key, value}]`) holds this service's VALUES for the parameters its plan declares with `scope='service'` — the plan owns the declaration, the service owns only the value, and both resolve to `{{service_plan.<key>}}`. Distinct from `connection_params`, which stays free-form and is not a playbook variable source. **Cycle 10 (`ng1`/`ng2`)**: `topology_id` is **dropped**; `cpe_item_id` (FK → `inventory_item`, SET NULL, indexed, `cpe_item` relationship) and `path_changed_at` (TIMESTAMPTZ NULL, stamped on a re-parent above the CPE, cleared by a SUCCEEDED non-dry-run ACTIVATION run) replace it. **`nm1_network_managed` (doc 71 §3):** `network_managed` BOOLEAN NOT NULL DEFAULT false = Uplink's playbooks made (or an admin attests they match) the service's network configuration, so SUSPENSION / REACTIVATION / DEPROVISION / CPE_SWAP / BOOST runs may act on it. Machine-written only (backend-erp's RUN_CLOSED settle, the admin bulk toggle, the nm1 backfill); never on Create/Update; `utils/network_managed.backfill_value` is the history predicate. `quantity >= 1` (`ck_client_service_quantity_positive`, `sec1_quantity_checks`, 6.39.0) **doc 78 (`bs1_billing_start_date`, 6.41.0):** `billing_start_date` DATE NULL — the office-stated billing start; NULL = today's rule (the `created_at` anchor), set = gap detection starts there and backend-erp `reanchor_to_install` never moves billing; invariant: written only together with / after `installed_at` (backend-erp backdated create and `PUT /{id}/billing-start`). Display-only property `billing_start` = `billing_start_date`, else the Guatemala date of `created_at`. `install_state` is written only by backend-erp `utils/install_state.py` (`recompute_install_state`, `mark_installed`); `adopted_at` is also written with it by the doc 78 backdated create/correction (behind `client_services.adopt`). |
| `ServiceSuspension` (service_suspension) | Suspension records with `SuspensionReason` |
| `PaymentPromise` (payment_promise) | cp1 (doc 52 §4.1): a client's promise to pay one **service** by `promised_date` (`source` PORTAL/COLLECTOR/BOT/OFFICE (OFFICE added by `po1_promise_office_source`, 6.15.0), `status` OPEN/KEPT/BROKEN/CANCELLED, `reconnected`, `suspension_id` → the episode, `created_by_user_id`). Partial unique index `uq_payment_promise_open_service` (one OPEN per `client_service_id`); `ix_payment_promise_open_date (company_id, promised_date) WHERE status='OPEN'` |
| `DunningRun` (dunning_run) | cp1 (doc 52 §3.3): one row per tenant per daily auto-suspension run — `mode` REPORT/ON, or `OFF` since cg1 (doc 68 §1: the tenant is OFF and a client group's policy ran; CHECK `ck_dunning_run_mode`), `outcome` `DunningRunOutcome` OK/TRIPPED, `candidates`/`suspended`/`skipped` JSON lists |

#### Service lifecycle status machine (doc 35)

Module-level constants in `models/isp.py`, next to the purpose constants. They
live **here, not in backend-erp**, because the workflow engine resolves the same
purposes and the import direction is strictly downward (see CLAUDE.md). They are
the single source of truth for both the backend's pre-flight gate and the
frontend's per-purpose action buttons (a button is enabled only when the machine
allows the transition **and** the service's path resolves a playbook for that
purpose — since Cycle 10 that means the CPE is set and attached, and every
non-passive node on the path has a binding for the purpose).

- `PURPOSE_TO_STATUS` — the status each canonical purpose writes:
  `SUSPENSION → SUSPENDED`, `REACTIVATION → ACTIVE`, `DEPROVISION → CANCELLED`,
  **`ACTIVATION → None`** and **`CPE_SWAP → None`** (6.18.0, doc 53: replacing a
  subscriber's CPE writes no status; `purpose_allowed_for_status` special-cases
  it as legal **only from ACTIVE**, and it is not in `TEARDOWN_PURPOSES`).
  **`BOOST → None`** and **`BOOST_END → None`** (6.23.0, doc 63-workflow-engine
  D13: a temporary speed boost and its end, started only by the workflow
  engine's `services.boost` action; legal **only from ACTIVE**, not teardown, not
  top-down. BOOST gets `input.extra_mb` / `boost_download_mbps` /
  `boost_upload_mbps` / `expires_at`; BOOST_END restores the plan speeds).
  The canonical purposes are `CANONICAL_PLAYBOOK_PURPOSES = (ACTIVATION,
  SUSPENSION, REACTIVATION, DEPROVISION, CPE_SWAP, BOOST, BOOST_END)`. `None` is deliberate: activating a service
  *enqueues only*. The `PENDING_INSTALL → ACTIVE` flip is written by backend-erp's
  `recompute_install_state` once the install state reaches `INSTALLED` — i.e.
  after the provisioning job succeeds. Encoding `None` means a caller writing
  `new_status = PURPOSE_TO_STATUS[purpose]` cannot short-circuit that and mark a
  service ACTIVE before the network agrees.
- `ALLOWED_TRANSITIONS` — legal status writes. `PENDING_INSTALL → {ACTIVE,
  CANCELLED}`, `ACTIVE → {SUSPENDED, CANCELLED}`, `SUSPENDED → {ACTIVE,
  CANCELLED}`, and `CANCELLED → {}`: **CANCELLED is terminal**, a cancelled
  service is never revived (re-selling creates a NEW `client_service` row).
  DELETE additionally refuses any non-cancelled service, so cancel is the only
  way out.
- `purpose_allowed_for_status(purpose, current_status) -> bool` — accepts a
  `ClientServiceStatus` or its string value and a purpose in any case/spacing the
  normalizer would take. Four cases:
  1. **ACTIVATION** is special-cased (it writes no status, so it has no target to
     look up): legal **only from `PENDING_INSTALL`**.
  2. **REACTIVATION** is *also* special-cased: it is the exact inverse of
     SUSPENSION, so it is legal **only from `SUSPENDED`**. The generic lookup
     would wrongly allow it from `PENDING_INSTALL`, because its target `ACTIVE`
     happens to be a legal edge out of `PENDING_INSTALL` — but that edge belongs
     to ACTIVATION and is owned by `recompute_install_state`, not by a status
     write. Taking the generic path there would mark a **never-installed service
     ACTIVE and start billing it** (status/`activation_date`/`billing_status`/
     `next_generation_date` all written) for an install that never happened and a
     CPE that was never linked. The legacy `POST /client-services/{id}/reactivate`
     endpoint has always rejected this; both paths share `_apply_reactivation`,
     so they must agree.
  3. Any other canonical purpose — legal iff its target status is in
     `ALLOWED_TRANSITIONS[current_status]`.
  4. A **tenant-defined custom purpose** (purposes are extensible free strings,
     see `PLAYBOOK_PURPOSE_PATTERN`) falls through to `True`: it is enqueue-only
     and writes no status, so there is no transition to police. It must never
     raise — an unknown purpose is normal tenant config, not a bug.

  A `None` purpose or an unparseable status returns `False`.

Covered by `tests/test_service_lifecycle.py`.

### Inventory (ADR-002 hybrid model)

| Model | Purpose |
|---|---|
| `DeviceCategory` (device_category) | **Global SaaS-admin table** (Cycle 3 `c3b` converted it from an enum to a FK table). Cycle 7 (`nc2a`): `tier` (`DEVICE_CATEGORY_TIERS` CHECK: CORE/EDGE; NULL = unclassified) — admin-editable, backfilled by key. Cycle 10 (`ng1`): `is_passive` (bool, NOT NULL, default false) — signal-passive gear that is **on** the path and never configured. `tier` says where a device sits; `is_passive` says whether it is ever configured. 2026-09-17 (`dc1_category_trim`): only 6 of the 22 baseline keys are `is_active` — ROUTER, SWITCH, OLT, ONU, FIBER_OPTIC, PATCH_CORD, the ones backend-erp seeds as every tenant's default products (`utils/inventory_defaults.py`). The other 16 are **deactivated, not deleted** (`device_type.category_id` is a RESTRICT FK); `isp_seed.DEVICE_CATEGORIES` grew an `is_active` 7th element so a fresh insert already lands in the trimmed state, and category-picking endpoints should filter on `is_active` |
| `DeviceType` (device_type) | Tenant device type catalog. Cycle 7: `cli_platform` (netmiko platform id, free string; NULL → generic drivers). et1 (doc 67): `identity_command` / `identity_regex` (EDGE telnet identity read, one group) |
| `Warehouse` (warehouse) | Stock location; `latitude`/`longitude` map pin (mi2) |
| `InventoryItem` (inventory_item) | Physical unit — **and, since Cycle 10, a node of the company network graph**: `parent_id` (self-FK, ON DELETE RESTRICT, indexed) + `network_attached` (bool) + the `parent`/`children` relationships. Root = attached with no parent; warehouse stock is simply not attached. Cycle 7 mgmt surface: `mgmt_host`/`mgmt_port`/`cli_protocol` (`CLI_PROTOCOLS` CHECK: ssh/telnet) + worker-stamped `mgmt_last_check_at`/`mgmt_last_check_ok`. NAT transport (2026-08-13, `nat1`): `nat_port` (Integer, range-CHECKed, unique per company where set — the external gateway port that `dst-nat`s to this device, never conflated with `mgmt_port`) + `mgmt_host_key` (pinned SSH host key, TOFU) — see [network-models.md](network-models.md). `status` `InventoryItemStatus` (IN_STOCK/RESERVED/INSTALLED/IN_REPAIR/RETIRED/LOST) and `condition` `InventoryItemCondition` (NEW/USED/REFURBISHED/DAMAGED). Field geolocation (mi2): `latitude`/`longitude`/`gps_precision_m`. Intake (ri1, doc 47): `received_at` (TIMESTAMPTZ NOT NULL, default now / server default `now()`) — when the unit (last) entered stock, the FIFO key for ONT auto-assignment; backdatable at receive, re-stamped on REMOVED by backend-erp. IN-14 (`is1`, 6.46.0): CHECK `ck_inventory_item_stock_unassigned` — an `IN_STOCK` item has `client_id` and `client_service_id` NULL (other statuses unconstrained; backend-erp maps the violation to 409). Lives only in the revision, not in `__table_args__`, so SQLite `create_all` tests don't enforce it |
| `EquipmentEvent` (equipment_event) | Equipment lifecycle events. `RECEIVED` is written by backend-erp's intake (`POST /inventory/receive`, doc 47) with `event_metadata.receipt_id/supplier/reference/received_by_user_id`. `EquipmentEventType` gained `CONSUMED` (a lot used on a task's materials) and `RELEASED` (reservation undone → IN_STOCK, custody kept) in mi1 |

### The network graph (ADR-003 → Cycle 10 tree)

There is **no topology model and no separate node model**. A network element is
an `InventoryItem` that has been attached to the company's tree via
`parent_id` + `network_attached`; roles come from `device_category`
(`tier`, `is_passive`). Structure, constraints and the two guard triggers:
[network-models.md](network-models.md).

This is the third attempt at a plant model and the history matters when reading
the code. Doc 07 specified exactly this tree; it shipped as
`network_node`/`network_node_type`/`network_link` and was **deleted** by
`c2d_graph_removal` because it was decorative — provisioning never traversed it,
it was a free-form graph with a link overlay, and it carried a second type
catalog alongside `device_type`. `Topology` replaced it as a named, ordered chain
of device *types*, and that in turn is what Cycle 10 removed. What is different
this time: the tree is **load-bearing** (it is the only source of the config
path), it is a **strict tree** with a single parent and no link overlay, and
nodes *are* `InventoryItem`s so there is **one catalog** and one identity.

### Provisioning (ADR-005/006)

| Model | Purpose |
|---|---|
| `Playbook` (playbook) | Declarative provisioning steps. A plain company-scoped library row with **no ownership column**: Cycle 8 dropped `target_vendor`/`target_category_id` (+ the `target_category_ref` relationship and `target_category` @property) and Cycle 10 dropped the `topology_id` it briefly gained. One playbook can therefore serve several device types |
| `PlaybookRevision` (playbook_revision) | **6.30.0, `mpb1`** (doc 70 §8, §10) — the playbook edit trail: one row per create/update/delete/bind/unbind (`PLAYBOOK_REVISION_ACTIONS` = BASELINE, CREATE, UPDATE, DELETE, BIND, UNBIND; CHECK `ck_playbook_revision_action`, no PG enum). `playbook_id` has **no FK** (the trail outlives a deleted playbook); `company_id` FK CASCADE; `playbook_name`/`version` snapshot (version after the change); `definition` JSON (NULL for DELETE/UNBIND); `target` JSON (bind scope); `actor_user_id` FK user SET NULL (NULL = system, e.g. connectivity self-heal); `actor_staff` (superadmin acting as staff). Indexes `ix_playbook_revision_company_created (company_id, created_at DESC)`, `ix_playbook_revision_playbook (playbook_id, created_at)`. BASELINE rows come from the revision's one-way data step |
| `DeviceTypePlaybook` (device_type_playbook) | Cycle 10 — the type-level default playbook for a purpose. UNIQUE (device_type_id, purpose) |
| `InventoryItemPlaybook` (inventory_item_playbook) | Cycle 10 — one node's override of its device type's default. UNIQUE (inventory_item_id, purpose). Precedence: **node override → device-type default → none** |
| `ProvisioningRun` (provisioning_run) | Cycle 10 — one service-path run: several devices, several playbooks. Snapshots the resolved `path`, the ordered `plan` and the variable `frames` at creation; children are created lazily, one at a time, leaf → root. et1 (doc 67): `warnings` (JSON, NULL) — best-effort step warnings merged from the children (`{code, step, label, hint, error, item_id, device_label, position}`), plus `WARN_STEP_NOT_UNDONE` when a run with an applied warn step rolls back. mpb1 (6.30.0, doc 70 §5.4): `staff_actor` (BOOLEAN NOT NULL, server default false) — the run was opened by a superadmin acting inside the tenant; only such a dry run, or one of a self-managed tenant, stamps «Requiere simulación» (`provisioning_gates.may_stamp_dry_run`, checked when the dry run finishes) |
| `ProvisioningJob` (provisioning_job) | Durable job queue row — `ProvisioningJobStatus`, `ProvisioningTrigger` (who or what started it, doc 68 §3.3: `USER` a person in the app, `MCP` a person through the MCP server, `WORKFLOW`, `BOT` the WhatsApp bot's purpose endpoint, `API` machine callers such as the connectivity sweep, `AUTO_SUSPENSION` the dunning rule, `AUTO_REACTIVATION` reconnection by a payment or a promise); consumed by backend-erp's `provision-worker` process (SKIP LOCKED claiming). Cycle 10 adds `run_id`/`run_position`; **`run_id` NULL means a standalone job** (explicit-playbook, ACS reboot, connectivity probe) and nothing about those changed. Since 5.1.0 `device_lock_key` is written only by the worker's claim (producers insert it NULL) and `claim_token` (`pc1`) fences the executor — see [network-models.md](network-models.md) |
| `ProvisioningEvent` (provisioning_event) | **6.10.0, `pw1`** — the provisioning outbox. Written by `utils/provisioning_events.emit_event` in the same transaction as the state change (`RUN_CLOSED` from `close_run`, `JOB_FINISHED` from `finish_job`, `MANUAL_WAITING` / `JOB_UPDATED` / `INSTALL_STATE_STALE` from the worker); drained in `id` order by backend-erp, which sets `processed_at` or bumps `attempts` / `last_error`. `run_id` / `job_id` carry no FK. Partial index `ix_provisioning_event_pending` on unprocessed rows |
| `ServiceBoost` (service_boost) | **6.23.0, `wf1`** (doc 63-workflow-engine D13) — a temporary speed boost on one service: `extra_mb`, base/boost speeds snapshotted at start, `starts_at`/`expires_at`, `ServiceBoostStatus` STARTING/ACTIVE/ENDING/ENDED/FAILED/END_FAILED, `ServiceBoostEndReason` EXPIRED/SUSPENDED/CANCELLED/PLAN_CHANGED/START_FAILED, `start_run_id`/`end_run_id`/`workflow_execution_id` (not FKs), `end_attempts`. One open boost (`OPEN_SERVICE_BOOST_STATUSES`) per service (`uq_service_boost_open`); `ix_service_boost_due` is the expiry scan. Written only by backend-erp `workflows/boosts.py`. `ProvisioningRun.workflow_execution_id` (not an FK) links a run to the workflow run that opened it (loop guard) |

### Insights (Cycle 4; v2 since `iv1_insights_v2`)

| Model | Purpose |
|---|---|
| `InsightDashboard` (insight_dashboard) | A company's named collection of charts. UNIQUE (company_id, name). `default_time_range` (JSON, nullable) is the dashboard's default TimeRange, `{"preset": ...}` or `{"from", "to"}`, validated by backend-erp |
| `InsightChart` (insight_chart) | One chart. `chart_type` is `InsightChartType` (`NUMBER`/`BAR`/`PIE`/`LINE`). `spec` (JSON, NOT NULL) is an opaque query-spec v2 owned by backend-erp. `viz` (JSON, nullable) is `{"width": 1\|2\|3, "stacked": bool}`. There is **no `company_id`**: tenant scope derives through `dashboard_id` → `insight_dashboard.company_id` |

models-utils never parses `spec`, `viz` or `default_time_range`. Adding a
presentation setting or a spec feature needs no migration.

### Custom SNMP device metrics (`models/device_metric.py`, dm1, 6.38.0, doc 75)

- **DeviceMetric** (`device_metric`) — a tenant-defined numeric OID the snmp-poller reads every
  minute on every device of `device_type_id` **or** on one `inventory_item_id` (exactly one:
  `ck_device_metric_one_scope`, in the revision only). `kind` `GAUGE` (stored as read) or
  `COUNTER` (per-second rate; a counter that goes down gives no value). `label_oid` names each
  table row (ifName, MikroTik gauge name, hrStorageDescr; NULL = the OID suffix), `instances`
  keeps only those rows (empty = all, max 64), `subtract_from_oid` stores `total - value`
  ("free memory"), `scale` is applied last. `last_poll` is the per-device preview
  `{item_id: {at, instances, sample, error}}` backend-erp writes on ingest. Unique name per
  company; 50 definitions per company (`DEVICE_METRIC_LIMIT_PER_COMPANY`, enforced by
  backend-erp).
- **DeviceMetric5m / DeviceMetric1h / DeviceMetric1d** (`device_metric_5m`/`_1h`/`_1d`) — one
  row per metric, device, `instance` (`''` = scalar) and bucket (`bucket_start`, or `day` for
  1d): `value_avg`/`value_min`/`value_max` (double) and `samples`. Plain tables (no partitions,
  unlike `traffic_5m`); the 5-minute rows come from the poller, the rollups from the daily job;
  retention follows the tenant's `traffic_settings`. An OLT table keyed by ONU would store one
  series per ONU through `instance` — no schema change needed.

## Connections to Other Components

- **backend-erp**: primary consumer (ISP routers + the provisioning worker)
- **Workflow engine** ([workflow-engine.md](workflow-engine.md)): the
  `ENQUEUE_PROVISIONING` step's **`use_service_path`** mode walks the service's
  network path via `utils/provisioning_resolution.py` and opens a
  `ProvisioningRun`. The retired `use_topology` key raises
- **Seeds**: `alembic/seeds/isp_seed.py` seeds ISP permissions, tier modules,
  purpose-based workflow-template blueprints, and the device_category baseline
  (Cycle 7: baseline entries carry a CORE/EDGE tier; Cycle 10: they also carry
  `is_passive`. Both classifications use the same gate — backfill only while no
  row anywhere is classified — so super-admin edits survive every re-seed)
- **CRM models** ([crm-models.md](crm-models.md)): `ClientService` links to
  `Client` (the legacy `RecurringOrder` table is dropped)

## Key Implementation Details

- All models: UUID v4 primary keys + `created_at`/`updated_at`
- `DeviceCategory` is global (SaaS-admin managed), unlike the tenant-scoped
  inventory tables; seeds converge with admin edits (idempotent upserts)
- Cycle-7 value sets are CHECK-constrained strings, never PG enums:
  `DEVICE_CATEGORY_TIERS`, `CLI_PROTOCOLS`, `INSTALL_STATES` (constants in
  `models/isp.py`, SQL fragments byte-identical with the nc2a migration)
- **The graph is the provisioning source of truth.** A service supplies exactly
  two network inputs — which CPE (`client_service.cpe_item_id`) and which node it
  hangs off (that item's `parent_id`) — and the whole configuration path is
  derived by walking to the root, leaf → root

## Environment Variables

- `POSTGRES_*` / `DATABASE_URL` / `DB_URL` — database connection (via `database.py`)
