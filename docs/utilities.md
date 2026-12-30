# Utilities

## Description

Shared utility modules in `database_utils/utils/` (30 modules) plus the
supporting `dependencies/` and `middleware/` packages. The two largest —
the workflow engine and provisioning resolution — have their own page:
[workflow-engine.md](workflow-engine.md).

## Goal

Eliminate duplication across auth-erp and backend-erp by centralizing common
patterns, and host all logic the workflow engine needs (backends import this
library, never the reverse).

## Utility Modules (in `database_utils/utils/`)

| Module | Purpose |
|------|---------|
| `workflow_events.py` (6.23.0) | Workflow v2 outbox: `emit_business_event(db, company_id, name, payload, *, flush=True)` adds a `workflow_event` row (ValueError on a name outside `EVENT_NAMES`; payload via `serialize_for_audit`; depth / source run from the `current_depth` / `current_run_id` ContextVars; never commits). Also called by `ClientService.status`'s validator with `flush=False` — see [workflow-models.md](workflow-models.md) |
| `workflow_engine.py` (58 KB) | **Legacy v1** (`engine_version == 1` only; removed by the C1 cleanup). Trigger matching + async DAG execution (`check_workflow_triggers`, `execute_workflow`, `execute_step`) — see [workflow-engine.md](workflow-engine.md) |
| `network_graph.py` | The **only** place the company plant tree is walked (Cycle 10, doc 35 §3) — see below |
| `provisioning_resolution.py` | Resolves a service's configuration path, its per-node playbooks and its variable frames (moved down from backend-erp in Cycle 3; **rewritten in Cycle 10** to traverse the graph instead of matching a topology chain) — see below |
| `provisioning_runs.py` | Opens and advances a multi-device `ProvisioningRun` (Cycle 10, doc 35 §5; **engine v2**, doc 42: phase-major plan, whole-run rollback, `close_run` emitting `RUN_CLOSED` (outbox, 6.10.0), revert, rollback retry, per-run secrets; **6.45.0 (PB-07): `stable` secrets are per SERVICE** — `_stable_values` picks the value from the service's own earlier runs' blobs (router-evidence run first, else newest; sticky via `frames.secret_sources`; fail closed with `SERVICE_SECRET_UNREADABLE` / `SERVICE_SECRET_NOT_STORED`, never regenerates over a stored value; one generation only when the run also renders the key on a non-CPE node), run by `create_run` (row-locks the service) and `preflight_run` (no lock)) — see below |
| `provisioning_gates.py` | The provisioning gates, enforced where every run is created (doc 43 §5.6) — see below |
| `acs_bootstrap.py` | The `acs.*` playbook namespace (doc 42 §9.7): ACS URL, tenant inform password, the CPE's registration ensure — see below |
| `playbook_expr.py` | Declared integer arithmetic for a playbook's `computed` block (doc 40 §3.3.3, ADR-006 amendment) and the shared `is_secret_name`/`_SECRET_HINTS` (moved from backend-erp's renderer, which re-exports them) — see below |
| `playbook_template.py`, `playbook_render.py`, `provisioning_codes.py`, `playbook_drivers.py`, `genieacs_nbi.py`, `connectivity.py`, `provisioning_jobs.py`, `provisioning_events.py` | **6.9.0, provisioning worker split R1** (+ **6.10.0 R2**: `provisioning_events.emit_event` and the outbox kinds; `finish_job` emits `JOB_FINISHED`): the playbook language, the job terminal transition (`finish_job`, `fail_parked`), connectivity-job construction and the read-side GenieACS NBI helpers, moved verbatim from backend-erp so the API and the worker share them — see [playbook-language.md](playbook-language.md) |
| `playbook_revisions.py` (6.30.0) | Doc 70 §8: `record_revision`, the **only** writer of `playbook_revision` (one row per playbook write, flushed inside the caller's transaction) — see [below](#playbook_revisionspy--the-playbook-edit-trail-6270-doc-70-8) |
| `transport.py` | Transport resolver, `resolve_endpoint()` + `default_outbound_access()` (2026-08-13, doc 34 canon R23 rewrite; `vpn` branch 2026-09-25) — see below |
| `jwt_utils.py` | HS256 JWT create/decode. Env: `SECRET_KEY`, `ACCESS_TOKEN_EXPIRE` (minutes, default 1440), `REFRESH_TOKEN_EXPIRE` (**seconds**, default 604800; dev/prod set 2592000 = 30 days), `MOBILE_ACCESS_TOKEN_EXPIRE` (minutes, default 60). Every token carries a `type` claim: `create_access_token(usuario, expires_minutes=None, sid=None)` → `"access"` (+ `sid` = the refresh `family_id` when auth-erp issues a pair — see `sessions.py`); `create_refresh_token(usuario, client_type="web", jti=None)` → `"refresh"` + `cl` (`"m"`/`"w"`, so `/refresh` keeps the client's TTL) + `jti` (the given one, else a fresh uuid4 hex — keys the `auth_refresh_token` row auth-erp records for rotation reuse detection). `is_refresh_payload(p)` also recognises legacy tokens (no `type`, no `roles`). `get_current_user` and `require_permission` reject refresh tokens (401 `Invalid token type`); `require_permission` also returns 403 `Account has been deactivated` for an inactive user. Both reject an access token whose session was revoked with 401 `SESSION_REVOKED` (`sessions.check_session`). `decode_token` never logs the payload. **Signing key (6.39.0, audit #23):** `get_secret_key()` reads `SECRET_KEY` on every `create_token` / `decode_token`; when unset it returns the development literal **only under `ENVIRONMENT=test`** and otherwise raises `RuntimeError("SECRET_KEY must be set (ENVIRONMENT=...)")` (import stays non-fatal so the worker/cron, which never sign, still load). Import still fails fast when `is_production()` and `SECRET_KEY` is unset. `is_production()` = `ENVIRONMENT.strip().lower() == "production"`, read per call — auth-erp/backend-erp production guards should use it. The module attribute `secret_key` is gone; test suites that sign tokens need `ENVIRONMENT=test` or a placeholder `SECRET_KEY` (this repo's `tests/conftest.py` sets the former) |
| `permission_utils.py` | `PermissionChecker` and require-permission FastAPI dependencies; the managed-playbooks overlay (6.30.0, doc 70) — see below |
| `sessions.py` | Access-token revocation (bug-fix/access-token-revocation). `check_session(db, payload)` — called by `get_current_user` and `require_permission` (so also backend-erp's `require_all_permissions`/`require_any_permission`) — raises 401 `{"code": "SESSION_REVOKED"}` when the token's `sid` family has any `auth_refresh_token` row with `revoked_at` set (logout, refresh reuse, user deactivated, password changed/reset). `is_session_revoked(db, sid)`: one lookup on the indexed `family_id` (no migration needed), cached per process — a revoked verdict until the cache clears, a live verdict for `SESSION_CACHE_SECONDS` (30). `revoke_user_sessions(db, user_id=… \| company_id=…)` revokes every family of a user/company (caller commits) and clears this process's cache. **Revocation latency: immediate in the revoking process, ≤ 30 s in every other process/replica** (no Redis — neither backend has a shared client in models-utils). **Legacy access tokens without `sid` are accepted until they expire** (≤ 24 h web / 60 min mobile after deploy) so a deploy logs nobody out; a malformed `sid` is rejected |
| `client_code.py` | Client short codes (cc1): `generate_client_code()` (6 chars from an alphabet without 0/O/1/I/L; kept in step with the cc1 SQL default `client_code_generate()`), `normalize_client_code()` (trim + upper-case, `^[A-Z0-9-]{1,16}$` else `ValueError`) |
| `task_status.py` | Fixed task status rules (ts1): `derive_status(status, has_technician)` — PENDING/ASSIGNED follow whether the task has a technician, IN_PROGRESS/DONE are only set explicitly and survive technician changes; `ASSIGNMENT_STATUSES`, `OPEN_STATUSES` |
| `audit_utils.py` | `log_create_operation` / `log_update_operation` / `log_delete_operation` / `log_custom_operation` helpers writing `AuditLog` rows |
| `cpe_web.py` (6.40.0) | The onu_web target allow-list over `provisioning_settings.cpe_web_cidrs` (doc 77 D2), stdlib only: `parse_cidrs` / `normalize_cidrs` (IPv4 only — any IPv6 network refused —, strict, deduplicated, max 32; refuses loopback, link-local, multicast, 0/8 and 240/4 overlaps) and `host_in_any_cidr` (literal IPv4 only; any IPv6 host, IPv4-mapped `::ffff:a.b.c.d` included, refused — never unmapped; fails closed on NULL/unparsable). Replaces `ssrf.py` for ONU web UIs on private ranges |
| `ssrf.py` | Outbound-integration SSRF guard (SEC-6; 6.39.0, audit #20/#21). `is_blocked_ip(ip)` is the single predicate: unwraps IPv4 embedded in IPv6 (mapped `::ffff:`, 6to4, NAT64 `64:ff9b::/96`, Teredo), then blocks `not is_global or is_multicast` (covers `0.0.0.0`, `::`, CGNAT 100.64/10, link-local, ULA, documentation). `validate_url_no_ssrf(url) -> ip` also refuses any scheme but http/https. `join_integration_url(base_url, path)` refuses a path that is not empty / single-`/`-led, carries `\\`, `@`, whitespace or control chars, or has a `.`/`..` segment after percent-decoding, and checks the authority is unchanged. `pin_url(url) -> PinnedRequest(url, headers, extensions)` points the URL at the validated IP with `Host` + `sni_hostname` of the original name (no DNS-rebinding second lookup). Workflow `HTTP_REQUEST` uses join + pin with `follow_redirects=False`; the worker http driver and backend integration `/test` should use the same pair |
| `workflow_fields.py` | Trigger-context variable/field handling for workflow steps |
| `tier_limits.py` | Plan limits and billing access (doc 61). `effective_limit(sub, key)` (per-tenant `Subscription.limit_overrides` > `tier.features`; None/−1 = unlimited); `billable_clients(db, company_id)` (clients not deactivated with ≥1 non-CANCELLED service — the doc 61 billing count); `check_tier_limit(db, company_id, resource)` — `"clients"`: 402 `QUOTE_REQUIRED` at `tier.quote_above_clients` billable without a `custom_monthly_price`, 402 `CLIENT_CAP_REACHED` when non-deactivated clients ≥ max(`client_cap_min`, ⌈`client_cap_ratio` × billable⌉); `"services"`: the quote stop only; `"users"`: `max_users` (pl2 system users excluded); `billing_access(db, company_id)` → `FULL` / `READ_ONLY` (a PENDING invoice 15+ days past due) / `LOCKED` (30+ days, or subscription INCOMPLETE/CANCELED); an active 100% discount (partner) is always `FULL` unless CANCELED; `MAX_CONCURRENT_RUNS` key read by the provisioning worker |
| `tier_modules.py` | `company_modules(db, company_id) -> list[str]` (6.39.0, audit #77 support): the one home for tier-module entitlement, moved from auth-erp `/me/permissions`. The company's subscription in `ACTIVE` / `TRIALING` / `PAST_DUE` (billing grace) supplies `tier.modules`; otherwise, or with a tier listing none, `["core", "admin"]`. Returns a fresh list. Consumed by backend-erp `require_module` and auth-erp `/me/permissions` |
| `pagination_utils.py` | Pagination helpers returning `PaginatedResponse[T]` |
| `timezone_utils.py` | `now_gt()` / `today_gt()` — America/Guatemala (UTC-6, no DST) |
| `token_utils.py` | Token generation/validation helpers (email verification, password reset) |
| `password.py` | bcrypt password hashing/verification |
| `order_typing.py` | Order type/classification helpers |
| `json_utils.py` | JSON serialization helpers |
| `email_templates.py` | Jinja2 rendering of the email templates (see [email-service.md](email-service.md)) |
| `error_handling.py` | `handle_exceptions` — wraps an async handler, re-raises `HTTPException` and the SQLAlchemy `IntegrityError` / `OperationalError` / `DataError` (6.45.0, CL-04: the app-registered handlers answer 409 / 503 / 400 instead of a constant 500), converts anything else to a 500 whose detail is exactly `"Internal server error"` (6.39.0, audit #90: the exception text stays in the server log, never in the response). Logs argument **types and keyword names only, never values**: every decorated handler receives its request body and the Capa 3 bodies carry plaintext secrets |
| `exception_handlers.py` | Standardized FastAPI exception handlers. 6.45.0: every 5xx body carries `error.request_id` (= `req=` log prefix = `X-Request-ID` = Honeycomb `request.id`, from `request.state.request_id` set by `LoggingMiddleware`), each 422 detail carries a dotted `path` next to `field`, the 409 integrity body carries `constraint` |
| `logging_utils.py` | Loguru structured JSON logging setup; request-scoped contextvars (`set_request_context` / `clear_request_context`). `request_client_context` / `request_client()` hold the request's client marker (`"mcp"` or `None`, doc 68 §3.4); `set_request_context(client=)` always sets it, so no marker survives from an earlier request, and `clear_request_context()` resets it |
| `telemetry_utils.py` | `get_tracer`, `set_request_span_attributes` — OTEL **API only**; SDK/exporter configured by the consuming services. Sets `request.id`, `enduser.id`, `company.id`, `enduser.role(s)`, and `uplink.client` when the request carries the allowlisted `X-Uplink-Client: mcp` marker (telemetry, not security) |
| `router_factory.py` | FastAPI router factory helpers |

## The provisioning trio (Cycle 10, doc 35)

These three modules are read together: `network_graph` produces the path,
`provisioning_resolution` turns it into playbooks and variables, and
`provisioning_runs` executes it as one child job per device. All three live here
rather than in backend-erp because the workflow engine's `ENQUEUE_PROVISIONING`
step calls them and the import direction is strictly downward.

### `network_graph.py`

The plant is a strict tree of `inventory_item` rows joined by `parent_id`, and
this module is the only place that walks it. Written against SQLAlchemy Core's
recursive-CTE API rather than raw `text()`, so the same code runs on Postgres and
on the in-memory SQLite the unit tests build with `create_all`.

| Name | Behaviour |
|---|---|
| `MAX_PATH_DEPTH = 32` | Hand-kept in sync with the same constant inside `trg_inventory_item_graph_guard` (revision `ng1_network_graph`). If they disagree the trigger wins, and traversal starts raising `PATH_TOO_DEEP` on paths the DB happily accepted |
| `GraphError(code, detail)` | `code` is stable and API-facing (`PATH_TOO_DEEP`) |
| `resolve_path(db, item_id, company_id) -> list[InventoryItem]` | The node itself, then every ancestor, ordered **leaf → root**. Returns `[]` for an unknown item or one belonging to another company; raises `GraphError("PATH_TOO_DEEP")` past the bound |
| `descendants(db, item_id, company_id)` | Everything behind a node, excluding the node itself, ordered by depth (nearest first). Impact analysis: "who is affected if I re-parent or take down this OLT?" |
| `would_create_cycle(db, item_id, new_parent_id, company_id) -> bool` | Service-layer pre-check mirroring the DB trigger, so the API can answer 422 with a readable message instead of surfacing a raised Postgres exception. The trigger remains the guarantee; this is the courtesy, and the two must stay in agreement |
| `child_count(db, item_id, company_id) -> int` | Immediate children only — the detach guard and the tree UI |
| `assert_links_consistent(db)` | (doc 40) Test helper: raises `AssertionError` naming every `network_link` whose down item's `parent_id` is not its `up_item_id` (the `NETWORK_LINK_PARENT_MISMATCH` the pt1 deferred triggers enforce on Postgres), or whose ports/items belong to another item or tenant (the composite FKs). SQLite `create_all` schemas have neither, so graph tests here and in backend-erp call it after each write |

Two invariants are load-bearing and appear in every query here:

1. **`company_id` is filtered in BOTH the anchor and the recursive term.** A
   cross-tenant tree cannot be produced through the API (the trigger rejects a
   cross-company parent), but a traversal that only filtered its anchor would
   still happily follow such an edge if one ever appeared through a direct DB
   write. Filtering both terms makes cross-tenant traversal impossible rather
   than merely unlikely — and `test_network_graph_traversal.py` proves it by
   writing an illegal edge with raw SQL, past both the service layer and the
   trigger.
2. **Every recursion is bounded by `MAX_PATH_DEPTH`.** An unbounded recursive CTE
   over a cycle does not error, it hangs — the worst possible failure mode for a
   query on the provisioning hot path.

`_ordered_items` re-hydrates the ORM objects in the order the CTE produced: the
CTE returns ids, and a plain `IN (...)` re-query returns them in whatever order
the planner likes. Path order is load-bearing, so it is re-imposed, not trusted.

### `provisioning_resolution.py`

`service_variables(client_service)` (6.36.0, doc 74) builds the variables fixed for a service, `service.*`, `client.*` (with custom fields) and `service_plan.*` (with per-service parameters), and returns `(variables, missing_service_params)`. `resolve_provisioning` calls it before adding the path and device frames. The SNMP traffic match (`traffic_match.py`: `check_match_template` refuses any namespace other than those three with `TEMPLATE_*`, and `render_match_key` returns None when a variable is missing or empty) renders over the same dict, so a template that works in a playbook renders the same value there.

`resolve_provisioning(db, client_service, purpose=PURPOSE_ACTIVATION, *, dry_run=False)` starts at
the service's CPE and walks to the root (`dry_run` only matters for `CPE_SWAP`'s
`old_cpe.*`, below):

1. `client_service.cpe_item_id` unset → **`CPE_NOT_SET`**
2. that CPE not attached to the graph → **`CPE_NOT_ATTACHED`**
3. `path = resolve_path(cpe)`, leaf → root (a `GraphError` is re-raised as a
   `ResolutionError` carrying the same code)
4. a node whose category `is_passive` contributes nothing but stays on `path`
5. every other node resolves **node override → device-type default → none**
   (`resolve_playbook_for`, one helper so the resolver, the API path preview and
   the node detail endpoint share one lookup semantics)
6. an active node with no playbook for the purpose is reported
   **`PLAYBOOK_NOT_BOUND`** — fatal for `ACTIVATION` unconditionally, and for
   other purposes only when some playbook on the path actually reads a
   device-derived variable (the pre-existing amendment-4 rule). A bound playbook
   that is inactive or belongs to another company raises **`PLAYBOOK_INACTIVE`**;
   a per-service parameter that is blank *and* referenced by a playbook on the
   path raises `RESOLUTION_FAILED` with `MISSING_SERVICE_PARAM` errors.
7. **Resolution-time refusal (doc 40 §3.3.2).** For every step node, the
   playbook's `computed` block is evaluated (`playbook_expr.evaluate_all`) and
   every resolver-owned token the executor renders must have a value — in
   **every phase, rollback included** (engine v2, doc 42 §9.4: a run must not
   start if its undo cannot render): templates, http/tr069 `request`,
   `target_item_id`, step guards, validation strings, capture regexes and
   thresholds, and every output value. `capture.*` / `secret.*` are outside
   `RESOLVER_NAMESPACES` and skipped (checked at save time instead). For any purpose other than
   ACTIVATION, every port fact the step reads must also match the last live
   activation. Everything found is raised once as `RESOLUTION_FAILED` with the
   whole list (see below). This applies to **every** purpose.

Runs execute on frames frozen at creation, so before step 7 a missing OLT port
failed the OLT step *after* another device had already been configured; now
nothing touches a device first.

Step 6 preserves the fatality posture exactly: ACTIVATION fails visibly (a
half-provisioned install is worse than a refused one), while a SUSPENSION whose
OLT happens to have no suspend playbook still suspends whatever it can.

**Retired with the chain, and they cannot occur any more:** `MISSING_DEVICE`,
`AMBIGUOUS_DEVICE`, `PINNED_DEVICE_UNAVAILABLE`, `TOPOLOGY_NOT_SET`,
`TOPOLOGY_INACTIVE`, `PURPOSE_NOT_CONFIGURED`. Every node on the path *is* a
concrete device, so there is nothing left to match or disambiguate — which
deletes the single most common class of provisioning failure in the old system.

Returns two dataclasses:

- `ResolvedNode` — `position` (hop count from the CPE, 0-based leaf → root),
  `item_id`, `serial_number`, `mac_address`, `device_type_id`,
  `device_type_name`, `category_key`, `category_tier`, `mgmt_host`, `mgmt_port`,
  `is_passive`, `playbook_id`, `playbook_source` (`"node"` | `"device_type"` |
  `None`), and since doc 40: `label` (`inventory_item.label`), `path_role`
  (the device type's), `out_slot`/`out_port`/`out_port_name` (see below) and
  `playbook_version` (the bound playbook's `version`, steps only). `position`
  is a **fact about the resolved path, never an addressing mechanism** —
  nothing templates it.
- `ResolvedProvisioning` — `path` (every node, passives included, so an operator
  can see that a splitter was considered and deliberately skipped rather than
  wondering where it went), `steps` (the subset that will be configured),
  `shared_variables`, `device_variables` (`item_id → that node's device.* frame`),
  `ambiguous_roles` (`role → [item_id, …]` for path roles held by more than one
  node — those get no frame).

**Two dicts, deliberately.** `device.*` means "the box this playbook is running
on", so it differs per child job; a single flat dict cannot express that. The
path-scoped half is identical for every node and is resolved once. Each child
job's `variables` column is written as
`shared_variables | device_variables[item_id]`, so the executor and the renderer
still receive exactly one flat dict and their contract is untouched.

#### The variable namespace

| Namespace | Contents |
|---|---|
| `device.<attr>` | the device **this playbook is running on** |
| `cpe.<attr>` | the subscriber edge device that triggered the run (the leaf, always `path[0]`) |
| `old_cpe.<attr>` | (6.18.0, doc 53) **`CPE_SWAP` only**: the unit the CPE replaced — `DEVICE_ATTRIBUTES` only, no port keys (the port is the same; read it from `path.*`). Read from `latest_swap_event(db, service)`: the newest `EquipmentEvent` with `event_type = REPLACED`, this `client_service_id`, `related_item_id = service.cpe_item_id` and `event_metadata.swap` true (a manual REPLACED never counts), ordered `created_at desc, id desc`. None and `dry_run` → the current CPE stands in; none and live → `RESOLUTION_FAILED` with one `OLD_CPE_NOT_SET` error. `replaced_unit` (6.51.2) then walks back over swaps whose run failed: a unit that never reached the devices is skipped for the one before it (not when the office closed that run by hand, its rollback was incomplete, Uplink ran nothing, or the earlier unit now serves another client). A live run whose old unit serves another client is refused: `RESOLUTION_FAILED` / `OLD_CPE_IN_USE`. Other purposes never get `old_cpe.*` keys |
| `path.<category_key>.<attr>` | any node on **this run's** path, named by its device-category key; **nearest-to-the-CPE wins** if a role repeats. Passives are addressable too (a playbook may legitimately want the splitter's serial for a description field) |
| `path.<path_role>.<attr>` | (doc 40) the node whose device type carries this per-company `path_role` (`mufa_principal`), emitted **only when exactly one node on the path holds it** — a repeated role is collected in `ambiguous_roles` instead, because "nearest wins" would silently pick the wrong splitter. A role whose name is already a category frame on the path raises **`ROLE_SHADOWS_CATEGORY`** rather than overwrite it — whatever the number of nodes holding it |
| `computed.<key>` | (doc 40) a playbook's declared integer arithmetic. Evaluated here for refusal and again by backend-erp's renderer; never stored in the frames |
| `service_plan.<field\|param>` | plan fields plus the plan's tenant-authored rows (`plan`- and `service`-scoped alike — the author writes `{{service_plan.<key>}}` either way) |
| `client.<attr>` | built-in subscriber fields plus the tenant's own client custom fields (built-ins win a clash) |
| `service.<attr>` | the `client_service` itself |
| `input.<key>` | author-declared playbook variables; the namespace is applied at REFERENCE time by `input_key()`, the declared key stays bare |

`DEVICE_ATTRIBUTES = ("item_id", "serial", "mac", "type", "category",
"category_tier", "mgmt_host", "mgmt_port", "depth")` — one tuple shared by all
device namespaces (and `old_cpe`), built by `build_device_frame(node, prefix)`. `depth` is
hops from the CPE (`cpe.depth == 0`).

`PORT_ATTRIBUTES = ("out_slot", "out_port", "out_port_name")` (doc 40 §3.3.1) —
emitted by `build_device_frame` **only when known** (ints for slot/number, the
port's name as a string, `out_slot` only when the port has a slot). An absent key
is not `""`: the renderer tests presence as `vars[name] is not None`, so an empty
string would render `slot  link` and fail open. A frame's keys are therefore
always ⊇ `DEVICE_ATTRIBUTES` and ⊆ `DEVICE_ATTRIBUTES ∪ PORT_ATTRIBUTES` (the pin
test). `out_*` of `path[i]` is the port on `path[i]` that `path[i-1]` hangs off,
read from `path[i-1]`'s `network_link` in **one company-scoped query** joined to
the upstream ports, and used **only if** `link.up_item_id == path[i].item_id` —
a reparent committed between the path read and the link read must not lend a
node another device's port. The CPE never has `out_*`; an unported edge (parent
but no link) simply has no keys. `out_port_name` is the template (factory) name
(`ether2`), so RouterOS templates use `[find default-name=…]`.

#### Resolution-time refusal errors (doc 40 §3.3.2)

Namespaces checked are the resolver's own: `device`, `cpe`, `old_cpe`, `path`,
`service_plan`, `client`, `service`, `computed`. A token whose body has a
`| default:` filter (regex `\|\s*default\s*:`, not a substring test, run after
quoted filter arguments are stripped so `replace:"|default:","x"` does not count
— 4.5.2, review F2) is skipped;
`input.*` keeps the renderer's required/default rule; bare legacy tokens are
skipped. A **malformed** construct — a token-shaped body whose head does not
parse (`{{path.ROUTER.serial}}`, `{{ not a token }}`) or a residual `{{`
outside any token shape — is `UNRESOLVED_TOKEN` `reason: malformed` (`token` is
the raw construct, plus `item_id`) whatever its namespace or `| default:`,
mirroring the executor's leftover guard, which fails the step on it anyway. A
missing value is explained as one of:

| Code | Fields | When |
|---|---|---|
| `ROLE_AMBIGUOUS` | `token`, `role`, `item_ids` | `path.<role>.*` for a role held by more than one node |
| `PORT_NOT_RECORDED` | `token`, `item_id`, `label`, `position`, `reason: no_link\|no_slot` | a port attribute of a node above the CPE (`no_slot`: the port is known but has no slot) |
| `UNRESOLVED_TOKEN` | `token`, `reason: not_on_path\|missing_value\|malformed` | anything else (`not_on_path`: no node holds that `path.<segment>`) |

Plus `COMPUTE_*` errors from `evaluate_all` (with `key` and the step's
`item_id`; an entry skipped for a missing operand is reported once, through its
operand), and, for non-ACTIVATION purposes, **`PATH_CHANGED_SINCE_ACTIVATION`**
(`token`, `was`, `now`, `item_id`): a port attribute a step reads (directly or
as a computed operand) whose value differs from the frames of the service's last
**SUCCEEDED, non-dry ACTIVATION or CPE_SWAP** run (a swap re-provisions the path,
so later runs compare against it; 6.18.0). No baseline run, or a baseline that never
had that key (activated before doc 40, or the port was not recorded then), means
no check for that fact. A fact cleared since activation (`now: null`) *is*
drift, even behind `| default`. This keeps a SUSPENSION or DEPROVISION from
addressing another subscriber's ONU id after a port correction, without blocking
on unrelated edits. Identical errors from two playbooks are de-duplicated.

**Retired outright, with no compatibility shim:** `chain[n].*`,
`edge_devices[n].*`, `core_devices[n].*`, the `position` attribute, and
`PlaybookStep.target_position`. `ng2_topology_drop` refuses to run over any
playbook whose definition still contains them.

Addressing is by **category**, not device-type slug and not relative hop.
Category is the stable semantic role ("OLT") on a curated, platform-global table
with a unique immutable key; a device-type slug is the hardware ("Huawei MA5800")
and would break every playbook on a vendor swap. Relative hops (`parent.parent.*`)
break the instant a splitter is inserted mid-path — the exact positional
fragility this cycle exists to remove — and have no downward form, so a
core-router playbook could never name the CPE. Addressing is *path*-relative
rather than *upstream*-relative for the same reason.

`variables` remains a **flat** dict whose keys are the whole dotted strings:
`path.olt.serial` is a key, not a walk. A nested dict under a namespace prefix
deliberately does **not** satisfy a dotted token — allowing it would be attribute
access by the back door (ADR-006).

> ⚠️ **Both token regexes in this module FAIL OPEN.**
> `_DEVICE_VARIABLE_PATTERN` now recognizes `device|cpe|path.<category>` and
> `_playbook_references_token` matches a single token; each tolerates the doc-34
> `| filter` suffix (`_FILTER_SUFFIX`). Since doc 40 both also read the
> `computed` block: an operand in a device namespace makes the playbook
> device-referencing, a token used only as an operand counts as referenced, and
> a block that does not parse counts as referencing everything. Path roles and
> the port attributes are single segments, so the regex itself did not change. A namespace that is emitted but not
> listed in the pattern does not raise, does not warn, and does not fail a test
> that is not looking for it — it quietly turns a hard resolution error into a
> partial run that half-configures a paying customer. Add a namespace here in the
> same commit you add it anywhere else;
> `test_device_variable_pattern_matches_the_new_namespaces` exists solely to
> catch that omission.

### `provisioning_gates.py` (6.4.0, doc 43 §5.6)

The blast-radius gates, moved down from backend-erp `utils/provisioning_guards.py`
so the workflow engine can apply them too (backend-erp keeps its public names and
409 bodies and delegates here). Dry runs bypass every gate.

| Name | Behaviour |
|---|---|
| `SYSTEM_PLAYBOOK_NAMES` / `CORE_CONNECTIVITY_PLAYBOOK_NAMES` | SaaS-verified playbooks, exempt from the dry-run gate (matched by name) |
| `kill_switch_enabled()` | env `PROVISIONING_KILL_SWITCH` in `1`/`true`/`yes` |
| `enable_gate_reason(db, company_id, device_type)` | `"kill_switch"`, `"device_type_disabled"` (`device_type.provisioning_enabled` false) or None. backend-erp's worker claim re-check uses it |
| `claim_time_gate_blocked(db, company_id, device_type)` | 6.9.0, moved from backend-erp `utils/provisioning_guards.py`: `enable_gate_reason(...) is not None`, the worker's claim-time re-check (never for dry runs) |
| `gate_failure(db, company_id, playbook, device_type, dry_run)` | None, or exactly today's 409 body: `{"code": "PROVISIONING_DISABLED", "reason"}` or `{"code": "DRY_RUN_REQUIRED", "playbook_version", "last_dry_run_version"}` (no `playbook_id`) |
| `run_gate_failures(db, resolved, dry_run)` | One `gate_failure` per configured node of the resolved path, each + `item_id` / `label` (the device, since 6.51.1) / `playbook_id` (readiness context for backend-erp's closeout); a node whose playbook no longer exists yields `{"code": "PLAYBOOK_NOT_FOUND"}` instead of crashing |
| `playbooks_self_managed(company)` | 6.30.0, doc 70 §4: `True` exactly when `company.playbook_management` is a dict with `status == "APPROVED"`; NULL, junk, a lower-case status or no company read as Uplink-managed (fail closed). Lives here, fastapi-free, so the pure provisioning code can use it; `permission_utils` re-exports it |
| `may_stamp_dry_run(company, *, staff_actor)` | 6.30.0, doc 70 §5.4 (70-A1): `staff_actor or playbooks_self_managed(company)` — whether a SUCCEEDED dry run may stamp `last_dry_run_version` (clear «Requiere simulación»). `_finish_dry_run` passes the run's `staff_actor` and the company read at finish time; the provisioning-worker's standalone dry-run job branch passes `staff_actor=False` |
| `unsimulated_counts(db, company_ids) -> {company_id: n}` | 6.30.0, doc 70 §5.4: one grouped query counting, per company, the distinct non-system playbooks (`SYSTEM_PLAYBOOK_NAMES` excluded) that are bound (`device_type_playbook` or `inventory_item_playbook`) and have `last_dry_run_version IS DISTINCT FROM version` — the ones the dry-run gate blocks. Companies with zero are absent; an empty id list returns `{}`. auth-erp's superadmin company list shows it as «Sin simular» |
| `ProvisioningGateError(errors)` | Raised by a live `create_run` (so by `create_or_get_run` too). Every producer goes through it: `/provision`, lifecycle, the cancel cascade, ZTP and the workflow engine's mode A. Callers map it to 409 / `ENQUEUE_FAILED` / a FAILED workflow step. Rollback, revert and rollback-retry children are not created by `create_run` and stay exempt |

### `provisioning_runs.py`

| Function | Behaviour |
|---|---|
| `run_idempotency_key(client_service_id, purpose, dry_run=False)` | **The single shared run key** (provisioning-concurrency fix): `deprovision-{service_id}` for DEPROVISION (the bare string the retired `service-removal` template composes, so a still-active copy dedupes against the native run), otherwise `path-provision-{service_id}-{purpose_lower}`; `-dry` appended for a dry run. `/provision`, backend-erp's lifecycle hooks and the workflow engine's default all use it, so they dedupe against each other |
| `find_in_flight_run(db, company_id, key)` | Dedupe lookup over `IN_FLIGHT = (QUEUED, RUNNING, PENDING_INFORM, PENDING_MANUAL)` (`PENDING_MANUAL` since `zm1`, doc 42d; the workflow engine's job dedupe reads the same tuple). That tuple **must** mirror the predicate on `uq_provisioning_run_company_idem`; if they disagree, the dedupe check and the unique index disagree and one of them starts raising `IntegrityError`. A SUSPENSION / REACTIVATION run with the opposite run queued behind it is not returned (6.51.2): the last request wins |
| `order_for_purpose(steps, purpose)` | Engine v2 (doc 42 §5). **ACTIVATION** runs root → leaf — core router → OLT → CPE (founder 2026-10-17: the service must exist on the router and OLT before the CPE's last steps, by OMCI, telnet or ACS, can work); it returns `steps` reversed. **DEPROVISION** also runs root → leaf (founder 2026-10-19: cut the PPPoE session before the OLT and the ACS), and so does **CPE_SWAP** (6.18.0, doc 53 DC8); `TOP_DOWN_PURPOSES` = {ACTIVATION, DEPROVISION, CPE_SWAP}. Every other purpose (REACTIVATION, SUSPENSION, custom) runs leaf → root — CPE → OLT → core router (founder 2026-10-12) — and returns `steps` as-is, the same order as `resolve_path`, `ResolvedProvisioning.steps` and `run.path`. Whole-run rollback runs the reverse of the configuration order (ACTIVATION: CPE first, core last) |
| `create_run(db, client_service, purpose, dry_run, triggered_by, ..., resolution=None, mode="AUTOMATIC", guided_timeout_seconds=1800, staff_actor=False)` | **`staff_actor` (6.30.0, doc 70 §5.4)** is stored on the run once, at creation (`create_or_get_run` forwards it through `**kw`); backend-erp's `open_provision_run` passes it for a superadmin acting on the tenant, every other caller keeps `False`. **Guided runs (6.8.0, doc 50):** stores `mode` (`ProvisioningRunMode`) and `guided_timeout_seconds` on the run (`None` timeout = the default, matching `ClientServiceProvisionIn`); an unknown mode or a timeout outside `GUIDED_TIMEOUT_MIN`..`GUIDED_TIMEOUT_MAX` (300..14400, default `GUIDED_TIMEOUT_DEFAULT` 1800 — module constants) raises `ValueError` first, before resolution or any write; `create_or_get_run` forwards both through `**kw` (a deduped in-flight run keeps its own mode). Resolves (passing its `dry_run` to `resolve_provisioning`, 6.18.0) or accepts an already-resolved `ResolvedProvisioning` (which the manual endpoint passes so it can 422 with the error list before touching anything), opens the run, and queues **only its first child**. Resolution happens exactly once per run. **Engine v2:** loads each bound playbook and snapshots its **normalized** definition in `frames["definitions"][playbook_id]` (children execute the snapshot, never the live row); builds a **phase-major** `plan` — every device's PRECONDITIONS, then CONFIGURATION, then VERIFICATION, each in `order_for_purpose`, one entry per (device, phase) with steps: `{item_id, playbook_id, playbook_version, category_key, device_label, phase, steps: [{name, label, kind?}], probe?}` (`kind: "manual"` on a `driver: manual` step, doc 42d). `probe: true` marks the implicit preflight session step `__session__` (doc 42 §6.4: a device whose configuration/verification uses ssh/telnet, that is not the CPE in build order, and whose preconditions do not already start with ssh/telnet). Raises `ResolutionError` `OUTPUT_KEY_CONFLICT` (two devices publish one output key) / `SECRET_SPEC_CONFLICT` (one secret key, two specs) — **from `create_run`, even when `resolution` was passed** (the checks need the snapshotted definitions), so a caller that resolved first must still map a `ResolutionError` from `create_run`/`create_or_get_run` to 422. A **non-dry** plan that declares `secrets` generates each once (`secrets.choice` over `SECRET_ALPHABET`) and stores them envelope-encrypted (`crypto.encrypt_secret(json, company_id, run.id)` → `secrets_ciphertext`/`secrets_dek_wrapped`/`secrets_kek_id`) **before** any row is inserted; a missing KEK raises `SECRETS_KEY_UNAVAILABLE`. When a snapshotted definition reads `{{acs.*}}` it also runs `acs_values` (below): `ACS_NOT_CONFIGURED` / `ACS_SERIAL_CLAIMED` / `ACS_VALUE_UNSAFE`, and a non-dry run **ensures the CPE's `acs_device_registration`** (no CR credentials are minted) before any child exists; the values themselves are discarded, never stored. A **non-dry** run whose path fails a provisioning gate raises `ProvisioningGateError` (doc 43 §5.6, `provisioning_gates.py` below) right after resolution, before anything is written. A **dry run** also plans every device's ROLLBACK (reverse configuration order) and generates nothing. Each child gets `phase` and `max_attempts = PHASE_MAX_ATTEMPTS[phase] (3, ROLLBACK 5) × len(job_steps)` |
| `preflight_run(db, client_service, resolved, purpose, dry_run=False)` | `create_run`'s plan-wide refusals with **no write** (`SECRET_SPEC_CONFLICT`, `OUTPUT_KEY_CONFLICT`, `SECRETS_KEY_UNAVAILABLE` for a non-dry plan with `secrets`, and the `acs.*` checks below). backend-erp's lifecycle pre-flight calls it so those codes are a 422 **before** the service status is written |
| `create_or_get_run(db, client_service, purpose, dry_run, idempotency_key=None, **create_run_kwargs) -> (run, created)` | `create_run` deduped on the run key (`idempotency_key` or `run_idempotency_key(...)`): an in-flight run with that key comes back with `created=False`. The INSERT runs in a **SAVEPOINT**, so losing a race to a concurrent producer (`uq_provisioning_run_company_idem`) rolls back only the savepoint and returns the winner — the caller's session stays usable. Any other `IntegrityError` (no winner found) and every other error propagate. **Re-run (doc 42 §7.7, founder Q10):** both idempotency indexes are partial over the in-flight statuses, so once a run is terminal the same key opens a **new** run (fresh resolution, snapshot, secrets, empty outputs); a run still in ROLLBACK is in flight and is returned instead. **Suspend, reactivate, suspend (6.51.2):** when the in-flight SUSPENSION (or REACTIVATION) already has the opposite run queued behind it, a new run opens on `<key>-after-<opposite run id>`; the worker runs a service's runs in order |
| `advance_run(db, job) -> ProvisioningJob \| None` | Called when a job reaches a terminal state. Locks the run row (`SELECT … FOR UPDATE`, `populate_existing`; lock order everywhere is job row, then run row) and is a **no-op** when the run is already terminal, when `job` is still in flight, or when a later child already exists. A standalone job (`run_id` NULL) is a no-op. Then (doc 42 §6.3) it merges `job.log.outputs` into `run.outputs` (last writer per `(item_id, key)`, on every terminal child, success or not) and `job.log.warnings` into `run.warnings` (6.26.0, doc 67: best-effort steps that WARNED; rows `{code, step, label, hint, error, item_id, device_label, position}`, last writer per `(item_id, step)`; a WARNED step leaves its job SUCCEEDED) and applies the table: **PRECONDITIONS** failed → FAILED/`PRECONDITION_FAILED` with `error = "<device> · <step label>: <display>"`, cancelled → CANCELLED/`CANCELLED`, **never a rollback**; **CONFIGURATION/VERIFICATION** failed or cancelled → `error_code` `CONFIGURATION_FAILED`/`VERIFICATION_FAILED`/`CANCELLED`, and the outcome follows the **rollback set** (devices whose CONFIGURATION child has a non-empty `ran_steps`): empty → FAILED (or CANCELLED), devices untouched; only `NO_ROLLBACK_DEFINED` devices and no entry → FAILED/`ROLLBACK_INCOMPLETE`; otherwise ROLLBACK entries are appended and the first is queued (`phase = ROLLBACK`); **ROLLBACK** any outcome → next rollback entry (rollback continues past failures); after the last one, ROLLED_BACK when the **latest ROLLBACK child per item** SUCCEEDED and no device is `NO_ROLLBACK_DEFINED`, else FAILED/`ROLLBACK_INCOMPLETE` (`error` = the original cause + a JSON list of failed steps, one `device_action_log` row `rollback_incomplete` per failed device). Forward success → next entry; the last → SUCCEEDED (+ `path_changed_at` cleared for ACTIVATION and CPE_SWAP). A **dry run** never branches: SUCCEEDED only if every child succeeded, and then — only when `provisioning_gates.may_stamp_dry_run(company, staff_actor=run.staff_actor)` holds (6.30.0, doc 70 §5.4: a staff run or a self-managed tenant; the company is read at finish, so a revoke mid-run does not stamp) — stamps `last_dry_run_version` on each plan playbook **only if its live version still equals the planned one**. A plan entry with no `phase` (a run opened before engine v2) keeps the pre-v2 rule: any non-success stops the run with that status |
| `close_run(db, run, status, error_code=None, error=None)` | **The only writer of a terminal run status** (doc 42 §6.5): sets `status`, `finished_at` and, when given, `error_code`/`error`; for a **non-dry** run then emits one `RUN_CLOSED` `provisioning_event` (payload `{status, error_code}`, 6.10.0) in the same transaction. backend-erp's event consumer classifies `RUN_SUCCEEDED` / `RUN_FAILED` / `RUN_NEEDS_ATTENTION` / `RUN_ROLLBACK_INCOMPLETE` for SP2 from it. (`RUN_CLOSED_LISTENERS`, the in-process list this replaced, is gone.) |
| `ran_steps(job) -> [name]` | Configuration steps that may have changed the device (doc 42 §7.3), from **any step-log entry of the name** (doc 42 §8.2.3: a step that failed at stage `command` and was retried counts as ran whatever its final outcome): an entry SUCCEEDED or FAILED at stage `command` (or an unknown stage) means it ran; SKIPPED and FAILED **or WARNED** (6.26.0) at stage `connect`/`render` entries sent nothing; `log.interrupted_step` (the name backend-erp's `_finish` keeps after a crash) ran; `__session__` never counts |
| `append_rollback(db, run, items=None) -> [entry]` | The one builder of ROLLBACK entries (doc 42 §7.6): per CONFIGURATION child, reverse `run_position`, with a non-empty `ran_steps`, one entry `{…, phase: "ROLLBACK", steps: [{name, label, skip?}], ran_steps}` from the snapshot's `rollback` (a step whose `undoes` did not run is pre-marked `skip: true`; a device whose every step would be skipped gets no entry). A device that changed something (not only simulator/ping) but has no `rollback` is recorded `NO_ROLLBACK_DEFINED` in `frames["rollback"]`. 6.26.0 (doc 67): best-effort steps (`on_failure: "warn"`) are left out of `ran_steps` here, so they are never undone and a device whose only ran steps are warn steps is not touched; on a forward failure `_enter_rollback` adds a `WARN_STEP_NOT_UNDONE` run warning per warn step that ran. `_needs_probe` ignores warn CLI steps (no implicit hard session probe on an ONU). Since 6.51.1 a device whose remaining undo steps are all `manual` goes last, so a technician's confirmation never holds up the OLT and router undo; an undo that must reach the ONU keeps its place, while the OLT still carries it. `plan` is reassigned (the forward plan stays a stable prefix). `items` limits it to those item ids |
| `revert_run(db, run) -> ProvisioningJob \| None` | "Revertir" (doc 42 §7.6): `RunNotRevertible` (409 `RUN_NOT_REVERTIBLE`, `.reason`) unless the run is non-dry, SUCCEEDED, v2 (`phase` set), an **ACTIVATION** (reverting a SUSPENSION/DEPROVISION/REACTIVATION would flip the device while `ClientService.status` stays put; change the service status instead), with no other in-flight run on the service and no later non-dry run. Then `error_code = REVERTED`, RUNNING, phase ROLLBACK, `append_rollback`, first entry queued — or closed at once (ROLLED_BACK, or ROLLBACK_INCOMPLETE for a `NO_ROLLBACK_DEFINED` device) when nothing needs undoing |
| `retry_rollback(db, run) -> ProvisioningJob \| None` | "Reintentar reversión": only a non-dry v2 FAILED/`ROLLBACK_INCOMPLETE` run, with the same service guards as `revert_run` — no other in-flight run on the service (any purpose) and no later non-dry run (a §7.7 corrective run that succeeded must not be undone by the old rollback); else `RunNotRevertible`. Re-appends rollback entries for the items whose latest ROLLBACK child did not succeed (or never ran), restores the original cause into `error_code`/`error`, and queues the first; a success ends ROLLED_BACK with that cause. `NO_ROLLBACK_DEFINED` devices are not retried |
| `revert_refusal(db, run)` / `rollback_retry_refusal(db, run) -> str \| None` | The ONE guard behind `revert_run` / `retry_rollback`: the `RUN_NOT_REVERTIBLE` reason they would raise, or None. Read-only (no lock) — backend-erp's run `actions` (doc 48 §10.3) call them to enable Revertir / Reintentar reversión, so a button can never be enabled for a run the endpoint refuses. `revert_run` / `retry_rollback` re-check them under the run lock |
| `in_flight_for_service(db, run) -> bool` | Another run (any purpose/mode) for `run`'s service is still in flight — part of the guards above, also used by backend-erp's Reintentar action |
| `decrypt_run_secrets(run) -> {key: value}` | Decrypts the run's generated secrets (`{}` when none). Never log or persist the result |
| `repair_stranded_runs(db, limit=100) -> int` | Backstop, called by the worker's reaper: an in-flight run quiet for > 30 s (`STRANDED_RUN_GRACE`) with **no in-flight child**, taken `FOR UPDATE SKIP LOCKED`. Per run, in its own savepoint, it re-reads the last child: still in flight → skip; none → queue child 0 (an empty plan goes straight to SUCCEEDED); terminal → `advance_run`. Quiet longer than `STRANDED_RUN_MAX_AGE` (1 h, from the last child's `finished_at`, else the run's `updated_at`) it is **phase-aware** (doc 42 §8.4): PRECONDITIONS, a legacy or a dry run → closed FAILED/`STRANDED_RUN_EXPIRED`; CONFIGURATION/VERIFICATION → **enters ROLLBACK** with `STRANDED_RUN_EXPIRED` (the safe direction), **except** when its last child is the final forward plan entry and succeeded (only the closing advance was lost) → `advance_run` closes it SUCCEEDED; ROLLBACK → keeps advancing (closed `ROLLBACK_INCOMPLETE` if it has no child). Returns the number repaired; the caller commits |

Callers (backend-erp, provisioning-concurrency fix): `POST /client-services/{id}/provision`
and the lifecycle hooks (`services/client_service_lifecycle.enqueue_lifecycle_run`)
both open runs through `create_or_get_run` with `run_idempotency_key`
(`/provision` answers `created=False` with 409 `PROVISIONING_ALREADY_QUEUED` +
`run_id`; the lifecycle hook returns the winner's id); the workflow engine's
ENQUEUE_PROVISIONING does too. `POST /provisioning/jobs/{id}/cancel` expires the
CAS-cancelled child before `advance_run`, because `advance_run` no-ops while the
job still looks in flight; `POST /provisioning/jobs/{id}/retry` refuses a run
child (409 `RUN_CHILD_NOT_RETRYABLE`): `advance_run` never resurrects a terminal
run, so a re-queued child would execute outside it. The real-Postgres races
(claim, fence, journal, reaper, producers) are covered by backend-erp's
`tests/pg/test_provisioning_concurrency.py`; this repo's
`tests/pg/test_provisioning_runs_pg.py` covers the module itself.

Child jobs derive their idempotency key as `{run_key}#{position}` (so each child
is still individually unique under `uq_provisioning_job_company_idem`), are
inserted with **`device_lock_key` NULL**, and get their `variables` from
`shared | device[item_id]`. **Producers never lock:** only backend-erp's worker
claim writes the device lock (never for a dry run). Writing it at INSERT made the
commit that recorded child N's outcome fail whenever child N+1's device was busy
with another run or a probe (the 2026-10-06 incident); now a busy device just
means the worker's claim skips that child until the device frees.

**Gates (6.4.0):** a live `create_run` evaluates the provisioning gates through
`provisioning_gates.run_gate_failures` and raises `ProvisioningGateError` before
any write, so every producer (the workflow engine included) is gated here.
backend-erp's routers still check first (`enforce_gates_for`) so they can refuse
before a service-status write; this is the backstop.

### `provisioning_runs.py` additions (6.9.0, worker split R1)

| Function | Behaviour |
|---|---|
| `run_captures(db, job)` | Captures of this run's EARLIER children on the same item, in plan order (doc 42 §6.3); was the worker's `_run_captures`. The executor re-gates them before use |
| `parked_step(run, job)` | The parked step's definition from the run's snapshot, or `{}`; was backend-erp `services/manual_steps.parked_step` |

### Run triggers (6.27.0, doc 68 §3.4)

Every run and job records who or what started it (`ProvisioningTrigger`, see
[isp-models.md](isp-models.md)). Callers pass an explicit value (`AUTO_SUSPENSION`,
`AUTO_REACTIVATION`, `BOT`, `WORKFLOW`, `API`) or leave the `USER` default; the MCP case
needs no parameter:

| Name | Behaviour |
|---|---|
| `provisioning_runs.effective_trigger(t)` | `MCP` when `t is USER` and the request carries the `X-Uplink-Client: mcp` marker (`request_client() == "mcp"`, set by `LoggingMiddleware`), else `t` unchanged. The swap only ever turns `USER` into `MCP`: the header cannot forge any other value, and it grants nothing |
| `create_run` | Stores `effective_trigger(triggered_by)`; `_queue_child` copies the stored value to every child job. After the flush it sets the span attributes `provisioning.trigger` (the value) and `provisioning.run_id` on the current span when it is recording (no-op without one) |
| `create_or_get_run` | **A dedupe hit keeps the first creator's trigger**: an MCP request that lands on an in-flight `AUTO_SUSPENSION` run gets that run back unchanged |
| `connectivity.enqueue_connectivity_check` | Stores `effective_trigger(triggered_by)`: the manual "test connection" button (`USER`) records `MCP` in an MCP request; the sweep's `API` default is never swapped |
| `provisioning_jobs.write_device_action_log` | `actor_kind = "user"` for `USER` and `MCP` (a person), `"automation"` for every other value |

### `transport.py` (transport resolution, 2026-08-13; transport axis `tr1_transport_axis`, 2026-09-26)

The one place that turns an `InventoryItem` plus its tenant's
`ProvisioningSettings` row into the address a driver actually dials. Lives here
(not in backend-erp) so `cli.py`, `ping.py`, and any future TCP driver share one
implementation instead of three drifting copies.

The configuration is **two orthogonal fields**, not one cross-product enum
(`tr1_transport_axis` replaced `network_access.mode` with them):

```
dial_target   'device' | 'gateway'    whose address do we dial
proxy_kind    'none'   | 'socks5'     is there a hop, and of what sort
```

| Name | Behaviour |
|---|---|
| `ResolvedEndpoint` | Frozen dataclass: `host`, `port`, `proxy` (SOCKS5 `host:port` when `proxy_kind='socks5'`, else `None`), `dial_target` (`'device'`/`'gateway'`) |
| `company_provisioning_settings(db, company_id)` | The tenant's `provisioning_settings` singleton, or `None` when it has never been created (canon C6 — absence means provisioning DISABLED). **Public on purpose**, and the successor to `default_outbound_access`: backend-erp's `cli.py` driver and the provisioning worker each carried a byte-identical private copy of the old `network_access` lookup, each docstring claiming to be the canonical one; they import this instead |
| `resolve_endpoint(db, item, company_id, default_port, settings=None)` | Returns `(endpoint, None)` or `(None, error_code)`. Reads the company's one `provisioning_settings` row (or the caller-supplied `settings`) — no longest-prefix match and no per-device override. The multi-row, per-CIDR `mgmt_subnets` resolver the old table existed for was never implemented and is **abandoned, not deferred** |

Resolution is the three lines in the module docstring:

```
host  = gateway_host if dial_target == 'gateway' else item.mgmt_host
port  = item.nat_port if dial_target == 'gateway' else (item.mgmt_port or default_port)
proxy = proxy_address if proxy_kind == 'socks5' else None
```

- `dial_target == 'gateway'`: the target is always `(settings.gateway_host, item.nat_port)`, **never** `item.mgmt_host`. A missing `gateway_host` or `nat_port` → `NAT_MAPPING_NOT_SET`.
- `dial_target == 'device'`: `(item.mgmt_host, item.mgmt_port or default_port)`. A blank `mgmt_host` → `MGMT_HOST_NOT_SET`.
- `proxy_kind == 'socks5'`: `settings.proxy_address` is the hop, on either dial target. Blank/NULL → `PROXY_NOT_PROVISIONED`. The hub TECHNOLOGY is not recorded and is none of the resolver's business — a Railway-internal ZeroTier/Pylon proxy, an external WireGuard-hub VPS and a future Tailscale exit node are the same thing here, which is why the old `PYLON_NOT_PROVISIONED`/`VPN_NOT_PROVISIONED` pair collapsed into one code.
- **No `provisioning_settings` row** → `device` + `none`, the legitimate public-IP case and the pre-existing default. Not a bypass: a tenant with no row also has provisioning DISABLED (canon C6), so no job reaches a driver.
- `settings` supplied by the caller (skipping the internal query) is rejected with `TRANSPORT_UNAVAILABLE` if `settings.company_id != company_id` — a cross-tenant guard, since nothing else here re-validates a caller-supplied row.
- **Dial-target check (6.39.0, security audit #33).** The final host — `item.mgmt_host` or `settings.gateway_host` — goes through `dial_host_refusal(host) -> Optional[str]`; a refusal returns `(None, "DIAL_TARGET_BLOCKED")` (`Codes.DIAL_TARGET_BLOCKED`). Refused: IP literals (IPv4 embedded in IPv6 unwrapped, as in `ssrf.embedded_ipv4`) that are loopback, unspecified, link-local (incl. the `169.254.169.254` metadata address) or multicast; any IP inside env `PROVISIONING_DIAL_DENY_CIDRS` (comma list read per call, invalid entries logged and skipped — the calibration knob, e.g. Railway's private `fd00::/8` on a Railway worker); hostnames `localhost` / `*.localhost` / `*.internal` (covers `*.railway.internal`) / `*.local`. RFC 1918, CGNAT and public addresses and all other hostnames are allowed (customer devices; hostnames are not resolved here because over SOCKS the proxy resolves them). `proxy_address` is **not** checked: Pylon legitimately lives on `*.railway.internal`, and which proxy a tenant may use is backend-erp's job.

The four combinations, and the operator scenario each is:

| `dial_target` | `proxy_kind` | scenario | old `mode` |
|---|---|---|---|
| `device` | `none` | the devices have public IPs | `direct` |
| `gateway` | `none` | NAT + port map to a public IP | `nat_public` |
| `gateway` | `socks5` | NAT + port map reached via ZeroTier | `nat_zt` |
| `device` | `socks5` | a hub with managed routes into the LAN: WireGuard, ZeroTier or any other | `vpn` — and the ZeroTier variant of this row had **no** `mode` value at all, which is why the axis was split |

Error-code vocabulary `resolve_endpoint` can return (spec N12):

| Code | When |
|---|---|
| `NAT_MAPPING_NOT_SET` | `dial_target == 'gateway'` and `gateway_host` or `item.nat_port` is missing |
| `PROXY_NOT_PROVISIONED` | `proxy_kind == 'socks5'` and `proxy_address` is blank/NULL (replaces both `PYLON_NOT_PROVISIONED` and `VPN_NOT_PROVISIONED`) |
| `MGMT_HOST_NOT_SET` | `dial_target == 'device'` and `item.mgmt_host` is empty |
| `TRANSPORT_UNAVAILABLE` | a caller-supplied `settings` row belongs to a different `company_id` |

Three invariants documented in the module docstring:

1. The `InventoryItem` is **never mutated** — `mgmt_host`/`mgmt_port` always
   describe the device, never the path to it (doc 34 §1.3).
2. It **fails closed** (doc 34 canon R23, rewritten). `proxy_kind` is
   LOAD-BEARING here and deliberately not collapsed into
   `proxy_address IS NOT NULL`: `device` with no proxy is the legitimate public-IP
   case, so without a stored intent the resolver could not tell "no hop needed"
   from "a hub is intended but its address is missing", and the second would
   silently dial an RFC1918 address from the Railway container. A blank
   `proxy_address` under `socks5` is a HARD ERROR, never a fallthrough.
   `ck_provisioning_settings_proxy_address` only demands NOT NULL, so `''`
   commits and `PROXY_NOT_PROVISIONED` stays reachable.
3. Absence of a settings row is a defined state, not an accident (point 4 above).

What the resolver still cannot know is whether a hub's route actually reaches
`mgmt_host`: a populated `proxy_address` and a populated `mgmt_host` resolve
successfully either way, and only the driver's connect attempt settles it.
Callers must surface any returned error code as a step failure. See
`tests/test_transport_resolver.py` and `tests/test_transport_axis.py`.

#### `company_dials_gateway(db, company_id)` (6.9.0, worker split R1)

Moved from backend-erp's worker: `True` when the tenant's `provisioning_settings.dial_target == 'gateway'`. It is the one predicate shared by `connectivity.enqueue_connectivity_check` (drops the ICMP ping step), the worker's sweep and the API's test-connection `MGMT_HOST_NOT_SET` precondition.

## `network_managed.py` (6.32.0, doc 71 §9.2)

`client_service.network_managed` from run history.

| Name | Behaviour |
|---|---|
| `MANAGED_EVIDENCE_PURPOSES` | ACTIVATION, CPE_SWAP, SUSPENSION, REACTIVATION, BOOST: a successful live run of any of them needs Uplink's scheme on the device |
| `backfill_value(db, service_id) -> bool` | One `exists()` query: a SUCCEEDED non-dry evidence run with no later SUCCEEDED non-dry DEPROVISION. The `nm1` backfill predicate for one service; backend-erp's RUN_CLOSED settle calls it when Revertir closes an ACTIVATION. The revision keeps a frozen SQL copy (`BACKFILL_SQL`) and a test runs both on the same fixtures |

## `playbook_expr.py` (doc 40 §3.3.3)

A playbook may declare `computed: [{"key", "expr", "min"?, "max"?}]`
(`schemas/playbook.py` `ComputedVar`); templates read the results by plain
lookup as `{{computed.<key>}}`. The renderer stays a dictionary lookup.

- **Grammar:** `expr := term (("+"|"-") term)*`, `term := unary (("*"|"/"|"%") unary)*`,
  `unary := "-" unary | atom`, `atom := INT | NAME | "(" expr ")"`, `INT` 1–9 digits,
  `NAME` = a namespace in {`device`, `cpe`, `path`, `service_plan`, `client`,
  `service`, `computed`} plus dotted segments. `input.*` is not an operand (the
  resolver cannot see author variables). A hand-written tokenizer and recursive
  descent return tuples; no `eval`, `ast`, `compile` or `format`
  (`test_no_dynamic_evaluation_in_the_source`).
- **Limits:** ≤ 16 entries, ≤ 256 characters, ≤ 64 tokens, paren depth ≤ 8; keys
  `^[a-z][a-z0-9_]{0,31}$`, unique, not secret-named; an entry reads only earlier
  `computed.*` keys.
- **Semantics:** operands are `int` (not `bool`) or strings that `fullmatch`
  `-?[0-9]{1,9}`; `/` truncates toward zero and `%` is `a − b·trunc(a/b)`, so the
  TypeScript mirror (`frontend-erp/lib/playbookExpr.ts`) is exact; every operand,
  intermediate and result satisfies |x| ≤ 2³¹−1.
- **API:** `parse(expr)` → tuple tree (raises `ExprError(code, detail)`, a
  `ValueError`), `names(tree)`, `evaluate_all(computed, variables) -> (values,
  missing, errors)` with `values = {"computed.<key>": int}`, `missing` = operand
  names absent/None, `errors = [{"code", "key", "detail"}]`. An entry with a
  missing operand, or reading an earlier failed entry, is skipped without a second
  error. Codes: `COMPUTE_SYNTAX`, `COMPUTE_LIMIT`, `COMPUTE_NAME`,
  `COMPUTE_SECRET`, `COMPUTE_TYPE`, `COMPUTE_OVERFLOW`, `COMPUTE_DIV_ZERO`,
  `COMPUTE_RANGE`.
  `evaluate_all` never raises on a malformed **stored** block (4.5.2, review F3):
  a non-list block, or an entry without string `key`/`expr`, is `COMPUTE_SYNTAX`;
  a non-int `min`/`max` is `COMPUTE_TYPE`.
- **Pinned by** the hash-locked `tests/fixtures/playbook_expr.json` (copied to
  `frontend-erp/lib/__fixtures__/`): changing it means changing both
  implementations and both hash pins.

## `provisioning_jobs.py` — failure causes (6.30.0, doc 70 §6.1)

"A code" has one definition, shared by `ProvisioningJobOut.error_cause`, backend-erp's
redaction and progress views, and the workflow trigger sanitizer:

| Name | Behaviour |
|---|---|
| `error_cause(text)` | the text before the first `:` (stripped) when it matches `^[A-Z][A-Z0-9_]*$`, else `PROVISIONING_FAILED`; `None` for no error |
| `job_error_cause(error, log)` | the **job** cause: `log["code"]` when code-shaped, else `error_cause(error)`. The worker writes a step failure as `job.error = "step '<name>': <entry error>"` with the real code in `log["code"]`, so `error_cause(job.error)` alone would be `PROVISIONING_FAILED` for almost every step failure. A step's own code is `entry["code"] or error_cause(entry["error"])` |
| `reduce_job_snapshot(snapshot)` | a copy without `log` and `variables`, `error` → `job_error_cause` (read before `log` is dropped); every other key kept. `workflow_engine.check_workflow_triggers` applies it to `provisioning_job` before/after data |

`error_code` on the run schemas keeps its one meaning, the run **outcome**; the cause is always
called `error_cause`. Readable text is built from the cause, never from the raw error.

## `playbook_revisions.py` — the playbook edit trail (6.30.0, doc 70 §8)

`record_revision(db, actor, playbook, action, target=None) -> PlaybookRevision` is the only writer of
`playbook_revision`. It flushes first (a just-added playbook gets its id and default `version`), adds the
row and flushes again; it **never commits**, so it runs before the commit that persists the playbook
write and a failing revision insert rolls that write back.

| Field | Value |
|---|---|
| `company_id`, `playbook_id`, `playbook_name`, `version` | from the playbook (`version` = after the change) |
| `definition` | the playbook's definition after the change; `None` for `DELETE` / `UNBIND` |
| `target` | `{scope, target_id, purpose}` for `BIND` / `UNBIND`, else `None` |
| `actor_user_id` | `getattr(actor, "id", None)`: the user, the superadmin behind a `StaffActor`, or `None` for system writes |
| `actor_staff` | `getattr(actor, "is_staff_actor", False)` |

An action outside `PLAYBOOK_REVISION_ACTIONS` raises `ValueError` before any write.

Write sites in models-utils: `connectivity._get_or_create_connectivity_playbook` records `CREATE` when it
creates a per-company `core_connectivity_check_*` playbook and `UPDATE` when it self-heals a drifted
definition in place (no version bump), both with no actor. That get-or-create runs in backend-erp's
core-device "test connection" route **and** in the provisioning-worker's hourly connectivity sweep, so the
worker now inserts `playbook_revision` rows too (its write allowlist and `docs/contract.md`, and the frozen
backend-erp worker copy's allowlist, list it). backend-erp's playbook routes and binding service call it for
`CREATE` / `UPDATE` / `DELETE` / `BIND` / `UNBIND`.

## `permission_utils.py` — managed playbooks (6.30.0, doc 70)

Every tenant's playbooks are operated by Uplink unless the company is approved for
self-management. The overlay is the only RBAC home of that rule; role rows, the seed and
custom roles are never touched (a custom role's `playbooks.*` rows come back to life on
approval).

| Name | Behaviour |
|---|---|
| `MANAGED_PERMISSIONS` | `playbooks.create` / `.read` / `.update` / `.delete` |
| `PLAYBOOKS_MANAGED_DETAIL` | the 403 body `{"code": "PLAYBOOKS_MANAGED", "message": "Uplink administra los playbooks de esta empresa."}` |
| `denied_permissions(user)` | `MANAGED_PERMISSIONS` for a user of a company that is not self-managed; empty for a staff actor, a company-less user (superadmin) or a self-managed company |
| `PermissionChecker.has_permission` | denies a denied name, and `playbooks.*` while anything is denied, **before** the `*` wildcard: a tenant ADMIN loses the four names too |
| `PermissionChecker.get_user_permissions` | a non-wildcard set minus the denied names and `playbooks.*`; `{'*'}` stays `{'*'}` (callers read the exceptions from `denied_permissions`) |
| `PermissionChecker.get_user_by_id_with_roles` | also `joinedload(User.company)`, so the overlay costs no extra query |
| `require_permission` | an overlay denial answers 403 `PLAYBOOKS_MANAGED_DETAIL`; every other denial keeps the generic text |

`playbooks_self_managed` is defined in `provisioning_gates.py` and re-exported here.

**Staff actor (doc 70 §5.1).** A superadmin edits one tenant's playbooks by sending
`X-Uplink-Act-Company: <company uuid>` (`ACT_COMPANY_HEADER`). `require_permission` resolves it
after the active check, so every existing endpoint works unchanged:

| Name | Behaviour |
|---|---|
| `STAFF_PERMISSIONS` | `MANAGED_PERMISSIONS` + `provisioning.read`, `device_types.read`, `inventory_items.read`, `service_plans.read`, `clients.read`, `client_services.read`. Never `provisioning.create/execute/cancel`, `acs_devices.action`, `device_credentials.*`, or any client/service/plan/billing/order/user write |
| `SELF_MANAGED_STAFF_DENIED` / `staff_permissions(company)` | on a self-managed company staff lose `playbooks.create/update/delete` (read-only); else the full `STAFF_PERMISSIONS` |
| `StaffActor(user, company)` | `is_staff_actor = True`; `company` / `company_id` are the tenant's, everything else (`id`, `email`, …) delegates to the ORM superadmin, so rows record the superadmin's id. Never added to a session |
| `resolve_staff_actor(db, request, user)` | header absent or blank → None; user not an **active, company-less** `is_super_admin` → None (the header is ignored, the caller acts as themselves); a header that is not a UUID or names no company → 404 `COMPANY_NOT_FOUND_DETAIL`. Sets span attributes `uplink.staff_actor` / `uplink.act_company_id` |
| `require_permission` | with an actor: returns it when the permission is in `staff_permissions(company)`; 403 `SELF_MANAGED_TENANT_DETAIL` for the three names on a self-managed company; else the generic 403 |
| `get_user_permissions(actor)` / `denied_permissions(actor)` | `staff_permissions(company)` / empty |

## Related packages

| Path | Purpose |
|---|---|
| `dependencies/db.py` | `get_db` FastAPI session dependency (rollback + close) |
| `dependencies/audit.py` | `get_client_ip` (6.39.0, audit #99): trusts `X-Forwarded-For` only when the direct peer is inside env `TRUSTED_PROXY_CIDRS` (comma list, default empty = trust nothing; invalid entries logged and skipped), then takes the right-most hop that is not itself a trusted proxy; `X-Real-IP` is ignored. Without the env, audit IPs are the direct peer (the Railway edge) — safe, just less useful |
| `middleware/logging_middleware.py` | `LoggingMiddleware` — request-ID + JWT-context + duration ASGI middleware. Also reads the `X-Uplink-Client` marker (doc 68 §3.4): `client_marker()` keeps the trimmed, lower-cased value only if it is in `CLIENT_MARKERS` (`{"mcp"}`), else `None`, and passes it as `set_request_context(client=)`. Telemetry, not security: the marker grants nothing (JWT + RBAC are unchanged); it only lets `create_run` record `MCP` instead of `USER`. **Token redaction (6.39.0, audit #43):** every logged path goes through `redact_path(path)` (the segment after each `/validate/` becomes `***` — auth-erp password_reset / invitations / email_confirmation links) and the logged query through `redact_query(params)` (values of `token`, `code`, `signature`, `key`, `password`, case-insensitive, become `***`). Both helpers live in `utils/logging_utils.py` (re-exported here) so `utils/exception_handlers.py` logs `redact_path(request.url.path)` too. OTEL's own `http.target` attribute is not touched here (the backends exclude or hook `/validate/` spans) |
| `constants/roles.py` | `Roles` ADMIN/VIEWER/COLLECTOR/TECHNICIAN |

## Connections to Other Components

- **auth-erp** and **backend-erp** import these utilities directly
- **JWT utilities**: auth-erp issues tokens; both backends validate with the
  shared `SECRET_KEY`
- **Workflow engine**: fired by backend-erp after CRM/ISP entity mutations
- **Audit utilities**: called by mutation endpoints in both services

## Environment Variables

- `SECRET_KEY`, `ENVIRONMENT`, `ACCESS_TOKEN_EXPIRE` (min), `REFRESH_TOKEN_EXPIRE` (s), `MOBILE_ACCESS_TOKEN_EXPIRE` (min) — `jwt_utils.py`
- `POSTGRES_*` / `DATABASE_URL` / `DB_URL` — anything touching the DB (via `database.py`)
- `EMAIL_PROVIDER`, `SMTP_USE_TLS` — email service (see [email-service.md](email-service.md))


### `acs_bootstrap.py`

**Registration follows management (doc 73):** `provisioning_runs._plan_checks` ensures the CPE's registration on every live run whose plan has a `tr069` step — through `acs_values(ensure=True)` when a playbook reads `{{acs.*}}`, else through `ensure_cpe_registration` alone (tenants whose ONUs learn the ACS URL out of band, e.g. DHCP option 43). Teardown purposes (SUSPENSION, DEPROVISION) never register. Dry runs and preflight write nothing; a live preflight raises the same `ACS_NOT_CONFIGURED` / `ACS_SERIAL_CLAIMED` refusals so lifecycle callers see them before their status write.

The `acs.*` namespace (doc 42 §9.7, doc 42c §5): values an OLT step pushes to the CPE over OMCI that no playbook author may type. `acs` is **not** in `RESOLVER_NAMESPACES`; backend-erp's worker loads the values at claim and merges them **in memory** (never `job.variables`, `frames` or logs).

| Name | Behaviour |
|---|---|
| `ACS_KEYS` | `url`, `inform_password`, `cr_username`, `cr_password` (the two passwords are secret-named: masked, filters refused). Only `url`/`inform_password` come from here; `cr_username`/`cr_password` are random per child, generated by backend-erp's worker in memory and discarded (founder round 4: the ACS cannot reach a CPE's connection-request URL, ACS tasks ride the 60 s periodic inform; the pair is pushed only because the OLT syntax / LAN hardening wants one) |
| `ACS_TOKEN`, `reads_acs(defs)` | `\{\{\s*acs\.` — does any definition / step list read the namespace |
| `ACS_DRIVERS`, `uses_tr069(defs)` | doc 73 §3.2 — does any step anywhere in these definitions use an ACS driver (`tr069`, `connection_request`) |
| `acs_serial(item)` | The serial the device informs the ACS with: `normalize(item.tr069_serial or item.serial_number)` (strip + uppercase, `''` if neither) |
| `ensure_cpe_registration(db, company_id, serial, *, item_id=None)` | doc 73 §3.1 — the tenant's registration of the CPE serial (with `item_id`: the item's `acs_serial`, `serial` is only a fallback). The item's own row is repointed when the serial changed; a quarantine row (company + item NULL) holding the serial is adopted; stale same-item row deleted; matching is case-insensitive (`upper(serial_number)`); created when absent (`created_by_user_id` NULL), `inventory_item_id` stamped when empty. Idempotent. `ACS_NOT_CONFIGURED` (no serial) / `ACS_SERIAL_CLAIMED`. Needs no ACS URL or inform password |
| `registration_conflict(db, company_id, serial, *, item_id=None)` | doc 73 §3.3 — read-only twin: `ACS_SERIAL_CLAIMED` when another tenant or a non-adoptable quarantine row holds the serial, else `None` |
| `acs_url(settings)` | `provisioning_settings.acs_base_url` when set, else env `GENIEACS_CWMP_PUBLIC_URL` (Backend **and** ProvisionWorker carry it) |
| `acs_values(db, company_id, serial, *, item_id=None, ensure=False) -> {key: value}` | Raises `ResolutionError` `ACS_NOT_CONFIGURED` (no URL, no/unreadable inform credential, no CPE serial), `ACS_SERIAL_CLAIMED` (the normalized serial is registered to another tenant **or quarantined** — the same rule as `POST /acs/registrations`' 409), `ACS_VALUE_UNSAFE` (a value outside `[A-Za-z0-9_.:/+-]{1,128}`). Returns `{url, inform_password}`. `ensure=True` creates/claims the tenant's registration (tags the device for the ACS) and stamps `inventory_item_id`; `ensure=False` writes nothing |


### tt1 additions (6.48.0)

- `utils/task_status.py`: CANCELLED is sticky in `derive_status` and in neither `OPEN_STATUSES` nor `ASSIGNMENT_STATUSES`.
- `utils/workflow_events.EVENT_NAMES` += `task.cancelled` (notification/outbox only, not a workflow trigger).
- `utils/provisioning_resolution.service_variables(cs, target_plan=None)` / `resolve_provisioning(..., target_plan=None)`: see `old_plan.*` in [playbook-language.md](playbook-language.md).


### Delegated chat tokens (ul1, 6.51.0, SG-06)

- `jwt_utils.create_access_token(user, expires_minutes=None, sid=None, extra_claims=None)`: extra claims merge into the payload (the gateway's token carries `ch="telegram"`); `RESERVED_CLAIMS` (`id`, `roles`, `company_id`, `is_super_admin`, `type`, `sid`, `exp`) raise `ValueError`.
- `logging_utils.request_channel_context` / `request_channel()`: the request's `ch` claim; `clear_request_context()` resets it. `sessions.check_session` sets it on EVERY authenticated request (None for a plain token), so it never carries over; it is set by an async dependency and is visible in sync endpoints (they run in a copy of the context).
- `audit_utils.create_audit_log`: when a channel is set, `details` gains `via` (`{"via": "telegram"}`).
- `permission_utils`: `BOT_DENIED_PERMISSIONS` (`payments.void.approve`, `payments.refund`, `cash_sessions.review`), `BOT_DENIED_PREFIXES` (`users.`, `roles.`, `integrations.`), `CHANNEL_NOT_ALLOWED_DETAIL` (`{"code": "CHANNEL_NOT_ALLOWED", "message": ...}`), `channel_denies(name)`. `PermissionChecker.has_permission` returns False for them while a channel is set (the single choke point, so `require_all_permissions`, `require_any_permission`, `assert_office` and inline checks are covered); `require_permission` answers 403 `CHANNEL_NOT_ALLOWED`; `dependencies.auth.get_admin_user` refuses any delegated token with the same 403.
