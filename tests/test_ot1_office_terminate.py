"""ot1_office_terminate (OT-03): the TERMINATE_REQUESTED office action."""
import uuid

import pytest
from _mi_helpers import load
from sqlalchemy.exc import IntegrityError

from database_utils.models.crm import _OFFICE_ACTION_CHECK, OFFICE_ACTIONS, Task, TaskJobKind


def _ot1():
    return load("versions/ot1_office_terminate.py", "ot1_office_terminate")


def test_chain_and_check_equals_model():
    m = _ot1()
    assert m.revision == "ot1_office_terminate" and m.down_revision == "ak1_api_keys"
    assert len(m.revision) <= 32
    assert m.CHECK == _OFFICE_ACTION_CHECK
    tt1 = load("versions/tt1_task_types.py", "tt1_task_types")
    assert m.OLD_CHECK == tt1.OFFICE_ACTION_CHECK


def test_terminate_requested_fits_the_column():
    assert OFFICE_ACTIONS[-1] == "TERMINATE_REQUESTED"
    assert len("TERMINATE_REQUESTED") <= Task.__table__.c.office_action.type.length


def _task(**kw):
    return Task(id=uuid.uuid4(), company_id=uuid.uuid4(), name="t", **kw)


def test_accepted_and_job_kind_refused(db):
    db.add(_task(office_action="TERMINATE_REQUESTED"))
    db.flush()
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.add(_task(office_action="TERMINATE_REQUESTED", job_kind=TaskJobKind.REMOVE))
            db.flush()
