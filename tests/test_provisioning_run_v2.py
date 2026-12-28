"""Engine v2 run state machine (doc 42 §5, §6, §7, §8.4, §10.2).

The seeded plant (conftest) is CORE-1 (router) -> OLT-1 -> SPL-1 -> SPL-2 ->
ONT-1; this module rebinds the three ACTIVATION playbooks to v2 definitions
shaped like the CSR ones (doc 42b): the OLT and the router are CLI devices with
preconditions, verification and an undoes-gated rollback; the ONU is one
simulator step with no rollback. Job outcomes are written by hand, the way
backend-erp's executor writes job.log.
"""
import base64
import json
import os
from datetime import timedelta

import pytest
import sqlalchemy as sa

from database_utils.models.isp import (
    PURPOSE_ACTIVATION,
    PURPOSE_CPE_SWAP,
    PURPOSE_DEPROVISION,
    PURPOSE_REACTIVATION,
    PURPOSE_SUSPENSION,
    DeviceActionLog,
    ProvisioningEvent,
    ProvisioningJob,
    ProvisioningRun,
)
from database_utils.models.isp import (
    ProvisioningJobStatus as S,
)
from database_utils.schemas.playbook import SESSION_PROBE_STEP
from database_utils.utils import provisioning_runs as pr
from database_utils.utils.provisioning_events import RUN_CLOSED
from database_utils.utils.provisioning_resolution import (
    ResolutionError,
    ResolvedNode,
    resolve_provisioning,
)
from database_utils.utils.provisioning_runs import (
    RunNotRevertible,
    advance_run,
    append_rollback,
    close_run,
    create_or_get_run,
    create_run,
    decrypt_run_secrets,
    order_for_purpose,
    preflight_run,
    ran_steps,
    repair_stranded_runs,
    retry_rollback,
    revert_refusal,
    revert_run,
    rollback_retry_refusal,
)
from database_utils.utils.timezone_utils import now_gt


def _cli(name, driver="telnet", **kw):
    return {"name": name, "label": name.upper(), "driver": driver, "template": f"run {name}"} | kw


OLT = {
    "preconditions": [_cli("onu-visible")],
    "configuration": [_cli("authorize"), _cli("vlan", idempotent=True)],
    "verification": [_cli("power", capture=[{"key": "rx_power", "regex": "(-?\\d+)",
                                             "type": "number", "min": -27, "max": -8}])],
    "rollback": [_cli("unvlan", undoes="vlan"), _cli("unauthorize", undoes="authorize")],
    "outputs": [{"key": "rx_power", "label": "Potencia", "value": "{{capture.rx_power}}",
                 "unit": "dBm", "audience": ["technician", "office"]}],
}
ROUTER = {
    # no preconditions: the session probe is implied (doc 42 §6.4)
    "configuration": [_cli("add", driver="ssh")],
    "verification": [_cli("listed", driver="ssh")],
    "rollback": [_cli("remove", driver="ssh", undoes="add")],
    "outputs": [{"key": "client_ip", "label": "IP", "value": "10.1.4.84",
                 "audience": ["office"]}],
}
ONU = {"configuration": [{"name": "noop", "driver": "simulator", "template": "ok"}]}


@pytest.fixture(autouse=True)
def partial_idem_indexes(db):
    """SQLite builds the two idempotency indexes WITHOUT their Postgres
    predicate; rebuild them partial so a terminal run frees its key, as on PG."""
    for table, name in (("provisioning_run", "uq_provisioning_run_company_idem"),
                        ("provisioning_job", "uq_provisioning_job_company_idem")):
        db.execute(sa.text(f"DROP INDEX {name}"))
        db.execute(sa.text(
            f"CREATE UNIQUE INDEX {name} ON {table} (company_id, idempotency_key) "
            "WHERE idempotency_key IS NOT NULL AND status IN ('QUEUED','RUNNING','PENDING_INFORM','PENDING_MANUAL')"))


@pytest.fixture()
def csr(db, plant):
    for key, definition in (("olt", OLT), ("router", ROUTER), ("onu", ONU)):
        plant.playbooks[f"{key}-activation"].definition = definition
    db.flush()
    return plant


def _children(db, run):
    return db.execute(sa.select(ProvisioningJob).where(ProvisioningJob.run_id == run.id)
                      .order_by(ProvisioningJob.run_position)).scalars().all()


def _entry(name, status="SUCCEEDED", stage="command", code="COMMAND_REJECTED", **kw):
    e = {"name": name, "status": status} | kw
    if status == "FAILED":
        e["detail"] = {"stage": stage, "code": code}
        e["code"] = code
    return e


def _settle(db, job, status=S.SUCCEEDED, steps=None, **log):
    job.status = status
    job.finished_at = now_gt()
    names = [s["name"] for s in job_definition_steps(db, job)]
    if steps is None:
        steps = [_entry(n, "SUCCEEDED" if status == S.SUCCEEDED else "FAILED") for n in names]
    job.log = {"steps": steps} | log
    db.flush()
    return advance_run(db, job)


def job_definition_steps(db, job):
    run = db.get(ProvisioningRun, job.run_id)
    return run.plan[job.run_position]["steps"]


def _drive(db, run, fail_at=None, **kw):
    """Succeed every child until position `fail_at`, which fails with kw."""
    job = _children(db, run)[0]
    while job is not None:
        if job.run_position == fail_at:
            return _settle(db, job, kw.pop("status", S.FAILED), **kw)
        job = _settle(db, job)
    return None


def _shape(run):
    return [(e["phase"], e["category_key"]) for e in run.plan]


@pytest.fixture()
def listener(db):
    """The RUN_CLOSED outbox rows close_run wrote, in id order, as
    (run_id, status, error_code) — what the old in-process listener saw."""
    def closed():
        rows = db.execute(sa.select(ProvisioningEvent).where(ProvisioningEvent.kind == RUN_CLOSED)
                          .order_by(ProvisioningEvent.id)).scalars().all()
        return [(e.run_id, S(e.payload["status"]), e.payload["error_code"]) for e in rows]
    return closed


@pytest.fixture()
def keks(monkeypatch):
    monkeypatch.setenv("CREDENTIALS_KEKS", json.dumps({"k1": base64.b64encode(os.urandom(32)).decode()}))
    monkeypatch.setenv("CREDENTIALS_ACTIVE_KEK_ID", "k1")


# ------------------------------------------------------------------- ordering

def _nodes(*positions):
    return [ResolvedNode(position=p, item_id=p, serial_number=None, mac_address=None,
                         device_type_id=None, device_type_name=str(p), category_key=None,
                         category_tier=None, mgmt_host=None, mgmt_port=None)
            for p in positions]


@pytest.mark.parametrize("purpose,expected", [
    (PURPOSE_ACTIVATION, [4, 3, 0]),
    (PURPOSE_REACTIVATION, [0, 3, 4]),
    ("CUSTOM_THING", [0, 3, 4]),
    (PURPOSE_SUSPENSION, [0, 3, 4]),
    (PURPOSE_DEPROVISION, [4, 3, 0]),
    (PURPOSE_CPE_SWAP, [4, 3, 0]),
])
def test_order_for_purpose(purpose, expected):
    assert [n.position for n in order_for_purpose(_nodes(0, 3, 4), purpose)] == expected


def test_cpe_swap_runs_top_down():
    cpe, olt, core = _nodes(0, 3, 4)
    assert order_for_purpose([cpe, olt, core], "CPE_SWAP") == [core, olt, cpe]


def test_cpe_swap_success_clears_path_changed_at(db, csr):
    csr.bind_cpe_swap()
    csr.swap_event({"swap": True})
    csr.service.path_changed_at = now_gt()
    db.flush()
    run = create_run(db, csr.service, PURPOSE_CPE_SWAP)
    _drive(db, run)
    assert run.status == S.SUCCEEDED
    db.refresh(csr.service)
    assert csr.service.path_changed_at is None


def test_cpe_swap_run_is_not_revertible(db, csr):
    csr.bind_cpe_swap()
    csr.swap_event({"swap": True})
    run = create_run(db, csr.service, PURPOSE_CPE_SWAP)
    _drive(db, run)
    assert run.status == S.SUCCEEDED
    assert "only an ACTIVATION" in (revert_refusal(db, run) or "")


def test_order_without_a_configured_cpe():
    assert [n.position for n in order_for_purpose(_nodes(3, 4), PURPOSE_ACTIVATION)] == [4, 3]
    assert [n.position for n in order_for_purpose(_nodes(0), PURPOSE_DEPROVISION)] == [0]


# ------------------------------------------------------------------- the plan

def test_phase_major_root_to_leaf_plan(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    assert _shape(run) == [
        ("PRECONDITIONS", "router"), ("PRECONDITIONS", "olt"),
        ("CONFIGURATION", "router"), ("CONFIGURATION", "olt"), ("CONFIGURATION", "onu"),
        ("VERIFICATION", "router"), ("VERIFICATION", "olt"),
    ]
    assert run.phase == "PRECONDITIONS"
    olt_cfg = run.plan[3]
    assert olt_cfg["steps"] == [{"name": "authorize", "label": "AUTHORIZE"},
                                {"name": "vlan", "label": "VLAN"}]
    assert olt_cfg["device_label"] == "OLT model · OLT-1"
    assert olt_cfg["playbook_version"] == csr.playbooks["olt-activation"].version


def test_the_probe_entry(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    router_pre = run.plan[0]
    assert router_pre["probe"] is True
    assert router_pre["steps"][0]["name"] == SESSION_PROBE_STEP
    assert "probe" not in run.plan[1], "the OLT preconditions already start with telnet"


def test_no_probe_for_the_cpe_in_build_order(db, csr):
    csr.playbooks["onu-activation"].definition = {"configuration": [_cli("wifi")]}
    db.flush()
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    assert ("PRECONDITIONS", "onu") not in _shape(run)


def test_teardown_order(db, csr):
    run = create_run(db, csr.service, PURPOSE_SUSPENSION)
    assert [e["category_key"] for e in run.plan if e["phase"] == "CONFIGURATION"] == [
        "onu", "olt", "router"], "HG260 -> OLT -> MikroTik"


def test_the_definitions_are_snapshotted(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    pid = str(csr.playbooks["olt-activation"].id)
    assert run.frames["definitions"][pid]["configuration"][0]["name"] == "authorize"
    csr.playbooks["olt-activation"].definition = {"configuration": [_cli("other")]}
    db.flush()
    assert run.frames["definitions"][pid]["configuration"][0]["name"] == "authorize"


def test_legacy_definitions_are_normalized_into_the_snapshot(db, plant):
    run = create_run(db, plant.service, PURPOSE_ACTIVATION)
    assert [e["phase"] for e in run.plan] == ["CONFIGURATION"] * 3
    definition = run.frames["definitions"][run.plan[0]["playbook_id"]]
    assert "steps" not in definition and definition["configuration"]


def test_output_key_conflict(db, csr):
    csr.playbooks["onu-activation"].definition = ONU | {"outputs": [
        {"key": "rx_power", "label": "x", "value": "1", "audience": ["office"]}]}
    db.flush()
    with pytest.raises(ResolutionError) as exc:
        create_run(db, csr.service, PURPOSE_ACTIVATION)
    assert exc.value.code == "OUTPUT_KEY_CONFLICT"


def test_children_carry_their_phase_and_step_budget(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    first = _children(db, run)[0]
    assert first.phase == "PRECONDITIONS" and first.max_attempts == 3  # probe only
    second = _settle(db, first)
    assert second.phase == "PRECONDITIONS" and second.max_attempts == 3  # 3 x 1 step
    router_cfg = _settle(db, second)
    assert router_cfg.phase == "CONFIGURATION" and router_cfg.max_attempts == 3  # 3 x 1 step
    cfg = _settle(db, router_cfg)
    assert cfg.phase == "CONFIGURATION" and cfg.max_attempts == 6  # 3 x 2 steps
    assert run.phase == "CONFIGURATION" and run.status == S.RUNNING


# ------------------------------------------------------------------- advance

def test_all_green_succeeds(db, csr, listener):
    csr.service.path_changed_at = now_gt()
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run)
    assert run.status == S.SUCCEEDED and run.error_code is None
    assert len(_children(db, run)) == 7
    assert csr.service.path_changed_at is None
    assert listener() == [(run.id, S.SUCCEEDED, None)]


def test_a_precondition_failure_ends_the_run_without_rollback(db, csr, listener):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run, fail_at=1, steps=[_entry("onu-visible", "FAILED",
                                             display="ONU no visible")])
    assert run.status == S.FAILED and run.error_code == "PRECONDITION_FAILED"
    assert run.error == "OLT model · OLT-1 · ONU-VISIBLE: ONU no visible"
    assert all(e["phase"] != "ROLLBACK" for e in run.plan)
    assert len(_children(db, run)) == 2
    assert listener() == [(run.id, S.FAILED, "PRECONDITION_FAILED")]


def test_run_error_never_carries_the_raw_driver_error(db, csr):
    """doc 42 §6.3/§11.2: no display -> the code, never `error` (hosts, ports)."""
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run, fail_at=1, steps=[_entry(
        "onu-visible", "FAILED", code="CONNECT_TIMEOUT",
        error="CONNECT_TIMEOUT: telnet failed against 10.9.9.9:3001")])
    assert run.error == "OLT model · OLT-1 · ONU-VISIBLE: CONNECT_TIMEOUT"


def test_a_cancelled_precondition_cancels_the_run(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run, fail_at=0, status=S.CANCELLED, steps=[])
    assert run.status == S.CANCELLED and run.error_code == "CANCELLED"


def test_an_olt_configuration_failure_rolls_back_olt_then_router(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    nxt = _drive(db, run, fail_at=3, steps=[_entry("authorize", "FAILED", stage="command")])
    assert run.status == S.RUNNING and run.phase == "ROLLBACK"
    assert run.error_code == "CONFIGURATION_FAILED"
    rollback = [e for e in run.plan if e["phase"] == "ROLLBACK"]
    assert [e["category_key"] for e in rollback] == ["olt", "router"]
    assert nxt.phase == "ROLLBACK" and nxt.inventory_item_id == csr.olt.id
    assert nxt.max_attempts == 10  # 5 x 2 OLT rollback steps
    assert rollback[0]["ran_steps"] == ["authorize"]
    # the forward plan is a stable prefix
    assert _shape(run)[:7] == [(e["phase"], e["category_key"]) for e in run.plan[:7]]


@pytest.mark.parametrize("steps", [
    [_entry("add", "FAILED", stage="connect", code="CONNECT_TIMEOUT")],
    [_entry("add", "SKIPPED")],
    [_entry("add", "FAILED", stage="render", code="RENDER_FAILED")],
])
def test_nothing_ran_means_failed_with_devices_untouched(db, csr, steps):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run, fail_at=2, steps=steps)  # the router is configured first
    assert run.status == S.FAILED and run.error_code == "CONFIGURATION_FAILED"
    assert all(e["phase"] != "ROLLBACK" for e in run.plan)


def test_a_crash_on_step_zero_still_rolls_the_olt_back(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run, fail_at=3, steps=[], interrupted_step="authorize")
    rollback = [e for e in run.plan if e["phase"] == "ROLLBACK"]
    assert [e["category_key"] for e in rollback] == ["olt", "router"]
    assert rollback[0]["steps"] == [
        {"name": "unvlan", "label": "UNVLAN", "skip": True},
        {"name": "unauthorize", "label": "UNAUTHORIZE"},
    ], "undoes-gated steps that will not run are pre-marked"


def test_a_verification_failure_rolls_back_every_configured_device(db, csr, listener):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    nxt = _drive(db, run, fail_at=6, steps=[_entry("power", "FAILED", code="THRESHOLD_VIOLATED")])
    assert run.error_code == "VERIFICATION_FAILED"
    rollback = [e for e in run.plan if e["phase"] == "ROLLBACK"]
    # the ONU (simulator only, no rollback) needs nothing
    assert [e["category_key"] for e in rollback] == ["olt", "router"]
    while nxt is not None:
        nxt = _settle(db, nxt)
    assert run.status == S.ROLLED_BACK and run.error_code == "VERIFICATION_FAILED"
    assert listener() == [(run.id, S.ROLLED_BACK, "VERIFICATION_FAILED")]


@pytest.mark.parametrize("undo,order", [
    ({"name": "notice", "driver": "manual", "template": "reset the ONU", "undoes": "set-wan"},
     ["olt", "router", "onu"]),
    # An undo that must reach the ONU runs while the OLT still carries it.
    ({"name": "restore", "driver": "tr069", "request": {"op": "factoryReset"}, "undoes": "set-wan"},
     ["onu", "olt", "router"]),
])
def test_an_undo_that_waits_for_a_person_goes_last(db, csr, undo, order):
    csr.playbooks["onu-activation"].definition = {
        "configuration": [{"name": "set-wan", "driver": "manual", "template": "set the WAN"}],
        "rollback": [undo]}
    db.flush()
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    first_verification = next(i for i, e in enumerate(run.plan) if e["phase"] == "VERIFICATION")
    nxt = _drive(db, run, fail_at=first_verification)
    assert [e["category_key"] for e in run.plan if e["phase"] == "ROLLBACK"] == order
    while nxt is not None:
        nxt = _settle(db, nxt)
    assert run.status == S.ROLLED_BACK


def test_a_failed_rollback_continues_and_ends_rollback_incomplete(db, csr, listener):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    rb = _drive(db, run, fail_at=5)
    router_rb = _settle(db, rb, S.FAILED, steps=[_entry("unauthorize", "FAILED", code="COMMAND_REJECTED",
                                                        label="UNAUTHORIZE", display="rejected")])
    assert router_rb is not None, "rollback continues past a failure"
    assert _settle(db, router_rb) is None
    assert run.status == S.FAILED and run.error_code == "ROLLBACK_INCOMPLETE"
    assert "COMMAND_REJECTED" in run.error and "UNAUTHORIZE" in run.error
    logs = db.execute(sa.select(DeviceActionLog)).scalars().all()
    assert [log.action for log in logs] == ["rollback_incomplete"]
    assert logs[0].provisioning_job_id == rb.id
    assert listener()[-1] == (run.id, S.FAILED, "ROLLBACK_INCOMPLETE")


def test_no_rollback_defined_with_zero_entries_is_rollback_incomplete(db, csr):
    csr.playbooks["olt-activation"].definition = OLT | {"rollback": []}
    csr.playbooks["router-activation"].definition = ROUTER | {"rollback": []}
    db.flush()
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run, fail_at=2, steps=[_entry("add", "FAILED")])
    assert run.status == S.FAILED and run.error_code == "ROLLBACK_INCOMPLETE"
    assert "NO_ROLLBACK_DEFINED" in run.error
    assert all(e["phase"] != "ROLLBACK" for e in run.plan)


def test_cancel_during_configuration(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run, fail_at=4, status=S.CANCELLED, steps=[])
    assert run.phase == "ROLLBACK" and run.error_code == "CANCELLED"
    job = _children(db, run)[-1]
    while job is not None:
        job = _settle(db, job)
    assert run.status == S.ROLLED_BACK and run.error_code == "CANCELLED"


def test_cancel_before_anything_ran(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run, fail_at=2, status=S.CANCELLED, steps=[])
    assert run.status == S.CANCELLED and run.error_code == "CANCELLED"


def test_outputs_merge_even_when_the_child_fails(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run, fail_at=6, steps=[_entry("power", "FAILED")],
           outputs=[{"key": "rx_power", "value": "-29.4", "ok": False}])
    assert [(o["key"], o["value"], o["ok"], o["category_key"], o["position"])
            for o in run.outputs] == [("rx_power", "-29.4", False, "olt", 6)]


def test_outputs_last_writer_wins_per_item_and_key(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    job = _children(db, run)[0]
    _settle(db, job, outputs=[{"key": "k", "value": "1"}])
    pr._merge_outputs(run, job, run.plan[0])
    job.log = job.log | {"outputs": [{"key": "k", "value": "2"}]}
    pr._merge_outputs(run, job, run.plan[0])
    assert [o["value"] for o in run.outputs] == ["2"]


def test_legacy_plan_entries_follow_the_old_rule(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    run.plan = [{k: v for k, v in e.items() if k != "phase"} for e in run.plan]
    run.phase = None
    db.flush()
    first = _children(db, run)[0]
    _settle(db, first, S.FAILED, steps=[_entry("onu-visible", "FAILED")])
    assert run.status == S.FAILED and run.error_code is None
    assert len(run.plan) == 7


# ------------------------------------------------------------------- close_run

def test_close_run_skips_listeners_for_dry_runs(db, csr, listener):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION, dry_run=True)
    close_run(db, run, S.FAILED)
    assert listener() == []


def test_close_run_emits_one_run_closed_event(db, csr, listener):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    close_run(db, run, S.FAILED, "PRECONDITION_FAILED", "x")
    assert run.status == S.FAILED and run.finished_at is not None
    assert listener() == [(run.id, S.FAILED, "PRECONDITION_FAILED")]


# ------------------------------------------------------------------- append / revert / retry

def test_append_rollback_limited_to_items(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run)
    entries = append_rollback(db, run, items=[str(csr.olt.id)])
    assert [e["category_key"] for e in entries] == ["olt"]
    assert run.plan[-1] == entries[0]


def test_ran_steps_counts_any_entry_that_may_have_sent():
    job = ProvisioningJob(log={"steps": [
        _entry(SESSION_PROBE_STEP),
        _entry("a", "FAILED", stage="connect"), _entry("a", "SUCCEEDED"),
        _entry("b", "FAILED", stage="command"),
        _entry("c", "SUCCEEDED"), _entry("c", "FAILED", stage="connect"),
        _entry("d", "SKIPPED"),
        # §8.2.3: a command-stage failure counts as ran whatever the retry did
        _entry("f", "FAILED", stage="command"), _entry("f", "SKIPPED"),
        _entry("g", "FAILED", stage="command"), _entry("g", "FAILED", stage="connect"),
    ], "interrupted_step": "e"})
    assert ran_steps(job) == ["a", "b", "c", "f", "g", "e"]


def test_revert_a_succeeded_run(db, csr, listener):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run)
    first = revert_run(db, run)
    assert run.status == S.RUNNING and run.phase == "ROLLBACK"
    assert run.error_code == "REVERTED" and run.finished_at is None
    assert first.phase == "ROLLBACK" and first.inventory_item_id == csr.olt.id
    job = first
    while job is not None:
        job = _settle(db, job)
    assert run.status == S.ROLLED_BACK and run.error_code == "REVERTED"
    assert listener()[-1] == (run.id, S.ROLLED_BACK, "REVERTED")


def test_revert_with_nothing_to_roll_back_ends_at_once(db, csr):
    for key in ("olt", "router"):
        csr.playbooks[f"{key}-activation"].definition = {
            "configuration": [{"name": f"{key}-noop", "driver": "simulator", "template": "ok"}]}
    db.flush()
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run)
    assert revert_run(db, run) is None
    assert run.status == S.ROLLED_BACK and run.error_code == "REVERTED"


def _refused(db, run, why):
    assert why in (revert_refusal(db, run) or ""), "the read-only guard agrees"
    with pytest.raises(RunNotRevertible) as exc:
        revert_run(db, run)
    assert exc.value.code == "RUN_NOT_REVERTIBLE"
    assert why in exc.value.reason, exc.value.reason


def test_revert_guards(db, csr):
    dry = create_run(db, csr.service, PURPOSE_ACTIVATION, dry_run=True)
    _drive(db, dry)
    _refused(db, dry, "dry run")

    legacy = create_run(db, csr.service, PURPOSE_SUSPENSION)
    legacy.status, legacy.phase = S.SUCCEEDED, None
    _children(db, legacy)[0].status = S.SUCCEEDED
    db.flush()
    _refused(db, legacy, "legacy")

    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _refused(db, run, "SUCCEEDED")
    _drive(db, run)

    later = create_run(db, csr.service, PURPOSE_SUSPENSION)
    _refused(db, run, "in flight")
    _drive(db, later)
    _refused(db, later, "only an ACTIVATION")
    later.status = S.SUCCEEDED
    later.created_at = run.created_at + timedelta(seconds=1)
    db.flush()
    _refused(db, run, "later run")


def test_rollback_retry_reruns_only_the_failed_devices(db, csr, listener):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    rb = _drive(db, run, fail_at=5)                       # olt rollback first
    router_rb = _settle(db, rb)                           # olt restored
    _settle(db, router_rb, S.FAILED, steps=[_entry("remove", "FAILED", code="CONNECT_TIMEOUT")])
    assert run.error_code == "ROLLBACK_INCOMPLETE"

    first = retry_rollback(db, run)
    assert run.status == S.RUNNING and run.phase == "ROLLBACK"
    assert run.error_code == "VERIFICATION_FAILED", "the original cause is restored"
    assert first.inventory_item_id == csr.core.id
    assert _settle(db, first) is None
    assert run.status == S.ROLLED_BACK and run.error_code == "VERIFICATION_FAILED"
    assert [c[1:] for c in listener()] == [(S.FAILED, "ROLLBACK_INCOMPLETE"),
                                         (S.ROLLED_BACK, "VERIFICATION_FAILED")]


def test_rollback_retry_guard(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run)
    assert revert_refusal(db, run) is None
    assert "ROLLBACK_INCOMPLETE" in rollback_retry_refusal(db, run)
    with pytest.raises(RunNotRevertible):
        retry_rollback(db, run)


def test_rollback_retry_refusal_allows_an_incomplete_rollback(db, csr):
    run = _rollback_incomplete(db, csr)
    assert rollback_retry_refusal(db, run) is None


def _rollback_incomplete(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    rb = _drive(db, run, fail_at=5)
    router_rb = _settle(db, rb)
    _settle(db, router_rb, S.FAILED, steps=[_entry("remove", "FAILED", code="CONNECT_TIMEOUT")])
    assert run.error_code == "ROLLBACK_INCOMPLETE"
    return run


def test_rollback_retry_refuses_while_another_run_for_the_service_is_in_flight(db, csr):
    run = _rollback_incomplete(db, csr)
    create_run(db, csr.service, PURPOSE_SUSPENSION)       # different key, same service
    with pytest.raises(RunNotRevertible) as exc:
        retry_rollback(db, run)
    assert "in flight" in exc.value.reason


def test_rollback_retry_refuses_after_a_later_corrective_run(db, csr):
    run = _rollback_incomplete(db, csr)
    fix = create_run(db, csr.service, PURPOSE_ACTIVATION)  # §7.7 corrective run
    _drive(db, fix)
    assert fix.status == S.SUCCEEDED
    fix.created_at = run.created_at + timedelta(seconds=1)
    db.flush()
    with pytest.raises(RunNotRevertible) as exc:
        retry_rollback(db, run)
    assert "later run" in exc.value.reason


# ------------------------------------------------------------------- secrets

def _wifi_onu():
    return {
        "secrets": [{"key": "wifi_key", "length": 12}],
        "configuration": [{"name": "set-wifi", "driver": "tr069",
                           "request": {"op": "setParameterValues",
                                       "parameters": {"p": ["{{secret.wifi_key}}", "xsd:string"]}}}],
        "rollback": [{"name": "reset", "driver": "tr069", "request": {"op": "factoryReset"},
                      "undoes": "set-wifi"}],
        "outputs": [{"key": "wifi_key", "label": "Clave WiFi", "value": "{{secret.wifi_key}}",
                     "audience": ["technician"], "shareable": True}],
    }


def test_secrets_are_generated_encrypted_and_new_per_run(db, csr, keks):
    csr.playbooks["onu-activation"].definition = _wifi_onu()
    db.flush()
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    secrets = decrypt_run_secrets(run)
    assert len(secrets["wifi_key"]) == 12
    assert not set(secrets["wifi_key"]) & set("0O1lI")
    assert secrets["wifi_key"].encode() not in run.secrets_ciphertext
    assert secrets["wifi_key"] not in json.dumps(run.frames)
    _drive(db, run, fail_at=0)
    again, created = create_or_get_run(db, csr.service, PURPOSE_ACTIVATION)
    assert created and decrypt_run_secrets(again)["wifi_key"] != secrets["wifi_key"]


def test_missing_kek_refuses_before_any_child(db, csr, monkeypatch):
    monkeypatch.delenv("CREDENTIALS_KEKS", raising=False)
    csr.playbooks["onu-activation"].definition = _wifi_onu()
    db.flush()
    with pytest.raises(ResolutionError) as exc:
        create_run(db, csr.service, PURPOSE_ACTIVATION)
    assert exc.value.code == "SECRETS_KEY_UNAVAILABLE"
    assert db.execute(sa.select(sa.func.count()).select_from(ProvisioningJob)).scalar() == 0


def test_a_dry_run_generates_nothing(db, csr, monkeypatch):
    monkeypatch.delenv("CREDENTIALS_KEKS", raising=False)
    csr.playbooks["onu-activation"].definition = _wifi_onu()
    db.flush()
    run = create_run(db, csr.service, PURPOSE_ACTIVATION, dry_run=True)
    assert run.secrets_ciphertext is None and decrypt_run_secrets(run) == {}


def test_secret_spec_conflict(db, csr, keks):
    csr.playbooks["onu-activation"].definition = _wifi_onu()
    olt = dict(OLT, secrets=[{"key": "wifi_key", "length": 20}])
    csr.playbooks["olt-activation"].definition = olt
    db.flush()
    with pytest.raises(ResolutionError) as exc:
        create_run(db, csr.service, PURPOSE_ACTIVATION)
    assert exc.value.code == "SECRET_SPEC_CONFLICT"


# ------------------------------------------------------------------- inputs (6.25.2)

def _input_onu(csr):
    """The ONU's playbook declares the CGG WIFI_PASSWORD input; returns its id."""
    pb = csr.playbooks["onu-activation"]
    pb.definition = ONU | {"variables": [
        {"key": "wifi_password", "type": "TEXT", "required": True,
         "min_length": 8, "max_length": 63}]}
    return str(pb.id)


def _count(db, model):
    return db.execute(sa.select(sa.func.count()).select_from(model)).scalar()


def test_a_live_run_missing_a_required_input_is_refused_before_any_write(db, csr):
    pid = _input_onu(csr)
    db.flush()
    with pytest.raises(ResolutionError) as exc:
        create_run(db, csr.service, PURPOSE_ACTIVATION)
    assert exc.value.code == "MISSING_INPUT"
    assert exc.value.errors[0] == {"code": "MISSING_INPUT", "key": "wifi_password",
                                   "playbook_id": pid,
                                   "detail": "input 'wifi_password' is missing"}
    assert _count(db, ProvisioningRun) == 0 and _count(db, ProvisioningJob) == 0


def test_a_live_run_with_an_invalid_input_is_refused(db, csr):
    _input_onu(csr)
    db.flush()
    with pytest.raises(ResolutionError) as exc:
        create_run(db, csr.service, PURPOSE_ACTIVATION,
                   extra_variables={"input.wifi_password": "abc"})
    assert exc.value.errors[0]["code"] == "INVALID_INPUT"
    assert _count(db, ProvisioningRun) == 0


def test_a_live_run_with_a_valid_input_opens(db, csr):
    _input_onu(csr)
    db.flush()
    run = create_run(db, csr.service, PURPOSE_ACTIVATION,
                     extra_variables={"input.wifi_password": "Prueba2026!"})
    assert run.frames["shared"]["input.wifi_password"] == "Prueba2026!"


def test_a_dry_run_needs_no_inputs(db, csr):
    _input_onu(csr)
    db.flush()
    assert create_run(db, csr.service, PURPOSE_ACTIVATION, dry_run=True).id


def test_preflight_judges_the_provided_inputs(db, csr):
    _input_onu(csr)
    db.flush()
    resolved = resolve_provisioning(db, csr.service, PURPOSE_ACTIVATION)
    with pytest.raises(ResolutionError) as exc:
        preflight_run(db, csr.service, resolved, PURPOSE_ACTIVATION, provided=None)
    assert exc.value.code == "MISSING_INPUT"
    preflight_run(db, csr.service, resolved, PURPOSE_ACTIVATION,
                  provided={"input.wifi_password": "Prueba2026!"})
    preflight_run(db, csr.service, resolved, PURPOSE_ACTIVATION, dry_run=True)


# ------------------------------------------------------------------- dry run

def test_a_dry_run_walks_every_phase_without_branching(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION, dry_run=True)
    assert _shape(run)[-2:] == [("ROLLBACK", "olt"), ("ROLLBACK", "router")]
    _drive(db, run, fail_at=1, steps=[_entry("onu-visible", "FAILED")])
    job = _children(db, run)[-1]
    assert job.run_position == 2, "a dry run never branches"
    while job is not None:
        job = _settle(db, job)
    assert len(_children(db, run)) == 9
    assert run.status == S.FAILED


def test_a_successful_dry_run_stamps_unchanged_playbooks_only(db, csr):
    # A staff run (doc 70 §5.4): a managed tenant's own dry run never stamps.
    csr.playbooks["olt-activation"].version = 2  # unstamped, so the stamp is observable
    db.flush()
    run = create_run(db, csr.service, PURPOSE_ACTIVATION, dry_run=True, staff_actor=True)
    csr.playbooks["router-activation"].version += 1
    db.flush()
    _drive(db, run)
    assert run.status == S.SUCCEEDED
    olt, router = csr.playbooks["olt-activation"], csr.playbooks["router-activation"]
    assert olt.last_dry_run_version == olt.version
    assert router.last_dry_run_version == 1 != router.version, "edited during the dry run"


# ------------------------------------------------------------------- stranded runs

def _stale(db, run, hours=2):
    for job in _children(db, run):
        job.finished_at = now_gt() - timedelta(hours=hours)
    run.updated_at = now_gt() - timedelta(hours=hours)
    db.flush()


def test_stranded_in_preconditions_expires_failed(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _children(db, run)[0].status = S.SUCCEEDED
    _stale(db, run)
    assert repair_stranded_runs(db) == 1
    assert run.status == S.FAILED and run.error_code == "STRANDED_RUN_EXPIRED"


def test_stranded_in_configuration_enters_rollback(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    job = _children(db, run)[0]
    for _ in range(3):
        job = _settle(db, job)
    job.status = S.SUCCEEDED
    job.log = {"steps": [_entry("authorize"), _entry("vlan")]}
    _stale(db, run)
    assert repair_stranded_runs(db) == 1
    assert run.phase == "ROLLBACK" and run.error_code == "STRANDED_RUN_EXPIRED"
    assert _children(db, run)[-1].phase == "ROLLBACK"


def test_stranded_after_the_last_forward_entry_succeeds_instead_of_rolling_back(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    job = _children(db, run)[0]
    while job.run_position < len(run.plan) - 1:
        job = _settle(db, job)
    job.status, job.finished_at = S.SUCCEEDED, now_gt()   # the final advance never committed
    job.log = {"steps": [_entry(s["name"]) for s in job_definition_steps(db, job)]}
    _stale(db, run)
    assert repair_stranded_runs(db) == 1
    assert run.status == S.SUCCEEDED and run.error_code is None
    assert all(c.phase != "ROLLBACK" for c in _children(db, run))


def test_stranded_in_rollback_keeps_advancing(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    rb = _drive(db, run, fail_at=5)
    rb.status = S.SUCCEEDED
    rb.log = {"steps": [_entry("unvlan"), _entry("unauthorize")]}
    _stale(db, run)
    assert repair_stranded_runs(db) == 1
    assert _children(db, run)[-1].inventory_item_id == csr.core.id
    assert run.status == S.RUNNING


# ------------------------------------------------------------------- re-runs (founder Q10)

@pytest.mark.parametrize("outcome", ["precondition", "rolled_back", "cancelled"])
def test_a_retry_is_a_new_run_on_the_same_key(db, csr, outcome):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    if outcome == "precondition":
        _drive(db, run, fail_at=0)
    elif outcome == "cancelled":
        _drive(db, run, fail_at=0, status=S.CANCELLED, steps=[])
    else:
        job = _drive(db, run, fail_at=5)
        while job is not None:
            job = _settle(db, job)
    assert run.status != S.RUNNING
    again, created = create_or_get_run(db, csr.service, PURPOSE_ACTIVATION)
    assert created and again.id != run.id
    assert again.idempotency_key == run.idempotency_key
    assert _children(db, again)[0].idempotency_key == f"{run.idempotency_key}#0"


def test_no_retry_while_the_previous_run_rolls_back(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run, fail_at=5)
    assert run.phase == "ROLLBACK"
    again, created = create_or_get_run(db, csr.service, PURPOSE_ACTIVATION)
    assert not created and again.id == run.id


# --- doc 67: best-effort (on_failure "warn") steps and run.warnings ---

CATV = {"name": "catv", "label": "CATV", "driver": "telnet", "on_failure": "warn",
        "hint": "Cable sigue encendido", "template": "config catv disable\nconfig save\nreboot",
        "expect_disconnect": True}


def test_needs_probe_ignores_warn_only_cli_steps():
    assert pr._needs_probe({"configuration": [CATV]}, cpe_not_up_yet=False) is False
    assert pr._needs_probe({"configuration": [_cli("x")]}, cpe_not_up_yet=False) is True


def test_ran_steps_skips_warned_at_connect_or_render():
    job = ProvisioningJob(log={"steps": [{"name": "catv", "status": "WARNED",
                                          "detail": {"stage": "connect"}}]})
    assert ran_steps(job) == []
    job.log = {"steps": [{"name": "catv", "status": "WARNED", "detail": {"stage": "render"}}]}
    assert ran_steps(job) == []
    job.log = {"steps": [{"name": "catv", "status": "WARNED", "detail": {"stage": "command"}}]}
    assert ran_steps(job) == ["catv"]


@pytest.fixture()
def suspension(db, csr):
    csr.playbooks["onu-suspension"].definition = {"configuration": [CATV]}
    csr.playbooks["olt-suspension"].definition = {
        "configuration": [{"name": "noop", "driver": "simulator", "template": "ok"}]}
    csr.playbooks["router-suspension"].definition = {
        "configuration": [_cli("cut", driver="ssh")],
        "rollback": [_cli("uncut", driver="ssh", undoes="cut")]}
    db.flush()
    return csr


def test_warn_only_suspension_plan_has_no_probe(db, suspension):
    run = create_run(db, suspension.service, PURPOSE_SUSPENSION)
    assert ("PRECONDITIONS", "onu") not in _shape(run)


def test_advance_run_merges_child_warnings_and_succeeds(db, suspension):
    run = create_run(db, suspension.service, PURPOSE_SUSPENSION)
    job = _children(db, run)[0]
    while job is not None:
        if run.plan[job.run_position]["category_key"] == "onu":
            warned = {"name": "catv", "status": "WARNED",
                      "detail": {"stage": "connect", "code": "WRONG_DEVICE"}}
            job = _settle(db, job, steps=[warned], warnings=[
                {"code": "WRONG_DEVICE", "step": "catv", "label": "CATV",
                 "hint": "Cable sigue encendido", "error": "identity mismatch"}])
        else:
            job = _settle(db, job)
    assert run.status == S.SUCCEEDED
    [w] = run.warnings
    assert w["code"] == "WRONG_DEVICE" and w["item_id"] == str(suspension.cpe.id)
    assert w["device_label"] and w["position"] is not None


def test_no_warnings_by_default(db, csr):
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, run)
    assert run.status == S.SUCCEEDED and run.warnings is None


@pytest.mark.parametrize("onu_entry, warned", [
    ({"name": "catv", "status": "SUCCEEDED"}, True),
    ({"name": "catv", "status": "WARNED", "detail": {"stage": "command"}}, True),
    ({"name": "catv", "status": "WARNED", "detail": {"stage": "connect"}}, False),
])
def test_suspension_router_failure_rolls_back_despite_onu_warn_step(db, suspension, onu_entry, warned):
    run = create_run(db, suspension.service, PURPOSE_SUSPENSION)
    job = _children(db, run)[0]
    while job is not None and run.plan[job.run_position]["phase"] != "ROLLBACK":
        e = run.plan[job.run_position]
        if e["category_key"] == "onu" and e["phase"] == "CONFIGURATION":
            job = _settle(db, job, steps=[onu_entry])
        elif e["category_key"] == "router" and e["phase"] == "CONFIGURATION":
            job = _settle(db, job, S.FAILED, steps=[_entry("cut", "FAILED")])
        else:
            job = _settle(db, job)
    assert [e["item_id"] for e in run.plan if e["phase"] == "ROLLBACK"] == [str(suspension.core.id)]
    assert ((run.frames or {}).get("rollback") or {}).get("no_rollback") == []
    _settle(db, job)
    assert run.status == S.ROLLED_BACK
    codes = [w["code"] for w in run.warnings or []]
    assert codes == (["WARN_STEP_NOT_UNDONE"] if warned else [])


# ------------------------------------------------------------------- stable secrets (PB-07, 6.45.0)

KEY = "pppoe_password"


def _pppoe(csr, *, stable=True, router_renders=True, router_stable=None, onu_stable=None):
    """ONU and router both declare `pppoe_password`; the router renders it
    only when `router_renders` (else the run never pushes it to a shared device)."""
    spec = lambda s: [{"key": KEY, "length": 12} | ({"stable": True} if s else {})]  # noqa: E731
    router = dict(ROUTER, secrets=spec(stable if router_stable is None else router_stable),
                  configuration=[_cli("add", driver="ssh", template="/ppp secret add password={{secret.%s}}" % KEY
                                      if router_renders else "/ppp secret print")])
    onu = {"secrets": spec(stable if onu_stable is None else onu_stable),
           "configuration": [{"name": "set-ppp", "driver": "tr069",
                              "request": {"op": "setParameterValues",
                                          "parameters": {"p": ["{{secret.%s}}" % KEY, "xsd:string"]}}}]}
    csr.playbooks["router-activation"].definition = router
    csr.playbooks["onu-activation"].definition = onu
    csr.playbooks["olt-activation"].definition = OLT


def _plan_index(run, category, phase="CONFIGURATION"):
    return next(i for i, e in enumerate(run.plan) if e["category_key"] == category and e["phase"] == phase)


def _next(db, csr, at=None, **drive):
    """Open the next ACTIVATION run (terminal key frees the previous), then drive it."""
    run, created = create_or_get_run(db, csr.service, PURPOSE_ACTIVATION)
    assert created
    if at is not None:
        run.created_at = at
    db.flush()
    _drive(db, run, **drive)
    return run


def _router_connect_failure(run):
    i = _plan_index(run, "router")
    return {"fail_at": i, "steps": [_entry("add", "FAILED", stage="connect", code="CONNECT_TIMEOUT")]}


def test_stable_key_is_reused_on_retry(db, csr, keks):
    _pppoe(csr)
    db.flush()
    r1 = create_run(db, csr.service, PURPOSE_ACTIVATION)
    first = decrypt_run_secrets(r1)[KEY]
    assert r1.frames["secret_sources"][KEY]["source"] == "generated"
    _drive(db, r1)
    r2, _ = create_or_get_run(db, csr.service, PURPOSE_ACTIVATION)
    assert decrypt_run_secrets(r2)[KEY] == first
    src = r2.frames["secret_sources"][KEY]
    assert (src["source"], src["evidence"], src["from_run_id"]) == ("reused", "router", str(r1.id))
    assert first not in json.dumps(r2.frames)
    _drive(db, r2)


def test_non_stable_key_still_rotates(db, csr, keks):
    _pppoe(csr, stable=False)
    db.flush()
    r1 = create_run(db, csr.service, PURPOSE_ACTIVATION)
    assert "secret_sources" not in r1.frames
    _drive(db, r1)
    r2, _ = create_or_get_run(db, csr.service, PURPOSE_ACTIVATION)
    assert decrypt_run_secrets(r2)[KEY] != decrypt_run_secrets(r1)[KEY]


def test_stable_adopts_prefeature_run_with_router_evidence_over_newer_blob(db, csr, keks):
    _pppoe(csr, stable=False)   # runs before the feature: no secret_sources
    db.flush()
    t0 = now_gt()
    r1 = create_run(db, csr.service, PURPOSE_ACTIVATION)
    r1.created_at = t0
    _drive(db, r1)                                   # pushed the router
    r2 = _next(db, csr, t0 + timedelta(minutes=1), fail_at=0)   # newer blob, nothing reached the router
    assert decrypt_run_secrets(r2)[KEY] != decrypt_run_secrets(r1)[KEY]
    _pppoe(csr)                                      # the playbook opts in
    db.flush()
    r3, _ = create_or_get_run(db, csr.service, PURPOSE_ACTIVATION)
    assert decrypt_run_secrets(r3)[KEY] == decrypt_run_secrets(r1)[KEY]
    assert r3.frames["secret_sources"][KEY]["evidence"] == "router"


def test_a_newer_failed_run_whose_router_step_ran_wins(db, csr, keks):
    _pppoe(csr, stable=False)
    db.flush()
    t0 = now_gt()
    r1 = create_run(db, csr.service, PURPOSE_ACTIVATION)
    r1.created_at = t0
    _drive(db, r1)
    r2 = _next(db, csr, t0 + timedelta(minutes=1), fail_at=_plan_index(
        create_run(db, csr.service, PURPOSE_ACTIVATION, dry_run=True), "onu"))
    close_run(db, r2, S.FAILED)   # its rollback is not the point here
    assert decrypt_run_secrets(r2)[KEY] != decrypt_run_secrets(r1)[KEY]
    _pppoe(csr)
    db.flush()
    r3, created = create_or_get_run(db, csr.service, PURPOSE_ACTIVATION)
    assert created and decrypt_run_secrets(r3)[KEY] == decrypt_run_secrets(r2)[KEY]
    assert r3.frames["secret_sources"][KEY]["evidence"] == "router"


def test_no_router_evidence_takes_newest_as_latest(db, csr, keks):
    """The CPE's own child (run_position > 0 in a top-down purpose) must not count."""
    _pppoe(csr, stable=False)
    db.flush()
    t0 = now_gt()
    r1 = create_run(db, csr.service, PURPOSE_ACTIVATION)
    r1.created_at = t0
    _drive(db, r1, **_router_connect_failure(r1))
    r2 = _next(db, csr, t0 + timedelta(minutes=1), **_router_connect_failure(r1))
    _pppoe(csr)
    r3, _ = create_or_get_run(db, csr.service, PURPOSE_ACTIVATION)
    assert decrypt_run_secrets(r3)[KEY] == decrypt_run_secrets(r2)[KEY]
    assert r3.frames["secret_sources"][KEY]["evidence"] == "latest"


def test_sticky_unconverted_playbook_cannot_rotate_a_stable_key(db, csr, keks):
    _pppoe(csr)
    db.flush()
    r1 = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, r1)
    _pppoe(csr, stable=False)
    r2, _ = create_or_get_run(db, csr.service, PURPOSE_ACTIVATION)
    assert decrypt_run_secrets(r2)[KEY] == decrypt_run_secrets(r1)[KEY]


def test_mixed_stable_on_one_path_is_not_a_conflict(db, csr, keks):
    _pppoe(csr, router_stable=True, onu_stable=False)
    db.flush()
    run = create_run(db, csr.service, PURPOSE_ACTIVATION)
    assert KEY in run.frames["secret_sources"]


def test_no_stored_value_and_no_router_render_is_refused_without_writes(db, csr, keks):
    _pppoe(csr, router_renders=False)
    db.flush()
    for call in (lambda: create_run(db, csr.service, PURPOSE_ACTIVATION),
                 lambda: preflight_run(db, csr.service, resolve_provisioning(db, csr.service, PURPOSE_ACTIVATION),
                                       PURPOSE_ACTIVATION)):
        with pytest.raises(ResolutionError) as exc:
            call()
        assert exc.value.code == "SERVICE_SECRET_NOT_STORED"
    assert _count(db, ProvisioningRun) == 0 and _count(db, ProvisioningJob) == 0


def test_unreadable_stored_value_fails_closed(db, csr, keks, monkeypatch):
    _pppoe(csr)
    db.flush()
    r1 = create_run(db, csr.service, PURPOSE_ACTIVATION)
    _drive(db, r1)
    monkeypatch.setenv("CREDENTIALS_KEKS", json.dumps({"k2": base64.b64encode(os.urandom(32)).decode()}))
    monkeypatch.setenv("CREDENTIALS_ACTIVE_KEK_ID", "k2")
    for call in (lambda: create_or_get_run(db, csr.service, PURPOSE_ACTIVATION),
                 lambda: preflight_run(db, csr.service, resolve_provisioning(db, csr.service, PURPOSE_ACTIVATION),
                                       PURPOSE_ACTIVATION)):
        with pytest.raises(ResolutionError) as exc:
            call()
        assert exc.value.code == "SERVICE_SECRET_UNREADABLE"
    assert _count(db, ProvisioningRun) == 1


def test_a_stored_value_outside_the_alphabet_is_refused(db, csr, keks):
    from database_utils.utils import crypto
    _pppoe(csr)
    db.flush()
    r1 = create_run(db, csr.service, PURPOSE_ACTIVATION)
    r1.secrets_ciphertext, r1.secrets_dek_wrapped, r1.secrets_kek_id = crypto.encrypt_secret(
        json.dumps({KEY: "short"}), r1.company_id, r1.id)
    _drive(db, r1)
    with pytest.raises(ResolutionError) as exc:
        create_or_get_run(db, csr.service, PURPOSE_ACTIVATION)
    assert exc.value.code == "SERVICE_SECRET_UNREADABLE"


def test_a_dry_run_neither_reads_nor_seals_a_stable_key(db, csr, monkeypatch):
    monkeypatch.delenv("CREDENTIALS_KEKS", raising=False)
    _pppoe(csr, router_renders=False)
    db.flush()
    run = create_run(db, csr.service, PURPOSE_ACTIVATION, dry_run=True)
    assert run.secrets_ciphertext is None and "secret_sources" not in run.frames


def test_stable_wifi_secret_is_refused_and_dumps_stay_byte_identical():
    from database_utils.schemas.playbook import PlaybookDefinition
    with pytest.raises(ValueError, match="SECRET_STABLE_WIFI"):
        PlaybookDefinition.model_validate(_wifi_onu() | {"secrets": [{"key": "wifi_key", "stable": True}]})
    plain = PlaybookDefinition.model_validate(_wifi_onu()).model_dump()
    assert "stable" not in plain["secrets"][0]
    ppp = {"secrets": [{"key": "pppoe_password", "stable": True}],
           "configuration": [{"name": "s", "driver": "simulator", "template": "{{secret.pppoe_password}}"}]}
    kept = PlaybookDefinition.model_validate(ppp).model_dump()
    assert kept["secrets"][0]["stable"] is True
