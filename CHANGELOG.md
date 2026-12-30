# Changelog

All notable changes to the `database-utils` library will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [6.52.0] - Technician tools (doc 89)

No migration. Re-pin `backend-erp`, `auth-erp` and `provisioning-worker` to the same SHA.

### Added
- `MobileSettings.technician_tools`: `[{purpose, label, confirm}]`, the custom playbook purposes the technicians app
  may run. Canonical purposes are refused.

## [6.51.2] - Fixes found by the full QA on the lab

No schema change. Re-pin `backend-erp`, `auth-erp` and `provisioning-worker` to the same SHA.

### Fixed
- `PermissionOut` accepts an action with dots (`payments.void.request`): `GET /roles/` answered 500 for everyone since
  6.49.0.
- `create_or_get_run`: a SUSPENSION (or REACTIVATION) no longer joins an in-flight run that has the opposite run queued
  behind it. It opens its own run on `<key>-after-<opposite run id>`, so the last request wins.
- CPE_SWAP `old_cpe.*`: after a swap whose run failed, the next swap takes off the unit the devices still know, not the
  one that never reached them (`replaced_unit`).
- A live CPE_SWAP run whose old unit serves another client by now is refused (`RESOLUTION_FAILED` / `OLD_CPE_IN_USE`);
  it would have removed that client's ONU.

## [6.51.1] - Undo by hand goes last, gate refusals name the device

No schema change. Re-pin `backend-erp`, `auth-erp` and `provisioning-worker` to the same SHA.

### Added
- `run_gate_failures`: each failure carries `label` (`ResolvedNode.device_label`), so `DRY_RUN_REQUIRED` can say which
  device was not tested.

### Changed
- `append_rollback` / `_plan_rollback`: a device whose remaining undo steps are all `manual` is undone after the
  others, so an unanswered technician notice no longer holds up the OLT and router undo (doc 88). Undos that must
  reach the ONU (`tr069`, `onu_web`, telnet) keep the reverse configuration order.

## [6.51.0] - CSR T6b, Telegram staff links (Alembic `ul1_user_channel_link`)

One additive revision (chained on `ot1_office_terminate`); pushing runs `migrate.yml`. Re-pin `backend-erp`,
`auth-erp` and `provisioning-worker` to the same SHA.

### Added
- `UserChannelLink` (`user_channel_link`, SG-06): CODE -> PENDING -> ACTIVE / REVOKED, two partial uniques
  (one live link per Telegram account per company, one per user and channel). `LINK_CHANNELS`, `LINK_STATUSES`.
- Delegated-token plumbing: `create_access_token(..., extra_claims=)` (reserved claims refused),
  `request_channel_context` / `request_channel()` (set by `check_session` on every request, reset by
  `clear_request_context`), `create_audit_log` adds `details.via` when a channel is set.
- Deny list: `BOT_DENIED_PERMISSIONS`, `BOT_DENIED_PREFIXES`, `CHANNEL_NOT_ALLOWED_DETAIL`, `channel_denies`;
  `PermissionChecker.has_permission` returns False for them on a delegated token, `require_permission` and
  `get_admin_user` answer 403 `CHANNEL_NOT_ALLOWED`. A plain token is unaffected.

## [6.50.0] - CSR T6a, API keys + office terminate (Alembic `ak1_api_keys`, `ot1_office_terminate`)

Both revisions are additive, no data fix; pushing runs `migrate.yml`. Re-pin `backend-erp`, `auth-erp` and
`provisioning-worker` to the same SHA. Operators: a bulk "revoke every refresh token" runbook now also kills
API keys and Telegram links (`auth_refresh_token.client_type` `api` / `bot`).

### Added
- `ak1` (SG-03): `auth_refresh_token.client_type` also accepts `api` (personal API key: never rotated,
  `jti = sha256(key)`, 100-year expiry) and `bot` (Telegram link families); new `RefreshToken.name`
  VARCHAR(60) (the key's label). `REFRESH_CLIENT_TYPES`, `API_KEY_CLIENT_TYPE_CHECK` in `models.auth`.
- `ot1` (OT-03): `OFFICE_ACTIONS` += `TERMINATE_REQUESTED`; `ck_task_office_action` re-created with seven
  actions (NOT VALID, then VALIDATE). Downgrade refuses while such a task exists.

## [6.49.0] - T5, payment void requests (Alembic `pv1_payment_void_request`)

One additive revision (chained on `tt1_task_types`); pushing it runs `migrate.yml`. Re-pin `backend-erp`,
`auth-erp` and `provisioning-worker` to the same SHA.

### Added
- `PaymentVoidRequest` (`payment_void_request`, CB-09) with `VOID_REASON_CODES`, `VOID_STATUSES`,
  `VOID_CHANNELS`; CHECKs and the partial unique `uq_payment_void_request_pending` (one PENDING request per
  payment) on the model (`sqlite_where`) and in the revision. Schemas `PaymentVoidRequestCreate/Out`,
  `PaymentVoidReviewIn`, `PaymentVoidRejectIn`.
- Permissions `payments.void.request` (ADMIN, COLLECTOR) and `payments.void.approve` (ADMIN):
  `Permissions.PAYMENTS_VOID_REQUEST/APPROVE`, `rbac_seed`, `isp_seed` COLLECTOR.
- `ClientServiceCreate.override_overdue/override_note` (CO-08), `ClientServiceUpdate.cancelled_at/cancel_note`
  (CO-07); Pydantic only, defaults keep old payloads unchanged.

## [6.48.0] - T4, task types + CANCELLED + plan-change orders (Alembic `tt1_task_types`)

One additive revision (chained on `pc0_run_mode_precheck`); pushing it runs `migrate.yml`. Re-pin
`backend-erp`, `auth-erp` and `provisioning-worker` to the same SHA (worker: pin only, no droplet redeploy).

### Fixed (review)
- `tt1` downgrade also refuses while `PLAN_CHANGE` field-lane tasks exist; `CreateTaskOption.job_kind`
  rejects `PLAN_CHANGE`.

### Added
- `TaskType` (`task_type`): per-tenant subtype of a fixed job kind (`key`, `name`, `job_kind`, `requires_reason`,
  `active`, `position`; `UNIQUE(company_id, key)`; PLAN_CHANGE refused). `Task.task_type_id` (SET NULL) and
  `Task.reason` VARCHAR(500). Schemas `TaskTypeIn/Patch/Out/Lite`; `TaskOut` += `task_type`, `reason`.
- Task status `CANCELLED` (`TASK_STATUSES`, `ck_task_status`, `TaskStatus`): closed like DONE, sticky, never
  open or assignable. Event name `task.cancelled` (outbox/notification only).
- Doc 85: `TaskJobKind.PLAN_CHANGE`, `OFFICE_ACTIONS` += `NETWORK_PLAN_CHANGE`, `Task.target_service_plan_id`
  (FK `service_plan` RESTRICT) with `ck_task_target_plan`, `TaskOut.target_service_plan_id/target_plan_name/
  current_plan_name`, playbook purpose `PLAN_CHANGE` (`PURPOSE_PLAN_CHANGE`, canonical, ACTIVE only, no status
  write) and `old_plan.*` variables (`resolve_provisioning(..., target_plan=)`), permission
  `client_services.downgrade` (ADMIN only; in `isp_seed`).
- Bot `CreateTaskOption.task_type_key` (optional, Pydantic only).

### Notes
- `ck_task_target_plan` wraps `job_kind` / `office_action` in COALESCE: the plan's bare OR is NULL (so it
  passes) when both columns are NULL.
- Downgrade refuses while a CANCELLED task or a NETWORK_PLAN_CHANGE task exists; the enum label stays.
- `TaskCreate.status` now accepts CANCELLED at the schema level: backend-erp must refuse it on create.

## [6.47.0] - T3, engine precheck + stable CR pair (no Alembic)

Models-only: pushing it does not trigger `migrate.yml` (no file under `alembic/`; `provisioning_run.mode`
is a plain `String(16)`, the CR pair uses the existing `acs_device_registration.cwmp_cr_*` columns). Re-pin
`backend-erp`, `auth-erp` and `provisioning-worker` to the same SHA (and the worker's `pyproject.toml` +
`MODELS_UTILS_SHA`). **Deploy order: every worker (Railway and each droplet) before the backend enables
PRECHECK**, because an old worker would run a PRECHECK's non-read-only steps for real.

### Added
- **PB-09 `ProvisioningRunMode.PRECHECK`** («Revisión en vivo») and `PlaybookStep.read_only` (preconditions
  only). `create_run(mode="PRECHECK")` forces `dry_run=True`, applies only the enable gates (kill switch,
  device-type opt-out; never `DRY_RUN_REQUIRED`), plans only the PRECONDITIONS entries (+ the session probe),
  judges only the inputs its read_only steps reference, seals no secrets, resolves/ensures/mints nothing in the
  ACS, and raises `ResolutionError("PRECHECK_EMPTY")` when there is nothing to run. It stops at its first
  failure (`PRECONDITION_FAILED` / `CANCELLED`), never stamps `last_dry_run_version`, and emits no `RUN_CLOSED`.
  Idempotency key suffix `-precheck` (`run_idempotency_key(..., precheck=True)`); `ClientServiceProvisionIn.mode`
  accepts `"PRECHECK"`.
- Save errors: `READ_ONLY_NOT_ALLOWED` (tr069 / onu_web / manual / snmp, `undoes`, http other than an explicit
  GET/HEAD), `READ_ONLY_USES_SECRET` (`secret.` / `credential.` / `acs.` / secret-named / declared-secret input),
  `PHASE_FIELD_NOT_ALLOWED` outside preconditions. Info warning `PRECONDITION_NOT_READ_ONLY`.
- **PB-22/PB-29 stored CR pair**: `acs_bootstrap.cr_credentials(db, company_id, serial, *, item_id=None,
  mint=False)`, `reads_acs_cr(definitions)`, `acs_values(..., cr=False)` (adds `cr_username` / `cr_password`).
  A live `create_run` whose definitions read `{{acs.cr_*}}` mints `cr-<serial lower>` + `token_urlsafe(20)` once,
  envelope-encrypted (AAD `company_id:registration_id`); dry runs, PRECHECK and preflight never mint; an
  unreadable ciphertext raises `ACS_NOT_CONFIGURED` ("CR pair unreadable") and is never re-minted.
- **PB-30 `PlaybookDefinition.run_order`** (`core_first` | `edge_first`); `order_for_purpose(steps, purpose,
  definitions=None)`; `core_first` wins a conflict.
- **PB-31 `PlaybookStep.only_if`** (`PlaybookOnlyIf`: `value` one `service_plan.* | service.* | client.* | cpe.* |
  old_cpe.*` token, `default:` allowed, exactly one of `equals` / `not_equals`, <= 64 static chars); refused in
  rollback and on manual steps; the token is resolved (and fails closed) like every other step token.
- **PB-32 `PlaybookCapture.code`** (`^[A-Z][A-Z0-9_]{2,40}$`, not with `all`): the failure code of that capture.

### Review fixes (same release)
- PRECHECK plans only entries the worker would execute (read_only, ping, the session probe); an entry that runs
  nothing is dropped and `PRECHECK_EMPTY` is raised when none remain. A leading CLI precondition that is not
  `read_only` forces the probe, so connectivity is at least proven.
- PRECHECK resolves with live semantics for `old_cpe.*`: a CPE_SWAP PRECHECK with no recorded swap is refused
  (`OLD_CPE_NOT_SET`) instead of using the stand-in. Everything else about PRECHECK is unchanged.
- Capture `code` may not collide with an engine failure code (`RESERVED_CAPTURE_CODES`: every provisioning
  `Codes` value plus the executor/worker-internal ones).
- `read_only` refuses driver `connection_request` and `config_mode: true` (`READ_ONLY_NOT_ALLOWED`).

### Changed
- `gate_failure(..., precheck=False)` / `run_gate_failures(..., precheck=False)`.
- `_plan_checks` loads the definitions before ordering the path.

## [6.46.0] - IN-14, CSR bug-fix train E (Alembic `is1`)

Pushing it runs `migrate.yml`. The upgrade **refuses** while any IN_STOCK `inventory_item` still holds a
`client_id` / `client_service_id`: run backend-erp `scripts/backfill/inventory_integrity.py --apply S`
on that database first (done on Railway dev and prod 2026-12-08; local compose DBs loaded from an older
prod dump need it too). No model or schema change: the consumers' pins can follow at their next re-pin (no code change needed).

### Added
- **`is1_inventory_stock_unassigned`**: CHECK `ck_inventory_item_stock_unassigned`
  (`status <> 'IN_STOCK' OR (client_id IS NULL AND client_service_id IS NULL)`). Added `NOT VALID`,
  then validated in an autocommit step, so the scan runs under SHARE UPDATE EXCLUSIVE. Downgrade drops it.
  **Revision only, not in `InventoryItem.__table_args__`** (like the ng1 triggers): consumers' SQLite
  `create_all` test fixtures build IN_STOCK items with a client/service (~37 backend-erp, 2 worker tests),
  and backend-erp's backfill tests need dirty rows. The `tests/pg` suite covers it.

## [6.45.0] - MU-1, CSR bug-fix train C (no Alembic)

Models-only: pushing it does not trigger `migrate.yml`. Re-pin `backend-erp`, `auth-erp` and
`provisioning-worker` to the same SHA (and the worker's `pyproject.toml` + `MODELS_UTILS_SHA`).

### Fixed
- **CL-04: `handle_exceptions` re-raises `IntegrityError` / `OperationalError` / `DataError`** (next to
  `HTTPException`), so the 409 / 503 / 400 handlers every app registers finally run. A constraint violation
  in a decorated route used to be a constant 500. Behaviour change for consumers: those routes now answer
  409 (503 for lock/connection errors), see the consumer notes in docs/utilities.md.
- `ClientBase` (`tax_id`, `address`, `phone`, `email`, `contact`, `observations`) and `CompanyBase`
  (`email`, `tier_id`, `tax_id`) get `= None`: `ClientCreate(name="X")` / `CompanyCreate(name="X")` validate.
- `InventoryItemUpdate.device_type_id` (IN-05 retype). backend-erp enforces same category and
  serialization, not CORE, nothing in flight.

### Added
- `request_id` in the `error` body of every 5xx (`http_exception_handler` for status >= 500 and
  `general_exception_handler`). It equals the `req=` log prefix, the `X-Request-ID` header and the Honeycomb
  `request.id`; `LoggingMiddleware` stores it in `request.state.request_id` so the outer handler can read it.
- 422 `details[]` items carry a dotted `path` (`body|query|path|header|cookie` prefix stripped) next to the
  unchanged `field`. The 409 integrity body carries `constraint` (the constraint name, never a value).
- **PB-07: `PlaybookSecret.stable`** (opt-in, default false, omitted from dumps when false; `SECRET_STABLE_WIFI`
  refuses it on `wifi_*`). `create_run` reuses the value the service already holds (`_stable_values`): the
  newest run that pushed it to a non-CPE device ("router" evidence), else the newest blob ("latest"); sticky
  once recorded; only the chosen blob is decrypted. `preflight_run` runs the same selection, so
  `SERVICE_SECRET_UNREADABLE` (stored value unreadable or invalid, never regenerated) and
  `SERVICE_SECRET_NOT_STORED` (no stored value and the run does not push the key to a non-CPE node) refuse
  before any status write. It generates once only when the run also pushes to the router.
  `run.frames["secret_sources"]` records where each stable value came from (never the value). Old workers
  read the unchanged blob.
- `wait_seconds` (public) in `schemas/playbook.py`; `_wait_seconds` stays as an alias.

 `hotfix/secret-outputs/models` (no Alembic)

### Security
- Retired `PlaybookSecret.visible` (SG-01/SG-05): `normalize_definition` strips it and forces
  `sensitive` (dropping the `customer` audience) on every `{{secret.k}}` output; the field is
  still accepted on input but ignored and never dumped. Strip-only: the `SECRET_VISIBLE_RETIRED`
  refusal of a newly set `visible:true` is not in this release.
- `mask_sensitive_outputs` also nulls entries with a `ref` and legacy plaintext entries keyed
  `cr_username` / `cr_password` / `wifi_password` or any secret-looking name.

## [Unreleased]

On `develop` (Railway development), head `wf2_conversational`; `ch1_client_chat` (6.25.0) is next.

### Security
- **6.39.0** (2026-11-24, security audit 2026-11-23) - Root-cause fixes shared by backend-erp, auth-erp and provisioning-worker (re-pin all three to the same SHA). Additive revision `sec1_quantity_checks` (parent `dm1_device_metrics`).
  - **#18 #19 #35 workflow write guards** (`utils/workflow_engine.py`): `WORKFLOW_PROTECTED_FIELDS` (`id`, `company_id`, `created_at`) refused on UPDATE_FIELD and CREATE_ENTITY (`PROTECTED_FIELD`); only real columns are written; `_assert_references_in_company` refuses a FK to another tenant's row, a missing row, or a table with no `company_id` (`FOREIGN_REFERENCE: <field>`); `invoice`, `order_item` and `provisioning_job` are trigger-only (`READ_ONLY_RESOURCE_TYPES`; `provisioning_job` points at `ENQUEUE_PROVISIONING`; `workflow_fields` marks them `writable: False`); UPDATE_FIELD of `order.status` refuses a non-PENDING `payment_status` (`PAID_ORDER`). Tests: `tests/test_workflow_write_guards.py`.
  - **#20 #21 SSRF** (`utils/ssrf.py`): `is_blocked_ip` (IPv4-in-IPv6 unwrap: mapped, 6to4, NAT64, Teredo; then `not is_global or is_multicast`), http/https only, `join_integration_url`, `pin_url` → `PinnedRequest(url, headers, extensions)` (Host + `sni_hostname`); workflow HTTP_REQUEST uses join + pin with `follow_redirects=False`. Tests: `tests/test_ssrf.py`.
  - **#6 (schema side)**: `ClientUpdate.company_id` removed (silently ignored). backend-erp must drop its `client_in.company_id` branch in the same bump. Test: `tests/test_client_schema_scope.py`.
  - **#22**: `render_string` refuses a substituted value with a line break / control character (`CONTROL_CHARACTER`; tab allowed). Tests: `tests/test_template_filters.py`.
  - **#23 JWT**: `get_secret_key()` (development literal only under `ENVIRONMENT=test`, else `RuntimeError("SECRET_KEY must be set ...")`), `is_production()` (trimmed, case-insensitive); module attribute `secret_key` removed. **Breaking for test suites** that sign tokens without `SECRET_KEY`: set `ENVIRONMENT=test` or a placeholder key (auth-erp `tests/test_access_token_revocation.py`, `tests/test_mobile_auth.py` and `tests/test_refresh_reuse.py` import `secret_key` and must switch to `get_secret_key()`). Tests: `tests/test_jwt_expiry.py`.
  - **#33 dial targets** (`utils/transport.py`): `dial_host_refusal` + `Codes.DIAL_TARGET_BLOCKED` for loopback / unspecified / link-local / multicast IPs, `PROVISIONING_DIAL_DENY_CIDRS`, and `localhost` / `*.localhost` / `*.internal` / `*.local`; non-canonical IPv4 literals (`127.1`, `2130706433`, `0x7f000001`, `0177.0.0.1`, `0`) are parsed like `inet_aton` and judged the same; RFC 1918, CGNAT and public stay allowed; `proxy_address` not checked. Tests: `tests/test_transport_resolver.py`.
  - **#69 #70 #12/#13 inventory** (`schemas/inventory.py`): `is_safe_probe_command` / `PROBE_COMMAND_VERBS` (also refuses `|` and `>`: IOS `| redirect`/`append`, Junos `| save` write files; `PROBE_COMMAND_UNSAFE` on DeviceType Create/Update; connectivity falls back to `DEFAULT_PROBE_COMMAND` for a stored unsafe value), `INVENTORY_MGMT_FIELDS`, `EquipmentEventBase` + `EquipmentEventCreate` refusing `event_metadata.swap` (`RESERVED_METADATA_KEY: swap`). Tests: `tests/test_inventory_schema_hardening.py`.
  - **#69 probe verbs**: the bare words `help` and `list` (no arguments) are also accepted as `probe_command`. Fiberhome AN5516 has no `show`/`display` at its top level, and CSR and Demo probe their OLT with `help` (found by the prod pre-release count; the OLT rejects `show version`).
  - **#68 bounds**: `quantity >= 1` on `OrderItem*`, `ClientServiceCreate`, `ClientServiceBillingUpdate`; `ServicePlanCreate`/`Update` refuse negative prices (`NEGATIVE_PRICE`); CHECKs `ck_order_item_quantity_positive` / `ck_client_service_quantity_positive` via `sec1_quantity_checks` (refuses with counts while any row has quantity < 1; downgrade drops both). Tests: `tests/test_quantity_bounds.py`, `tests/pg/test_sec1_pg.py`.
  - **#43 logs**: `redact_path` / `redact_query` (`utils/logging_utils.py`, re-exported by `middleware/logging_middleware.py`) on every path/query `LoggingMiddleware` and `exception_handlers` log; `MockEmailService` logs invitation / confirmation / password-reset links through `_redact_link` (token masked as `***`). Tests: `tests/test_logging_redaction.py`, `tests/test_email_service.py`.
  - **#90 (root cause)**: `handle_exceptions` 500 detail is exactly `"Internal server error"`; the cause is still logged. Tests: `tests/test_error_handling.py`.
  - **#94**: `UserCreate` / `UserUpdate` / `SuperAdminCreate` passwords need 8 characters. Tests: `tests/test_user_password_policy.py`.
  - **#95**: `provisioning_gates.is_reserved_playbook_name`; `PlaybookCreate` / `PlaybookUpdate` refuse system names (`RESERVED_PLAYBOOK_NAME`). Tests: `tests/test_provisioning_gates.py`.
  - **#96**: wider secret hints (`passw`, `passphrase`, `pwd`, `psk`, `wpa`, whole-word `pass`), `PlaybookVariable.secret`, `declared_secret_names(definition)`, `mask_secrets(variables, extra_secret_names=frozenset())`; `PlaybookDefinition` refuses a filter on a `secret: true` variable (`SECRET_FILTER`); `PlaybookOut` re-validates stored definitions under `playbook_expr.legacy_secret_names()` (pre-6.39 hints) so rows with keys like `wpa_mode` still read. Tests: `tests/test_redaction.py`, `tests/test_playbook_schema_v2.py`.
  - **#99**: `get_client_ip` trusts `X-Forwarded-For` only from a peer in `TRUSTED_PROXY_CIDRS` (right-most untrusted hop); `X-Real-IP` ignored. Tests: `tests/test_audit_client_ip.py`.
  - **#77 support**: `utils/tier_modules.company_modules(db, company_id)` (ACTIVE/TRIALING/PAST_DUE → `tier.modules`, else `["core", "admin"]`). Tests: `tests/test_tier_modules.py`.
  - **#116 (template path)**: CREATE_ENTITY `task` capped at `WORKFLOW_TASKS_PER_CLIENT_PER_DAY = 5` automation-created tasks per client per 24 h (`TASK_RATE_LIMITED`); `created_by` cannot be set there; a task given only `client_service_id` gets that service's client and is counted; every system-created task counts (CREATE_TASK included, though not capped). Tests: `tests/test_workflow_engine_task_cap.py`.

### Removed
- **6.37.0** (2026-11-19, doc 74 §9) - Destructive revision `tm2_drop_pppoe_username` (parent `tm1_traffic_match`) drops `client_service.pppoe_username` and `uq_client_service_pppoe`, unmapped since 6.36.0. Ship only after every consumer (backend-erp, auth-erp, provisioning worker on Railway and the relay droplet) runs a 6.36.0+ pin. Downgrade re-adds the empty column and index. Tests: `tests/pg/test_tm2_pg.py`, `tests/test_tm1_traffic_match.py::test_tm2_revision_chain`.

### Added
- **6.44.0** (2026-12-01, doc 77) - onu_web `request.action` also accepts `wan_pppoe_v3` (V3.4.00 fixed IPoE -> PPPoE through the ONU's own WAN page: add PPPoE link, then old link to mgmt VLAN DHCP TR069). Needs `request.expect_serial`. Validation only, no revision. Consumers: re-pin backend-erp, auth-erp and provisioning-worker together.
- **6.43.0** (2026-12-01, doc 77) - onu_web `request.action` also accepts `enable_acs` (the worker points the ONU at the ACS from its web UI: TR-069 form + WAN type INTERNET_TR069; for full_config firmwares it seals a backup first). Needs `request.expect_serial`. Validation only, no revision. Consumers: re-pin backend-erp, auth-erp and provisioning-worker together.
- **6.42.1** (2026-11-30, doc 77) - onu_web `request.action` also accepts `backup` (the worker seals the ONU's config without restoring or rebooting; a later tr069 `download` with `file_from_backup` sends the full config through the ACS, V1.0.7). `backup` needs `request.expect_serial` like migrate/restore_backup. Validation only, no revision. Consumers: re-pin backend-erp, auth-erp and provisioning-worker together.
- **6.42.0** (2026-11-29, acs-tr069-serial) - Additive revision `ts1_inventory_tr069_serial` (parent `bs1_billing_start_date`): `inventory_item.tr069_serial` VARCHAR NULL (the serial a CPE informs GenieACS with when it differs from `serial_number`; no backfill). `InventoryItemBase`/`InventoryItemUpdate` accept it (strip + uppercase, blank -> None). `acs_bootstrap`: `acs_serial(item)`; `ensure_cpe_registration` / `registration_conflict` (new `item_id=None` kwarg) / `acs_values` register the item's `acs_serial` when `item_id` is given, repoint the item's own row on a serial change, adopt a quarantined row (company + item NULL), and match serials case-insensitively. Tests: `tests/test_acs_bootstrap.py`.
- **6.41.0** (2026-11-29, doc 78, backdated services and back-filled charges) - Additive revision `bs1_billing_start_date` (parent `ow1_onu_web`): `client_service.billing_start_date` DATE NULL, no default, no backfill (NULL = today's `created_at` rule, byte for byte). `ClientService.billing_start` display property (column, else the GT date of `created_at`). Schemas: `ClientServiceCreate` `start_date` / `network_managed` / `cpe_device_type_id` / `cpe_serial` (max 64, blank -> None) / `paid_period_dates` / `installation_fee_paid` (all defaulted); `ClientServiceOut` `billing_start_date` + `billing_start`; `OrderLastPaymentOut.reference`; `RegeneratePeriodRequest.paid_period_dates`, `RegeneratePeriodResponse.paid_order_ids`, new `BillingStartIn` and `BackdatePreviewOut`. Docs only: `PaymentMethodType.LEGACY` also carries reference `PREVIOUS` (previous payments, no enum change); `install_state` / `adopted_at` / `network_managed` comments. Consumers: re-pin backend-erp, auth-erp and provisioning-worker together. Tests: `tests/test_bs1_billing_start.py`, `tests/pg/test_bs1_pg.py`.
- **6.40.0** (2026-11-24, doc 77, ONU web driver + fixed-IP -> PPPoE migration) - Additive revision `ow1_onu_web`, parent `sec1_quantity_checks` (6.39.0; built on `dm1_device_metrics`, re-chained at compose). `device_credential.priority` INTEGER NOT NULL DEFAULT 0 and kind `CPE_WEB` (`ck_device_credential_kind` re-created; downgrade refuses while a CPE_WEB credential exists); `provisioning_settings.cpe_web_cidrs` TEXT NULL; new table `onu_config_backup` (`OnuConfigBackup`: company/item CASCADE, run/job/credential SET NULL, device_credential's envelope columns, index `ix_onu_config_backup_item` (company_id, inventory_item_id, created_at)). Schemas: `DeviceCredential*` `priority` 0..1000 (an explicit null on Update is refused); `DeviceCredentialCreate` refuses an unbound CPE_WEB (`CPE_WEB_BINDING_REQUIRED`, D4) and `require_cpe_web_binding` is exported for the router to check the merged row on Update; `ProvisioningSettings*` `cpe_web_cidrs` (IPv4 only — every IPv6 network refused —, normalized, max 32, no loopback/link-local/multicast/0-net/240-reserved overlap). New `utils/cpe_web.py` (`parse_cidrs`, `normalize_cidrs`, `host_in_any_cidr`). Driver `onu_web` in `PLAYBOOK_DRIVERS`, `NETWORK_DRIVERS`, `REQUEST_DRIVERS`, `EDITOR_DRIVERS` and `ALLOWED_BY_TIER["EDGE"]` (not `NO_UNDO_DRIVERS`); its step needs `request.action` in status|migrate|restore_backup and a non-empty `request.hosts` list of non-blank strings, plus a non-blank `request.expect_serial` for migrate/restore_backup and for a status with a truthy `reboot_if_wifi_empty`. Codes `FIRMWARE_UNSUPPORTED`, `RESTORE_REJECTED`, `BACKUP_NOT_FOUND`, `TARGET_NOT_ALLOWED`, `NOT_ELIGIBLE` (all deterministic). `resolve_provisioning`: a custom (non-canonical) purpose skips devices with no binding and refuses a path with none (`RESOLUTION_FAILED` / `NO_PLAYBOOKS_BOUND`); canonical purposes unchanged. `genieacs_nbi.find_device_id` queries the stripped serial plus its upper- and lower-case forms. Template filter `mac_add:N` (-255..255, bare upper-case hex out, overflow is an error); the shared fixture `tests/fixtures/playbook_filters.json` changed (new SHA `ef47cdee...`; copy it to frontend-erp `lib/__fixtures__/playbookFilters.json`). Consumers: re-pin backend-erp, auth-erp and provisioning-worker together. Tests: `tests/test_ow1_onu_web.py`, `tests/test_genieacs_nbi.py`, additions in `test_playbook_drivers.py`, `test_playbook_schema_v2.py`, `test_provisioning_resolution.py`, `test_template_filters.py`.
- **6.38.0** (2026-11-20, doc 75) - Custom SNMP device metrics (a blank `name` is refused after trimming). Additive revision `dm1_device_metrics` (parent `tm2_drop_pppoe_username`): `device_metric` (a tenant-defined numeric OID per device type or per device, `GAUGE`/`COUNTER`, optional `label_oid`, `instances` filter, `subtract_from_oid`, `scale`, `last_poll` JSON; CHECKs `ck_device_metric_kind`, `ck_device_metric_one_scope`; unique name per company) and the value tables `device_metric_5m` / `_1h` / `_1d` (PK metric, device, instance, bucket; plain tables, no partitions). Models `models/device_metric.py`, schemas `schemas/device_metric.py` (`normalize_oid` raises `INVALID_OID: ...`, create needs exactly one scope: `SCOPE_REQUIRED: ...`). Tests: `tests/test_dm1_device_metrics.py`, `tests/pg/test_dm1_pg.py`.
- **6.36.0** (2026-11-19, doc 74) - SNMP traffic matching by tenant template. `TrafficSettings` gains `source` (`mikrotik_queue` | `interface`) and `match_template` (playbook language over `client.*` / `service.*` / `service_plan.*`, checked by `utils/traffic_match.check_match_template`, `TEMPLATE_*` codes; `render_match_key` renders it). `provisioning_resolution.service_variables(client_service)` is the one builder of those variables (resolve_provisioning calls it). Revision `tm1_traffic_match` (parent `sm1_snmp_traffic_metrics`, additive): `inventory_item.traffic_last_poll` JSON. `ClientService.pppoe_username` and its schema fields are no longer mapped (column kept until `tm2_drop_pppoe_username`). Consumers: re-pin backend-erp, auth-erp and provisioning-worker. Test: `tests/test_tm1_traffic_match.py`.

### Fixed
- **6.34.1** (2026-11-16) - `BillingInvoice.credit_detail` is `JSON(none_as_null=True)`: an invoice without referral credit now stores SQL NULL instead of the JSON literal `null`. Data-only revision `cdn1_credit_detail_null` (parent `rtg2_run_trigger_backfill`) moves existing `null` rows to SQL NULL (idempotent, no DDL; the only reader, `credit_detail or []`, treats both as empty, so it is safe at any point of a deploy). Tests: `tests/test_credit_detail_null.py`, `tests/pg/test_cdn1_pg.py`. Consumers: re-pin auth-erp (the writer) with backend-erp and provisioning-worker as usual. Test: `tests/test_referral_models.py::test_invoice_credit_detail_none_is_sql_null`.

### Added
- **6.35.0** (SNMP traffic, 2026-11-16) - Additive revision `sm1_snmp_traffic_metrics` (parent `cdn1_credit_detail_null`; re-chained from `nm1_network_managed`, then `rtg2_run_trigger_backfill`, as develop was merged in): `client_service.pppoe_username` (unique per company among services that are not CANCELLED, backfilled from `pppoe_user` on non-cancelled services only), `company.traffic_settings` (`TrafficSettings`), `traffic_5m` RANGE-partitioned per Guatemala day (no DEFAULT partition), `traffic_1h`, `traffic_1d`, `saturation_event`; `utils/traffic_partitions.py` (takes a date or a UTC datetime and resolves the Guatemala day, DDL under a 5 s `lock_timeout`); `alembic/env.py` hides the daily partitions from autogenerate. Consumers: re-pin backend-erp, auth-erp and provisioning-worker together.
- **6.34.0** (doc 68 §3.4, run triggers backfill, released 2026-11-16) - **Data-only** revision `rtg2_run_trigger_backfill` (parent `nm1_network_managed`, re-chained at compose; one-way, no DDL, no model change, so no consumer re-pin is needed). Cron-user `SUSPENSION` runs created as `USER` become `AUTO_SUSPENSION`, every `API` run becomes `BOT`, and their jobs follow their run (standalone `API` jobs stay). Safe now: production already runs a worker and backend-erp that know the rtg1 labels (68-A3). Tests: `tests/test_run_triggers_backfill.py`, `tests/pg/test_rtg2_pg.py`.
- **6.33.0** (doc 73, ACS registration follows management, 2026-11-15) - **No migration.** `_plan_checks` now ensures the CPE's ACS registration on any live run whose plan has a `tr069` step, not only when a playbook reads `{{acs.*}}` (tenants whose ONUs learn the ACS URL by DHCP option 43 never got one, so every tr069 step ended `DEVICE_NOT_FOUND`). New helpers in `utils/acs_bootstrap.py`: `ensure_cpe_registration` (public, idempotent), `registration_conflict` (read-only twin) and `uses_tr069`. URL / inform-password checks stay tied to `{{acs.*}}`. ACS drivers = `tr069` + `connection_request`; teardown purposes (SUSPENSION, DEPROVISION) never register; a live `preflight_run` raises the same refusals without writing.
- **6.32.0** (doc 71, CSR operations fixes, 2026-11-13) - Additive revision `nm1_network_managed` (parent `rf1_referral_programs`, re-chained at compose). **Inert for old code**: the new columns default to false / NULL and nothing old reads them.
  - `client_service.network_managed` BOOLEAN NOT NULL DEFAULT false (`ClientService.network_managed`): Uplink's playbooks manage this service's network configuration. Machine-written (backend RUN_CLOSED settle, admin toggle); never on Create/Update.
  - `task.office_action` VARCHAR(20) (`OFFICE_ACTIONS`: NETWORK_CUT / NETWORK_RECONNECT / NETWORK_REMOVE / NETWORK_SWAP / RUN_BY_HAND) with `ck_task_office_action` (an office action forces `job_kind IS NULL`; declared on the model too), `task.provisioning_run_id` (FK `provisioning_run`, SET NULL, `ix_task_provisioning_run_id`), `task.completed_by` (FK `user`, SET NULL), `task.completion_note` VARCHAR(500).
  - Backfill (doc 71 §9.2): `network_managed = true` for a service with a SUCCEEDED non-dry ACTIVATION / CPE_SWAP / SUSPENSION / REACTIVATION / BOOST run and no later SUCCEEDED non-dry DEPROVISION.
  - `utils/network_managed.py`: `MANAGED_EVIDENCE_PURPOSES`, `backfill_value(db, service_id)` (the backfill predicate for one service; the revision keeps a frozen `BACKFILL_SQL`).
  - Schemas: `ClientServiceOut` + `network_managed`, `network_run: Optional[ServiceNetworkRun]`, `open_office_tasks: List[OfficeTaskRef]` (the last two backend-computed); new `ServiceNetworkRun`, `OfficeTaskRef`; `TaskOut` + `office_action`, `provisioning_run_id`, `completed_by`, `completed_by_name`, `completion_note`. No Create/Update schema gains any of them.
  - Downgrade drops the index, the CHECK, the FKs and the columns (nothing irreversible).
  - Consumers: re-pin backend-erp, auth-erp and provisioning-worker together.
  - Tests: `tests/test_nm1_network_managed.py`, `tests/pg/test_nm1_pg.py` (CI `pg` job); `test_task_links.py` index set.
- **6.31.0** — rf1_referral_programs: referral/partner programs (doc 69). Purely additive revision `rf1_referral_programs` (parent `mpb1_managed_playbooks`): tables `referral`, `referral_reward`, `billing_reversal`, `billing_card`, `company_identity`, `referral_identity` (VARCHAR + CHECK statuses, history kept on company delete by DB `ON DELETE` rules, no ORM relationship on `Company`); `company.referral_code`, `subscription.partner_since` / `balance_due_cents`, `billing_invoice.credit_cents` / `previous_balance_cents` / `carried_out_cents` / `refunded_cents` / `credit_detail` / `recurrente_payment_id`.
  - Schemas: `SignupCompanyRequest` optional `referral_code` / `tax_id` / `phone`; `SubscriptionWithTier` credit/balance/partner fields; `SubscriptionExceptionUpdate.partner`; `BillingInvoiceOut` credit/balance/refund cents + computed `discounted`; new `schemas/referral.py`.
- **6.30.0** - doc 70, Uplink-managed playbooks. Additive revision `mpb1_managed_playbooks` (parent `cg1_client_groups`): `company.playbook_management` JSON (the self-management request; NULL = Uplink-managed), `provisioning_run.staff_actor` BOOLEAN NOT NULL DEFAULT false, new table `playbook_revision` (edit trail; no FK on `playbook_id`; CHECK on `action`) with a one-way BASELINE row per existing playbook (downgrade loses the trail).
  - Schemas: `PlaybookManagement`, `PlaybookManagementOut`, `PlaybookManagementRequestIn` (`accept_responsibility: Literal[True]`), `PlaybookManagementDecisionIn`, `AdminCompanyOut` (junk `playbook_management` reads as `None`); `PlaybookRevisionOut`, `PlaybookRevisionDetailOut`, `PlaybookSimulateIn`, `DeclaredInputOut`. `CompanyUpdate`/`CompanyOut` deliberately get no `playbook_management`.
  - `permission_utils`: the managed-playbooks overlay (`MANAGED_PERMISSIONS`, `denied_permissions`, checked before `*`, 403 `PLAYBOOKS_MANAGED`) and the staff actor (`X-Uplink-Act-Company`, `StaffActor`, `resolve_staff_actor`, `STAFF_PERMISSIONS`, `staff_permissions`, 403 `SELF_MANAGED_TENANT`, 404 `COMPANY_NOT_FOUND`); `provisioning_gates.playbooks_self_managed` (APPROVED only, junk fails closed).
  - `provisioning_jobs.error_cause` / `job_error_cause` / `reduce_job_snapshot`; `ProvisioningJobOut.playbook_name` / `error_cause`; `provisioning_job` workflow triggers see the reduced snapshot (no `log`, `variables` or raw `error`).
  - `provisioning_gates.may_stamp_dry_run` / `unsimulated_counts`; `create_run(staff_actor=)`: only a staff or self-managed tenant's dry run stamps `last_dry_run_version` (company read at finish).
  - `playbook_revisions.record_revision`, the only `playbook_revision` writer (flushes, never commits); the connectivity get-or-create records `CREATE` / self-heal `UPDATE`.
- **6.29.0** (doc 68 §1, client groups, 2026-11-11) - Additive revision `cg1_client_groups` (parent `vn1_visit_no_money`). No backfill: every client starts ungrouped (= the tenant's dunning settings).
  - New `ClientGroup` (`client_group`): `name` VARCHAR(60) unique per company, `color` palette key `grey|blue|green|yellow|red` (default `grey`), `auto_suspension_mode` NULL/`OFF`/`REPORT`/`ON`, `min_overdue_orders` NULL or >= 1; CHECKs `ck_client_group_color` / `_mode` / `_min`.
  - `client.client_group_id` (FK `client_group` ON DELETE SET NULL, index `ix_client_client_group`); `Client.client_group` is viewonly and company-scoped.
  - `dunning_run.mode` may be `OFF` (`ck_dunning_run_mode` widened). **Not code-rollback-safe once an `OFF` run exists**: an older backend-erp 500s on `GET /dunning/runs`; the remedy SQL is in the revision docstring (founder-only on production). Downgrade maps `OFF` -> `REPORT`.
  - Schemas: `ClientGroupColor`, `ClientGroupRef`; `client_group_id` on `ClientBase`/`ClientCreate`/`ClientUpdate`; `ClientOut.client_group`.
  - Workflow engine v1: `UPDATE_FIELD` and `CREATE_ENTITY` refuse `client.client_group_id` (assignment is gated in backend-erp); the denylist error no longer names only PaymentService.
  - Consumers: re-pin backend-erp, auth-erp and provisioning-worker together.
  - Tests: `tests/test_cg1_client_groups.py`, `tests/pg/test_cg1_pg.py`.
- **6.28.0** (doc 68 §2, collector reasons & promises, 2026-11-12) - Additive revision `vn1_visit_no_money` (parent `rtg1_run_triggers`): the `collectionvisitcode` PG enum gains the label `noMoney` (`ALTER TYPE ... ADD VALUE IF NOT EXISTS` in an autocommit block, `lock_timeout` 5s). Downgrade is a no-op (PG cannot drop an enum label).
  - `CollectionVisitCode.NO_MONEY = "noMoney"` ("no tenía el dinero aún"), bound by value, so `CollectionVisitCreate.visit_code` accepts it. Docstring and column comment now point at the strings cobros sends (`VISIT_REASONS`).
  - Irreversible label: a backend-erp older than this pin raises `LookupError` on a `noMoney` visit row. Consumers: re-pin backend-erp, auth-erp and provisioning-worker together.
  - Tests: `tests/test_vn1_visit_no_money.py`, `tests/pg/test_vn1_pg.py`.
- **6.27.0** (doc 68 §3, run triggers, 2026-11-11) - Additive revision `rtg1_run_triggers` (labels only, irreversible; parent `et1_edge_telnet`). No row is rewritten; the backfill of past rows is a separate, later revision.
  - `ProvisioningTrigger` gains `MCP`, `BOT`, `AUTO_SUSPENSION`, `AUTO_REACTIVATION` (PG `provisioningtrigger`, shared by `provisioning_run` and `provisioning_job`).
  - `X-Uplink-Client` marker: `LoggingMiddleware` accepts only a trimmed, case-insensitive `mcp` (`CLIENT_MARKERS`, `client_marker()`), stores it per request (`request_client()`, `set_request_context(client=)`, cleared after every request) and `set_request_span_attributes()` sets `uplink.client`. Telemetry, not security: JWT + RBAC are unchanged.
  - `effective_trigger()` in `create_run` and `enqueue_connectivity_check`: `USER` becomes `MCP` inside an MCP-marked request; nothing else is ever swapped (the connectivity sweep stays `API`). A dedupe hit keeps the first creator's trigger.
  - `create_run` sets the span attributes `provisioning.trigger` / `provisioning.run_id` on the current span.
  - `write_device_action_log`: `actor_kind` is `user` for `MCP` as well as `USER`.
  - Consumers: re-pin backend-erp, auth-erp and provisioning-worker together; every worker (Railway and the droplet zone workers) runs this pin before backend-erp writes the new values.
  - Tests: `tests/test_run_triggers.py`, `tests/test_client_marker.py`, `tests/pg/test_rtg1_pg.py`.
- **6.26.0** (doc 67, telnet on EDGE devices / ONU CATV on/off, 2026-11-10) - Additive revision `et1_edge_telnet` (parent `ch1_client_chat`): `device_type.identity_command` / `identity_regex`, `provisioning_settings.edge_mgmt_cidr`, `provisioning_run.warnings`. **Inert unless a tenant sets `edge_mgmt_cidr`.**
  - `edge_mgmt_cidr` must lie inside RFC 1918 space (10/8, 172.16/12, 192.168/16): `is_private` alone admitted loopback, 0.0.0.0/8, link-local and 192.0.0.0/24. `host_in_cidr` also refuses any host outside RFC 1918 whatever the stored CIDR (`EDGE_MGMT_SPACE`, `edge_mgmt_network_ok`).
  - `utils/edge_telnet.py`: `host_in_cidr`, `oui_of`, `identity_matches`, `extract_identity` (re2), `edge_telnet_ready`, `edge_telnet_step_problem`, `EDGE_FRESH_SECONDS = 180`, `EDGE_TELNET_PORT = 23`.
  - `playbook_drivers`: EDGE allows `telnet` in the pure matrix; `driver_options(..., edge_telnet_ok=False)` / `mismatches(..., edge_telnet_ok=False)` gate it (`EDGE_TELNET_NOT_CONFIGURED`), and an EDGE telnet step must be `on_failure: "warn"` (`EDGE_TELNET_REQUIRES_WARN`) with no `session.enable` / `config_mode` (`EDGE_TELNET_NO_ENABLE`). Every `mismatches` entry gains `reason`.
  - `Codes`: `CPE_NOT_IN_ACS`, `EDGE_HOST_STALE`, `EDGE_HOST_OUT_OF_RANGE`, `WRONG_DEVICE`, `EDGE_TELNET_NOT_CONFIGURED`, `EDGE_TELNET_REQUIRES_WARN`, `EDGE_TELNET_NO_ENABLE`, `WARN_STEP_NOT_UNDONE` (`NON_RETRYABLE_CODES` unchanged).
  - `PlaybookStep.on_failure: "warn"` (configuration/verification; may use `wait_until` in configuration; never undone, a rollback `undoes` it is refused) and `expect_disconnect` (ssh/telnet, configuration/verification). `normalize_definition` keeps the string `"warn"` on a legacy shape. `ROLLBACK_EMPTY` ignores warn steps.
  - Runs: `advance_run` merges `job.log.warnings` into `run.warnings` (last writer per `(item_id, step)`); `_needs_probe` ignores warn CLI steps; `ran_steps` skips a WARNED entry at stage `connect`/`render`; rollback planning leaves warn steps out (never undone) and adds a `WARN_STEP_NOT_UNDONE` run warning when one ran.
  - Schemas: `DeviceType*` `identity_command` / `identity_regex` (one group, re2-safe); `ProvisioningSettingsUpdate/Out.edge_mgmt_cidr` (strict private IPv4, `""` clears).
  - Not in this release (founder scope cut 2026-11-10): `run_if`, the catv template tokens, the internet-only ACTIVATION plan flag.
  - Consumers: re-pin backend-erp, auth-erp and provisioning-worker together.
  - Tests: `tests/test_edge_telnet.py`, `tests/test_et1_edge_telnet.py`, additions in `test_playbook_drivers.py`, `test_playbook_schema_v2.py`, `test_provisioning_run_v2.py`.

### Changed
- **6.25.2** (v1.7.4, playbook inputs, 2026-11-10) - Schema and pure-code only, no Alembic revision. Consumers: re-pin backend-erp, auth-erp and provisioning-worker together.
  - `playbook_template.input_problem(var, value)` -> `MISSING_INPUT` / `INVALID_INPUT` / None (required-without-default, `min_length`/`max_length`; a «input.k» stand-in counts as missing).
  - `resolve_variables(..., *, dry_run=False)`: a dry run fills a missing required TEXT input with `«input.<key>»` (NUMBER/BOOLEAN still missing); a live call treats a provided stand-in as missing and applies `input_problem` to every provided value (`''` for a required input -> the key; outside `min_length`/`max_length` -> `"<key>: INVALID_INPUT"`), so a standalone job or workflow mode B is judged like a run. `dry_run_playbook` passes `dry_run=True`.
  - `_plan_checks` refuses a live run whose declared inputs fail `input_problem` with `ResolutionError("MISSING_INPUT"|"INVALID_INPUT", errors=[{code, key, playbook_id, detail}])`, before any write. `create_run` judges its shared frame (incl. `extra_variables`); `preflight_run` gains `provided=`.
  - `PlaybookVariable.min_length` / `max_length` (TEXT only, 1..64, min <= max).
  - `ProvisioningJobOut.variables` is masked with `mask_secrets`.
  - Tests: `test_namespaced_variables.py` (stand-ins, `input_problem`, the live `input_problem` backstop, `dry_run_playbook`), `test_playbook_schema_v2.py` (length limits, variables mask), `test_provisioning_run_v2.py` (inputs at `create_run` / `preflight_run`).
- **6.25.1** (demo-UX, 2026-11-09) - `ClientAccountOut.state` gains `SUSPENDED`, plus optional `suspended_reason` (the `SuspensionReason` value of the open suspension). Schema only, no Alembic revision. `SUSPENSION_RISK` now means auto-suspension ON + an ACTIVE service at the dunning threshold (computed by backend-erp). Consumers: re-pin backend-erp, auth-erp and provisioning-worker together.
  - Tests: `tests/test_client_dpi_deactivation.py::test_account_state_suspended_with_reason`.

### Added
- **6.25.0** (v1.7.0, doc 65) - integration types: `TELEGRAM_BOT` provider, integration interest, client chats, default/menu flags. Two additive revisions, no backfill, full downgrades. Consumers: re-pin backend-erp, auth-erp and provisioning-worker together.
  - `ii1_integration_interest` (down `wf2_conversational`): new `integration_interest` + `IntegrationInterest` model; unique `(company_id, type, COALESCE(provider,''))`.
  - `ch1_client_chat` (down ii1): `integration.is_default` (default false) and `integration.menu_enabled` (default true); new `client_chat` + `ClientChat` model, unique `(client_id, integration_id, address)`.
  - Schemas: `IntegrationType`, `IntegrationInterestIn/Out`, `ClientChatOut`, `is_default`/`menu_enabled` on `IntegrationOut/Update/Create`; `WorkflowDefinition.schema` accepts 1 or 2, `DefinitionProblem.severity`, `TestRunIn.channel`, `TemplateOut.requires`.
  - `TELEGRAM_BOT` integration provider (Nova on Telegram). No migration for it: `integration.provider` is a VARCHAR without CHECK.
  - `IntegrationProvider` gains `TELEGRAM_BOT`. Credentials: `token` (BotFather, sensitive), `webhook_secret` (the webhook `secret_token`, server-set, sensitive), `bot_id` / `bot_username` (shown). `from_orm_masked` already masks both secrets through `SENSITIVE_KEYS`.
  - Tests: `tests/test_integration_telegram.py`.
- **6.24.0** – conversational workflows (doc 64 / plan 64a §2): revision `wf2_conversational` (down `wf1_workflow_engine_v2`). Additive, no backfill, full downgrade.
  - `workflow_execution` + `awaited_key` VARCHAR(160) (the chat a run waits on, `wa:{company}:{integration}:{digits}` / `test:{run_id}`; partial UNIQUE `uq_workflow_execution_awaited` WHERE `status = 'WAITING' AND awaited_key IS NOT NULL`: one waiting run per chat, C1), `cancel_requested_at` + `cancel_code` VARCHAR(32) (cancel marker for a run mid-turn), `outbox_delivered` INTEGER NOT NULL default 0 (highest acknowledged transcript seq).
  - `workflow_step_execution` + `messages_sent` SMALLINT NOT NULL default 0 (C5 cap sum; partial `ix_step_execution_sent` on `started_at` WHERE `messages_sent > 0`).
  - No enum change: `SUPERSEDED` / `CANCELLED_BY_CLIENT` are `error_code` values on a `CANCELLED` run.
  - `schemas/workflow_v2.py`: `EdgeDef.branch` widened from yes/no to any `NODE_KEY_PATTERN` name (ask option ids, `answered`/`invalid`/`timeout`, `verified`, …); `NodeDef.locked` (default false, omitted from dumps when false, so phase 1 definitions dump unchanged); `WorkflowStepRunOut` + `branch`, `messages_sent`; `WorkflowRunDetail` + `conversation`, `awaiting`; new `ChatOption`, `ConversationEntry`, `BotMessage`, `HandOff`, `RunTurnOut` (`handled=False` carries no run), `RunReplyIn` (exactly one of `text` / `option_id`).
  - **Consumers:** re-pin backend-erp, auth-erp and provisioning-worker together.
- **6.23.0** - Workflow engine v2 tables (doc 63-workflow-engine, plan 63a §2), revision `wf1_workflow_engine_v2` (down `up1_usage_pricing`). Additive. On branch `feat/workflows-v2/models`.
  - `executionstatus` gains `WAITING` and `CANCELLED` (autocommit block; irreversible, kept on downgrade).
  - `workflow` + `engine_version` (SMALLINT NOT NULL default 1, CHECK 1/2; legacy rows = 1), `active_version_id` (FK `workflow_version` SET NULL, `use_alter`; ORM `active_version` uses `post_update`, so install's single flush works), `source_template_key`, `source_template_version`, `template_params`, `ignored_template_version`.
  - New `workflow_version` (`WorkflowVersion`, `WorkflowVersionStatus` DRAFT/PUBLISHED/SUPERSEDED; JSONB `definition`, denormalized `trigger_type`/`trigger_key`; UNIQUE (workflow, number), one DRAFT per workflow, index (company, trigger_key)), `automation_template` (`AutomationTemplate`, global, UNIQUE (key, version), sha256 `checksum`; not `workflow_template`, which ld1 dropped), `workflow_event` (`WorkflowEvent`, the business-event outbox, bigserial, `depth`/`source_run_id` loop guard, partial pending index) and `service_boost` (`ServiceBoost`, `ServiceBoostStatus`, `ServiceBoostEndReason`, `OPEN_SERVICE_BOOST_STATUSES`; one open boost per service, partial due index; CHECKs in the revision).
  - `workflow_execution` + `company_id` (backfilled from `workflow`), `version_id`, frozen `definition` (NULL = legacy run), `dedupe_key` (partial unique per workflow), `depth`, `is_test`, `test_options`, `context`, `cursor`, `resume_at`, `claim_token`, `heartbeat_at`, `client_id`, `client_service_id`, `customer_message`, `error_code`, `updated_at`; partial `ix_workflow_execution_runnable`. `workflow_step_execution` + `node_key` (unique per run), `action_key`, `attempts`, `simulated`, `input`, `error_code`, `resume_at`; `ix_step_execution_messages`.
  - `company.workflow_daily_message_cap` (NULL = 500); `provisioning_run.workflow_execution_id` (not an FK; carries the loop-guard depth across the provisioning hop).
  - Purposes `BOOST` / `BOOST_END` (`PURPOSE_BOOST`, `PURPOSE_BOOST_END`): canonical (so the bot's `PurposeOption` refuses them), `PURPOSE_TO_STATUS` None, legal only from ACTIVE; not teardown, not top-down.
  - New `utils/workflow_events.py`: `EVENT_NAMES`, `current_depth` / `current_run_id` ContextVars, `emit_business_event(db, company_id, name, payload, *, flush=True)` (ValueError on an unknown name, payload through `serialize_for_audit`, never commits). `ClientService.status` `@validates` emits `client_service.activated/reactivated/suspended/cancelled` on a real transition of an attached instance.
  - New `schemas/workflow_v2.py` (definition `WorkflowDefinition`/`TriggerDef`/`NodeDef`/`EdgeDef`, structure only; API I/O `WorkflowV2Out`/`Detail`/`CreateIn`/`PatchIn`, `WorkflowVersionOut`/`Detail`, `WorkflowRunOut`/`Detail`, `WorkflowStepRunOut`, `TemplateOut`, `TemplatePreviewIn`, `InstallIn`, `DraftIn`, `ParamsIn`, `TestRunIn`, `MessageCapIn`, `DefinitionProblem`). `schemas/whatsapp_bot.py` + `WorkflowOption` (`type: "WORKFLOW"`, `workflow_id`).
  - `EmailService.send_generic(to_email, subject, html_body, from_name=None, reply_to=None)` (abstract; Mock + SMTP): From keeps the mailbox address with the tenant's display name, `Reply-To` set when given, line breaks folded out of the subject.
  - Legacy engine: `find_matching_workflows` matches `engine_version == 1` only; the module is marked legacy v1 (removed by the C1 cleanup).
  - RBAC: `workflows.read/create/update/delete` in `rbac_seed.PERMISSIONS_DATA` (ADMIN all, VIEWER read via the read filter).
  - **Consumers:** re-pin backend-erp, auth-erp and provisioning-worker together; a custom `EmailService` subclass must implement `send_generic`.
- **6.22.1** - `OrderOut.is_future: Optional[bool] = None` (pay-ahead, doc 62; set by backend-erp annotation). Schema-only, **no Alembic revision**. On branch `feat/pay-ahead/models`.
- **6.22.0** - Usage-based pricing (doc 61), revision `up1_usage_pricing` (down `sb1_billing_exceptions`). On branch `feat/usage-pricing/models`.
  - Columns: `Tier.included_clients` / `extra_client_price` (GTQ) / `quote_above_clients` (NULL = flat tier); `Subscription.period_peak_clients` (NOT NULL default 0, highest billable count this period) / `custom_monthly_price` (quoted GTQ price replacing the formula) / `limit_overrides` (JSON, per-tenant caps) / `recurrente_payment_method_id` (card saved at signup, auto-charged monthly); `BillingInvoice.period_start` / `period_end` / `billed_clients`.
  - **Hard caps (doc 61 §7)** in `utils/tier_limits.py`: billable = clients not deactivated with ≥1 non-CANCELLED service (`billable_clients`); `check_tier_limit` "clients" → 402 `QUOTE_REQUIRED` (≥ `quote_above_clients` billable, no custom price) / `CLIENT_CAP_REACHED` (non-deactivated clients ≥ max(1,100, ⌈1.1 × billable⌉)), new resource "services" (quote stop), deactivated clients never count; `effective_limit` (overrides > tier features); `billing_access` (active 100% discount = FULL unless CANCELED) FULL / READ_ONLY (15+ days past due) / LOCKED (30+, INCOMPLETE, CANCELED). Tier `Uplink` features: `max_users` 50, `max_concurrent_runs` 5, `client_cap_min` 1100, `client_cap_ratio` 1.1. **Consumers:** backend-erp should call `check_tier_limit(..., "services")` on service creation and gate requests on `billing_access`; the worker caps concurrent runs.
  - **Data, one-way:** inserts tier `Uplink` (Q800 incl. 1,000 clients, Q0.80/extra, quote above 5,000, MONTHLY, all modules, the caps below), deactivates every other tier, moves every company + subscription onto it (subscriptions forced MONTHLY). Downgrade drops the columns only.
  - Schemas: `TierBase/TierUpdate/TierPublic` + the three pricing fields; `SubscriptionOut` + `period_peak_clients`/`custom_monthly_price`; `SubscriptionWithTier` + `tier_included_clients`/`tier_extra_client_price`/`tier_quote_above_clients`/`billable_clients`/`estimate_total`; `SubscriptionExceptionUpdate.custom_monthly_price` / `limit_overrides`; `SubscriptionWithTier` + `billing_access` / `has_card`; `BillingInvoiceOut` + period/billed_clients.
- **6.21.0** - SaaS billing exceptions + pay-by-invoice (doc 60), revision `sb1_billing_exceptions` (down `pl2_payment_link_support`). Additive. On branch `feat/saas-billing/models-exceptions` (not yet on `develop`).
  - `Subscription.discount_percent` (0–100, default 0; 100 = complimentary), `discount_until`, `billing_note`; `BillingInvoice.recurrente_checkout_id`; `BillingInvoice.status` may be `VOID`.
  - Schemas: `SubscriptionOut` + `discount_percent`/`discount_until`; new `SubscriptionExceptionUpdate`; `BillingInvoiceOut` + `notes`.
- **6.20.0** - Links de pago en línea (Alembic `pl1_payment_link` on `sv1_service_entity`, additive; downgrade drops the table). **Schema:** new `payment_link` (`company_id` FK company ON DELETE CASCADE, `client_id` / `order_id` FK ON DELETE RESTRICT, `integration_id` FK ON DELETE SET NULL, `payment_id` FK payment ON DELETE RESTRICT; `status` VARCHAR(16) CREATING/PENDING/PAID/EXPIRED/REVIEW/FAILED with `ck_payment_link_status`, `amount_cents` >= 500, `currency` GTQ/USD, `payment_methods` JSON, `expires_at`, `checkout_id` / `checkout_url` / `live_mode`, `last_checked_at` / `checks`, `intent_id`, `paid_at`, `review_reason`, and for the WhatsApp payment notice (doc 59 §6) `wa_integration_id` FK integration ON DELETE SET NULL, `wa_to` VARCHAR(32) (PII), `notified_at` TIMESTAMPTZ, all NULL). Guards in the revision: `ck_payment_link_has_checkout` (a checkout outside CREATING/FAILED), `ck_payment_link_paid` (PAID needs intent, payment and paid_at), `ck_payment_link_review` (REVIEW needs a reason); partial unique indexes `uq_payment_link_active_order` (one CREATING/PENDING link per order), `uq_payment_link_checkout`, `uq_payment_link_intent`. Model `PaymentLink` (`models/payment_link.py`), `PaymentLinkStatus`, `ACTIVE_PAYMENT_LINK_STATUSES`. `IntegrationProvider` gains `RECURRENTE`. **Workflow engine:** `payment_link` joins `KNOWN_RESOURCE_TYPES` / the model map as a TRIGGER-ONLY resource: new `READ_ONLY_RESOURCE_TYPES` makes UPDATE_FIELD and CREATE_ENTITY fail the step on it whatever the field (an automation can never mark a link PAID or forge one); `workflow_fields` exposes its condition fields, all `writable: False`. **Revision `pl2_payment_link_support`** (on `pl1`): `user.is_system` BOOLEAN NOT NULL DEFAULT false (a machine account such as the per-company "Bot de WhatsApp" that receives online payments; `check_tier_limit` never counts it, auth-erp refuses its login, no user-facing schema sets it) + `ck_user_system_not_super_admin`; `UploadedFileOwnerType.PAYMENT_LINK` (a transfer receipt for an unconfirmed link, owner_id = payment_link.id). The enum label is irreversible: downgrade drops the column and keeps it. New `schemas/payment_link.py`: `RecurrenteSettings` (per-company `payment_methods`, default `["bank_transfer", "card"]`; `link_hours` 1..720, default 120) and `PaymentLinkOut` (adds `notified_at`; never `wa_to`/`wa_integration_id`). `SENSITIVE_KEYS` gains `webhook_secret` (the server-set Recurrente webhook signing secret, masked like `api_key`). Consumers need not change; backend-erp adopts it in the Recurrente cycle.
- **6.19.0** - Service entity (doc 58), revision `sv1_service_entity` (down `pa2_micronode_category`). Additive.
  - New `Service` (`service`: company, unique name per company, `service_type` = existing enum `serviceplantype`, `network_automation` default false) + `service_device_category` association; `ServicePlan.service_id` (NULL FK, RESTRICT, indexed) and `ServicePlan.service`. `Service.plans`, `.allowed_device_categories`, read-only `.allowed_device_category_ids`, `.plan_count`, `.is_active` (any plan active).
  - **ORM break:** `ServicePlan.network_automation` / `allowed_device_categories` attributes removed; `network_automation` and `allowed_device_category_ids` are now read-only properties derived from the service (True / [] when the plan has no service). The pa1 column (mapped as `_deprecated_network_automation`), `service_plan_device_category` and `service_plan.service_group` stay in the DB, deprecated, dropped by a later revision.
  - Backfill: one service per (company, service_group) of SERVICE-kind plans (blank group -> Internet/Cable/Inalámbrico/DSL/Otro), type = mode of plan_type, automation = bool_or, categories = union; `plan_type` untouched.
  - Schemas: `ServiceCreate/Update/Out`; `ServicePlanCreate/Update` gain `service_id` and drop `network_automation`/`allowed_device_category_ids`; `ServicePlanOut` adds `service_id` and keeps both (derived).
- **6.18.0** - The `CPE_SWAP` canonical purpose (doc 53 §8): replace an ACTIVE service's CPE. **No Alembic revision, no schema change.**
  - `PURPOSE_CPE_SWAP = 'CPE_SWAP'` (exported from `database_utils.models`), last in `CANONICAL_PLAYBOOK_PURPOSES`; `PURPOSE_TO_STATUS[CPE_SWAP] = None` (writes no status); `purpose_allowed_for_status` special-cases it as legal **only from ACTIVE**. Not in `TEARDOWN_PURPOSES` (a bring-up). The WhatsApp bot schema refuses it as a canonical purpose automatically.
  - `TOP_DOWN_PURPOSES` gains `CPE_SWAP` (root → leaf: core → OLT → CPE); a SUCCEEDED non-dry `CPE_SWAP` run clears `path_changed_at` like an ACTIVATION. `revert_refusal` and `run_idempotency_key` unchanged (a swap run is not revertible).
  - `resolve_provisioning(db, client_service, purpose, *, dry_run=False)`; `create_run` passes its `dry_run`. For `CPE_SWAP` only, the shared frame gains `old_cpe.*` (`DEVICE_ATTRIBUTES`, no port keys) from the new public `latest_swap_event(db, client_service)` — the newest `REPLACED` `EquipmentEvent` for the service whose `related_item_id` is the current CPE and whose `event_metadata.swap` is true (a manual REPLACED never counts). No such event: a dry run stands the current CPE in, a live run raises `RESOLUTION_FAILED` with `OLD_CPE_NOT_SET`.
  - `old_cpe` joins `_DEVICE_VARIABLE_PATTERN`, `_DEVICE_NAMESPACES` and `playbook_expr.NAMESPACES` (so `RESOLVER_NAMESPACES` refuses an unresolved `old_cpe.*` token up front).
  - Drift baseline: `PATH_CHANGED_SINCE_ACTIVATION` compares against the newest SUCCEEDED non-dry ACTIVATION **or** CPE_SWAP run.
- **6.17.0** - Receive into custody (doc 55). `InventoryReceiveIn.warehouse_id` is now optional and `custodian_user_id` (optional UUID) is new; backend-erp requires exactly one of the two (422 `RECEIVE_DESTINATION_REQUIRED`) and the custodian to be the caller (403 `CUSTODY_SELF_ONLY`). Web callers that send `warehouse_id` are unchanged. No Alembic revision; consumers re-pin (backend-erp adopts it).
- **6.16.1** - Device category `MICRONODE` ("Micronodo", EDGE, passive, active), revision `pa2_micronode_category` (on `pa1_plan_network_automation`; insert ON CONFLICT DO NOTHING, downgrade deletes it only while unreferenced) + the matching `isp_seed.DEVICE_CATEGORIES` row. The Cable GPON plan's allowed CPE (doc 56 §2). No model change.
- **6.16.0** - Plan network automation (doc 56), revision `pa1_plan_network_automation` (on `po1_promise_office_source`). `service_plan.network_automation` BOOLEAN NOT NULL `server_default true` (existing plans stay automated; `ServicePlanBase.network_automation` defaults to `False` for new plans); new association table `service_plan_device_category` (plan CASCADE, category RESTRICT, composite PK) + `ServicePlan.allowed_device_categories` (selectin) and the read-only `allowed_device_category_ids` property; schemas gain `allowed_device_category_ids: List[UUID]` (Base `[]`, Update Optional, Out from the relationship). Backfill: every `SERVICE` plan gets ONU. `TaskJobKind.RECONNECT` (`taskjobkind` label, autocommit block). Permission `client_services.cancel` (isp_seed; ADMIN only via the revision + the `*` convergence, no ISP base role). Downgrade drops the table and the column; the enum label and permission row stay. Additive. Consumers must not pass `allowed_device_category_ids` to the `ServicePlan(...)` constructor/`setattr` (it is a getter) — resolve the ids to `allowed_device_categories`.
- **6.15.0** - `PaymentPromiseSource.OFFICE` (backoffice-registered payment promises), revision `po1_promise_office_source`: `ALTER TYPE paymentpromisesource ADD VALUE IF NOT EXISTS 'OFFICE'` in an autocommit block; downgrade is a no-op (PG cannot drop enum values). Additive.
- **6.14.0** - Captive portal / automatic suspension schema (doc 52 phase 1), revision `cp1_dunning`. `company.dunning_settings` JSON with `schemas.company.DunningSettings` (nested `PortalContact`; `min_overdue_orders >= 1`, `promise_capacity_pct` 0..100, `promise_window_days >= 0`, `promise_reconnect_enabled` requires mode `ON`) exposed on `CompanyUpdate`/`CompanyOut`; `MobileSettings.working_days` (unique ints 0..6, Mon=0; absent = `DEFAULT_WORKING_DAYS` Mon-Sat). New tables `payment_promise` (per service, one OPEN per `client_service_id`; enums `PaymentPromiseSource`, `PaymentPromiseStatus`) and `dunning_run` (enum `DunningRunOutcome`). New permission `captive_portal.access` and built-in `CAPTIVE_PORTAL` role (`Roles.CAPTIVE_PORTAL`).
- **6.13.0** - The `connection_request` playbook driver: a step that makes the provisioning worker summon a CPE (a CWMP connection request sent from the tenant's network) so it informs the ACS now instead of at its next periodic inform. It joins `PLAYBOOK_DRIVERS`, `NETWORK_DRIVERS`, `NO_UNDO_DRIVERS` and the EDGE tier, and requires a `request`. New `REQUEST_DRIVERS` (`http`, `tr069`, `connection_request`) drives `request` rendering. No schema change.
- **6.12.2** - A `customer` output audience, for the WhatsApp bot. `OUTPUT_AUDIENCES` gains `customer`: an output a subscriber may be shown (their new Wi-Fi key, the devices on their LAN, this month's usage). A customer output may never be sensitive — `OUTPUT_CUSTOMER_SENSITIVE` is raised by `PlaybookOutput` when `sensitive` is set with `customer` in the audience, and again by `PlaybookDefinition` after it settles a secret output's sensitivity, so a `{{secret.<key>}}` output reaches the customer only when the secret is declared `visible` (6.11.3). `shareable` is unchanged and still needs `technician`.

  `PlaybookCapture.all` (default false) keeps EVERY match instead of the first, joined by newlines and capped at `MAX_CAPTURE_ITEMS` = 50 — the devices on a subscriber's LAN. It is text and takes no threshold; no match is an empty list, not `CAPTURE_NOT_FOUND`, because "nobody is connected" is an answer. Every item passes the single-value charset gate on its own (`playbook_render.gate_capture_items`; one refused item refuses the lot, so a half-list never reaches the reader). The joined value is multi-line, so an **output** may read it and a step may not: `CAPTURE_ALL_IN_STEP` at save time, since a newline inside a device command is command injection. No schema change.
- **6.12.1** - Per-company WhatsApp bot menu, F1 (Alembic `wb1_whatsapp_bot_config` on `ca1_collection_areas`, additive; downgrade drops the table). **Schema:** new `whatsapp_bot_config` (`company_id` FK company ON DELETE CASCADE, unique index `uq_whatsapp_bot_config_company`; `enabled` default true, `welcome_text`, `menu_button_text` default `'Ver opciones'`, `options` JSON default `[]`); model `WhatsAppBotConfig` (`models/whatsapp_bot.py`). **New** `schemas/whatsapp_bot.py`: `WhatsAppBotConfigIn` / `WhatsAppBotConfigOut` and the option union discriminated by `type` — `INFO` (`text`), `CREATE_TASK` (`job_kind` from `TaskJobKind`, `task_name`, `requires_client` default true, `confirmation_text`), `BUILTIN` (`flow` in `BUILTIN_FLOWS`: aumento, falla, factura, instalacion, agente, resincronizar) and `PURPOSE` (`purpose`, a custom playbook purpose matching `PLAYBOOK_PURPOSE_PATTERN`, run by the bot's generic purpose flow; the four `CANONICAL_PLAYBOOK_PURPOSES` are refused, they are office actions). WhatsApp list limits are enforced: 1–10 options, title ≤ 24, description ≤ 72, button ≤ 20, ids `^[a-z0-9_]{1,40}$` and unique, unknown fields refused. `default_whatsapp_bot_config()` returns the bot's current menu (the six built-in flows plus `WIFI_PASSWORD`, `LAN_HOSTS` and `TRAFFIC_USAGE`), used when a company has no row or `enabled` is false. Consumers need not change; backend-erp (config endpoints) and whatsapp-bot-gateway (reading the menu) adopt it in the same F1 cycle. New tests `test_whatsapp_bot_config.py` and `pg/test_wb1_pg.py` (server defaults, one row per company, company FK + cascade, idempotent round trip).
- **6.12.0** - Collection areas (Alembic `ca1_collection_areas` on `pz1_provisioning_zone`, additive; downgrade drops the table, the columns and the ADMIN grants). **Schema:** new `collection_area` (`id`, `created_at`, `updated_at`, `name` VARCHAR(80) unique per company, `color` `#RRGGBB` with `ck_collection_area_color`, `polygon` JSON ring of `[lat, lng]` pairs with `ck_collection_area_polygon` (array of at least 3), `company_id` FK company ON DELETE CASCADE, `collector_id` FK user ON DELETE SET NULL, one area per collector through the partial unique index `uq_collection_area_collector`); model `CollectionArea`. `user` gains `home_latitude` / `home_longitude` (FLOAT NULL, both or neither by `ck_user_home_location`), where a collector lives. **Permissions:** `collection_areas.read` and `collection_areas.update` (rbac_seed + ADMIN grant in the revision; VIEWER gets read through its filter). **Schemas** `schemas/collection_area.py`: `CollectionAreaCreate` / `CollectionAreaUpdate` / `CollectionAreaOut`, `CollectorHomeUpdate` (both or neither) and `normalize_polygon` (drops a closing point, needs 3 distinct corners, at most 1000). The CHECKs live in the revision only. New tests `test_collection_area.py` and `pg/test_ca1_pg.py`.
- **6.11.3** - Visible secrets and a `last` filter. `PlaybookSecret.visible` (default false): a visible secret may be a plain, non-sensitive output (`{{secret.<key>}}` with `sensitive` false or unset), for values the office must read on the run later such as a generated customer Wi-Fi password; it is still generated per run, encrypted on the run and masked in logs. A non-visible secret output stays always sensitive (the check moved from `PlaybookOutput` to `PlaybookDefinition`, which knows the secrets). Template filter `last:N` (the last N characters: `{{cpe.serial | last:4}}`). No schema change.
- **6.11.2** - DEPROVISION runs top-down too, root → leaf: core router → OLT → CPE (founder decision 2026-10-19, CSR's deprovision order: cut the PPPoE session first, then the OLT, then the ACS). `order_for_purpose` reverses `resolved.steps` for `TOP_DOWN_PURPOSES` = {ACTIVATION, DEPROVISION}. SUSPENSION, REACTIVATION and custom purposes keep leaf → root. Rollback stays reverse configuration order. No schema change.
- **6.11.1** - ACTIVATION runs top-down again, root → leaf: core router → OLT → CPE (founder decision 2026-10-17). The service has to exist on the MikroTik and the OLT before the CPE's last steps (OMCI, telnet or ACS) can work. `order_for_purpose` returns `resolved.steps` reversed for ACTIVATION only. REACTIVATION, SUSPENSION, DEPROVISION and custom purposes keep 6.7.2's leaf → root order. Phases stay phase-major; whole-run rollback still runs in reverse configuration order, so an ACTIVATION rolls back CPE first, core last. The CPE session probe is position-based and unchanged. No schema change; runs already created keep their snapshotted plan.
- **6.11.0** - Per-tenant provisioning worker routing (Alembic `pz1_provisioning_zone` on `pw1_provisioning_event`, additive). **Schema:** `company.provisioning_zone` VARCHAR(64) NULL. **New** `utils.provisioning_jobs.company_in_zone(company_id_col, zone)` — SQL clause, `None`/`""` = the default zone (`provisioning_zone IS NULL`). `repair_stranded_runs(db, limit=100, where=None)` gains an optional extra run clause (default unchanged). Consumers need not change; the provisioning worker filters every loop by its `PROVISIONING_ZONE`.
- **6.10.0** - Provisioning worker split, R2: the provisioning outbox (Alembic `pw1_provisioning_event` on `gr1_guided_runs`, additive; downgrade drops the table). **Schema:** new `provisioning_event` (`id` bigserial, `company_id` FK company ON DELETE CASCADE, `kind` VARCHAR(32), `run_id`/`job_id` plain UUIDs with no FK, `payload` JSONB, `created_at` default now(), `processed_at`, `attempts` default 0, `last_error`) and the partial index `ix_provisioning_event_pending (id) WHERE processed_at IS NULL`; model `ProvisioningEvent`. **New** `utils/provisioning_events.py`: `emit_event(db, kind, *, job=None, run=None, company_id=None, payload=None)` (adds and flushes, never commits; `ValueError` on an unknown kind or no company) and the kinds `RUN_CLOSED`, `MANUAL_WAITING`, `JOB_FINISHED`, `JOB_UPDATED`, `INSTALL_STATE_STALE`. **Behaviour changes (consumers must repin together):**
  - `close_run` emits one `RUN_CLOSED` event (payload `{status, error_code}`) for a non-dry run, in place of calling listeners. `RUN_CLOSED_LISTENERS` is **deleted**; backend-erp's `provisioning/run_events.py` registration must go in the same repin.
  - `finish_job` drops `extra_follow_ons`. Its last follow-on, after `advance_run`, emits `JOB_FINISHED` (payload `{status, error, probed, playbook_name, client_service_id}`), so a final child's `RUN_CLOSED` always has the smaller id. `fail_parked` drops `extra_follow_ons` too.
  - `stamp_connectivity` drops `promote` and only stamps `mgmt_last_check_at`/`mgmt_last_check_ok`; it never changes `inventory_item.status`. The IN_STOCK/RESERVED → INSTALLED promotion and the install_state recompute move to backend-erp's `JOB_FINISHED` handler.

  New tests `test_provisioning_events.py` and `pg/test_pw1_pg.py` (defaults, partial index, company FK, idempotent downgrade/upgrade); `test_provisioning_run_v2.py` reads `RUN_CLOSED` rows instead of a listener; `test_finish_job.py` follows the new seams.
- **6.9.0** - Provisioning worker split, R1: shared pure moves. There is no schema change and no behaviour change. Code from backend-erp was moved verbatim, and only its imports changed, so the API and the provisioning worker (which moves to its own repo, ADR-011) import one implementation and neither imports the other. New modules in `database_utils/utils/`:
  - `playbook_template.py`: all of backend `provisioning/renderer.py`.
  - `playbook_render.py`: the executor's render half and `dry_run_playbook`, plus `redaction.redact_secrets` and the guided helpers. `re2` is imported inside `_render_regex`. `RenderError` and `merge_captures` are public now; the `_`-prefixed aliases stay.
  - `provisioning_codes.py`: `Codes` and `NON_RETRYABLE_CODES`.
  - `playbook_drivers.py`: the driver/tier matrix, without the 422 wrapper.
  - `genieacs_nbi.py`: `tenant_tag`, `nbi_base_url`, `nbi_client` (imports httpx lazily) and `find_device_id`.
  - `connectivity.py`: the core_connectivity_check definition, its get-or-create and `enqueue_connectivity_check`. It raises the existing `ProvisioningGateError([409 body])` instead of `HTTPException`.
  - `provisioning_jobs.py`: `finish_job` (the worker's `_finish`, plus an R1-only `extra_follow_ons` seam after `advance_run`), `write_device_action_log`, `stamp_connectivity(promote=True)` and `fail_parked`.

  Added to existing modules: `transport.company_dials_gateway`, `provisioning_gates.claim_time_gate_blocked`, `provisioning_runs.run_captures` and `provisioning_runs.parked_step`. `requirements-dev.txt` adds `google-re2`. `install_requires` is unchanged; httpx and re2 are imported lazily. Moved tests: `test_template_filters.py` (renderer half, plus the hash-locked `fixtures/playbook_filters.json`), `test_namespaced_variables.py`, `test_redaction.py` and `test_playbook_drivers.py`. New tests: `test_connectivity.py` and `test_finish_job.py`. See `docs/playbook-language.md`.
- **6.8.0** - Guided provisioning runs, schema + plumbing (doc 50, Alembic `gr1_guided_runs` on `pd2_payment_day_backfill`, additive). `provisioning_run.mode` (VARCHAR(16) NOT NULL DEFAULT `'AUTOMATIC'`, values `ProvisioningRunMode.AUTOMATIC` / `GUIDED`, no PG enum) and `provisioning_run.guided_timeout_seconds` (INTEGER NOT NULL DEFAULT 1800). `create_run` (and so `create_or_get_run` via `**kw`) takes `mode="AUTOMATIC"` and `guided_timeout_seconds=1800`, raising `ValueError` on an unknown mode or a timeout outside 300–14400 before anything is resolved or written; new constants `GUIDED_TIMEOUT_MIN` / `GUIDED_TIMEOUT_MAX` / `GUIDED_TIMEOUT_DEFAULT` in `utils/provisioning_runs.py`. `ClientServiceProvisionIn` gains `mode: Literal["AUTOMATIC","GUIDED"] = "AUTOMATIC"` and `guided_timeout_seconds: Optional[int]` (300–14400). The pause itself (executor, worker, continue/abort) lives in backend-erp. New `tests/test_guided_runs_model.py`.
- **6.7.2** - Run order is leaf → root again for every purpose (founder decision 2026-10-12, reverting 6.3.0's founder 9.A build order): `order_for_purpose` returns `resolved.steps` as-is — CPE → OLT → core router for ACTIVATION, REACTIVATION, SUSPENSION, DEPROVISION and custom purposes alike. Phases stay phase-major; whole-run rollback still runs in reverse configuration order (core first, CPE last). `TEARDOWN_PURPOSES` now only gates the implicit CPE session probe and the `CPE_NETWORK_PRECONDITION` warning. No schema change; runs already created keep their snapshotted plan.
- **6.7.1** - `client.payment_day` backfill (Alembic `pd2_payment_day_backfill`, data only, on `zt3_ztp_always_on`). Every client whose `payment_day` is NULL gets the day of month (GT) that appears on the most dates of its PAYMENT ledger rows; several payments on one date count once, payments reversed by a REFUND are skipped, and a tie goes to the day of the most recent tied date. A client with no usable payment gets 15. Values already set are kept, so a re-run is a no-op; downgrade is a no-op. Feeds the collector route ETL (dispatch-etls `collection_routes.py`). New `tests/pg/test_payment_day_backfill_pg.py`.
- **6.7.0** - ZTP always on (founder decision 2026-10-09; Alembic `zt3_ztp_always_on` on `zm1_manual_step`, **destructive**, single head). **Schema:** drops `provisioning_settings.ztp_enabled` (zt1 reached Railway development only, never prod); downgrade re-adds it NOT NULL default false. **Model/schemas:** `ProvisioningSettings.ztp_enabled`, `ProvisioningSettingsUpdate.ztp_enabled` and `ProvisioningSettingsOut.ztp_enabled` removed; a stale `ztp_enabled` key in a PATCH is ignored (pydantic default), not applied. The INSTALL closeout always starts ZTP; safety = provisioning gates (`DRY_RUN_REQUIRED`, …) + env `PROVISIONING_KILL_SWITCH`. **Consumers:** backend-erp must drop every `ztp_enabled` read in the same repin. **Deploy order reverses the usual rule:** push backend-erp `develop` (repinned, reads removed) first and wait for Backend + ProvisionWorker to deploy, then push models-utils `develop` so `migrate.yml` drops the column (an older pin SELECTs the dropped column and 500s; new code is fine against a DB that still has it). backend-erp keeps returning `ztp_enabled: true` (constant) in `TaskActivationOut` and the closeout response until a tecnicos build that no longer reads the field ships (installed builds treat a false/missing value as office-only). frontend-erp removes `components/network/ZtpSettingsCard.tsx` (and its CODEBASE_INDEX entry) in the same compose, since a stale `ztp_enabled` PATCH is silently ignored.

- **6.6.0** - Compose re-chain (doc 42a §4): `oa1_task_onu_auto_assigned` (doc 45, merged from `feat/ont-autoassign/models-task-flag`) now sits under the ZTP chain and `pe1_playbook_phases.down_revision` is re-pointed `tl1_task_location` → `oa1_task_onu_auto_assigned`; chain `tl1 → oa1 → pe1 → zt1 → zm1`, single head `zm1_manual_step`. No schema change of its own.

- **6.5.0** - Manual playbook steps (doc 42d; Alembic `zm1_manual_step` on `zt1_ztp_trigger`, additive). **Schema:** `ProvisioningJobStatus.PENDING_MANUAL` (PG enum value, job only — the run stays RUNNING); `uq_provisioning_job_company_idem`, `uq_provisioning_job_device_lock` and `uq_provisioning_run_company_idem` now include it; `ck_user_notification_kind` + `ZTP_MANUAL_STEP`. Downgrade takes `LOCK TABLE provisioning_job IN SHARE ROW EXCLUSIVE MODE`, then refuses while a job is `PENDING_MANUAL`. **Playbook format:** `driver: manual` with `PlaybookStep.manual` (`PlaybookManualSpec`: `instructions`, `fields` with `copyable`/`secret`, `checklist`), allowed in configuration and as a non-blocking rollback notice; `timeout_seconds` is the confirm deadline (default 1800, 300–3600); save-time codes `MANUAL_PHASE_NOT_ALLOWED`, `MANUAL_SPEC_REQUIRED`, `MANUAL_FIELD_NOT_ALLOWED`, `MANUAL_SECRET_IN_TEXT`, `MANUAL_SECRET_MIXED` (any secret field, forced or hand-marked, is exactly one plain token); warnings `MANUAL_UNVERIFIED`, `MANUAL_OUTSIDE_ACTIVATION`; `is_resend_safe` true for manual. **Runs:** `IN_FLIGHT` + `PENDING_MANUAL` (the workflow engine's job dedupe now reads `IN_FLIGHT`); plan step labels carry `kind: "manual"`; the resolver's up-front token refusal scans the `manual` block. **Consumers:** backend-erp must deploy the manual-step executor/worker with this pin (doc 42d §6, §14); never roll the worker below it while a job is `PENDING_MANUAL`.

- **6.4.0** - ZTP SP2 trigger, models side (doc 43; Alembic `zt1_ztp_trigger` on `pe1_playbook_phases`, additive). **Schema:** `provisioning_settings.ztp_enabled` (NOT NULL default false; a new column, not the dead `enabled`); `ck_user_notification_kind` + `ZTP_SUCCEEDED`/`ZTP_FAILED`/`ZTP_NEEDS_ATTENTION`/`ZTP_ROLLBACK_INCOMPLETE`; `user_notification.push_state` (push outbox, `PUSH_STATES`) + partial index `ix_user_notification_push_pending`; new `user_push_token` / `UserPushToken` (Expo token UNIQUE, `PUSH_PLATFORMS`, `PUSH_APPS`). Downgrade deletes `ZTP_*` rows first. **Schemas:** `ztp_enabled` on `ProvisioningSettingsUpdate`/`Out`; `ProvisioningSettingsUpdate` rejects an explicit `null` on NOT NULL columns (422 instead of a 500). **Gates (doc 43 §5.6):** new `utils/provisioning_gates.py` (moved from backend-erp `utils/provisioning_guards.py`: `SYSTEM_PLAYBOOK_NAMES`, `kill_switch_enabled`, `enable_gate_reason`, `gate_failure`, `run_gate_failures`, `ProvisioningGateError`); a live `create_run` raises `ProvisioningGateError` before any write. **Consumers:** a live `create_run` / `create_or_get_run` now enforces the dry-run gate, so test fixtures that start a live run must stamp `Playbook.last_dry_run_version = version` (backend-erp `tests/pg/test_provisioning_concurrency.py` and friends, in its 6.4.0 pin commit); routers already call `enforce_gates_for` first, so production behaviour is unchanged.

- **6.4.0** - Public read-only run guards in `utils/provisioning_runs.py` (doc 48 §10.5): `revert_refusal(db, run)` / `rollback_retry_refusal(db, run)` return the human reason (or `None`) that `revert_run` / `retry_rollback` would raise as 409, and `in_flight_for_service(db, run)`; they replace the private `_guard_service` / `_in_flight_for_service`, and `revert_run` / `retry_rollback` now raise from them, so a UI can show or hide Revert / Retry rollback without attempting either. `revert_refusal` refuses anything but an ACTIVATION (`RUN_NOT_REVERTIBLE`). No Alembic change.

- **6.3.0** - ZTP SP1 provisioning engine v2 (doc 42; Alembic `pe1_playbook_phases`, additive, metadata-only, on `tl1_task_location` — the program chain re-points it after `oa1` when SP4 composes first). **Schema:** `provisioning_run.phase`/`error_code`/`error`/`outputs`/`secrets_ciphertext`/`secrets_dek_wrapped`/`secrets_kek_id`, `provisioning_job.phase` (both `phase` columns CHECK-constrained to `PROVISIONING_PHASES`), and `ck_device_credential_kind` re-created with the new `CLI_ENABLE` kind (enable password; downgrade refuses while one exists). **Playbook format v2** (`schemas/playbook.py`): top-level `preconditions`/`configuration`/`verification`/`rollback`, `session` (enable, config mode, error/busy patterns), per-run `secrets`, `outputs` with `shareable`/`sensitive`; steps gain `label`, `hint`, `idempotent` (now actually stored), `config_mode`, `capture` (typed thresholds), `wait_until`, `undoes`; validation gains `expect_regex`/`expect_not_regex`; save-time codes `PHASE_FIELD_NOT_ALLOWED`, `CONFIG_COMMAND_REQUIRED`, `UNDOES_UNKNOWN_STEP`, `CAPTURE_UNDECLARED`, `CAPTURE_SECRET_NAME`, `REGEX_UNSUPPORTED`, `SECRET_UNDECLARED`, `OUTPUT_SECRET_MIXED`, `OUTPUT_SHARE_AUDIENCE`, `LEGACY_STEPS_CONFLICT`; `normalize_definition` converts the legacy `steps`/`on_failure`/`rollback` shape on read and save (no data rewrite); `PlaybookOut` returns a read-only `steps` mirror; helpers `job_steps`, `playbook_warnings`, `shared_device_wait_errors`. **Runs** (`utils/provisioning_runs.py`): `order_for_purpose` (core bottom-up, CPE last; SUSPENSION/DEPROVISION reversed), phase-major plan with `device_label`/step labels/implicit `__session__` probe, definition snapshot in `frames`, whole-run preflight (a precondition failure never rolls back), whole-run rollback in reverse configuration order through each playbook's own `rollback` gated by `ran_steps`/`undoes`, `ROLLBACK_INCOMPLETE` with `device_action_log` rows, outputs merged per `(item_id, key)`, dry runs walk every phase and stamp only unchanged playbooks, phase-aware `repair_stranded_runs`, `close_run` + `RUN_CLOSED_LISTENERS` (run events for SP2), `append_rollback`, `revert_run`, `retry_rollback`, per-run secrets (`SECRETS_KEY_UNAVAILABLE`, `decrypt_run_secrets`). **Resolution:** up-front refusal now scans every phase (rollback tokens are fatal), validation/threshold strings and output values. **SP1 follow-ups:** `revert_run` only reverts an ACTIVATION (`RUN_NOT_REVERTIBLE` otherwise); `run.error` falls back to the step code, never the raw driver error; `sensitive_capture_keys` + `mask_log_outputs` blank the captures behind a non-secret sensitive output (`log.sensitive_captures`).

- **6.3.0** - `normalize_definition` parity: `tests/fixtures/playbook_normalize.json` (hash-locked, shared byte-for-byte with frontend-erp) + `test_playbook_normalize_fixture.py`.
- **6.3.0** - `acs.*` playbook namespace (doc 42 §9.7, founder N4): `utils/acs_bootstrap.py` (`acs_url`, `acs_values` = URL + tenant inform password; no CR credentials are minted or stored — founder round 4, the worker generates them per child in memory); `create_run` checks a plan that reads `{{acs.*}}` (`ACS_NOT_CONFIGURED`, `ACS_SERIAL_CLAIMED`, `ACS_VALUE_UNSAFE`) and, non-dry, ensures the CPE's `acs_device_registration`; `preflight_run` = `create_run`'s plan-wide refusals with no write (for callers that must 422 before mutating). No schema change.

- **6.3.0** - `Task.onu_auto_assigned` (Boolean, NOT NULL, default false): the server picked `inventory_item_id` (doc 45, ONT auto-assignment; backend-erp `services/onu_assignment.py`). Output-only on `TaskOut` (`onu_auto_assigned: bool = False`). Alembic `oa1_task_onu_auto_assigned` (**new head**, on `tl1_task_location`, doc 42a §4 chain): the column + a one-off backfill reserving every `IN_STOCK` ONU held by an open `INSTALL` task (`RESERVED` + one `RESERVED` `equipment_event`, `event_metadata.backfill = true`; doubly held units reserved once). Downgrade drops the column only.
- **6.2.0** - `Task.latitude` / `Task.longitude` (Float, nullable): the task's own reference point (doc 46, pre-dispatch). NULL = derived in backend-erp (`utils/tasks.reference_point`). Output-only on `TaskOut`; inputs belong to backend-erp's `TaskCreateIn`/`TaskUpdateIn`. Alembic `tl1_task_location` (**new head**, on `ri1_inventory_received_at`, doc 42a §4 chain; this branch carries `ri1`): two nullable DOUBLE PRECISION columns + `ck_task_location` (both or neither, in range). `isp_seed` COLLECTOR comment notes the `POST /tasks/` `new_client` exception (no grant change).
- **6.1.0** - inventory intake, schema half (doc 47 SP6; Alembic `ri1_inventory_received_at`, additive, **new head**, on `ta1_task_assignee_model`). `inventory_item.received_at` TIMESTAMPTZ NOT NULL, server default `now()`: when the unit entered stock (the FIFO key). Existing rows are backfilled from `created_at` before the NOT NULL alter; `downgrade()` drops the column. `InventoryItemOut.received_at` (output only; create/update schemas do not take it). New `InventoryReceiveIn` (one `POST /inventory/receive` request: device type, warehouse, 1–100 serials, condition, optional backdated `received_at` (a naive value is America/Guatemala), purchase date, per-unit cost, supplier, reference, notes, `receipt_id` idempotency key), `InventoryReceiveRow` (per serial: `CREATED` / `DUPLICATE` / `INVALID` + `code`, `warning`, `item`) and `InventoryReceiveOut` (counts + rows). New `tests/pg/test_inventory_received_at_pg.py` (backfill on real rows, NOT NULL + default, downgrade/upgrade round trip).

### Changed
- **6.4.0** - The workflow engine's `ENQUEUE_PROVISIONING` now honours the kill switch, the device-type opt-out and the **dry-run gate** (mode A through `create_run`, mode B before its insert); a blocked step FAILS visibly. A legacy automation reaching a playbook not dry-run at its current version starts failing — check `ENQUEUE_PROVISIONING` steps before composing (doc 43 §9).
- **6.3.0** - Run order is no longer leaf → root: ACTIVATION / REACTIVATION / custom purposes configure the core bottom-up and the CPE last; any configuration or verification failure rolls back every device that ran a step (the old rule stopped the run and left earlier devices configured). Legacy playbook `rollback` lists now run only in a whole-run rollback. `PlaybookStep.on_failure` is retired (converted to `undoes`-gated rollback steps). `PLAYBOOK_CHANGED_DURING_RUN` has no producer any more (children run the snapshot). Consumers must deploy backend-erp `feat/ztp-engine/backend-phases` with this pin (kill switch + drain, doc 42 §16).
- **BREAKING (6.0.0)** - `task_assignee` is now the mapped model `TaskAssignee` (`__tablename__ = "task_assignee"`), like the rest of the tables, instead of a bare `Table`. Same columns, primary key and `ck_task_assignee_role`, so no DDL; Alembic `ta1_task_assignee_model` (**new head**, on `pc1_provisioning_claim_token`) only asserts the table shape. `Task.assignees` keeps working through `secondary="task_assignee"`. Breaking for importers: `database_utils.models.task_assignee` is gone; use `TaskAssignee` (`TaskAssignee.role`, `insert(TaskAssignee)`, `TaskAssignee.__table__` where a `Table` is needed).

### Fixed
- **5.1.0** - provisioning concurrency (release-v1.0.0/provisioning-concurrency; Alembic `pc1_provisioning_claim_token`, additive, metadata-only, on `pt2_unmap_port_labels`). `provisioning_job.claim_token` UUID NULL: the worker's per-claim fence token. **Producers never lock:** `_queue_child` inserts every run child with `device_lock_key` NULL (`_device_lock_key` deleted) — the lock is written only by the worker claim, so settling child N no longer rolls back when child N+1's device is busy (the 2026-10-06 incident). `advance_run` locks the run row (`FOR UPDATE`, `populate_existing`) and no-ops on a terminal run, on an in-flight job, and when a later child already exists (duplicate/stale advance). New `create_or_get_run(db, svc, ...) -> (run, created)`: dedupes on the run key and inserts in a SAVEPOINT, so a lost race returns the winner instead of an IntegrityError. New `repair_stranded_runs(db, limit=100)`: advances in-flight runs with no in-flight child (quiet > 30 s, `FOR UPDATE SKIP LOCKED`, one savepoint per run); a run whose last child finished over an hour ago (`STRANDED_RUN_MAX_AGE`) is closed FAILED instead (`STRANDED_RUN_EXPIRED`), so the first deploy does not resume runs stranded long before it. **Key change:** `run_idempotency_key` is now the single shared key — `deprovision-{id}` for DEPROVISION, else `path-provision-{id}-{purpose}`, `-dry` suffix (was `path-{id}-{purpose}`); the workflow engine's `ENQUEUE_PROVISIONING` (service path) uses `create_or_get_run` and returns `deduped: true` with the existing `run_id`, so it dedupes against `/provision` and the lifecycle hooks. New `tests/pg/test_provisioning_runs_pg.py`.
### Removed
- **BREAKING (5.0.0)** - `InventoryItem.parent_port` / `uplink_port` and the `uq_inventory_item_parent_port` Index are no longer mapped (doc 40 §4.2 C8a; Alembic `pt2_unmap_port_labels` on `vw1_viewer_no_credential_read` drops that index and nothing else). The lp1 free-text labels are superseded by `network_link` + `inventory_item_port`; the index goes now because a C8a backend no longer clears a re-parented item's label, so a move next to a sibling with the same legacy label would raise a unique violation (an old backend still checks label uniqueness in code). The DB keeps the columns until C8b (`pt3_drop_port_labels`), which must not migrate a database before every backend deployed on it runs C8a. Consumers that read or write the attributes must drop them first (backend-erp: `PATCH /network/nodes/{id}/link` and the legacy-label holder logic).

### Security
- **4.5.2** - `computed` block hardening (ADR-006 integration review F1–F3). F1: `PlaybookDefinition` refuses any `{{computed…}}` token that is not exactly `{{computed.<key>}}` (+ filters) — `{{computed.onu.y}}`/`{{computed[0].x}}` could otherwise be filled by a caller-supplied value. F2: the resolver's `| default:` detection ignores quoted filter arguments (`replace:"|default:","x"` no longer skips the up-front refusal). F3: `evaluate_all` reports malformed stored blocks/entries (non-list, non-dict, non-string key/expr, non-int min/max) as `COMPUTE_SYNTAX`/`COMPUTE_TYPE` instead of raising.

## [4.5.1] - 2026-10-06 — released to production as Uplink v1.0.0

`main` `67c2af4` (tag `uplink-v1.0.0`), prod Alembic head
`vw1_viewer_no_credential_read`. Promotes every models-utils change since prod's
1.33.0 (`iv1_insights_v2`): the 2.0.0 – 4.5.1 entries below, 19 revisions, four
of them one-way (among them `ld1_legacy_drop` and `sh1_service_history_repair`,
whose `downgrade()` raises). Rehearsed on a prod snapshot first.

### Added
- **4.5.1** - VIEWER no longer reads device credentials (Alembic `vw1_viewer_no_credential_read`, data-only, on `cc1_client_code`). Deletes the global VIEWER role's `device_credentials.read` grant; `rbac_seed.VIEWER_PERMISSION_FILTER` now excludes it so the post-upgrade seed does not re-grant it. Founder decision D2 of the v1.0.0 release plan. `downgrade()` re-grants it.
- **4.5.0** - client short codes (Alembic `cc1_client_code`, additive). `client.code` VARCHAR(16) NOT NULL: a per-company unique id, case-insensitive (`uq_client_company_code` on `(company_id, upper(code))`), format `^[A-Z0-9-]{1,16}$` (`ck_client_code_format`, Alembic-only). Backfilled from `[LEGACY_ID:<code>]` observation tags where unique per company, otherwise random. New clients get a random 6-char code (`utils/client_code.py`: `generate_client_code`, `normalize_client_code`; DB default `client_code_generate()` for writers that predate the column). `ClientCreate/ClientUpdate.code` (optional override, normalized) and `ClientOut.code`. Playbook variable `client.code`.
- **4.4.0** - port-level topology, schema half (doc 40 §3.1, §3.3.3; Alembic `pt1_port_topology`, additive and inert). `device_type.port_template` (JSON, `none_as_null`) + `path_role` + `ck_device_type_ports_serialized`; `inventory_item` `uq_inventory_item_id_company`; new models `InventoryItemPort` (`inventory_item_port`: name/slot/number/medium/direction/origin, composite FK to the item, `uq_item_port_name` on `lower(name)`, partial `uq_item_port_pon_number`) and `NetworkLink` (`network_link`: one upstream link per device, composite port/item/company FKs, port FKs NO ACTION); two deferred constraint triggers (`trg_network_link_parent_sync`, `trg_inventory_item_link_sync`, Alembic-only) raising `NETWORK_LINK_PARENT_MISMATCH` at COMMIT when a link disagrees with `parent_id`; `downgrade()` refuses while links or ITEM ports exist. Schemas: `PortTemplateGroup`, `PortSpec`, `expand_port_template`, `validate_port_template`, `normalize_path_role`, `path_role_shadows_category` (`schemas/inventory.py`); `DeviceTypeCreate/Update/Out.port_template` + `path_role` (`PORT_TEMPLATE_REQUIRES_SERIALIZED`). New `utils/playbook_expr.py` (declared integer arithmetic: `parse`, `names`, `evaluate_all`; codes `COMPUTE_*`) and `is_secret_name`/`_SECRET_HINTS` moved here from backend-erp's renderer; `ComputedVar` + `PlaybookDefinition.computed` with save-time checks. Hash-locked fixture `tests/fixtures/playbook_expr.json`; `tests/pg` + CI job `pg` for the Postgres-only guarantees.
- **4.4.0** - port-level topology, resolver half (doc 40 §3.3.1–3.3.2; no schema change). `ResolvedNode` gains `label`, `path_role`, `out_slot`/`out_port`/`out_port_name` (from the link below, one company-scoped query, only if `link.up_item_id` is this node; never on the CPE) and `playbook_version`; `ResolvedProvisioning.ambiguous_roles`. `PORT_ATTRIBUTES` emitted by `build_device_frame` only when known. `path.<role>.*` frames for roles held by exactly one node; `ROLE_SHADOWS_CATEGORY`. **Behaviour change for every purpose:** resolution evaluates each step's `computed` block and every resolver-owned token rendered before a step (skipping `| default:`), refusing up front with `RESOLUTION_FAILED` + `ROLE_AMBIGUOUS` / `PORT_NOT_RECORDED` / `UNRESOLVED_TOKEN` / `COMPUTE_*`; non-ACTIVATION purposes also get `PATH_CHANGED_SINCE_ACTIVATION` against the last SUCCEEDED non-dry ACTIVATION run's frames. `provisioning_run.plan` entries carry `playbook_version`. Fail-open fix: `_playbook_references_device_variables`/`_playbook_references_token` read `computed` operands; an unparseable block counts as referenced. New test helper `network_graph.assert_links_consistent`.

### Fixed
- **4.3.1** - data repair `sh1_service_history_repair` (one-way, no schema change): reconstructs client-service history for plan changes the ISP adoption import missed. For services whose RECURRING orders switch once from an older price to the current plan's price, each older run becomes a CANCELLED historical `client_service` (`migration_source='sh1'`, on the single SERVICE plan with that price) and its orders + line items move to it; the current service's `activation_date`/`created_at` move to its first current-price order. Other mismatched single-line orders get their line price set to the order total. Services left ACTIVE with billing INACTIVE after being replaced by a later service are cancelled at the replacement's start (`recurrence_end` = their last billed order). Order totals and payments are untouched.

### Added
- (4.3.0) Alembic `cr1_cash_review`: `CashSessionStatus` SUBMITTED/REJECTED/APPROVED; `cash_session.submitted_at/reviewed_at/reviewed_by/review_note`; permission `cash_sessions.review` (ADMIN); `CashSessionOut` review fields.
- (4.2.0) Alembic `pd1_client_payment_day`: nullable `client.payment_day` (1..31, CHECK) on model + `ClientBase`/`ClientUpdate`/`ClientOut`.
- (4.1.0) Alembic `mp1_technician_plan_read`: grants `service_plans.read` to the system TECHNICIAN role (install-order plan picker in uplink-mobile tecnicos); `isp_seed.ISP_ROLES` updated.

### Removed
- **BREAKING (4.0.0)** - legacy drop (Alembic `ld1_legacy_drop`, destructive, no downgrade). Models/tables `Product`, `RecurringOrder`, `RecurringOrderItem`, `TaskState` (+`TaskStateColor`, `TASK_STATE_KINDS`), `WorkflowTemplate`; columns `order.recurring_order_id`, `order_item.product_id`, `service_plan.product_id`, `client_service.recurring_order_id`, `task.task_state_id`; schemas `product`, `recurring_order` (kept DTOs moved to `schemas/billing_due.py`), `task_state`, `workflow_template`; `OrderOut.recurring_order`/`generation_period`; `TaskLinkedObjectType.RECURRING_ORDER`; permissions `products.*`, `recurring_orders.*`, `task_states.*`, `workflow_templates.*` (grants copied to `service_plans.*`/`client_services.*` first); the workflow-template seed catalog; `CREATE_ORDER` `product_id` items and `CREATE_TASK` `task_state_id`; `KNOWN_RESOURCE_TYPES` `product`/`task_state`/`recurring_order`. Unbridged ACTIVE recurring orders are migrated into `client_service`; legacy workflows are deleted. `OrderItemBase.service_plan_id` is now required. `alembic/env.py` seed sentinel is `client_service`.

### Changed
- **BREAKING (3.0.0)** — built-in roles collapse to ADMIN / VIEWER / COLLECTOR / TECHNICIAN (Alembic `rr1_four_builtin_roles`). `Roles.MANAGER`, `Roles.SALES`, `Roles.USER` are removed; `Roles.VIEWER`, `Roles.COLLECTOR`, `Roles.TECHNICIAN` are added. New permission `web.access` (web dashboard gate). Holders of the removed roles are remapped (MANAGER→ADMIN, BILLING→COLLECTOR, others→VIEWER); seeds no longer create MANAGER/SALES/USER/NOC/WAREHOUSE/SUPPORT/BILLING; `rbac_seed.MANAGER_EXCLUDED_PERMISSIONS` and `isp_seed.ADMIN_ONLY_PERMISSIONS` are gone.

### Security
- Only the **global** ADMIN role (`company_id IS NULL`) gets the `*` wildcard (`PermissionChecker`) or passes `get_admin_user` / `require_roles`; a tenant custom role named "ADMIN" (or any built-in name) no longer escalates. rr1 renames such existing custom roles to `"<name> (custom)"`.
- Alembic `ci1_category_icons` (data-only): default `device_category.icon` for ROUTER `radio-tower` -> `router` and OLT `radio` -> `server` (customised icons untouched); seed updated to match.

### Fixed
- Workflow engine `CREATE_TASK` assigns only company users holding the TECHNICIAN role (tasks are for technicians; mirrors backend-erp's 422 `ASSIGNEE_NOT_TECHNICIAN`). Rejected ids are skipped and reported in the step result (`skipped_assignee_ids`, `warning`) instead of failing the run; the task is created unassigned (PENDING) if nobody qualifies. No migration.

## [2.4.0] - 2026-09-30

Bug fix `session-revocation`: logging out or disabling a user did not stop
their access tokens.

### Added
- `utils/sessions.py`: `check_session` / `is_session_revoked` (indexed
  `auth_refresh_token.family_id` lookup, 30 s per-process cache; a revoked
  verdict stays cached until cleared) and `revoke_user_sessions()` (revokes every
  refresh family of a user or a whole company).
- Access tokens issued with a refresh pair carry `sid` = the refresh `family_id`.

### Changed
- `get_current_user` / `require_permission` reject a token whose family has a
  revoked row with 401 `SESSION_REVOKED`. Legacy tokens without `sid` are
  accepted until they expire. No migration (`ix_auth_refresh_token_family_id`
  already exists).

## [2.3.1] - 2026-09-30

Bug fix `refresh-token-reuse`: a rotated refresh token stayed valid until expiry.

### Added
- Alembic `rt1_auth_refresh_token` (additive): `auth_refresh_token` table, model `RefreshToken`.
- Refresh JWTs carry a `jti` claim; `create_refresh_token(..., jti=None)`.

## [2.3.0] - 2026-09-29

Mobile integration (feature `mobile-integration`): uplink-mobile cobros and
tecnicos on the real system. Built on the fixed-task-status and
dispatch-routes cycles, with `origin/develop` (lp1_link_ports) merged in.

### Added
- Alembic `mi1_mobile_enum_labels` (merge of `dr1_task_route_sequence` + `lp1_link_ports`): `TaskJobKind.RELOCATION`, `CashSessionStatus.DEPOSITED`, `EquipmentEventType.CONSUMED` / `.RELEASED`.
- Alembic `mi2_mobile_field_ops` (**new head**, additive): `Task.started_at`/`completed_at`/`step_progress`; `TaskMaterial`; `InventoryItem` + `Warehouse` coordinates; `UserNotification`; `CashSession` opening/deposit/reopen columns; `CashMovement`; `Payment.allocation_id`/`cash_session_id`; `UploadedFile.idempotency_key`; `Company.mobile_settings`; `ix_order_open_receivables`. COLLECTOR gains `mobile.collector`, `tasks.create`, `service_plans.read`, `inventory_items.read`.
- Schemas: `idempotency_key` on `PaymentCreate`/`FullPaymentCreate`; `allocation_id`/`cash_session_id` on `PaymentOut`; coordinates on inventory item/warehouse schemas; `BankAccount` + `MobileSettings` on `CompanyUpdate`/`CompanyOut`; `LoginRequest.client_type`.
- JWT `type` claim (`access`/`refresh`), refresh `cl` claim, `is_refresh_payload()`, `MOBILE_ACCESS_TOKEN_EXPIRE`, `create_access_token(expires_minutes=)`, `create_refresh_token(client_type=)`.

### Changed
- `get_current_user` / `require_permission` reject refresh tokens (401 `Invalid token type`); `require_permission` returns 403 for an inactive user.
- `decode_token` and `require_permission` no longer log tokens or payloads.

## [2.2.0] - 2026-09-28

Dispatch routes (feature `dispatch-routes`).

### Added
- `Task.route_sequence` (INTEGER, nullable): the stop's order in its technician's route for `scheduled_date`, written by backend-erp's `POST /dispatch/routes` and read by the technician app. NULL means not routed. It is not `position`, which the move and reorder endpoints renumber.
- `TaskOut.route_sequence` (read-only, not on `TaskUpdate`).
- Alembic revision `dr1_task_route_sequence` (parent `ts1_task_status`, **new head**), additive and reversible. No index: `ix_task_company_scheduled_date` covers the reads.
- `tests/test_task_route_sequence.py`.

## [2.1.0] - 2026-09-28

Fixed task status (feature `fixed-task-status`). Every tenant's tasks use the
same four statuses instead of tenant-defined board columns.

### Added
- `Task.status` (VARCHAR(20), NOT NULL, default `PENDING`), CHECK `ck_task_status` over `TASK_STATUSES = ("PENDING", "ASSIGNED", "IN_PROGRESS", "DONE")`, index `ix_task_company_status`.
- `utils/task_status.py`: `derive_status()` (PENDING and ASSIGNED follow the technician assignment, IN_PROGRESS and DONE are only set explicitly) and `STATUS_FROM_STATE_KIND` (CANCELLED maps to DONE).
- `schemas/task.py`: `TaskStatus` Literal, and `status` on `TaskCreate`, `TaskUpdate` and `TaskOut`.
- Alembic revision `ts1_task_status` (parent `tr1_transport_axis`, **new head**). It backfills `status` from each task's `task_state.kind` (ASSIGNED without a technician becomes PENDING, CANCELLED becomes DONE), makes `task_state_id` nullable and rewrites installed workflows that reference task_state UUIDs (task triggers on `task_state_id` and `task_state_id` in step configs) to `status`. `downgrade()` restores `task_state_id`, creating default columns for a company that has none, and maps workflows back.
- `tests/test_task_status.py`.

### Changed
- `Task.task_state_id` is nullable. The `task_state` table, the FK and the `task_states.*` permissions stay until every consumer reads `status`.
- `TaskMove` and `TaskBulkReorder` take `status` instead of `task_state_id`. **Breaking** for backend-erp, which moves to `status` in the same re-pin.
- Workflow engine CREATE_TASK: `status` is optional and follows the assignment. A legacy `task_state_id` is still accepted and mapped through its kind, and an unresolved `{{param:...}}` is ignored. Position is computed within the status. The step output carries `status`.
- Seed templates `new-installation` (no board-column parameter) and `installation-provisioning` (fires on `status` changed to `DONE`, no parameter), gated on the `task.status` column.

## [2.0.0] - 2026-09-27

Transport and Capa 3 (canon C9/C17). Four revisions on `iv1_insights_v2`.

### Added
- Alembic `vpn1_vpn_socks5`: `vpn` transport mode (WireGuard hub + SOCKS5 hop,
  dials `mgmt_host` directly) with its `vpn_socks5` endpoint; renamed from the
  lab-validated `tun1_tunnel_socks5` and re-parented onto the real head.
- Alembic `ac1_acs_tenant_auth` (Capa 3): per-tenant CWMP Inform auth gate
  `acs_auth_required` (default OFF = ALLOW, CHECK-limited to the ACS row), the
  ADMIN-only `device_credentials.reveal` permission and the partial UNIQUE
  `uq_acs_registration_serial_no_oui` (serial WHERE `oui IS NULL`).

### Changed
- Alembic `na1_kind_outbound`: `network_access.kind` `olt` renamed `outbound`
  (the tenant's default outbound path for any device); CHECK narrowed to
  `('acs','outbound')`.
- **BREAKING** — Alembic `tr1_transport_axis`: the `network_access` table and
  `NetworkAccess` model are deleted and folded into `ProvisioningSettings`
  (`dial_target` `device|gateway`, `proxy_kind` `none|socks5`, `proxy_address`,
  `gateway_host`, read-only `acs_base_url`, `acs_auth_required`,
  `cwmp_credential_id` / `cwmp_pending_credential_id`, five CHECKs).
  `DIAL_TARGETS` / `PROXY_KINDS` replace `NETWORK_ACCESS_KINDS` /
  `NETWORK_ACCESS_MODES` / `NAT_MODES`; `DeviceCredential.network_access_id` is
  gone. `utils/transport.py`: `resolve_endpoint(db, item, company_id,
  default_port, settings=None)` and `company_provisioning_settings()`.
  `downgrade()` runs but is not a true inverse (`mgmt_subnets` unrecoverable).

## [1.33.0] - 2026-09-18

Insights v2 persistence (feature `insights-v2`, spec
`uplink-workspace/docs/superpowers/specs/2026-09-18-insights-v2-design.md` §5).

### Added
- `InsightChartType.LINE`.
- `InsightDashboard.default_time_range` (JSON, nullable): the dashboard's default TimeRange, `{"preset": ...}` or `{"from", "to"}`.
- `InsightChart.viz` (JSON, nullable): presentation settings `{"width": 1|2|3, "stacked": bool}`.
- Alembic revision `iv1_insights_v2` (parent `dc1_category_trim`, **new head**). It is hand-written: `ALTER TYPE insightcharttype ADD VALUE IF NOT EXISTS 'LINE'` inside `autocommit_block()`, the two `ADD COLUMN IF NOT EXISTS ... JSON`, and post-upgrade assertions. `downgrade()` drops the two columns and keeps the enum label (PG cannot drop labels). It refuses while any chart still uses `LINE`.
- `tests/test_insights_v2.py` (revision guardrails) and `tests/test_insight_schemas_v2.py` (schema pins).

### Changed
- `schemas/insight.py`: chart `spec` is now an opaque `Dict[str, Any]`. `viz` (`InsightChart*`) and `default_time_range` (`InsightDashboard*`) are opaque optional dicts. backend-erp owns query-spec v2 and validates all three on write.
- `ordering` moves from `InsightChartBase` into `InsightChartCreate` (`Optional[int] = None`, meaning the backend assigns it), `InsightChartUpdate` and `InsightChartOut` (`int`, required).

### Removed
- `InsightChartSpec` (the v1 `{entity, measure, dimension, filters}` shape). **Breaking** for any consumer that imports it: backend-erp replaces its v1 insights code in the same re-pin.

## [1.17.0] - 2026-07-19

### Removed
- **Client install fields (feature `client-install-field`, doc 31)**: `Client.installation_status` / `Client.installation_date` columns and the `InstallationStatus` enum are gone — a single stored per-client install state is ambiguous under multi-service and was a stale display cache; the truth is `client_service.install_state` (nc2a) + adoption attestation (ba1).
  - `ClientBase`/`ClientUpdate` (and thus `ClientCreate`/`ClientOut`) drop both fields.
  - `workflow_fields.py` client registry drops both entries.
  - `isp_seed.py` `new-installation` template v3: step s3 ("Mark client install scheduled") and edge s2→s3 removed — s2 (dispatch task) is terminal.

### Added
- `ClientOut.services_total` / `ClientOut.services_installed` (both `int`, default `0`) — read-only services-summary rollup COMPUTED by backend-erp's clients list/detail endpoints from `client_service` rows (`install_state='INSTALLED'` for the second count); never stored, never on Create/Update.
- Alembic revision `cf1_drop_client_install_fields` (parent `ba1_attested_adoption`, **new head**): data cleanup BEFORE the DDL — deletes installed `UPDATE_FIELD` workflow steps writing the dropped fields (edges rerouted predecessors→successors with dedupe; step executions keep their `step_name` snapshot via the c2e SET NULL FK) and clients insight charts using the `installation_status` dimension/filter — then drops both columns and the `installationstatus` PG enum type. Downgrade recreates structure only; data is not restorable.
- `tests/test_client_install_field_drop.py` guardrails (incl. single-head file scan).

## [1.16.0] - 2026-07-19

### Added
- **Attested Adoption (brownfield onboarding, doc 30)**:
  - `ClientService.adopted_at` / `adopted_by_user_id` (FK → `user`, ON DELETE SET NULL) / `adoption_note` columns, plus the `adopted_by` relationship and partial index `ix_client_service_adopted` (`company_id` WHERE `adopted_at IS NOT NULL`).
  - Read-only `ClientServiceOut` fields `adopted_at` / `adopted_by_user_id` / `adoption_note`, plus backend-computed `activation_evidence` (`'provisioned'` | `'attested'` | `None`; constants `ACTIVATION_EVIDENCE_*` in `models/isp.py` — not a DB column).
  - New schemas `ClientServiceAdoptIn` (note required non-empty, optional historical `installed_at`), `ClientServiceAdoptBulkItem`, `ClientServiceAdoptBulkIn` (1–500 items), `ClientServiceAdoptBulkRowResult`, `ClientServiceAdoptBulkOut`.
  - Permission `client_services.adopt` — ADMIN-only: excluded from the MANAGER auto-grants via `isp_seed.ADMIN_ONLY_PERMISSIONS` and `rbac_seed.MANAGER_EXCLUDED_PERMISSIONS` (subset-pinned by tests), granted to no ISP base role, no rbac_seed step-4 grant-copy source.
  - Alembic revision `ba1_attested_adoption` (parent `t2_grandfather_email_verified`): additive columns + FK + partial index + idempotent permission insert with global-ADMIN-only grant; total downgrade.
  - `tests/test_attested_adoption.py` guardrails.

### Notes
- `install_state` CHECK constraint and the `INSTALL_STATES` set are unchanged — adoption adds no state; it substitutes for job evidence only inside backend-erp's `_activation_ok` (a real SUCCEEDED job is checked first).

## [1.11.1] - 2026-07-07

### Added
- **ISP Insights (Cycle 4)** — tenant-defined analytics dashboards in `database_utils/models/isp.py`:
  - `InsightDashboard` (`insight_dashboard`): company-scoped, `UniqueConstraint(company_id, name)`; `Company` gains an `insight_dashboards` relationship.
  - `InsightChart` (`insight_chart`): scoped through its parent dashboard (no `company_id`); `chart_type` enum `InsightChartType` (`NUMBER`/`BAR`/`PIE`); `spec` JSON = `{entity, measure, dimension?, filters?}` (filters is a list of `{column, op, value}` clauses).
  - New Pydantic module `database_utils/schemas/insight.py`.
  - Alembic revision `c4a_insights_dashboards` (additive; creates both tables).

### Removed
- `Client.installation_address` column (Alembic revision `c4b_drop_installation_address`) — never populated separately from the billing `address`; clients now use their single `address`.

### Migrations
- New linear chain on the existing head: `c3b_device_categories` → `c4a_insights_dashboards` → `c4b_drop_installation_address`. New head: **`c4b_drop_installation_address`**.

## [0.7.0] - 2026-01-12

### Added
- **Comprehensive Audit Logging System**
  - New audit logging utilities in `database_utils/utils/audit_utils.py`
    - `log_create_operation()` - Log resource creation with full details
    - `log_update_operation()` - Log updates with before/after states
    - `log_delete_operation()` - Log deletions with preserved resource data
    - `log_custom_operation()` - Log custom actions not fitting CRUD pattern
  - New audit context dependencies in `database_utils/dependencies/audit.py`
    - `AuditContext` class for holding audit information
    - `get_client_ip()` function with proxy support (X-Forwarded-For, X-Real-IP)
    - `get_audit_context()` dependency for authenticated endpoints
    - `get_audit_context_optional()` dependency for optional authentication
  - Comprehensive documentation in `AUDIT_LOGGING.md` with integration guide and examples

### Changed
- Updated `audit_utils.py` from async to sync operations to match codebase architecture
- Enhanced `dependencies/__init__.py` to export new audit context dependencies
- Updated package description to highlight audit logging capabilities

### Fixed
- Improved JSON serialization in audit utilities to handle Pydantic models, datetime objects, and SQLAlchemy models

## [0.6.1] - 2025-XX-XX

### Previous release
- (Previous changes not documented here)

---

## Migration Guide to 0.7.0

### For Existing Projects

1. **Update the dependency** in your `requirements.txt`:
   ```
   git+https://github.com/pel19072/models-utils.git@main
   ```

2. **Import the new utilities** where needed:
   ```python
   from database_utils.dependencies.audit import get_client_ip
   from database_utils.utils.audit_utils import (
       log_create_operation,
       log_update_operation,
       log_delete_operation
   )
   ```

3. **Add audit logging to your endpoints**:
   - Add `request: Request` parameter to capture HTTP context
   - Capture IP address: `ip_address = get_client_ip(request)`
   - Add appropriate logging calls after CRUD operations

4. **No database migrations required** - The `audit_log` table already exists in the schema.

### Breaking Changes

None. This release is fully backward compatible.

### New Features Available

- Track all CRUD operations across your application
- Capture user context automatically from JWT tokens
- Record IP addresses with proxy support
- Store before/after states for updates
- Preserve deleted resource data for compliance

See `AUDIT_LOGGING.md` for detailed implementation guide and examples.
