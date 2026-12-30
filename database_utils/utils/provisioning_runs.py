"""Service-path provisioning runs (doc 35 §5).

Lives in models-utils, not backend-erp, for the same reason
provisioning_resolution does: the workflow engine's ENQUEUE_PROVISIONING path
opens runs too, and the engine cannot import backend-erp. Import direction is
strictly downward.

A run is the container; each configured device gets its own child job. Children
are created LAZILY, one at a time, in `plan` order, so at most one child of a
run is QUEUED or RUNNING at any moment. Two consequences worth stating plainly:

- No new ProvisioningJobStatus value was needed. A "BLOCKED" state would have
  had to be understood by every status consumer across three services and the
  automations run list.
- Producers never lock. Every child is inserted with device_lock_key NULL;
  only the worker's claim writes the lock (provisioning-concurrency fix). A
  lock written at INSERT made the commit that recorded child N's outcome fail
  whenever child N+1's device was busy with another run or a probe (the
  2026-10-06 incident). The worker's claim skips a child whose device is held.
- Every run-row write goes through advance_run, which locks the run row and
  no-ops on a terminal run or a stale/duplicate advance, so a late settle can
  never resurrect a finished run or queue a child twice.

Engine v2 (doc 42 §5-§8): the plan is phase-major — every device's
PRECONDITIONS, then CONFIGURATION, then VERIFICATION, in order_for_purpose
(ACTIVATION, DEPROVISION and CPE_SWAP root -> leaf, every other purpose
leaf -> root — TOP_DOWN_PURPOSES) — one entry and one child per
(device, phase). A precondition failure ends the run with nothing changed; a
configuration or verification failure APPENDS one ROLLBACK entry per device
that ran a step, in reverse configuration order, each running that playbook's
own rollback (append_rollback). Every child executes the definition snapshot
in frames["definitions"], never the live row. close_run is the only writer of
a terminal run status and emits RUN_CLOSED (doc 42 §6.5; outbox since R2). Office
actions: revert_run ("Revertir") and retry_rollback ("Reintentar reversión").
A retry after a failure is a NEW run on the same key (create_or_get_run).

Gates (doc 43 §5.6): a live create_run refuses with ProvisioningGateError
(utils/provisioning_gates.py: kill switch, device-type opt-out, dry-run gate)
before it writes anything, so every producer is gated here, the workflow
engine included. Routers still check first (enforce_gates_for) so they can
refuse before a status write; this is the backstop. Rollback, revert and
rollback-retry children never pass through create_run and stay exempt.
"""

from __future__ import annotations

import json
import re
import secrets as _secrets
import uuid
from dataclasses import asdict
from datetime import timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

import sqlalchemy as sa
from loguru import logger
from opentelemetry import trace
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database_utils.models.auth import Company
from database_utils.models.isp import (
    PHASE_CONFIGURATION,
    PHASE_PRECONDITIONS,
    PHASE_ROLLBACK,
    PHASE_VERIFICATION,
    PURPOSE_ACTIVATION,
    PURPOSE_CPE_SWAP,
    PURPOSE_DEPROVISION,
    PURPOSE_REACTIVATION,
    PURPOSE_SUSPENSION,
    TEARDOWN_PURPOSES,
    ClientService,
    DeviceActionLog,
    InventoryItem,
    Playbook,
    ProvisioningJob,
    ProvisioningJobStatus,
    ProvisioningRun,
    ProvisioningRunMode,
    ProvisioningTrigger,
)
from database_utils.schemas.playbook import (
    CLI_DRIVERS,
    MANUAL_DRIVER,
    NO_UNDO_DRIVERS,
    SECRET_ALPHABET,
    SESSION_PROBE_STEP,
    WARN_STEP,
    job_steps,
    normalize_definition,
)
from database_utils.utils import crypto, playbook_expr
from database_utils.utils.acs_bootstrap import (
    ACS_SERIAL_CLAIMED,
    acs_values,
    ensure_cpe_registration,
    reads_acs,
    reads_acs_cr,
    registration_conflict,
    uses_tr069,
)
from database_utils.utils.logging_utils import request_client
from database_utils.utils.provisioning_gates import (
    ProvisioningGateError,
    may_stamp_dry_run,
    run_gate_failures,
)
from database_utils.utils.playbook_template import input_problem
from database_utils.utils.provisioning_events import RUN_CLOSED, emit_event
from database_utils.utils.provisioning_resolution import (
    ResolutionError,
    ResolvedNode,
    ResolvedProvisioning,
    input_key,
    resolve_provisioning,
    used_by_another_client,
)
from database_utils.utils.timezone_utils import make_aware_gt, now_gt

# Statuses in which a run (or job) is still live. Must mirror the predicate on
# uq_provisioning_run_company_idem — if these disagree, the dedupe check and
# the unique index disagree, and one of them starts raising IntegrityError.
IN_FLIGHT = (
    ProvisioningJobStatus.QUEUED,
    ProvisioningJobStatus.RUNNING,
    ProvisioningJobStatus.PENDING_INFORM,
    ProvisioningJobStatus.PENDING_MANUAL,   # doc 42d, zm1
)

TERMINAL_OK = (ProvisioningJobStatus.SUCCEEDED,)


# A run with no in-flight child is only "stranded" once it has been quiet this
# long; younger ones may still have a settle in progress.
STRANDED_RUN_GRACE = timedelta(seconds=30)
# ...and one quiet for longer than this is not simply advanced: the reaper
# repairs a fresh stranding within a minute, so anything older would configure
# the next device from a plan resolved long ago. Engine v2 (doc 42 §8.4): a run
# stranded in PRECONDITIONS (or a legacy / dry run) is closed FAILED, one in
# CONFIGURATION / VERIFICATION enters ROLLBACK (the safe direction), and one in
# ROLLBACK keeps advancing.
STRANDED_RUN_MAX_AGE = timedelta(hours=1)

# Run outcome codes (doc 42 §6.3), run.error_code.
PRECONDITION_FAILED = "PRECONDITION_FAILED"
CONFIGURATION_FAILED = "CONFIGURATION_FAILED"
VERIFICATION_FAILED = "VERIFICATION_FAILED"
CANCELLED = "CANCELLED"
STRANDED_RUN_EXPIRED = "STRANDED_RUN_EXPIRED"
ROLLBACK_INCOMPLETE = "ROLLBACK_INCOMPLETE"
REVERTED = "REVERTED"
NO_ROLLBACK_DEFINED = "NO_ROLLBACK_DEFINED"
# Run-warning code (doc 67): a best-effort step applied in a run that rolled back.
WARN_STEP_NOT_UNDONE = "WARN_STEP_NOT_UNDONE"

# Guided runs (doc 50): bounds of run.guided_timeout_seconds, the deadline of
# each guided pause. ClientServiceProvisionIn validates the same range.
GUIDED_TIMEOUT_MIN = 300
GUIDED_TIMEOUT_MAX = 14400
GUIDED_TIMEOUT_DEFAULT = 1800

# Per-step attempt budget by phase (doc 42 §8.2.3). A child's max_attempts
# (the claim-time backstop) is this times its step count.
PHASE_MAX_ATTEMPTS = {
    PHASE_PRECONDITIONS: 3,
    PHASE_CONFIGURATION: 3,
    PHASE_VERIFICATION: 3,
    PHASE_ROLLBACK: 5,
}
_FORWARD_PHASES = (PHASE_PRECONDITIONS, PHASE_CONFIGURATION, PHASE_VERIFICATION)

class RunNotRevertible(Exception):
    """409 RUN_NOT_REVERTIBLE from revert_run / retry_rollback (doc 42 §7.6)."""

    code = "RUN_NOT_REVERTIBLE"

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def run_idempotency_key(client_service_id, purpose: str, dry_run: bool = False,
                        precheck: bool = False) -> str:
    """Stable key for "this service, this purpose, this mode" — the ONE key
    every producer uses (manual /provision, the lifecycle hooks, the workflow
    engine's default), so they dedupe against each other instead of racing.

    DEPROVISION is the bare `deprovision-{id}`: that is literally what the
    retired 'service-removal' workflow template composes, so a still-active
    copy dedupes against the native lifecycle run instead of opening a second
    one. Every other purpose keeps a purpose suffix so a queued ACTIVATION
    cannot block a SUSPENSION. A dry run gets `-dry` so it never collides with
    (or blocks) the live run it precedes. A PRECHECK (`precheck=True`, T3)
    gets `-precheck` instead, so it neither blocks nor dedupes against a dry run.
    """
    if str(purpose).upper() == PURPOSE_DEPROVISION:
        key = f"deprovision-{client_service_id}"
    else:
        key = f"path-provision-{client_service_id}-{purpose.lower()}"
    if precheck:
        return key + "-precheck"
    return key + "-dry" if dry_run else key


# A queued run of one undoes what the other did.
_OPPOSITE = {PURPOSE_SUSPENSION: PURPOSE_REACTIVATION, PURPOSE_REACTIVATION: PURPOSE_SUSPENSION}


def _dedupe(db: Session, company_id, key: str) -> Tuple[Optional[ProvisioningRun], str]:
    """(the in-flight run a request with `key` joins, the key a new run takes).

    Runs of one service execute in order. A SUSPENSION asked for while an older
    SUSPENSION and then a REACTIVATION are in flight must run after both:
    joining the older one would leave the service reactivated. So a run with an
    opposite run queued behind it is not joined, and the new run takes
    `<key>-after-<opposite run id>` (the unique index still holds the bare key).
    """
    run = db.execute(
        sa.select(ProvisioningRun).where(
            ProvisioningRun.company_id == company_id,
            sa.or_(ProvisioningRun.idempotency_key == key,
                   ProvisioningRun.idempotency_key.startswith(f"{key}-after-", autoescape=True)),
            ProvisioningRun.status.in_(IN_FLIGHT),
        ).order_by(ProvisioningRun.created_at.desc(), ProvisioningRun.id.desc())
    ).scalars().first()
    if run is None or run.dry_run or run.purpose not in _OPPOSITE:
        return run, key
    undone_by = db.execute(
        sa.select(ProvisioningRun.id).where(
            ProvisioningRun.client_service_id == run.client_service_id,
            ProvisioningRun.purpose == _OPPOSITE[run.purpose],
            ProvisioningRun.dry_run.is_(False),
            ProvisioningRun.status.in_(IN_FLIGHT),
            sa.or_(ProvisioningRun.created_at > run.created_at,
                   sa.and_(ProvisioningRun.created_at == run.created_at, ProvisioningRun.id > run.id)),
        ).order_by(ProvisioningRun.created_at.desc(), ProvisioningRun.id.desc()).limit(1)
    ).scalar()
    return (run, key) if undone_by is None else (None, f"{key}-after-{undone_by}")


def find_in_flight_run(
    db: Session, company_id, idempotency_key: str
) -> Optional[ProvisioningRun]:
    if not idempotency_key:
        return None
    return _dedupe(db, company_id, idempotency_key)[0]


def _child_variables(run: ProvisioningRun, item_id: str) -> Dict[str, Any]:
    """shared | device — one flat dict, exactly what the renderer expects.

    The renderer contract (doc 33) is that `variables` is a flat dict whose keys
    are the whole dotted strings. Splitting the frames on the run and merging
    them here keeps that contract intact while letting `device.*` differ per
    node.
    """
    frames = run.frames or {}
    merged = dict(frames.get("shared") or {})
    merged.update((frames.get("device") or {}).get(str(item_id)) or {})
    return merged


# --------------------------------------------------------------------- plan

# Purposes that run top-down, root -> leaf (core router -> OLT -> CPE).
TOP_DOWN_PURPOSES = frozenset({PURPOSE_ACTIVATION, PURPOSE_DEPROVISION, PURPOSE_CPE_SWAP})


def order_for_purpose(steps: List[ResolvedNode], purpose: str,
                      definitions: Optional[Dict[str, Dict[str, Any]]] = None) -> List[ResolvedNode]:
    """Configuration order. `steps` is resolved.steps, leaf -> root.
    PB-30 (T3): when a playbook of the path declares `run_order`, that wins
    over the purpose default (`definitions` = playbook id -> definition):
    any `core_first` -> root -> leaf, else any `edge_first` -> leaf -> root;
    `core_first` wins a conflict.
    ACTIVATION runs top-down so the service exists upstream before the CPE's
    last steps need it (founder 2026-10-17); DEPROVISION runs top-down so the
    PPPoE session is cut before the ONU leaves the OLT and the ACS (CSR's
    deprovision order, founder 2026-10-19); CPE_SWAP runs top-down so the
    old unit is released upstream before the new one is authorized (doc 53
    DC8). Every other purpose keeps
    leaf -> root (CPE -> OLT -> core, founder 2026-10-12)."""
    declared = {(definitions or {}).get(str(n.playbook_id), {}).get("run_order") for n in steps}
    if "core_first" in declared:
        return list(reversed(steps))
    if "edge_first" in declared:
        return list(steps)
    return list(reversed(steps)) if purpose in TOP_DOWN_PURPOSES else list(steps)


def _needs_probe(definition: Dict[str, Any], cpe_not_up_yet: bool) -> bool:
    """The implicit preflight session probe (doc 42 §6.4). A best-effort CLI
    step (on_failure "warn", doc 67) never implies it: a hard probe on an
    offline ONU would fail the whole run, which the warn step exists to avoid."""
    if cpe_not_up_yet:
        return False
    if not any(s.get("driver") in CLI_DRIVERS and s.get("on_failure") != WARN_STEP
               for key in ("configuration", "verification")
               for s in definition.get(key) or []):
        return False
    pre = definition.get("preconditions") or []
    return not (pre and pre[0].get("driver") in CLI_DRIVERS)


def _precheck_runs(step: Dict[str, Any]) -> bool:
    """Mirrors the worker's _precheck_allowed: read_only, ping and the probe run."""
    return (bool(step.get("read_only")) or step.get("driver") == "ping"
            or step.get("name") == SESSION_PROBE_STEP)


def _step_labels(steps: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    # doc 42d §4.3: a manual step's plan entry carries kind "manual" (the
    # progress view copies it to the step row); other entries are unchanged.
    return [{"name": s.get("name"), "label": s.get("label") or s.get("name")}
            | ({"kind": MANUAL_DRIVER} if s.get("driver") == MANUAL_DRIVER else {})
            for s in steps]


def _plan_entry(node: ResolvedNode, phase: str, steps: List[Dict[str, Any]],
                probe: bool = False) -> Dict[str, Any]:
    entry = {
        "item_id": str(node.item_id),
        "playbook_id": str(node.playbook_id),
        # playbook_version is the dry-run stamping key (doc 42 §9.2).
        "playbook_version": node.playbook_version,
        "category_key": (node.category_key or "").lower(),
        "device_label": node.device_label,
        "phase": phase,
        "steps": _step_labels(steps),
    }
    if probe:
        entry["probe"] = True
    return entry


def definition_for(run: ProvisioningRun, playbook_id: Any) -> Dict[str, Any]:
    """The normalized definition snapshot a run child executes (doc 42 §6.1);
    never the live playbook row."""
    return ((run.frames or {}).get("definitions") or {}).get(str(playbook_id)) or {}


def _collect_specs(ordered: List[ResolvedNode], definitions: Dict[str, Dict[str, Any]]):
    """Secrets shared across the plan, and the output-key collision check
    (doc 42 §6.1, §9.4)."""
    secret_specs: Dict[str, Dict[str, Any]] = {}
    output_owner: Dict[str, str] = {}
    for node in ordered:
        d = definitions[str(node.playbook_id)]
        for spec in d.get("secrets") or []:
            stable = bool(spec.get("stable"))
            spec = {"key": spec.get("key"), "length": spec.get("length", 12)}
            prior = secret_specs.get(spec["key"])
            if prior and {k: prior[k] for k in spec} != spec:
                raise ResolutionError(
                    "SECRET_SPEC_CONFLICT",
                    f"Two playbooks on this path declare the secret '{spec['key']}' differently")
            # `stable` is ORed across the path, never a conflict: a path where
            # only some playbooks are converted must keep working.
            secret_specs[spec["key"]] = spec | {"stable": stable or bool(prior and prior["stable"])}
        for out in d.get("outputs") or []:
            owner = output_owner.setdefault(out.get("key"), str(node.item_id))
            if owner != str(node.item_id):
                raise ResolutionError(
                    "OUTPUT_KEY_CONFLICT",
                    f"Two devices on this path publish the output '{out.get('key')}'")
    return secret_specs


def generate_secret(length: int) -> str:
    return "".join(_secrets.choice(SECRET_ALPHABET) for _ in range(length))


def _encrypt_secrets(run_id, company_id, specs: Dict[str, Dict[str, Any]],
                     preset: Optional[Dict[str, str]] = None):
    preset = preset or {}
    values = {key: preset[key] if key in preset else generate_secret(spec["length"])
              for key, spec in specs.items()}
    try:
        return crypto.encrypt_secret(json.dumps(values), company_id, run_id)
    except crypto.CredentialCryptoError as exc:
        raise ResolutionError(
            "SECRETS_KEY_UNAVAILABLE",
            "This path generates secrets but no encryption key is configured") from exc


def decrypt_run_secrets(run: ProvisioningRun) -> Dict[str, str]:
    """{key: value} of the run's generated secrets ({} when none). Callers must
    never log or persist the result (doc 42 §10.2)."""
    if not run.secrets_ciphertext:
        return {}
    return json.loads(crypto.decrypt_secret(
        run.secrets_ciphertext, run.secrets_dek_wrapped, run.secrets_kek_id,
        run.company_id, run.id))


_STABLE_LOOKBACK = 20   # newest runs of a service searched for a stable value


def _renders_secret(step: Any, key: str) -> bool:
    return bool(re.search(r"\{\{[^}]*\bsecret\." + re.escape(key) + r"\b", json.dumps(step)))


def _declares_secret(definition: Dict[str, Any], key: str) -> bool:
    return any(x.get("key") == key for x in definition.get("secrets") or [])


def _reached_router(db: Session, run: ProvisioningRun, key: str) -> bool:
    """True when a non-CPE CONFIGURATION child of `run` ran a step that renders
    {{secret.<key>}}: the value reached the device the ONU authenticates
    against. The CPE is the path entry at position 0 (a child's run_position
    is a plan index, not a hop count: top-down purposes run the CPE later)."""
    cpe = next((e.get("item_id") for e in run.path or [] if e.get("position") == 0), None)
    defs = (run.frames or {}).get("definitions") or {}
    for job in db.execute(sa.select(ProvisioningJob).where(
            ProvisioningJob.run_id == run.id,
            ProvisioningJob.phase == PHASE_CONFIGURATION)).scalars():
        if str(job.inventory_item_id) == str(cpe):
            continue
        steps = {x.get("name"): x for x in (defs.get(str(job.playbook_id)) or {}).get("configuration") or []}
        if any(_renders_secret(steps[n], key) for n in ran_steps(job) if n in steps):
            return True
    return False


def _stable_values(db: Session, client_service: ClientService, specs: Dict[str, Dict[str, Any]],
                   definitions: Dict[str, Dict[str, Any]], ordered: List[ResolvedNode],
                   *, lock: bool) -> Tuple[Dict[str, str], Dict[str, Dict[str, Any]]]:
    """PB-07: (preset values, sources) for the secrets this service keeps.

    A key is stable when this path marks it `stable` OR the service's newest run
    carrying it recorded it in frames.secret_sources (sticky: an unconverted
    playbook cannot quietly rotate it). The value is the newest one a run held
    AND pushed to a non-CPE device (evidence "router"), else the newest one
    held at all ("latest"). Only the chosen run is decrypted. Never generates
    over a stored value: an unreadable or invalid one raises
    SERVICE_SECRET_UNREADABLE. With no stored value it generates one only when
    this run's plan also renders it on a non-CPE node, else raises
    SERVICE_SECRET_NOT_STORED (an ONU-only run must not invent a PPPoE password).
    `sources` never holds a value. Lock-then-read assumes READ COMMITTED.
    """
    if not specs:
        return {}, {}
    if lock:  # the row cpe_swap and client_services already lock: no new lock order
        db.get(ClientService, client_service.id, with_for_update=True)
    rows = db.execute(
        sa.select(ProvisioningRun.id, ProvisioningRun.created_at, ProvisioningRun.purpose,
                  ProvisioningRun.frames["secret_sources"])
        .where(ProvisioningRun.company_id == client_service.company_id,
               ProvisioningRun.client_service_id == client_service.id,
               ProvisioningRun.dry_run.is_(False),
               ProvisioningRun.secrets_ciphertext.is_not(None))
        .order_by(ProvisioningRun.created_at.desc(), ProvisioningRun.id.desc())
        .limit(_STABLE_LOOKBACK)).all()
    history = [(rid, at, purpose, ss if isinstance(ss, dict) else {}) for rid, at, purpose, ss in rows]
    values: Dict[str, str] = {}
    sources: Dict[str, Dict[str, Any]] = {}
    for key, spec in specs.items():
        if not (spec.get("stable") or any(key in ss for *_x, ss in history)):
            continue
        holders: List[ProvisioningRun] = []
        for rid, _at, _purpose, ss in history:
            run = db.get(ProvisioningRun, rid)
            defs = (run.frames or {}).get("definitions") or {}
            if key in ss or any(_declares_secret(d, key) for d in defs.values()):
                holders.append(run)
        chosen = next((r for r in holders if _reached_router(db, r, key)), None)
        evidence = "router"
        if chosen is None and holders:
            chosen, evidence = holders[0], "latest"
        if chosen is not None:
            try:
                value = decrypt_run_secrets(chosen).get(key)
            except (crypto.CredentialCryptoError, ValueError, TypeError) as exc:
                raise ResolutionError("SERVICE_SECRET_UNREADABLE",
                                      f"The stored value of '{key}' for this service cannot be read") from exc
            if (not isinstance(value, str) or not 8 <= len(value) <= 63
                    or set(value) - set(SECRET_ALPHABET)):
                raise ResolutionError("SERVICE_SECRET_UNREADABLE",
                                      f"The stored value of '{key}' for this service is not valid")
            values[key] = value
            sources[key] = {"source": "reused", "stable": True, "from_run_id": str(chosen.id),
                            "from_run_at": chosen.created_at.isoformat(),
                            "from_purpose": chosen.purpose, "evidence": evidence}
        elif any(n.position != 0 and any(
                _renders_secret(st, key)
                for st in definitions[str(n.playbook_id)].get("configuration") or [])
                for n in ordered):
            sources[key] = {"source": "generated", "stable": True}
        else:
            raise ResolutionError(
                "SERVICE_SECRET_NOT_STORED",
                f"This service has no stored '{key}' and this run does not configure the router, "
                "so it cannot create one")
    return values, sources


def _queue_child(db: Session, run: ProvisioningRun, position: int) -> Optional[ProvisioningJob]:
    """Create and queue the child at `position`, or None if the plan is done."""
    plan = run.plan or []
    if position >= len(plan):
        return None
    entry = plan[position]
    item_id = entry["item_id"]
    phase = entry.get("phase")
    max_attempts = 3
    if phase is not None:
        steps = job_steps(definition_for(run, entry["playbook_id"]), phase,
                          probe=bool(entry.get("probe")))
        max_attempts = PHASE_MAX_ATTEMPTS[phase] * max(1, len(steps))
        run.phase = phase
    job = ProvisioningJob(
        id=uuid.uuid4(),
        company_id=run.company_id,
        playbook_id=uuid.UUID(entry["playbook_id"]),
        client_service_id=run.client_service_id,
        inventory_item_id=uuid.UUID(item_id),
        variables=_child_variables(run, item_id),
        dry_run=run.dry_run,
        # Derived from the run's key so a child is still individually unique
        # under uq_provisioning_job_company_idem.
        idempotency_key=(
            f"{run.idempotency_key}#{position}" if run.idempotency_key else None
        ),
        triggered_by=run.triggered_by,
        triggered_by_user_id=run.triggered_by_user_id,
        # Never locked at INSERT: the worker's claim takes the device lock.
        device_lock_key=None,
        run_id=run.id,
        run_position=position,
        phase=phase,
        max_attempts=max_attempts,
        status=ProvisioningJobStatus.QUEUED,
    )
    db.add(job)
    db.flush()
    return job


_INPUT_REF = re.compile(r"[ \t]*input\.([a-z][a-z0-9_]*)")


def _read_only_inputs(definitions: Dict[str, Dict[str, Any]]) -> Dict[str, set]:
    """playbook id -> the `input.<key>`s its read_only preconditions reference:
    the only inputs a PRECHECK judges (it has no inputs of its own, D3)."""
    out: Dict[str, set] = {}
    for pid, d in definitions.items():
        keys = set()
        for step in d.get("preconditions") or []:
            if not (isinstance(step, dict) and step.get("read_only")):
                continue
            for text in playbook_expr.strings(step):
                for m in playbook_expr.TOKEN_SHAPE.finditer(text):
                    ref = _INPUT_REF.match(m.group("body"))
                    if ref:
                        keys.add(ref.group(1))
        out[pid] = keys
    return out


def _input_errors(definitions: Dict[str, Dict[str, Any]], provided: Dict[str, Any],
                  only: Optional[Dict[str, set]] = None):
    """input_problem over every declared variable on the plan, one entry per
    key (`only` = playbook id -> the keys to judge, for a PRECHECK)."""
    errors: Dict[str, Dict[str, Any]] = {}
    for pid, d in definitions.items():
        for var in d.get("variables") or []:
            key = var.get("key")
            if only is not None and key not in only.get(pid, ()):
                continue
            code = input_problem(var, provided.get(input_key(key), provided.get(key)))
            if code and key not in errors:
                errors[key] = {"code": code, "key": key, "playbook_id": pid,
                               "detail": f"input '{key}' is {'missing' if code == 'MISSING_INPUT' else 'invalid'}"}
    return list(errors.values())


def _plan_checks(db: Session, client_service: ClientService, resolved: ResolvedProvisioning,
                 purpose: str, *, ensure: bool, provided: Optional[Dict[str, Any]] = None,
                 dry_run: bool = False, precheck: bool = False):
    """(ordered, definitions, secret_specs) plus every plan-wide refusal that
    needs the snapshotted definitions: SECRET_SPEC_CONFLICT,
    OUTPUT_KEY_CONFLICT (§9.4), a live CPE_SWAP's OLD_CPE_IN_USE (its old unit
    serves another client by now), a live run's MISSING_INPUT / INVALID_INPUT
    (input_problem over `provided`; a dry run gets «input.k» stand-ins
    instead) and, when a definition reads {{acs.*}}, the ACS checks of §9.7
    (ensure=True also ensures the CPE's registration). With ensure and a
    `tr069` step but no {{acs.*}}, only the registration (doc 73 §3.2).

    `precheck` (T3, a dry run that touches the real device) judges only the
    inputs its read_only steps reference and skips the whole ACS block: it
    resolves, mints and registers nothing. A definition's `run_order` (PB-30)
    is applied here, so the definitions are loaded before the order."""
    definitions: Dict[str, Dict[str, Any]] = {}
    for node in resolved.steps:
        pid = str(node.playbook_id)
        if pid not in definitions:
            pb = db.get(Playbook, node.playbook_id)
            definitions[pid] = normalize_definition(dict((pb.definition if pb else None) or {}))
    ordered = order_for_purpose(list(resolved.steps), purpose, definitions)
    definitions = {str(n.playbook_id): definitions[str(n.playbook_id)] for n in ordered}
    secret_specs = _collect_specs(ordered, definitions)
    if precheck:
        errors = _input_errors(definitions, provided or {}, only=_read_only_inputs(definitions))
        if errors:
            raise ResolutionError(errors[0]["code"], "playbook inputs refused", errors=errors)
        return ordered, definitions, secret_specs
    if not dry_run and purpose == PURPOSE_CPE_SWAP:
        old_id = resolved.shared_variables.get("old_cpe.item_id")
        old = db.get(InventoryItem, uuid.UUID(str(old_id))) if old_id else None
        if old is not None and used_by_another_client(db, old, client_service):
            detail = f"The replaced CPE {old.serial_number} now serves another client; this run would cut them"
            raise ResolutionError("RESOLUTION_FAILED", detail, errors=[{
                "code": "OLD_CPE_IN_USE", "item_id": str(old.id), "detail": detail}])
    if not dry_run:
        errors = _input_errors(definitions, provided or {})
        if errors:
            raise ResolutionError(errors[0]["code"], "playbook inputs refused", errors=errors)
    cpe = next((n for n in resolved.path if n.position == 0), None)
    if reads_acs(definitions.values()):
        # The values are checked and discarded: the worker reloads them. Only
        # a live run (ensure) mints the stored CR pair, and only when a
        # definition reads {{acs.cr_*}} (T3, FD-F1).
        acs_values(db, client_service.company_id, cpe.serial_number if cpe else None,
                   item_id=cpe.item_id if cpe else None, ensure=ensure,
                   cr=reads_acs_cr(definitions.values()))
    elif purpose not in TEARDOWN_PURPOSES and uses_tr069(definitions.values()):
        # doc 73 §3.2: the run talks to the ACS even though no playbook pushes
        # its URL (DHCP option 43 tenants). Without the registration the device
        # is never tagged and every tr069 step ends DEVICE_NOT_FOUND. Teardown
        # purposes never register (a CPE leaving service must not claim its
        # serial). preflight / live checks raise the same refusals without
        # writing, so lifecycle callers see them before their status write.
        serial = cpe.serial_number if cpe else None
        if ensure:
            ensure_cpe_registration(db, client_service.company_id, serial,
                                    item_id=cpe.item_id if cpe else None)
        elif not dry_run:
            if not (serial or "").strip():
                raise ResolutionError("ACS_NOT_CONFIGURED",
                                      "The service's CPE has no serial number to register in the ACS")
            if registration_conflict(db, client_service.company_id, serial,
                                     item_id=cpe.item_id if cpe else None):
                raise ResolutionError(ACS_SERIAL_CLAIMED,
                                      f"The CPE serial {serial} is registered in the ACS outside this company "
                                      "(another tenant or quarantine)")
    return ordered, definitions, secret_specs


def preflight_run(db: Session, client_service: ClientService, resolved: ResolvedProvisioning,
                  purpose: str, dry_run: bool = False,
                  provided: Optional[Dict[str, Any]] = None) -> None:
    """create_run's plan-wide refusals with NO write (doc 42 §9.4, §9.7), for
    a caller that must refuse before it mutates anything (the lifecycle
    endpoints write the service status before they open the run). Raises the
    same ResolutionError codes create_run would, SECRETS_KEY_UNAVAILABLE
    included, and MISSING_INPUT / INVALID_INPUT judged on `provided` (the
    caller's extra_variables; a live preflight without them refuses a plan
    that declares a required input)."""
    ordered, definitions, secret_specs = _plan_checks(
        db, client_service, resolved, purpose, ensure=False, provided=provided or {}, dry_run=dry_run)
    if secret_specs and not dry_run:
        # PB-07: SERVICE_SECRET_UNREADABLE / _NOT_STORED refuse here, before any status write.
        _stable_values(db, client_service, secret_specs, definitions, ordered, lock=False)
        _encrypt_secrets(uuid.uuid4(), client_service.company_id, {})


def effective_trigger(t: ProvisioningTrigger) -> ProvisioningTrigger:
    """The trigger to store (doc 68 §3.4): MCP when a USER-triggered row is
    created inside a request marked `X-Uplink-Client: mcp`, else `t`
    unchanged. The swap only ever turns USER into MCP, so the header cannot
    forge any other value."""
    if t is ProvisioningTrigger.USER and request_client() == "mcp":
        return ProvisioningTrigger.MCP
    return t


def create_run(
    db: Session,
    client_service: ClientService,
    purpose: str = PURPOSE_ACTIVATION,
    dry_run: bool = False,
    triggered_by: ProvisioningTrigger = ProvisioningTrigger.USER,
    triggered_by_user_id=None,
    idempotency_key: Optional[str] = None,
    extra_variables: Optional[Dict[str, Any]] = None,
    resolution: Optional[ResolvedProvisioning] = None,
    mode: str = ProvisioningRunMode.AUTOMATIC.value,
    guided_timeout_seconds: Optional[int] = GUIDED_TIMEOUT_DEFAULT,
    staff_actor: bool = False,
) -> ProvisioningRun:
    """Resolve the path and open a run with only its first child queued.

    `staff_actor` (doc 70 §5.4) records, once, that a superadmin acting on
    the company opened the run; only such a dry run (or a self-managed
    tenant's) stamps `last_dry_run_version` (`_finish_dry_run`).

    `mode` / `guided_timeout_seconds` (doc 50) are stored on the run (a None
    timeout means GUIDED_TIMEOUT_DEFAULT); an
    unknown mode or a timeout outside GUIDED_TIMEOUT_MIN..MAX raises
    ValueError before anything is resolved or written. A dry run keeps the
    stored mode but never pauses (the executor's call).

    `resolution` may be passed by a caller that already resolved (the manual
    endpoint resolves first so it can 422 with the error list before touching
    anything); otherwise it is resolved here. Either way it is resolved EXACTLY
    ONCE per run — the frames and the definitions are snapshotted so later
    children cannot silently follow a path or a playbook edit the operator
    never saw.

    Engine v2 (doc 42 §6.1): `plan` is phase-major — every device's
    PRECONDITIONS, then CONFIGURATION, then VERIFICATION, each in
    order_for_purpose — one entry per (device, phase) that has steps, plus the
    implicit session probe. A dry run also plans every device's ROLLBACK, in
    reverse configuration order, and never branches. Secrets declared by the
    plan are generated and encrypted here (non-dry only), before anything is
    inserted.

    Raises ResolutionError even when `resolution` is passed: the plan-wide
    checks need the snapshotted definitions, so SECRET_SPEC_CONFLICT,
    OUTPUT_KEY_CONFLICT, SECRETS_KEY_UNAVAILABLE and a live run's
    MISSING_INPUT / INVALID_INPUT (declared inputs judged on the shared frame,
    extra_variables included; errors[] names each key) come from here, not
    from resolve_provisioning. Callers map it to 422 like a resolution failure.

    A definition that reads {{acs.*}} (doc 42 §9.7) also raises
    ACS_NOT_CONFIGURED / ACS_SERIAL_CLAIMED / ACS_VALUE_UNSAFE, and a non-dry
    run ensures the CPE's acs_device_registration before any child exists; a
    dry run writes no registration. A non-dry run whose definitions read
    {{acs.cr_*}} also mints the CPE's stored connection-request pair, once
    (T3, FD-F1: acs_bootstrap.cr_credentials); a dry run and a PRECHECK never
    mint, never ensure a registration and skip the whole ACS block.

    `mode="PRECHECK"` (T3, «Revisión en vivo») forces `dry_run=True`, enforces
    only the enable gates, plans ONLY the PRECONDITIONS entries (+ the probe),
    judges only the inputs its read_only steps reference, seals no secrets and
    raises ResolutionError PRECHECK_EMPTY when there is nothing to run.

    A live run whose path fails a provisioning gate raises
    ProvisioningGateError (doc 43 §5.6) before anything is written.

    `triggered_by` is stored through effective_trigger (USER becomes MCP in an
    MCP-marked request; doc 68 §3.4) and copied to every child; the current
    span gets `provisioning.trigger` / `provisioning.run_id`.
    """
    mode = ProvisioningRunMode(mode).value  # ValueError on an unknown mode
    if guided_timeout_seconds is None:  # ClientServiceProvisionIn's "run default"
        guided_timeout_seconds = GUIDED_TIMEOUT_DEFAULT
    if not GUIDED_TIMEOUT_MIN <= guided_timeout_seconds <= GUIDED_TIMEOUT_MAX:
        raise ValueError(
            f"guided_timeout_seconds must be {GUIDED_TIMEOUT_MIN}-{GUIDED_TIMEOUT_MAX}, "
            f"got {guided_timeout_seconds}")
    precheck = mode == ProvisioningRunMode.PRECHECK.value
    if precheck:
        dry_run = True  # a PRECHECK is a dry run that executes its read-only steps live
    # A PRECHECK resolves with live semantics: its forced dry_run must not let
    # old_cpe.* stand in for a swap that was never recorded (OLD_CPE_NOT_SET).
    resolved = resolution or resolve_provisioning(
        db, client_service, purpose, dry_run=dry_run and not precheck)
    gate_errors = run_gate_failures(db, resolved, dry_run, precheck=precheck)
    if gate_errors:
        raise ProvisioningGateError(gate_errors)

    shared = dict(resolved.shared_variables)
    if extra_variables:
        shared.update(extra_variables)

    ordered, definitions, secret_specs = _plan_checks(
        db, client_service, resolved, purpose, ensure=not dry_run,
        provided=shared, dry_run=dry_run, precheck=precheck)

    bring_up = purpose not in TEARDOWN_PURPOSES
    plan: List[Dict[str, Any]] = []
    for phase in _FORWARD_PHASES:
        for node in ordered:
            d = definitions[str(node.playbook_id)]
            probe = phase == PHASE_PRECONDITIONS and _needs_probe(d, bring_up and node.position == 0)
            if precheck and phase == PHASE_PRECONDITIONS:
                first = (d.get("preconditions") or [{}])[0]
                # A leading CLI step that is not read_only is skipped, so the
                # probe is what proves connectivity.
                probe = probe or (first.get("driver") in CLI_DRIVERS and not first.get("read_only"))
            steps = job_steps(d, phase, probe=probe)
            if precheck and not any(_precheck_runs(s) for s in steps):
                continue  # nothing here the worker would execute
            if steps:
                plan.append(_plan_entry(node, phase, steps, probe))
    if precheck:
        # Only the preconditions (and the probe) exist in a PRECHECK: nothing
        # is configured, so there is nothing to verify or roll back.
        plan = [e for e in plan if e["phase"] == PHASE_PRECONDITIONS]
        if not plan:
            raise ResolutionError("PRECHECK_EMPTY",
                                  "Este servicio no tiene revisiones para este propósito")
    elif dry_run:
        for node in reversed(ordered):
            steps = job_steps(definitions[str(node.playbook_id)], PHASE_ROLLBACK)
            if steps:
                plan.append(_plan_entry(node, PHASE_ROLLBACK, steps))

    run_id = uuid.uuid4()
    sealed = (None, None, None)
    sources: Dict[str, Dict[str, Any]] = {}
    if secret_specs and not dry_run:
        preset, sources = _stable_values(db, client_service, secret_specs, definitions, ordered, lock=True)
        sealed = _encrypt_secrets(run_id, client_service.company_id, secret_specs, preset)

    run = ProvisioningRun(
        id=run_id,
        company_id=client_service.company_id,
        client_service_id=client_service.id,
        purpose=purpose,
        dry_run=dry_run,
        mode=mode,
        guided_timeout_seconds=guided_timeout_seconds,
        status=ProvisioningJobStatus.QUEUED,
        phase=plan[0]["phase"] if plan else None,
        path=[asdict(n) | {"item_id": str(n.item_id),
                           "device_type_id": str(n.device_type_id),
                           "playbook_id": str(n.playbook_id) if n.playbook_id else None}
              for n in resolved.path],
        plan=plan,
        frames={
            "shared": shared,
            "device": {str(k): v for k, v in resolved.device_variables.items()},
            "definitions": definitions,
            # Where each stable secret came from (PB-07); never a value.
            **({"secret_sources": sources} if sources else {}),
        },
        secrets_ciphertext=sealed[0],
        secrets_dek_wrapped=sealed[1],
        secrets_kek_id=sealed[2],
        idempotency_key=idempotency_key
        or run_idempotency_key(client_service.id, purpose, dry_run, precheck),
        triggered_by=effective_trigger(triggered_by),
        triggered_by_user_id=triggered_by_user_id,
        staff_actor=staff_actor,
    )
    db.add(run)
    db.flush()

    span = trace.get_current_span()
    if span.is_recording():
        span.set_attribute("provisioning.trigger", run.triggered_by.value)
        span.set_attribute("provisioning.run_id", str(run.id))
        if sources:  # counts only, never a value
            span.set_attribute("provisioning.stable_secrets.reused",
                               sum(v["source"] == "reused" for v in sources.values()))
            span.set_attribute("provisioning.stable_secrets.generated",
                               sum(v["source"] == "generated" for v in sources.values()))

    _queue_child(db, run, 0)
    return run


# --------------------------------------------------------------------- closing

def close_run(db: Session, run: ProvisioningRun, status: ProvisioningJobStatus,
              error_code: Optional[str] = None, error: Optional[str] = None) -> None:
    """The ONLY writer of a terminal run status (doc 42 §6.5). Sets status,
    finished_at and (when given) error_code / error, then — for a non-dry run —
    emits one RUN_CLOSED `provisioning_event` in the same transaction
    (worker split R2; it replaced the in-process RUN_CLOSED_LISTENERS).
    The payload records the status / error_code this close wrote, since a
    run can close more than once (revert, rollback retry). backend-erp's
    event consumer classifies and settles it."""
    run.status = status
    if error_code is not None:
        run.error_code = error_code
    if error is not None:
        run.error = error
    run.finished_at = now_gt()
    db.flush()
    if not run.dry_run:
        emit_event(db, RUN_CLOSED, run=run,
                   payload={"status": run.status.value, "error_code": run.error_code})


def _merge_outputs(run: ProvisioningRun, job: ProvisioningJob, entry: Dict[str, Any]) -> None:
    """job.log.outputs -> run.outputs, last writer per (item_id, key); on every
    terminal child, success or not (a broken reading still shows, ok=false)."""
    outs = (job.log or {}).get("outputs") or []
    if not outs:
        return
    merged = list(run.outputs or [])
    for out in outs:
        row = dict(out) | {"item_id": entry["item_id"], "position": job.run_position,
                           "category_key": entry.get("category_key")}
        merged = [o for o in merged
                  if (o.get("item_id"), o.get("key")) != (row["item_id"], row.get("key"))]
        merged.append(row)
    run.outputs = merged


def _add_warnings(run: ProvisioningRun, rows: List[Dict[str, Any]]) -> None:
    """Append run warnings, last writer per (item_id, step) (doc 67 §4.5)."""
    if not rows:
        return
    merged = list(run.warnings or [])
    for row in rows:
        merged = [w for w in merged
                  if (w.get("item_id"), w.get("step")) != (row.get("item_id"), row.get("step"))]
        merged.append(row)
    run.warnings = merged


def _merge_warnings(run: ProvisioningRun, job: ProvisioningJob, entry: Dict[str, Any]) -> None:
    """job.log.warnings (best-effort steps that WARNED) -> run.warnings, rows
    {code, step, label, hint, error, item_id, device_label, position}."""
    _add_warnings(run, [
        dict(w) | {"item_id": entry["item_id"], "device_label": entry.get("device_label"),
                   "position": job.run_position}
        for w in (job.log or {}).get("warnings") or [] if isinstance(w, dict)
    ])


def _warn_names(definition: Dict[str, Any]) -> set:
    return {s.get("name") for s in definition.get("configuration") or []
            if s.get("on_failure") == WARN_STEP}


def _last_entries(job: ProvisioningJob) -> Dict[str, Dict[str, Any]]:
    """Last step-log entry per step name (a retried or resumed step appends)."""
    last: Dict[str, Dict[str, Any]] = {}
    for e in (job.log or {}).get("steps") or []:
        if isinstance(e, dict) and e.get("name") is not None:
            last.pop(e["name"], None)
            last[e["name"]] = e
    return last


def ran_steps(job: ProvisioningJob) -> List[str]:
    """Configuration steps of `job` that may have changed the device (doc 42
    §7.3, §8.2.3): ANY entry of the step SUCCEEDED, or FAILED at stage
    `command` (or an unknown stage — conservative), or is anything other than
    SKIPPED — so a step that failed at `command` and was retried counts as ran
    whatever its final outcome; plus the step interrupted by a crash
    (`log.interrupted_step`, the step NAME backend-erp's _finish copies from
    the journal before stripping it, doc 42 §8.3). An entry SKIPPED or FAILED
    at stage `connect` / `render` sent nothing, and so did a best-effort step
    WARNED at those stages (doc 67). The session probe never counts."""
    ran: List[str] = []
    for e in (job.log or {}).get("steps") or []:
        if not isinstance(e, dict):
            continue
        name = e.get("name")
        if name is None or name == SESSION_PROBE_STEP or name in ran or e.get("status") == "SKIPPED":
            continue
        stage = (e.get("detail") or {}).get("stage")
        if e.get("status") in ("FAILED", "WARNED") and stage in ("connect", "render"):
            continue
        ran.append(name)
    name = (job.log or {}).get("interrupted_step")
    if isinstance(name, str) and name != SESSION_PROBE_STEP and name not in ran:
        ran.append(name)
    return ran


def _label_of(entry: Dict[str, Any], name: Optional[str]) -> Optional[str]:
    for s in entry.get("steps") or []:
        if s.get("name") == name:
            return s.get("label") or name
    return name


def _failed_steps(job: ProvisioningJob, entry: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [
        {"device": entry.get("device_label"),
         "step": e.get("label") or _label_of(entry, name),
         "code": e.get("code") or (e.get("detail") or {}).get("code"),
         "display": e.get("display")}
        for name, e in _last_entries(job).items() if e.get("status") == "FAILED"
    ]


def _failure_text(job: ProvisioningJob, entry: Dict[str, Any]) -> str:
    """"<device> · <step label>: <display>" for the step that failed (doc 42
    §6.3). Falls back to the step's code, never its raw `error`: run.error
    reaches the technician (§11.2) and a driver error can carry hosts, ports
    or rendered expectations; the raw error stays in jobs[].log (office)."""
    failed = _failed_steps(job, entry)
    if failed:
        f = failed[-1]
        return f"{f['device']} · {f['step']}: {f['display'] or f['code'] or job.status.value}"
    return f"{entry.get('device_label')}: {(job.log or {}).get('code') or job.status.value}"


# --------------------------------------------------------------------- rollback

def _children(db: Session, run: ProvisioningRun) -> List[ProvisioningJob]:
    return db.execute(
        sa.select(ProvisioningJob).where(ProvisioningJob.run_id == run.id)
        .order_by(ProvisioningJob.run_position)
    ).scalars().all()


def _plan_rollback(db: Session, run: ProvisioningRun, items: Optional[Iterable[str]] = None):
    """(touched, entries, no_rollback) for the run's CONFIGURATION children
    (doc 42 §7.1): touched = items with a non-empty ran_steps, in reverse
    configuration order; entries = the ROLLBACK plan entries to append, in the
    same order except that devices undone only by hand go last;
    no_rollback = touched items that changed the device but have no rollback.
    Best-effort steps (on_failure "warn", doc 67) are never undone, so they
    are left out of ran_steps here: a device whose only ran steps are warn
    steps is not touched."""
    wanted = None if items is None else {str(i) for i in items}
    plan = run.plan or []
    cfg = [j for j in _children(db, run)
           if (plan[j.run_position].get("phase") if j.run_position < len(plan) else None)
           == PHASE_CONFIGURATION]
    touched, entries, by_hand, no_rollback = [], [], [], []
    for job in sorted(cfg, key=lambda j: j.run_position, reverse=True):
        entry = plan[job.run_position]
        if wanted is not None and entry["item_id"] not in wanted:
            continue
        d = definition_for(run, entry["playbook_id"])
        warn = _warn_names(d)
        ran = [n for n in ran_steps(job) if n not in warn]
        if not ran:
            continue
        touched.append(entry["item_id"])
        rollback = d.get("rollback") or []
        if not rollback:
            drivers = {s.get("name"): s.get("driver") for s in d.get("configuration") or []}
            if not all(drivers.get(name) in NO_UNDO_DRIVERS for name in ran):
                no_rollback.append(entry["item_id"])
            continue
        steps = []
        for s in _step_labels(rollback):
            undoes = next((r.get("undoes") for r in rollback if r.get("name") == s["name"]), None)
            steps.append(s | {"skip": True} if undoes and undoes not in ran else s)
        if all(s.get("skip") for s in steps):
            continue
        # Never hold the OLT and router undo behind a person (doc 88). Only
        # manual undos move: one that must reach the ONU runs while the OLT
        # still carries it.
        skipped = {s["name"] for s in steps if s.get("skip")}
        manual = all(r.get("driver") == "manual" for r in rollback if r.get("name") not in skipped)
        (by_hand if manual else entries).append(
            {k: v for k, v in entry.items() if k not in ("probe",)}
            | {"phase": PHASE_ROLLBACK, "steps": steps, "ran_steps": ran})
    return touched, entries + by_hand, no_rollback


def _record_rollback(run: ProvisioningRun, entries: List[Dict[str, Any]],
                     no_rollback: List[str]) -> None:
    frames = dict(run.frames or {})
    state = dict(frames.get("rollback") or {})
    state["no_rollback"] = sorted(set(state.get("no_rollback") or []) | set(no_rollback))
    frames["rollback"] = state
    run.frames = frames
    if entries:
        run.plan = list(run.plan or []) + entries


def append_rollback(db: Session, run: ProvisioningRun,
                    items: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """The one builder of ROLLBACK entries (doc 42 §7.6): computes ran_steps per
    item from the CONFIGURATION children, appends one entry per device needing
    rollback in reverse configuration order, devices undone only by hand last
    (reassigning `plan`, the forward plan stays a stable prefix), and records NO_ROLLBACK_DEFINED devices.
    `items` limits it to those item ids (the rollback retry). Returns the
    appended entries; the caller queues the first."""
    _, entries, no_rollback = _plan_rollback(db, run, items)
    _record_rollback(run, entries, no_rollback)
    db.flush()
    return entries


def _set_cause(run: ProvisioningRun, code: str, error: Optional[str]) -> None:
    frames = dict(run.frames or {})
    frames["rollback"] = {"cause_code": code, "cause_error": error, "no_rollback": []}
    run.frames = frames
    run.error_code = code
    run.error = error


def _rollback_incomplete_text(run: ProvisioningRun, details: List[Dict[str, Any]]) -> str:
    cause = ((run.frames or {}).get("rollback") or {}).get("cause_error") or ""
    return f"{cause}\n{json.dumps(details, ensure_ascii=False, default=str)}".strip()


def _close_after_rollback_planned(db: Session, run: ProvisioningRun,
                                  entries: List[Dict[str, Any]],
                                  no_rollback: List[str]) -> Optional[ProvisioningJob]:
    """Queue the first appended entry, or close at once when none was needed."""
    if entries:
        run.phase = PHASE_ROLLBACK
        run.status = ProvisioningJobStatus.RUNNING
        return _queue_child(db, run, len(run.plan) - len(entries))
    if no_rollback:
        details = [{"device": _item_label(run, i), "code": NO_ROLLBACK_DEFINED}
                   for i in no_rollback]
        close_run(db, run, ProvisioningJobStatus.FAILED, ROLLBACK_INCOMPLETE,
                  _rollback_incomplete_text(run, details))
    else:
        close_run(db, run, ProvisioningJobStatus.ROLLED_BACK)
    return None


def _item_label(run: ProvisioningRun, item_id: str) -> Optional[str]:
    return next((e.get("device_label") for e in run.plan or [] if e.get("item_id") == item_id),
                item_id)


def _enter_rollback(db: Session, run: ProvisioningRun, code: str, error: Optional[str],
                    cancelled: bool = False) -> Optional[ProvisioningJob]:
    """A forward failure (doc 42 §6.3): the outcome follows the rollback SET.
    (a) nothing ran anywhere -> FAILED / CANCELLED, devices untouched;
    (b) NO_ROLLBACK_DEFINED and no entry -> FAILED / ROLLBACK_INCOMPLETE;
    (c) otherwise phase ROLLBACK and the first entry is queued."""
    _set_cause(run, code, error)
    touched, entries, no_rollback = _plan_rollback(db, run)
    _warn_not_undone(db, run)
    if not touched:
        close_run(db, run, ProvisioningJobStatus.CANCELLED if cancelled
                  else ProvisioningJobStatus.FAILED)
        return None
    _record_rollback(run, entries, no_rollback)
    return _close_after_rollback_planned(db, run, entries, no_rollback)


def _warn_not_undone(db: Session, run: ProvisioningRun) -> None:
    """A run that rolls back after a best-effort step ran: that step is not
    undone (doc 67), so the office gets a WARN_STEP_NOT_UNDONE run warning."""
    plan = run.plan or []
    rows = []
    for job in _children(db, run):
        entry = plan[job.run_position] if job.run_position < len(plan) else {}
        if entry.get("phase") != PHASE_CONFIGURATION:
            continue
        cfg = {s.get("name"): s for s in
               definition_for(run, entry["playbook_id"]).get("configuration") or []}
        for name in ran_steps(job):
            step = cfg.get(name) or {}
            if step.get("on_failure") != WARN_STEP:
                continue
            rows.append({"code": WARN_STEP_NOT_UNDONE, "step": name,
                         "label": step.get("label") or name, "hint": step.get("hint"),
                         "error": "best-effort step applied; it is not undone by the rollback",
                         "item_id": entry["item_id"], "device_label": entry.get("device_label"),
                         "position": job.run_position})
    _add_warnings(run, rows)


def _finish_rollback(db: Session, run: ProvisioningRun) -> None:
    """Last ROLLBACK entry done: ROLLED_BACK when the LATEST rollback child per
    item SUCCEEDED and no device is NO_ROLLBACK_DEFINED, else FAILED /
    ROLLBACK_INCOMPLETE with the failed steps listed (doc 42 §6.3, §7.4)."""
    plan = run.plan or []
    latest: Dict[str, ProvisioningJob] = {}
    for job in _children(db, run):
        if job.run_position < len(plan) and plan[job.run_position].get("phase") == PHASE_ROLLBACK:
            latest[plan[job.run_position]["item_id"]] = job
    no_rollback = ((run.frames or {}).get("rollback") or {}).get("no_rollback") or []
    failed = [j for j in latest.values() if j.status not in TERMINAL_OK]
    if not failed and not no_rollback:
        close_run(db, run, ProvisioningJobStatus.ROLLED_BACK)
        return
    details: List[Dict[str, Any]] = []
    for job in failed:
        entry = plan[job.run_position]
        steps = _failed_steps(job, entry) or [
            {"device": entry.get("device_label"), "step": None,
             "code": (job.log or {}).get("code") or job.status.value, "display": None}]
        details += steps
        db.add(DeviceActionLog(
            id=uuid.uuid4(), company_id=run.company_id, actor_kind="system",
            device_kind=entry.get("category_key"), device_identity=entry.get("device_label"),
            action="rollback_incomplete", provisioning_job_id=job.id,
            detail={"run_id": str(run.id), "item_id": entry["item_id"], "steps": steps},
        ))
    details += [{"device": _item_label(run, i), "code": NO_ROLLBACK_DEFINED} for i in no_rollback]
    close_run(db, run, ProvisioningJobStatus.FAILED, ROLLBACK_INCOMPLETE,
              _rollback_incomplete_text(run, details))


# --------------------------------------------------------------------- advance

def _finish_dry_run(db: Session, run: ProvisioningRun) -> None:
    jobs = _children(db, run)
    ok = bool(jobs) and all(j.status in TERMINAL_OK for j in jobs)
    close_run(db, run, ProvisioningJobStatus.SUCCEEDED if ok else ProvisioningJobStatus.FAILED)
    if not ok or run.mode == ProvisioningRunMode.PRECHECK.value:
        return  # a PRECHECK proves nothing about a playbook version: it never stamps
    # doc 70 §5.4: only a staff run or a self-managed tenant clears the gate;
    # the company is read now, at finish, so a revoke mid-run does not stamp.
    if not may_stamp_dry_run(db.get(Company, run.company_id), staff_actor=run.staff_actor):
        return
    # doc 42 §9.2: stamp only a playbook whose live version still equals the
    # version this run planned — a playbook edited mid-run was not simulated.
    for entry in run.plan or []:
        pb = db.get(Playbook, uuid.UUID(entry["playbook_id"]))
        if pb is not None and pb.version == entry.get("playbook_version"):
            pb.last_dry_run_version = pb.version
    db.flush()


def _succeed(db: Session, run: ProvisioningRun) -> None:
    close_run(db, run, ProvisioningJobStatus.SUCCEEDED)
    # The path this service was provisioned against is now the path it sits
    # on, so any re-parent drift recorded earlier is settled. A CPE_SWAP
    # re-provisions the path too (doc 53 §8.2).
    if run.purpose in (PURPOSE_ACTIVATION, PURPOSE_CPE_SWAP):
        svc = db.get(ClientService, run.client_service_id)
        if svc is not None:
            svc.path_changed_at = None
            db.flush()


def _advance_legacy(db: Session, run: ProvisioningRun, job: ProvisioningJob):
    """A plan entry without `phase` (a run opened before engine v2): any
    non-success stops the run and takes that status (the pre-v2 rule)."""
    if job.status not in TERMINAL_OK:
        close_run(db, run, job.status)
        return None
    nxt = _queue_child(db, run, (job.run_position or 0) + 1)
    if nxt is None:
        if run.dry_run:
            close_run(db, run, ProvisioningJobStatus.SUCCEEDED)
        else:
            _succeed(db, run)
    else:
        run.status = ProvisioningJobStatus.RUNNING
        db.flush()
    return nxt


def _lock_run(db: Session, run_id) -> Optional[ProvisioningRun]:
    return db.execute(
        sa.select(ProvisioningRun)
        .where(ProvisioningRun.id == run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalars().first()


def advance_run(db: Session, job: ProvisioningJob) -> Optional[ProvisioningJob]:
    """Called when a job reaches a terminal state. Returns the next child, if any.

    A standalone job (run_id NULL) is a no-op — ACS reboots and connectivity
    probes must keep behaving exactly as they did.

    Locks the run row (lock order everywhere: job row, then run row) and is a
    no-op when:
      - the run is already terminal — a late settle never resurrects it;
      - `job` is itself still in flight;
      - a later child already exists — a duplicate or stale advance (reaped
        executor, cancel racing a settle, repair_stranded_runs) queues nothing.

    Otherwise (doc 42 §6.3): merge the child's outputs into the run, then
      PRECONDITIONS  ok -> next; failed -> FAILED/PRECONDITION_FAILED, cancelled
                     -> CANCELLED; never a rollback (nothing was changed)
      CONFIGURATION / VERIFICATION  ok -> next, the last one SUCCEEDED; else
                     the run enters ROLLBACK (or closes, by the rollback set)
      ROLLBACK       any outcome -> next rollback entry; rollback continues
                     past failures; the last one decides ROLLED_BACK vs
                     ROLLBACK_INCOMPLETE
      dry run        next entry whatever the outcome; SUCCEEDED only if every
                     child succeeded
    """
    if job.run_id is None:
        return None
    run = _lock_run(db, job.run_id)
    if run is None or run.status not in IN_FLIGHT:
        return None
    if job.status in IN_FLIGHT:
        return None
    later = db.execute(
        sa.select(ProvisioningJob.id).where(
            ProvisioningJob.run_id == run.id,
            ProvisioningJob.run_position > (job.run_position or 0),
        ).limit(1)
    ).first()
    if later is not None:
        return None

    position = job.run_position or 0
    plan = run.plan or []
    entry = plan[position] if position < len(plan) else {}
    phase = entry.get("phase")
    if phase is None:
        return _advance_legacy(db, run, job)

    _merge_outputs(run, job, entry)
    _merge_warnings(run, job, entry)
    ok = job.status in TERMINAL_OK
    cancelled = job.status == ProvisioningJobStatus.CANCELLED

    # A PRECHECK stops at its first failure like a live run (nothing to undo).
    if (run.dry_run and run.mode != ProvisioningRunMode.PRECHECK.value) or ok or phase == PHASE_ROLLBACK:
        nxt = _queue_child(db, run, position + 1)
        if nxt is not None:
            run.status = ProvisioningJobStatus.RUNNING
            db.flush()
            return nxt
        if run.dry_run:
            _finish_dry_run(db, run)
        elif phase == PHASE_ROLLBACK:
            _finish_rollback(db, run)
        else:
            _succeed(db, run)
        return None

    if phase == PHASE_PRECONDITIONS:
        if cancelled:
            close_run(db, run, ProvisioningJobStatus.CANCELLED, CANCELLED)
        else:
            close_run(db, run, ProvisioningJobStatus.FAILED, PRECONDITION_FAILED,
                      _failure_text(job, entry))
        return None

    code = CANCELLED if cancelled else (
        CONFIGURATION_FAILED if phase == PHASE_CONFIGURATION else VERIFICATION_FAILED)
    return _enter_rollback(db, run, code, _failure_text(job, entry), cancelled=cancelled)


# --------------------------------------------------------------------- office actions

def in_flight_for_service(db: Session, run: ProvisioningRun) -> bool:
    """Another run for `run`'s service is still in flight (any purpose/mode)."""
    return db.execute(
        sa.select(ProvisioningRun.id).where(
            ProvisioningRun.client_service_id == run.client_service_id,
            ProvisioningRun.id != run.id,
            ProvisioningRun.status.in_(IN_FLIGHT),
        ).limit(1)
    ).first() is not None


def _later_run_for_service(db: Session, run: ProvisioningRun) -> bool:
    """A non-dry run opened on the same service after `run`: undoing `run`'s
    devices now would undo that newer state (doc 42 §7.6)."""
    return db.execute(
        sa.select(ProvisioningRun.id).where(
            ProvisioningRun.client_service_id == run.client_service_id,
            ProvisioningRun.id != run.id,
            ProvisioningRun.dry_run.is_(False),
            ProvisioningRun.created_at > run.created_at,
        ).limit(1)
    ).first() is not None


def _service_refusal(db: Session, run: ProvisioningRun) -> Optional[str]:
    if in_flight_for_service(db, run):
        return "another run for this service is in flight"
    if _later_run_for_service(db, run):
        return "a later run exists for this service"
    return None


def revert_refusal(db: Session, run: ProvisioningRun) -> Optional[str]:
    """Why `revert_run` would refuse `run` (409 RUN_NOT_REVERTIBLE reason), or
    None. The ONE guard: revert_run raises from it, and the backend's run
    `actions` (doc 48 §10.3) call it read-only to enable the button."""
    if run.dry_run:
        return "a dry run changed nothing"
    if run.status != ProvisioningJobStatus.SUCCEEDED:
        return "only a SUCCEEDED run can be reverted"
    if run.phase is None:
        return "a legacy run has no rollback snapshot"
    if run.purpose != PURPOSE_ACTIVATION:
        return (f"only an ACTIVATION run can be reverted (this one is {run.purpose}); "
                "change the service status instead")
    return _service_refusal(db, run)


def rollback_retry_refusal(db: Session, run: ProvisioningRun) -> Optional[str]:
    """Why `retry_rollback` would refuse `run`, or None (see revert_refusal)."""
    if (run.dry_run or run.status != ProvisioningJobStatus.FAILED
            or run.error_code != ROLLBACK_INCOMPLETE or run.phase is None):
        return "only a ROLLBACK_INCOMPLETE run can retry its rollback"
    return _service_refusal(db, run)


def revert_run(db: Session, run: ProvisioningRun) -> Optional[ProvisioningJob]:
    """"Revertir" a SUCCEEDED run (doc 42 §7.6): roll back every device it
    configured, through each playbook's own rollback. Returns the first
    rollback child, or None when the run closed at once (nothing to undo).
    Raises RunNotRevertible (409) unless the run is non-dry, SUCCEEDED, v2,
    an ACTIVATION, with no in-flight run on the service and no later non-dry
    run (reverting an ACTIVATION after a later SUSPENSION would undo the wrong
    state). Only ACTIVATION: reverting a SUSPENSION/DEPROVISION/REACTIVATION
    would flip the device while ClientService.status stays put — nothing here
    reconciles the service status, only install_state."""
    run = _lock_run(db, run.id)
    reason = revert_refusal(db, run)
    if reason:
        raise RunNotRevertible(reason)

    _set_cause(run, REVERTED, None)
    run.status = ProvisioningJobStatus.RUNNING
    run.phase = PHASE_ROLLBACK
    run.finished_at = None
    _, entries, no_rollback = _plan_rollback(db, run)
    _record_rollback(run, entries, no_rollback)
    return _close_after_rollback_planned(db, run, entries, no_rollback)


def retry_rollback(db: Session, run: ProvisioningRun) -> Optional[ProvisioningJob]:
    """"Reintentar reversión" of a ROLLBACK_INCOMPLETE run (doc 42 §7.6): re-run
    the rollback of the devices whose latest ROLLBACK child did not succeed
    (or never ran). error_code goes back to the original cause, so a
    successful retry ends ROLLED_BACK with it. NO_ROLLBACK_DEFINED devices are
    not retried (nothing to run): such a run ends ROLLBACK_INCOMPLETE again.
    Refused, like revert_run, while another run for the service is in flight
    or once a later non-dry run exists (a §7.7 corrective run that succeeded
    must not be undone by retrying the old rollback)."""
    run = _lock_run(db, run.id)
    reason = rollback_retry_refusal(db, run)
    if reason:
        raise RunNotRevertible(reason)

    plan = run.plan or []
    latest: Dict[str, Optional[ProvisioningJob]] = {
        e["item_id"]: None for e in plan if e.get("phase") == PHASE_ROLLBACK}
    for job in _children(db, run):
        if job.run_position < len(plan) and plan[job.run_position].get("phase") == PHASE_ROLLBACK:
            latest[plan[job.run_position]["item_id"]] = job
    items = [i for i, j in latest.items() if j is None or j.status not in TERMINAL_OK]

    state = (run.frames or {}).get("rollback") or {}
    run.error_code = state.get("cause_code") or run.error_code
    run.error = state.get("cause_error")
    run.status = ProvisioningJobStatus.RUNNING
    run.phase = PHASE_ROLLBACK
    run.finished_at = None
    entries = append_rollback(db, run, items=items) if items else []
    if entries:
        return _queue_child(db, run, len(run.plan) - len(entries))
    _finish_rollback(db, run)
    return None


def create_or_get_run(
    db: Session,
    client_service: ClientService,
    purpose: str = PURPOSE_ACTIVATION,
    dry_run: bool = False,
    idempotency_key: Optional[str] = None,
    **kw: Any,
) -> Tuple[ProvisioningRun, bool]:
    """create_run, deduped on the run key: returns (run, created).

    `**kw` goes to create_run unchanged — mode / guided_timeout_seconds
    (doc 50) included. A deduped in-flight run keeps its own mode.

    An in-flight run with the same key wins and comes back with created=False.
    The INSERT runs in a SAVEPOINT, so losing the race to a concurrent producer
    (uq_provisioning_run_company_idem) rolls back only the savepoint: the
    caller's session stays usable (a workflow execution still commits) and the
    winner's run is returned instead of a 500. Any other error propagates —
    including create_run's ResolutionError (SECRET_SPEC_CONFLICT,
    OUTPUT_KEY_CONFLICT, SECRETS_KEY_UNAVAILABLE), which callers map to 422,
    and its ProvisioningGateError (a gate that changed after the caller's own
    check), which callers map to 409 / ENQUEUE_FAILED (doc 43 §5.6).

    Re-running (doc 42 §7.7, founder Q10): both idempotency indexes are partial
    over QUEUED/RUNNING/PENDING_INFORM, so once a run is terminal the same key
    opens a NEW run — fresh resolution, snapshot and secrets (`stable` ones reused per service). A run still in
    ROLLBACK is in flight, so a retry returns it (created=False) and always
    starts from devices that are untouched or restored.
    """
    key = idempotency_key or run_idempotency_key(
        client_service.id, purpose, dry_run, precheck=kw.get("mode") == ProvisioningRunMode.PRECHECK.value)
    existing, run_key = _dedupe(db, client_service.company_id, key)
    if existing is not None:
        return existing, False
    try:
        with db.begin_nested():
            run = create_run(db, client_service, purpose=purpose, dry_run=dry_run,
                             idempotency_key=run_key, **kw)
    except IntegrityError:
        existing = find_in_flight_run(db, client_service.company_id, key)
        if existing is None:
            raise
        return existing, False
    return run, True


def repair_stranded_runs(db: Session, limit: int = 100, where=None) -> int:
    """Backstop: advance in-flight runs that have no in-flight child.

    A run strands when its child reached a terminal state but advance_run did
    not commit with it (the settle isolates it in a savepoint, so a failure
    there no longer rolls back the job's outcome). Each candidate is taken FOR
    UPDATE SKIP LOCKED — a run a settle is advancing right now is skipped — and
    repaired in its own savepoint. Only run rows are locked here, so there is no
    deadlock cycle with a settle (job row, then run row).

    A run whose last child finished more than STRANDED_RUN_MAX_AGE ago is not
    simply advanced (doc 42 §8.4): in PRECONDITIONS, or a legacy / dry run, it
    is closed FAILED/STRANDED_RUN_EXPIRED; in CONFIGURATION / VERIFICATION it
    ENTERS ROLLBACK (the safe direction) — unless its last forward entry
    already succeeded and only the final advance was lost, then it is finished
    SUCCEEDED; in ROLLBACK it keeps advancing, and
    one with nothing left to advance is closed ROLLBACK_INCOMPLETE. Returns the
    number of runs repaired; the caller commits.

    `where` (6.11.0): an extra clause on the run rows, e.g. the worker's
    `company_in_zone(ProvisioningRun.company_id, zone)` so a zoned worker only
    repairs its own tenants' runs. None = every run.
    """
    has_live_child = sa.exists().where(
        ProvisioningJob.run_id == ProvisioningRun.id,
        ProvisioningJob.status.in_(IN_FLIGHT),
    )
    runs = db.execute(
        sa.select(ProvisioningRun)
        .where(
            ProvisioningRun.status.in_(IN_FLIGHT),
            ProvisioningRun.updated_at < now_gt() - STRANDED_RUN_GRACE,
            ~has_live_child,
            *([where] if where is not None else []),
        )
        .order_by(ProvisioningRun.updated_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).scalars().all()

    repaired = 0
    for run in runs:
        run_id = run.id
        try:
            with db.begin_nested():
                last = db.execute(
                    sa.select(ProvisioningJob)
                    .where(ProvisioningJob.run_id == run_id)
                    .order_by(ProvisioningJob.run_position.desc())
                    .limit(1)
                ).scalars().first()
                if last is not None and last.status in IN_FLIGHT:
                    continue
                quiet_since = (last.finished_at if last is not None else None) or run.updated_at
                expired = make_aware_gt(quiet_since) < now_gt() - STRANDED_RUN_MAX_AGE
                if expired and run.phase == PHASE_ROLLBACK and not run.dry_run:
                    if last is None:
                        close_run(db, run, ProvisioningJobStatus.FAILED, ROLLBACK_INCOMPLETE)
                    else:
                        advance_run(db, last)
                elif (expired and not run.dry_run and last is not None
                      and last.status in TERMINAL_OK
                      and last.run_position == len(run.plan or []) - 1):
                    # Only the final advance was lost: nothing would be
                    # configured forward, so finishing carries no stale-plan risk.
                    advance_run(db, last)
                elif (expired and not run.dry_run
                      and run.phase in (PHASE_CONFIGURATION, PHASE_VERIFICATION)):
                    _enter_rollback(db, run, STRANDED_RUN_EXPIRED,
                                    "La ejecución quedó detenida más de 1 h")
                elif expired:
                    close_run(db, run, ProvisioningJobStatus.FAILED, STRANDED_RUN_EXPIRED)
                    logger.bind(run_id=str(run_id)).warning(
                        "repair_stranded_runs: STRANDED_RUN_EXPIRED, run closed FAILED")
                elif last is None:
                    if _queue_child(db, run, 0) is None:
                        # An empty plan has nothing to configure.
                        close_run(db, run, ProvisioningJobStatus.SUCCEEDED)
                else:
                    advance_run(db, last)
            repaired += 1
        except Exception:
            logger.bind(run_id=str(run_id)).exception("repair_stranded_runs: run not repaired")
    return repaired


def run_captures(db, job: ProvisioningJob) -> dict:
    """Captures of this run's EARLIER children on the same item, in plan
    order (doc 42 §6.3). The executor re-gates them before use. Moved from
    backend-erp provisioning/worker.py `_run_captures` (provisioning worker
    split, R1): the worker and the manual-step confirm both read it."""
    merged: dict = {}
    earlier = (
        db.query(ProvisioningJob)
        .filter(ProvisioningJob.run_id == job.run_id,
                ProvisioningJob.inventory_item_id == job.inventory_item_id,
                ProvisioningJob.run_position < (job.run_position or 0))
        .order_by(ProvisioningJob.run_position)
        .all()
    )
    for sibling in earlier:
        merged.update((sibling.log or {}).get("captures") or {})
    return merged


def parked_step(run: ProvisioningRun, job: ProvisioningJob) -> dict:
    """The parked step's definition (from the run's snapshot), or {}. Moved
    from backend-erp services/manual_steps.py (provisioning worker split,
    R1)."""
    steps = job_steps(definition_for(run, job.playbook_id) or {}, job.phase)
    i = job.pending_step_index
    return steps[i] if i is not None and 0 <= i < len(steps) else {}
