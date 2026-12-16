"""tt1_task_types: task_type, CANCELLED, plan-change orders (docs 86d + 85)."""
import uuid

import pytest
from _mi_helpers import isp_seed, load
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from database_utils.models.crm import (
    _OFFICE_ACTION_CHECK, _TASK_STATUS_CHECK, _TASK_TARGET_PLAN_CHECK,
    OFFICE_ACTIONS, TASK_STATUSES, Task, TaskJobKind, TaskType,
)
from database_utils.models.isp import (
    CANONICAL_PLAYBOOK_PURPOSES, PURPOSE_PLAN_CHANGE, purpose_allowed_for_status,
)
from database_utils.schemas.task import TaskOut, TaskTypeIn, TaskTypeOut, TaskTypePatch
from database_utils.schemas.whatsapp_bot import CreateTaskOption
from database_utils.utils.task_status import ASSIGNMENT_STATUSES, OPEN_STATUSES, derive_status
from database_utils.utils.workflow_events import EVENT_NAMES

TT1 = "versions/tt1_task_types.py"


def _tt1():
    return load(TT1, "tt1_task_types")


def _company(db):
    from database_utils.models.auth import Company, Tier
    tier = Tier(name=f"t-{uuid.uuid4()}")
    db.add(tier)
    db.flush()
    co = Company(name=f"co-{uuid.uuid4()}", tier_id=tier.id)
    db.add(co)
    db.flush()
    return co


def test_revision_chain():
    m = _tt1()
    assert m.revision == "tt1_task_types" and m.down_revision == "pc0_run_mode_precheck"
    assert len(m.revision) <= 32


def test_revision_checks_equal_the_model():
    m = _tt1()
    assert m.TASK_STATUS_CHECK == _TASK_STATUS_CHECK
    # ot1 appended TERMINATE_REQUESTED: tt1's list is the model's first six.
    assert m.OFFICE_ACTION_CHECK == _OFFICE_ACTION_CHECK.replace(",'TERMINATE_REQUESTED'", "")
    assert m.TARGET_PLAN_CHECK == _TASK_TARGET_PLAN_CHECK
    ck = next(c for c in TaskType.__table__.constraints if c.name == "ck_task_type_job_kind")
    assert m.TASK_TYPE_JOB_KIND_CHECK == str(ck.sqltext)
    assert "PLAN_CHANGE" not in m.TASK_TYPE_JOB_KIND_CHECK


def test_status_and_office_actions():
    assert TASK_STATUSES[-1] == "CANCELLED"
    assert "NETWORK_PLAN_CHANGE" in OFFICE_ACTIONS and len("NETWORK_PLAN_CHANGE") <= 20
    assert "CANCELLED" not in OPEN_STATUSES + ASSIGNMENT_STATUSES


def test_cancelled_is_sticky():
    assert derive_status("CANCELLED", True) == "CANCELLED"
    assert derive_status("CANCELLED", False) == "CANCELLED"


def test_downgrade_permission_matches_seed():
    seeded = next(p for p in isp_seed().ISP_PERMISSIONS if p["name"] == "client_services.downgrade")
    assert _tt1().DOWNGRADE_PERMISSION == seeded
    for role, spec in isp_seed().ISP_ROLES.items():
        assert "client_services.downgrade" not in spec["permissions"], role


def test_plan_change_enum_and_purpose():
    assert TaskJobKind("PLAN_CHANGE") is TaskJobKind.PLAN_CHANGE
    assert PURPOSE_PLAN_CHANGE in CANONICAL_PLAYBOOK_PURPOSES
    assert purpose_allowed_for_status("PLAN_CHANGE", "ACTIVE")
    assert not purpose_allowed_for_status("PLAN_CHANGE", "SUSPENDED")
    assert not purpose_allowed_for_status("PLAN_CHANGE", "PENDING_INSTALL")


def test_task_cancelled_event_is_known():
    assert "task.cancelled" in EVENT_NAMES


def test_task_type_unique_per_company(db):
    a, b = _company(db), _company(db)
    db.add(TaskType(company_id=a.id, key="fault-net", name="Falla", job_kind="FAULT"))
    db.add(TaskType(company_id=b.id, key="fault-net", name="Falla", job_kind="FAULT"))
    db.flush()
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.add(TaskType(company_id=a.id, key="fault-net", name="Otra", job_kind="FAULT"))
            db.flush()


def test_task_type_refuses_plan_change_and_unknown_kind(db):
    co = _company(db)
    for kind in ("PLAN_CHANGE", "NOPE"):
        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.add(TaskType(company_id=co.id, key=f"k-{kind}", name="x", job_kind=kind))
                db.flush()


def test_type_defaults_and_task_relationship(db):
    co = _company(db)
    tt = TaskType(company_id=co.id, key="no-signal", name="Sin senal", job_kind="FAULT")
    db.add(tt)
    db.flush()
    assert (tt.requires_reason, tt.active, tt.position) == (False, True, 0)
    t = Task(company_id=co.id, name="t", task_type_id=tt.id, reason="r", job_kind=TaskJobKind.FAULT)
    db.add(t)
    db.flush()
    db.expire(t)
    assert t.task_type.key == "no-signal" and t.reason == "r"


def test_cancelled_status_accepted_unknown_refused(db):
    co = _company(db)
    db.add(Task(company_id=co.id, name="t", status="CANCELLED"))
    db.flush()
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.add(Task(company_id=co.id, name="t", status="NOPE"))
            db.flush()


def test_target_plan_check(db):
    from database_utils.models.isp import ServicePlan
    co = _company(db)
    plan = ServicePlan(name="P", company_id=co.id)
    db.add(plan)
    db.flush()
    for kw in ({"job_kind": TaskJobKind.PLAN_CHANGE}, {"office_action": "NETWORK_PLAN_CHANGE"}):
        db.add(Task(company_id=co.id, name="ok", target_service_plan_id=plan.id, **kw))
    db.flush()
    for kw in ({"job_kind": TaskJobKind.FAULT}, {}):  # {}: both NULL must not slip through
        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.add(Task(company_id=co.id, name="bad", target_service_plan_id=plan.id, **kw))
                db.flush()


def test_schemas():
    out = TaskTypeOut.model_validate(
        {"id": uuid.uuid4(), "key": "k", "name": "n", "job_kind": "FAULT",
         "requires_reason": False, "active": True, "position": 0})
    assert out.key == "k"
    with pytest.raises(ValidationError):
        TaskTypeIn(key="k", name="n", job_kind="PLAN_CHANGE")
    with pytest.raises(ValidationError):
        TaskTypeIn(key="Bad Key", name="n", job_kind="FAULT")
    assert TaskTypeIn(key="k", name="n", job_kind="RECONNECT").requires_reason is False
    assert set(TaskTypePatch.model_fields) == {"name", "requires_reason", "active", "position"}
    assert {"task_type", "reason", "target_service_plan_id", "target_plan_name",
            "current_plan_name"} <= set(TaskOut.model_fields)
    assert TaskOut.model_fields["task_type"].default is None


def test_bot_option_task_type_key_optional():
    base = {"type": "CREATE_TASK", "id": "x", "title": "t", "job_kind": "FAULT", "task_name": "n"}
    opt = CreateTaskOption.model_validate(base)
    assert opt.task_type_key is None
    assert CreateTaskOption.model_validate(base | {"task_type_key": "no-signal"}).task_type_key == "no-signal"


def test_bot_option_refuses_plan_change():
    import pytest
    base = {"type": "CREATE_TASK", "id": "x", "title": "t", "job_kind": "PLAN_CHANGE", "task_name": "n"}
    with pytest.raises(Exception, match="PLAN_CHANGE"):
        CreateTaskOption.model_validate(base)
