"""T3 PB-09: PRECHECK («Revisión en vivo») runs — key, plan, gates, advance, no stamp."""
import uuid

import pytest
import sqlalchemy as sa

from database_utils.models.isp import (
    PURPOSE_ACTIVATION,
    AcsDeviceRegistration,
    ProvisioningEvent,
    ProvisioningJob,
    ProvisioningRun,
)
from database_utils.models.isp import ProvisioningJobStatus as S
from database_utils.schemas.playbook import SESSION_PROBE_STEP
from database_utils.utils.provisioning_gates import ProvisioningGateError
from database_utils.utils.provisioning_resolution import ResolutionError
from database_utils.utils.provisioning_runs import (
    advance_run,
    create_or_get_run,
    create_run,
    run_idempotency_key,
)
from database_utils.utils.timezone_utils import now_gt


def _cli(name, driver="telnet", **kw):
    return {"name": name, "label": name.upper(), "driver": driver, "template": f"run {name}"} | kw


OLT = {
    "preconditions": [_cli("onu-visible", read_only=True), _cli("write-check")],
    "configuration": [_cli("authorize")],
    "verification": [_cli("power")],
    "rollback": [_cli("unauthorize", undoes="authorize")],
}
ROUTER = {"configuration": [_cli("add", driver="ssh")], "rollback": [_cli("rm", driver="ssh", undoes="add")]}
ONU = {"configuration": [{"name": "noop", "driver": "simulator", "template": "ok"}]}


@pytest.fixture(autouse=True)
def partial_idem_indexes(db):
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


def _settle(db, job, status=S.SUCCEEDED):
    job.status = status
    job.finished_at = now_gt()
    job.log = {"steps": [{"name": "x", "status": "SUCCEEDED" if status == S.SUCCEEDED else "FAILED"}]}
    db.flush()
    return advance_run(db, job)


def _precheck(db, csr, **kw):
    return create_run(db, csr.service, PURPOSE_ACTIVATION, mode="PRECHECK", **kw)


def _drive(db, run):
    job = _children(db, run)[0]
    while job is not None:
        job = _settle(db, job)


# ---------------------------------------------------------------------- key

def test_precheck_key_suffix():
    sid = uuid.uuid4()
    assert run_idempotency_key(sid, "ACTIVATION", precheck=True) == f"path-provision-{sid}-activation-precheck"
    assert run_idempotency_key(sid, "DEPROVISION", precheck=True) == f"deprovision-{sid}-precheck"


def test_precheck_and_dry_keys_differ():
    sid = uuid.uuid4()
    keys = {run_idempotency_key(sid, "ACTIVATION"), run_idempotency_key(sid, "ACTIVATION", True),
            run_idempotency_key(sid, "ACTIVATION", precheck=True)}
    assert len(keys) == 3


def test_create_or_get_run_dedupes_precheck_on_its_own_key(db, csr):
    run, created = create_or_get_run(db, csr.service, PURPOSE_ACTIVATION, mode="PRECHECK")
    again, created2 = create_or_get_run(db, csr.service, PURPOSE_ACTIVATION, mode="PRECHECK")
    dry, created3 = create_or_get_run(db, csr.service, PURPOSE_ACTIVATION, dry_run=True)
    assert created and not created2 and again.id == run.id
    assert created3 and dry.id != run.id
    assert run.idempotency_key.endswith("-activation-precheck")


# ---------------------------------------------------------------------- plan

def test_plan_preconditions_and_probe_only(db, csr):
    run = _precheck(db, csr)
    assert run.dry_run is True and run.mode == "PRECHECK"
    assert [(e["phase"], e["category_key"]) for e in run.plan] == [
        ("PRECONDITIONS", "router"), ("PRECONDITIONS", "olt")]
    assert run.plan[0]["probe"] is True and run.plan[0]["steps"][0]["name"] == SESSION_PROBE_STEP
    # unmarked preconditions stay in the plan: the worker skips them
    assert [s["name"] for s in run.plan[1]["steps"]] == ["onu-visible", "write-check"]
    assert len(_children(db, run)) == 1


def test_no_rollback_no_secrets_ciphertext(db, csr):
    csr.playbooks["onu-activation"].definition = {
        "secrets": [{"key": "wifi_key", "length": 12}],
        "configuration": [{"name": "w", "driver": "simulator", "template": "{{secret.wifi_key}}"}]}
    db.flush()
    run = _precheck(db, csr)
    assert all(e["phase"] == "PRECONDITIONS" for e in run.plan)
    assert run.secrets_ciphertext is None and run.secrets_dek_wrapped is None


def test_no_registration_ensured_and_acs_skipped(db, csr, monkeypatch):
    monkeypatch.delenv("GENIEACS_CWMP_PUBLIC_URL", raising=False)
    csr.playbooks["olt-activation"].definition = OLT | {"configuration": [
        _cli("set-acs", template="acs {{acs.url}} {{acs.cr_username}}")]}
    csr.playbooks["onu-activation"].definition = {
        "configuration": [{"name": "t", "driver": "tr069", "request": {"action": "get"}}]}
    db.flush()
    run = _precheck(db, csr)  # no ACS URL, no credential: a live run would refuse
    assert run.id
    assert db.execute(sa.select(AcsDeviceRegistration)).scalars().all() == []


def test_kill_switch_refuses_precheck(db, csr, monkeypatch):
    monkeypatch.setenv("PROVISIONING_KILL_SWITCH", "true")
    with pytest.raises(ProvisioningGateError) as exc:
        _precheck(db, csr)
    assert {e["code"] for e in exc.value.errors} == {"PROVISIONING_DISABLED"}
    assert exc.value.errors[0]["reason"] == "kill_switch"
    assert create_run(db, csr.service, PURPOSE_ACTIVATION, dry_run=True).id  # a plain dry run is not gated


def test_device_type_opt_out_refuses_precheck(db, csr):
    csr.types["OLT"].provisioning_enabled = False
    db.flush()
    with pytest.raises(ProvisioningGateError) as exc:
        _precheck(db, csr)
    assert exc.value.errors[0]["reason"] == "device_type_disabled"


def test_dry_run_required_not_enforced(db, csr):
    for pb in csr.playbooks.values():
        pb.version = 2
    db.flush()
    assert _precheck(db, csr).id
    with pytest.raises(ProvisioningGateError) as exc:
        create_run(db, csr.service, PURPOSE_ACTIVATION)
    assert exc.value.errors[0]["code"] == "DRY_RUN_REQUIRED"


def test_unrelated_required_input_gets_standin(db, csr):
    csr.playbooks["onu-activation"].definition = ONU | {"variables": [
        {"key": "wifi_password", "type": "TEXT", "required": True}]}
    db.flush()
    assert _precheck(db, csr).id


def test_read_only_referenced_input_missing_input(db, csr):
    csr.playbooks["olt-activation"].definition = OLT | {
        "variables": [{"key": "pin", "type": "TEXT", "required": True}],
        "preconditions": [_cli("onu-visible", read_only=True, template="show {{input.pin}}")]}
    db.flush()
    with pytest.raises(ResolutionError) as exc:
        _precheck(db, csr)
    assert exc.value.code == "MISSING_INPUT" and exc.value.errors[0]["key"] == "pin"
    assert _precheck(db, csr, extra_variables={"input.pin": "1234"}).id


def test_precheck_empty_422_code(db, csr):
    for key in ("olt", "router"):
        csr.playbooks[f"{key}-activation"].definition = ONU
    db.flush()
    with pytest.raises(ResolutionError) as exc:
        _precheck(db, csr)
    assert exc.value.code == "PRECHECK_EMPTY"
    assert db.execute(sa.select(sa.func.count()).select_from(ProvisioningRun)).scalar() == 0


def test_plan_drops_entries_that_run_nothing(db, csr):
    csr.playbooks["router-activation"].definition = {
        "preconditions": [_cli("write-check", driver="simulator")], "configuration": [_cli("x", driver="simulator")]}
    db.flush()
    run = _precheck(db, csr)
    assert [e["category_key"] for e in run.plan] == ["olt"]


def test_unmarked_leading_cli_precondition_forces_probe(db, csr):
    csr.playbooks["router-activation"].definition = {
        "preconditions": [_cli("write-check", driver="ssh")], "configuration": [_cli("x", driver="simulator")]}
    db.flush()
    run = _precheck(db, csr)
    router = next(e for e in run.plan if e["category_key"] == "router")
    assert router["probe"] is True and router["steps"][0]["name"] == SESSION_PROBE_STEP


def test_all_unmarked_is_precheck_empty(db, csr):
    for key in ("olt", "router"):
        csr.playbooks[f"{key}-activation"].definition = {
            "preconditions": [{"name": "p", "driver": "simulator", "template": "ok"}],
            "configuration": [{"name": "c", "driver": "simulator", "template": "ok"}]}
    db.flush()
    with pytest.raises(ResolutionError) as exc:
        _precheck(db, csr)
    assert exc.value.code == "PRECHECK_EMPTY"


def test_cpe_swap_precheck_without_swap_refused(db, csr):
    csr.bind_cpe_swap()
    for key in ("olt", "router", "onu"):
        csr.playbooks[f"{key}-cpe_swap"].definition = OLT
    db.flush()
    with pytest.raises(ResolutionError) as exc:
        create_run(db, csr.service, "CPE_SWAP", mode="PRECHECK")
    assert exc.value.errors[0]["code"] == "OLD_CPE_NOT_SET"
    assert create_run(db, csr.service, "CPE_SWAP", dry_run=True).id  # a dry run keeps its stand-in


# ------------------------------------------------------------ advance / stamp

def _events(db):
    return db.execute(sa.select(ProvisioningEvent)).scalars().all()


@pytest.mark.parametrize("staff", [True, False])
def test_precheck_succeeded_never_stamps(db, csr, staff):
    csr.playbooks["olt-activation"].version = 2
    csr.playbooks["router-activation"].version = 2
    db.flush()
    run = _precheck(db, csr, staff_actor=staff)
    _drive(db, run)
    assert run.status == S.SUCCEEDED and run.finished_at is not None
    assert csr.playbooks["olt-activation"].last_dry_run_version == 1
    assert csr.playbooks["router-activation"].last_dry_run_version == 1
    assert _events(db) == []


def test_precheck_succeeded_never_stamps_self_managed_tenant(db, csr, monkeypatch):
    from database_utils.utils import provisioning_runs as pr
    monkeypatch.setattr(pr, "may_stamp_dry_run", lambda company, staff_actor: True)
    csr.playbooks["olt-activation"].version = 2
    db.flush()
    run = _precheck(db, csr)
    _drive(db, run)
    assert run.status == S.SUCCEEDED
    assert csr.playbooks["olt-activation"].last_dry_run_version == 1


def test_plain_dry_run_still_stamps(db, csr):
    csr.playbooks["olt-activation"].version = 2
    db.flush()
    run = create_run(db, csr.service, PURPOSE_ACTIVATION, dry_run=True, staff_actor=True)
    job = _children(db, run)[0]
    while job is not None:
        job = _settle(db, job)
    assert run.status == S.SUCCEEDED
    assert csr.playbooks["olt-activation"].last_dry_run_version == 2


def test_first_failed_child_precondition_failed_nothing_queued(db, csr):
    run = _precheck(db, csr)
    assert _settle(db, _children(db, run)[0], S.FAILED) is None
    assert run.status == S.FAILED and run.error_code == "PRECONDITION_FAILED"
    assert len(_children(db, run)) == 1


def test_cancelled_child_closes_cancelled(db, csr):
    run = _precheck(db, csr)
    assert _settle(db, _children(db, run)[0], S.CANCELLED) is None
    assert run.status == S.CANCELLED and run.error_code == "CANCELLED"
    assert len(_children(db, run)) == 1
