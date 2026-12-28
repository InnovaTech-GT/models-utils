# models-utils

Shared Python library (repo `models-utils`, pip package `database-utils`, module `database_utils` — the naming mismatch is historical and intentional) and the **schema authority** of Uplink: SQLAlchemy models, Pydantic schemas, Alembic migrations + seeds, shared utilities, the workflow engine and provisioning resolution. Not a running service.

Consumers pin it by commit SHA (`database-utils @ git+https://github.com/InnovaTech-GT/models-utils.git@<sha>`): `backend-erp`, `auth-erp` and `provisioning-worker`. `cron-erp` does not import it. Wiki: [docs/README.md](docs/README.md), [CODEBASE_INDEX.md](CODEBASE_INDEX.md).

## Commands

```bash
pip install -e . -r requirements-dev.txt          # editable + test deps (pytest-asyncio required)
pytest -v                                         # in-memory SQLite; needs placeholder POSTGRES_* env (conftest sets ENVIRONMENT=test for the JWT dev key); tests/pg skip unless PG_TEST_URL
alembic revision --autogenerate -m "description"  # needs a reachable DB env
```

## Migrations

Branch names are `{type}/{feature-id}/models-{description}`. The migration cycle is the **erp-migration** skill; the push order against Railway is in the workspace CLAUDE.md. Locally the compose `migrate` service (this repo's `Dockerfile`, used for nothing else) runs `alembic upgrade head` + seeds; `.github/workflows/migrate.yml` does it on Railway (push to `develop` → development DB, `main` → production DB).

- Every model change ships with an Alembic revision, and every seed change ships with a (possibly no-op) revision, because `migrate.yml` is path-filtered on `alembic/**`.
- Bump `version` in `setup.cfg` (not `pyproject.toml`, which only holds build config) for non-trivial changes.
- Additive changes are safe once consuming code is ready; destructive ones (drop/rename) need all consuming code in production first, because the prod migration runs the moment `main` merges.
- Not every migration is reversible: `c1e_install_actions` (`ALTER TYPE ... ADD VALUE`), `iv1_insights_v2` (refuses while a `LINE` chart exists), `ng2_topology_drop` (raises `NotImplementedError` on purpose) and `ld1_legacy_drop`; `tr1_transport_axis` downgrades but is not a true inverse (`network_access.name` is synthesised, `mgmt_subnets` is lost).
- Seeds must be idempotent (ON CONFLICT / upsert) so SaaS-admin edits converge.
- Test changes from `backend-erp` and `auth-erp` before publishing a new SHA, since both break on schema drift.

## Gotchas

- **DB triggers and plpgsql live only in their Alembic revision, never in SQLAlchemy metadata**, because every consuming service's tests build schemas with SQLite `create_all`, which cannot parse plpgsql or the PG `~` operator. This covers `trg_inventory_item_graph_guard`, `trg_inventory_item_detach_guard`, `trg_network_link_parent_sync`/`trg_inventory_item_link_sync`, `nc1b_device_audit_trigger` and the purpose-format CHECKs.
- `network_graph.MAX_PATH_DEPTH` (32) is hand-kept in sync with the same constant inside `trg_inventory_item_graph_guard`; if they diverge the trigger wins and traversal raises `PATH_TOO_DEEP` on paths the DB accepted.
- `traffic_5m` is partitioned per day only in its revision (SQLite builds a plain table); call `utils/traffic_partitions.ensure_traffic_5m_partitions` before inserting.
- Import direction is strictly downward: backends import models-utils, never the reverse. Logic the workflow engine needs (e.g. provisioning resolution) lives here, not in backend-erp.
- Shared provisioning code must stay pure: `playbook_*`, `provisioning_codes`, `genieacs_nbi`, `connectivity`, `provisioning_jobs`, `provisioning_events` are imported by the API and the worker, so never import fastapi, backend-erp or worker code there, and keep `import re2` / `import httpx` inside the function (neither is in `install_requires`). A gate refusal is `ProvisioningGateError`, never `HTTPException`. Renderer changes need a models-utils release because preview and execution share one renderer.
- The worker never runs business code: a state change that needs a backend follow-on emits a `provisioning_event` in the same transaction (`emit_event`, never commit), and a new kind needs a backend handler in the same repin.
- `ClientService.status` writes emit `workflow_event` rows through a `@validates` hook; bulk `UPDATE`s bypass it, so use ORM assignment for status writes.
- The two token regexes in `provisioning_resolution.py` fail open: adding a variable namespace without adding it to `_DEVICE_VARIABLE_PATTERN` downgrades a fatal resolution error into a half-configured customer. Change them in the same commit; an unparseable `computed` block counts as referencing everything.
- Playbook definitions are never read raw: go through `schemas.playbook.normalize_definition`, and a run child executes `run.frames["definitions"]`, not the live row. A new `PlaybookStep` field must also be added to the phase-placement rules in `PlaybookDefinition`, or `model_dump()` drops it on save.
- `driver: manual` jobs park `PENDING_MANUAL`; anything listing in-flight statuses must use `provisioning_runs.IN_FLIGHT` (and the three partial-unique predicates of `zm1`), never a hand-written tuple.
- Every worker query that picks up company-scoped work must filter through `provisioning_jobs.company_in_zone(col, zone)` (`repair_stranded_runs(where=...)` too), because a worker that skips it fights over tenants it cannot reach (`company.provisioning_zone`).
- Run creation never locks (`device_lock_key` NULL); only backend-erp's worker claim does.
- `alembic/env.py` gates the ISP seed on the `client_service` table; `isp_seed.DEVICE_CATEGORIES` rows are 7-wide since `dc1_category_trim`.
