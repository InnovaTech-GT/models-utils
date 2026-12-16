# Playbook language and job lifecycle (provisioning worker split, R1 6.9.0, R2 6.10.0)

## Description

Seven modules under `database_utils/utils/` hold the code that both the API
(backend-erp) and the provisioning worker need. They were moved here from
backend-erp in release R1 of the provisioning worker split. R1 only moves code.
Nothing changes behaviour and there is no schema change. (R2, 6.10.0, then
changed `finish_job` / `stamp_connectivity` and added the outbox: see
[R2](#r2-6100-the-outbox).) Each module was copied
verbatim, and only its imports changed. The exceptions are listed under
[What changed in the move](#what-changed-in-the-move).

## Goal

The worker is moving to its own repo (`InnovaTech-GT/provisioning-worker`,
ADR-011). Neither side may import the other, so everything they share has to
live in models-utils:

- **The playbook language.** The UI needs dry runs, template lint and
  `resolve_variables` synchronously, and preview and execution must come from
  one implementation. The worker's executor imports these same functions.
- **The job state machine.** A parked step's «Abortar» runs synchronously in
  the API, and the worker settles jobs. Both use one `finish_job`.
- **Connectivity-job construction and read-side NBI helpers.** The API's
  "test connection" and ACS administration use them, and so do the worker's
  sweep and tr069 driver.

Design and plan: workspace `docs/superpowers/specs/2026-10-15-provisioning-worker-split-design.md`
§4 and `docs/superpowers/plans/2026-10-15-provisioning-worker-split.md` P1.1.

## Modules

| Module | Moved from (backend-erp) | Public surface |
|---|---|---|
| `playbook_template.py` | `provisioning/renderer.py` (all of it) | `TOKEN_SHAPE`, `TemplateError`, `Expr`, `FILTERS`, `parse_body`, `find_variables`, `find_template_errors`, `render_string`, `render_value`, `resolve_variables` (`dry_run=` since 6.25.2), `input_problem` (6.25.2), `mask_secrets`; re-exports `input_key`, `INPUT_NAMESPACE`, `is_secret_name`, `_SECRET_HINTS` |
| `playbook_render.py` | the render half of `provisioning/executor.py`, plus all of `provisioning/redaction.py` and `provisioning/guided.py` | render: `_render_step`, `_leftover_tokens`, `_render_text`, `_render_regex` (RE2, imported lazily), `_threshold`, `_prepare_checks`, `RenderError` (alias `_RenderError`), `_render_target_item`; captures: `_gate_capture`, `merge_captures` (alias `_merge_captures`), `_placeholders`; manual: `is_secret_field`, `_render_manual`; redaction: `redact_secrets`; guided: `GUIDED`, `should_pause`, `render_preview`, `is_pause_entry`, `without_pause`; preview: `_shows_probe`, `dry_run_playbook`, `_NOT_SIMULATED`, `_NOT_SHIPPED_DRIVERS` |
| `provisioning_codes.py` | `Codes`, `NON_RETRYABLE_CODES` from `provisioning/errors.py` | the failure-code vocabulary. Stages, `RETRYABLE`, `is_transient` and `classify_connect_error` stay with the worker |
| `playbook_drivers.py` | `services/playbook_drivers.py`, without `reject_driver_mismatch` and fastapi | `DRIVER_NOT_ALLOWED_FOR_TARGET`, `EDITOR_DRIVERS`, `ALLOWED_BY_TIER`, `allowed_drivers`, `ping_probe`, `driver_options`, `mismatches` |
| `genieacs_nbi.py` | the helpers in `provisioning/drivers/genieacs.py` | `tenant_tag`, `nbi_base_url`, `_nbi_auth`, `nbi_client` (imports httpx lazily), `find_device_id`, `GENIEACS_NBI_TIMEOUT_SECONDS` |
| `connectivity.py` | `provisioning/worker.py` (connectivity section) | `DEFAULT_PROBE_COMMAND`, `_connectivity_definition`, `_get_or_create_connectivity_playbook`, `enqueue_connectivity_check` |
| `provisioning_jobs.py` | `provisioning/worker.py` | `finish_job` (was `_finish`), `write_device_action_log`, `stamp_connectivity`, `fail_parked` (`FollowOn` removed in 6.10.0) |

Additions to existing modules:

| Module | Added | From |
|---|---|---|
| `transport.py` | `company_dials_gateway(db, company_id)` | `provisioning/worker.py` |
| `provisioning_gates.py` | `claim_time_gate_blocked(db, company_id, device_type)` | `utils/provisioning_guards.py` |
| `provisioning_runs.py` | `run_captures(db, job)` (was the worker's `_run_captures`), `parked_step(run, job)` | `provisioning/worker.py`, `services/manual_steps.py` |

## What changed in the move

These are the only differences from the backend-erp source. The verbatim
check is an AST comparison that ignores docstrings:

- **`enqueue_connectivity_check`** no longer calls the backend's
  `enforce_provisioning_gates`, which raised `HTTPException(409)`. It runs
  `failure = gate_failure(...)`, and on a failure it raises the **existing**
  `ProvisioningGateError([failure])`. `errors[0]` is byte-identical to the old
  409 body. The backend maps it back with
  `except ProvisioningGateError as e: raise HTTPException(409, detail=e.errors[0])`,
  and the worker's sweep catches it instead of `HTTPException`.
- **`finish_job(db, job, status, error, *, probed)`** (R2, 6.10.0): its last
  follow-on emits a `JOB_FINISHED` `provisioning_event` with payload
  `{status, error, probed, playbook_name, client_service_id}`. The
  install_state recompute and the INSTALLED promotion are business logic and
  run in backend-erp's event consumer. The event comes after `advance_run`,
  so a final child's `RUN_CLOSED` (emitted by `close_run`) has the smaller id
  and the backend sees the run closed before it recomputes.
- **`stamp_connectivity(db, job)`** stamps `mgmt_last_check_at` /
  `mgmt_last_check_ok` only. It never changes `inventory_item.status`.
- **`fail_parked`** fails the PENDING entry and calls `finish_job`. It
  imports `parked_step` from `provisioning_runs` instead of backend
  `services.manual_steps`.
- **`re2` and `httpx` are imported inside the function** that needs them
  (`_render_regex`, `nbi_client`). models-utils installs neither at runtime,
  so a consumer that never renders a regex or dials the NBI, such as auth-erp,
  needs neither. Both rendering consumers already pin them.
  `requirements-dev.txt` adds `google-re2` for the tests.
- `RenderError` and `merge_captures` were made public. The old names
  `_RenderError` and `_merge_captures` stay as aliases.

`finish_job` keeps the order of the old `_finish`:

1. The job's columns are written and flushed.
2. If `probed`, `device_action_log` runs, then `connectivity_stamp`.
3. `advance_run` runs.
4. Then the `JOB_FINISHED` event is emitted.

Each follow-on runs in its own SAVEPOINT, so a failing one is logged and rolled
back alone and the outcome is kept. The caller commits.

## R2 (6.10.0): the outbox

`utils/provisioning_events.py` holds `emit_event(db, kind, *, job=None,
run=None, company_id=None, payload=None)` and the kinds `RUN_CLOSED`,
`MANUAL_WAITING`, `JOB_FINISHED`, `JOB_UPDATED`, `INSTALL_STATE_STALE`.
`emit_event` derives `company_id` / `run_id` / `job_id` from the job or run,
adds the `provisioning_event` row and flushes; it never commits, so the event
commits or rolls back with the state change. `close_run` emits `RUN_CLOSED`
(payload `{status, error_code}`) for a non-dry run; `RUN_CLOSED_LISTENERS`
is gone. backend-erp drains the table in `id` order behind one advisory lock
and runs the handlers.

## 6.13.0: the `connection_request` driver

`connection_request` is a playbook driver for a step that summons a CPE: the
worker sends it a CWMP connection request from inside the tenant's network
(the ACS on Railway cannot reach CPEs on a private LAN). The CPE then opens a
session with the ACS at once, and GenieACS runs every task queued for it.

- `PLAYBOOK_DRIVERS`, `NETWORK_DRIVERS` and `NO_UNDO_DRIVERS` include it (a
  summon changes nothing to undo, so it is resend-safe and needs no rollback).
- `REQUEST_DRIVERS` (`http`, `tr069`, `connection_request`) are the drivers
  whose payload is a `request` dict. `playbook_render` renders those value by
  value, and the step validator requires `request` for `http` and
  `connection_request`.
- `ALLOWED_BY_TIER["EDGE"]` allows it. It is not in `EDITOR_DRIVERS`: playbooks
  normally use the tr069 request flag `summon` instead, which runs the same
  summon inside the tr069 step (provisioning-worker `drivers/connection_request.py`).

The request shape is defined by the worker driver, not validated here.

## 6.25.2: playbook inputs

A playbook's `variables` are the inputs a caller supplies (`{{input.<key>}}`),
for example the customer's new Wi-Fi password from the bot.

**Declaring an input.** `PlaybookVariable` is `{key, label, type, required,
default, min_length, max_length}`. `min_length` / `max_length` are optional,
TEXT only, `1 <= min_length <= max_length <= 64` (64 is backend's SAFE_TEXT
cap). A WPA2 passphrase is declared with `min_length: 8, max_length: 63`.
Because they are modelled, both survive the playbook POST/PATCH `model_dump`.

**Judging a value.** `input_problem(var, value)` (pure, in
`playbook_template`) returns `MISSING_INPUT` when the value is `None`, `""`
or its dry-run stand-in and the variable is required with no default;
`INVALID_INPUT` when the text is shorter than `min_length` or longer than
`max_length`; otherwise `None`. backend-erp's `clean_input` calls the same
function, so the bot and run creation agree.

**Live runs are refused at run creation.** `_plan_checks` runs
`input_problem` over every declared variable on the plan's snapshotted
definitions, judged on the run's shared frame (`extra_variables` included,
bare or `input.`-namespaced keys). On a problem it raises
`ResolutionError(code, ..., errors=[{code, key, playbook_id, detail}])`, one
entry per key, `code` = the first entry's. This happens before the ACS
registration ensure, so nothing is written. `create_run` passes its shared
frame; `preflight_run(..., provided=)` takes the caller's inputs (a live
preflight without them refuses a plan that declares a required input).
Callers map it to 422 like any resolution failure. A standalone job (no run)
still fails in the worker (and backend `POST /jobs` refuses it), because a
live `resolve_variables` applies `input_problem` to every provided value: an
empty required input is reported by its key, a value outside
`min_length`/`max_length` as `"<key>: INVALID_INPUT"`.

**Dry runs get stand-ins.** `resolve_variables(definition, provided,
dry_run=True)` fills a missing required TEXT input (type unset counts as
TEXT) with `«input.<key>»`, which has no braces, so the leftover-token guard
passes. NUMBER and BOOLEAN inputs stay missing, so they need a `default` to be
simulated. `dry_run_playbook` and the worker's executor pass `dry_run`; a dry
run never refuses on inputs. In a live call a provided value equal to its
stand-in counts as missing, so a stand-in can never reach a device.

**Masking is name-based.** A variable's value is masked (`***`) in
`ProvisioningJobOut.variables`, in `log.variables` and redacted from rendered
steps only when its key contains `password`, `secret`, `token`, `key` or
`credential` (`is_secret_name`). A customer secret must be named that way
(`wifi_password`, not `wifi_clave`). There is no declared `sensitive` flag.

## 6.26.0: telnet on EDGE devices and best-effort steps (doc 67)

ONU CATV on/off over telnet. The whole feature is **inert unless the tenant
sets `provisioning_settings.edge_mgmt_cidr`**: without it every driver option,
bind/edit validation and run is unchanged.

**Driver matrix** (`utils/playbook_drivers.py`, `utils/edge_telnet.py`):
- `ALLOWED_BY_TIER["EDGE"]` gains `telnet`, so the worker's runtime guard
  (`allowed_drivers`) accepts it.
- `driver_options(..., edge_telnet_ok=False)` and `mismatches(..., edge_telnet_ok=False)`
  only treat EDGE telnet as allowed when the caller passes `edge_telnet_ok`
  (`edge_telnet_ready`: device type `cli_platform` + `identity_command` +
  `identity_regex`, a TELNET credential bound at item/device-type level, the
  tenant's `edge_mgmt_cidr`, `dial_target == "device"`). Otherwise the reason
  is `EDGE_TELNET_NOT_CONFIGURED`.
- Even when ready, an EDGE telnet step must be best effort
  (`EDGE_TELNET_REQUIRES_WARN`) and enable-free: no `session.enable`, no
  `config_mode` (`EDGE_TELNET_NO_ENABLE`). `edge_telnet_step_problem` is the
  shared check. Every `mismatches` entry has a `reason` (None for the plain
  tier mismatch).
- Helpers: `host_in_cidr` (the host must also be RFC 1918, whatever the CIDR,
  so a wide stored CIDR cannot reach loopback/link-local), `edge_mgmt_network_ok`
  (`EDGE_MGMT_SPACE` = 10/8, 172.16/12, 192.168/16), `oui_of`, `identity_matches` (MAC tail = GPON
  serial tail; OUI = ACS device id prefix when known), `extract_identity`
  (re2), `EDGE_FRESH_SECONDS = 180`, `EDGE_TELNET_PORT = 23`.

**Best-effort steps** (`schemas/playbook.py`):
- `on_failure: "warn"` (configuration / verification, never `manual`): a
  failure after its retries is `WARNED`, not FAILED. No rollback; the job and
  the run continue and end SUCCEEDED with a run warning
  (`provisioning_run.warnings`). A warn step may poll with `wait_until` in
  configuration. A rollback step may not `undoes` a warn step: best-effort
  steps are never undone. `playbook_warnings`' `ROLLBACK_EMPTY` ignores them.
- `expect_disconnect: true` (ssh/telnet, configuration / verification): the
  last line (e.g. `reboot`) may close the session; that counts as success.
- `normalize_definition` keeps the string `on_failure: "warn"` on a legacy
  `steps` shape; any other truthy `on_failure` is still a legacy compensation.

New codes: `CPE_NOT_IN_ACS`, `EDGE_HOST_STALE` (retryable), `EDGE_HOST_OUT_OF_RANGE`,
`WRONG_DEVICE`, `EDGE_TELNET_NOT_CONFIGURED`, `EDGE_TELNET_REQUIRES_WARN`,
`EDGE_TELNET_NO_ENABLE`, and the run-warning code `WARN_STEP_NOT_UNDONE`.

## 6.39.0: security audit hardening (#22, #95, #96)

- **No control characters in substituted values (#22).** `render_string`
  leaves a token unrendered and adds the problem
  `"{{ <token> }} — CONTROL_CHARACTER: value contains a line break or control character"`
  when the value it would substitute (after filters and `default`) contains any
  of `\x00-\x08`, `\x0a-\x1f` or `\x7f` (`CONTROL_CHARS`). Tab is allowed, and
  newlines written in the template itself (multi-line command blocks) are
  untouched. Every caller already treats non-empty `problems` as fatal, so the
  job fails before dispatch. This covers every namespace at once (`cpe.*`,
  `client.*`, `input.*`, ...) and HTTP payloads too (founder D3: one rule).
- **System playbook names are reserved (#95).** `provisioning_gates.is_reserved_playbook_name(name)`
  (trimmed, case-insensitive match on `SYSTEM_PLAYBOOK_NAMES`); `PlaybookCreate`
  and `PlaybookUpdate` (on rename) raise `RESERVED_PLAYBOOK_NAME: ...`.
  `PlaybookOut` still reads the code-created system rows.
- **Secret names (#96, founder D6).** `playbook_expr.is_secret_name` hints are now
  `password`, `secret`, `token`, `key`, `credential`, `passw`, `passphrase`,
  `pwd`, `psk`, `wpa` (substrings), plus `pass` as a whole word (`wifi_pass`,
  never `is_passive`); `pin` stays out (ping, mapping). An author can mark any
  variable explicitly: `PlaybookVariable.secret: bool = False`.
  `playbook_template.declared_secret_names(definition) -> frozenset` returns
  `input.<key>` for every `secret: true` variable, and
  `mask_secrets(variables, extra_secret_names=frozenset())` masks both. The
  worker executor and backend-erp `run_redaction.py` must pass
  `declared_secret_names(playbook.definition)`; until they do, only the
  widened heuristic applies. No existing test template applies a filter to a
  newly secret-named variable.
  `PlaybookDefinition` refuses a filter on a `secret: true` variable with
  `SECRET_FILTER: ...` (the same rule `parse_body` applies to secret-NAMED ones;
  `computed` cannot read `input.*` at all). Stored rows: `PlaybookOut`
  re-validates its definition inside `playbook_expr.legacy_secret_names()`,
  which judges keys by the pre-6.39 hints, so a playbook saved with a capture
  or computed key such as `wpa_mode` / `pass_count` still lists and reads; the
  next save must rename it. Rendering and masking always use the wide list, so
  a stored `{{ input.wpa_mode | upper }}` fails at render (fail closed) — count
  those on a prod dump before release.

## 6.40.0: the `onu_web` driver, custom-purpose skips, `mac_add` (doc 77)

**Driver.** `onu_web` drives a Realtek ONU's web UI from the worker (the
fixed-IP -> PPPoE migration). It is in `PLAYBOOK_DRIVERS`, `NETWORK_DRIVERS`,
`REQUEST_DRIVERS` (its `request` is rendered value by value), `EDITOR_DRIVERS`
and `ALLOWED_BY_TIER["EDGE"]` only. It is **not** in `NO_UNDO_DRIVERS`: a
migrate needs a rollback step (`restore_backup`, `undoes: migrate`). The step
validator requires `request.action` in `ONU_WEB_ACTIONS` (`status`, `migrate`,
`restore_backup`, `backup`, `enable_acs`, `wan_pppoe_v3`), a non-empty `request.hosts` list whose every element is a
non-blank string, and a non-blank `request.expect_serial` for `migrate`,
`restore_backup` and for a `status` whose `reboot_if_wifi_empty` is truthy
(a write, or a status that may reboot, must be pinned to the ONU); the rest of the request
shape belongs to the worker driver. Every host must be a literal IPv4
address in `provisioning_settings.cpe_web_cidrs` (IPv4-only;
`utils/cpe_web.host_in_any_cidr` refuses every IPv6 host, IPv4-mapped included).

New codes, all deterministic (never retried): `FIRMWARE_UNSUPPORTED`,
`RESTORE_REJECTED`, `BACKUP_NOT_FOUND`, `TARGET_NOT_ALLOWED`, `NOT_ELIGIBLE`.

**Custom purposes skip unbound devices** (`resolve_provisioning`, D7). For a
purpose outside `CANONICAL_PLAYBOOK_PURPOSES` (e.g. `PPPOE_PREP`), a device with
no binding is skipped and `PLAYBOOK_NOT_BOUND` is never fatal. A path with no
bound device at all is refused: `RESOLUTION_FAILED` with `errors[0].code =
NO_PLAYBOOKS_BOUND`, followed by the `PLAYBOOK_NOT_BOUND` entries. Canonical
purposes are unchanged (ACTIVATION always fatal, the others by the
device-variable rule; a device-free canonical plan may still be empty).

**`mac_add:N`** (`playbook_template.FILTERS`, D12): MAC + N, N in -255..255.
The input may use any separator but must hold exactly 12 hex digits; the
output is bare upper-case hex, the `mac:bare` shape, so chain
`{{cpe.mac | mac_add:1 | mac:colon}}` for a separated form. Leaving the 48-bit
range (`FF:FF:FF:FF:FF:FF | mac_add:1`) is a `TemplateError`, never a wrap.
The shared fixture `tests/fixtures/playbook_filters.json` carries the cases;
its hash changed, so frontend-erp's copy and SHA must follow.

**GenieACS.** `genieacs_nbi.find_device_id` queries the stripped serial plus its
upper- and lower-case forms (D11), so an inventory serial in either case finds
an ONU that informs the other. A mixed-case inform against a differently-cased
inventory serial still misses.

## Tests

| File | Covers |
|---|---|
| `tests/test_template_filters.py` | The renderer half of backend's test: filters, security, static/runtime errors, the guard, the hash-locked shared fixture `tests/fixtures/playbook_filters.json` (byte-identical to backend-erp's and frontend-erp's copies) |
| `tests/test_namespaced_variables.py` | The doc-33 grammar, `input.*`, the leftover-token guard; 6.25.2: dry-run stand-ins, the live stand-in and `input_problem` backstop, `dry_run_playbook` on the CGG WIFI_PASSWORD definition, the `input_problem` table |
| `tests/test_provisioning_run_v2.py` (inputs) | 6.25.2: a live `create_run` missing / with an invalid input raises `MISSING_INPUT` / `INVALID_INPUT` with no run or job rows; a valid input lands in `frames.shared`; a dry run needs none; `preflight_run(provided=)` |
| `tests/test_playbook_schema_v2.py` (inputs) | 6.25.2: `min_length`/`max_length` refusals, the WIFI_PASSWORD variable keeps both through `model_dump`, `ProvisioningJobOut.variables` masked |
| `tests/test_redaction.py` | `redact_secrets`. The executor-integration and `secret_safe_audit` cases stay in backend-erp |
| `tests/test_playbook_drivers.py` | The tier matrix, `ping_probe`, `driver_options`, `mismatches` (incl. the EDGE telnet gate). The 422 wrapper cases stay in backend-erp |
| `tests/test_ow1_onu_web.py` | 6.40.0: the ow1 chain and CHECK copies, the new columns/table/FKs/index, `priority` and `cpe_web_cidrs` schemas, the CPE_WEB binding rule, `host_in_any_cidr` |
| `tests/pg/test_ow1_pg.py` | 6.40.0 on Postgres: CPE_WEB accepted, `priority` backfills 0, downgrade refuses while a CPE_WEB row exists then round-trips, `onu_config_backup` FKs (run/job/credential SET NULL, item CASCADE) |
| `tests/test_genieacs_nbi.py` | `find_device_id`: tenant tag, stripped/upper/lower serial forms |
| `tests/test_edge_telnet.py` | `host_in_cidr`, `oui_of`, `identity_matches`, `extract_identity`, `edge_telnet_ready`, `edge_telnet_step_problem` |
| `tests/test_connectivity.py` | A gate failure raises `ProvisioningGateError` with `errors[0]` equal to the old 409 body and creates no job; device-dial vs gateway-dial playbook selection; get-or-create reuse |
| `tests/test_finish_job.py` | Follow-on order (… `advance_run`, then the event); a failing follow-on is rolled back alone (the outcome and the later follow-ons survive); `stamp_connectivity` never touches `status` |
| `tests/test_provisioning_events.py` | `emit_event` id derivation, refusals, no commit; `close_run` emits once, a dry run emits nothing; `finish_job` emits `JOB_FINISHED` after the final child's `RUN_CLOSED` (id order) with the full payload; a connectivity job through `finish_job` leaves an IN_STOCK core IN_STOCK |
| `tests/pg/test_pw1_pg.py` | The migration on Postgres: bigserial ids, defaults, the partial index, the company FK, idempotent downgrade then upgrade |

## Connections to Other Components

- **backend-erp**: in P1.2 its old module paths (`provisioning/renderer.py`,
  `guided.py`, `redaction.py`, `services/playbook_drivers.py` and others)
  become re-export shims over these modules. Its routers import from here
  directly.
- **provisioning-worker** (from P4): the executor, the drivers and the worker
  loop import these modules. The worker must never import backend-erp.

## Retired `secrets[].visible` (6.44.1)

A `{{secret.<key>}}` output is always `sensitive`; the run stores only a ref and the API/MCP/bot
mask it. `visible` is still accepted on input (stored rows, MCP clients) but ignored: `normalize_definition`
strips it and forces `sensitive` (dropping the `customer` audience) on such outputs.
`mask_sensitive_outputs` also nulls legacy plaintext `cr_username` / `cr_password` / `wifi_password` entries.

## Stable secrets: `secrets[].stable` (6.45.0, PB-07)

`{"key": "pppoe_password", "length": 12, "stable": true}` makes the secret per SERVICE instead of per
run: `create_run` reuses the value the service already holds instead of generating one, so a retry, a CPE
swap or a PREP never pushes a different PPPoE password. Opt-in per playbook, no reveal, no rotation.

- Selection (`provisioning_runs._stable_values`), over the service's last 20 live runs: the newest run
  whose non-CPE CONFIGURATION child ran a step rendering `{{secret.<key>}}` (evidence `router`; the CPE is
  the `path` entry at position 0, never judged by `run_position`), else the newest run that holds the key
  (evidence `latest`). Only the chosen blob is decrypted.
- Sticky: a key recorded in `frames.secret_sources` stays stable even if a later path's playbook is not
  marked; `stable` is ORed across the path (never `SECRET_SPEC_CONFLICT`; length still conflicts).
- Fails closed (`ResolutionError`, also from `preflight_run`): `SERVICE_SECRET_UNREADABLE` (blob unreadable,
  or value outside `SECRET_ALPHABET` / 8..63) never falls back to generating; `SERVICE_SECRET_NOT_STORED`
  (no stored value and no non-CPE node of this run renders the key: an ONU-only run must not invent it).
- A first value is generated only when this run also pushes the key to a non-CPE node.
- `frames.secret_sources[key]` = `{source: reused|generated, stable, from_run_id, from_run_at, from_purpose,
  evidence}`, never a value. `stable` on a `wifi_*` key is refused (`SECRET_STABLE_WIFI`).

## T3 (6.47.0): PRECHECK, `read_only`, `only_if`, `run_order`, capture `code`, the stored CR pair

- **`read_only`** (preconditions only): the step only reads. `READ_ONLY_NOT_ALLOWED` for tr069, onu_web, manual,
  snmp and connection_request steps, `config_mode: true`, `undoes`, and an http step whose `request.method` is not an explicit GET/HEAD;
  `READ_ONLY_USES_SECRET` when any string reads `secret.`, `credential.`, `acs.`, a secret-named or a declared
  secret input. Unmarked preconditions get the info warning `PRECONDITION_NOT_READ_ONLY`. Put the checks that do
  not depend on what the run configures in `preconditions` and mark them: only those can run in a PRECHECK.
- **PRECHECK** (`ProvisioningRunMode.PRECHECK`, «Revisión en vivo»): a dry run whose `read_only` preconditions,
  `ping` steps and session probe run LIVE; every other step is skipped without rendering (the worker). The
  models side: `create_run(mode="PRECHECK")` plans only the PRECONDITIONS entries, enforces the kill switch and
  device-type opt-out but not `DRY_RUN_REQUIRED`, judges only the inputs read_only steps reference (a PRECHECK
  carries no inputs), stops at the first failure, never stamps `last_dry_run_version`, never resolves or mints
  anything in the ACS, and refuses `PRECHECK_EMPTY` when nothing would run. Key suffix `-precheck`. An entry is planned only if it has a
  step the worker executes (read_only, ping, the probe); a leading CLI precondition that is not read_only forces
  the probe. `old_cpe.*` resolves live: a CPE_SWAP PRECHECK without a recorded swap is `OLD_CPE_NOT_SET`.
- **Capture `code`** may not be an engine failure code (`COMMAND_TIMEOUT`, `DEVICE_BUSY`, `CAPTURE_NOT_FOUND`,
  `THRESHOLD_VIOLATED`, ... see `RESERVED_CAPTURE_CODES`).
- **`only_if {value, equals | not_equals}`**: a false condition SKIPS the step (never undone). `value` is exactly
  one `service_plan.* | service.* | client.* | cpe.* | old_cpe.* | old_plan.*` token (`default:` allowed); operands are static
  strings of at most 64 characters. Refused in rollback and on manual steps.
- **`run_order`** (`core_first` | `edge_first`, definition level): overrides the purpose's default device order;
  when the playbooks of one path disagree, `core_first` wins. Not warned about.
- **Capture `code`**: a capture may name its own failure code (`^[A-Z][A-Z0-9_]{2,40}$`); it replaces
  `CAPTURE_NOT_FOUND` / `THRESHOLD_VIOLATED` for that capture only. Not allowed with `all: true`.
- **Stored CR pair**: `{{acs.cr_username}}` / `{{acs.cr_password}}` are the CPE's stored, envelope-encrypted
  pair (`acs_bootstrap.cr_credentials`), minted once by the first live run that reads them and reused after.
  Dry runs and PRECHECK never mint. The worker's per-run random pair is only a fallback.


## `old_plan.*` (PLAN_CHANGE, doc 85)

`resolve_provisioning(..., target_plan=plan)` renders `service_plan.*` from the target plan and `old_plan.*` (id, name, download_mbps, upload_mbps, the plan's parameters) from the service's current plan. Without `target_plan`, `old_plan.*` is not emitted, so a playbook that reads it is refused with `UNRESOLVED_TOKEN`. Purpose `PLAN_CHANGE` is canonical, writes no status and is legal only from ACTIVE.
