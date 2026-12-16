"""pv1_payment_void_request (CB-09): model, revision, schemas, permissions."""
import uuid
from datetime import datetime, timezone

import pytest
from _mi_helpers import isp_seed, load
from pydantic import ValidationError
from sqlalchemy import CheckConstraint
from sqlalchemy.exc import IntegrityError

from database_utils.models.crm import (
    VOID_CHANNELS, VOID_REASON_CODES, VOID_REASON_LEN_CHECK, VOID_STATUSES,
    PaymentVoidRequest,
)
from database_utils.schemas.client_service import ClientServiceCreate, ClientServiceUpdate
from database_utils.schemas.payment_void import (
    PaymentVoidRejectIn, PaymentVoidRequestCreate, PaymentVoidRequestOut, PaymentVoidReviewIn,
)
from database_utils.utils.permission_utils import Permissions

PV1 = "versions/pv1_payment_void_request.py"


def _pv1():
    return load(PV1, "pv1_payment_void_request")


def _rbac_seed():
    return load("seeds/rbac_seed.py", "rbac_seed_pv1_test")


def test_revision_chain_and_constants_match_model():
    m = _pv1()
    assert m.revision == "pv1_payment_void_request" and m.down_revision == "tt1_task_types"
    assert len(m.revision) <= 32
    assert m.VOID_REASON_CODES == VOID_REASON_CODES
    assert m.VOID_STATUSES == VOID_STATUSES
    assert m.VOID_CHANNELS == VOID_CHANNELS
    assert m.REASON_LEN_CHECK == VOID_REASON_LEN_CHECK
    checks = {c.name: str(c.sqltext) for c in PaymentVoidRequest.__table__.constraints
              if isinstance(c, CheckConstraint)}
    assert checks["ck_payment_void_request_status"] == m._in("status", VOID_STATUSES)
    assert checks["ck_payment_void_request_reason_code"] == m._in("reason_code", VOID_REASON_CODES)
    assert checks["ck_payment_void_request_channel"] == m._in("channel", VOID_CHANNELS)


def test_permissions_match_seeds_and_constants():
    seeded = {p["name"]: p for p in _rbac_seed().PERMISSIONS_DATA}
    for perm in _pv1().PERMISSIONS:
        assert seeded[perm["name"]] == perm
    assert Permissions.PAYMENTS_VOID_REQUEST == "payments.void.request"
    assert Permissions.PAYMENTS_VOID_APPROVE == "payments.void.approve"
    collector = isp_seed().ISP_ROLES["COLLECTOR"]["permissions"]
    assert "payments.void.request" in collector and "payments.void.approve" not in collector
    assert _pv1().GRANTS == {"ADMIN": ("payments.void.request", "payments.void.approve"),
                             "COLLECTOR": ("payments.void.request",)}


def _row(payment_id, **kw):
    base = dict(company_id=uuid.uuid4(), order_id=uuid.uuid4(), payment_id=payment_id,
                reason_code="OTHER", reason="cobro duplicado")
    return PaymentVoidRequest(**(base | kw))


def test_one_pending_per_payment_sqlite(db):
    pid = uuid.uuid4()
    db.add(_row(pid, status="REJECTED"))
    db.add(_row(pid))
    db.flush()
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.add(_row(pid))
            db.flush()


def test_defaults_and_checks_sqlite(db):
    r = _row(uuid.uuid4())
    db.add(r)
    db.flush()
    assert (r.status, r.channel) == ("PENDING", "web")
    for bad in ({"reason_code": "NOPE"}, {"status": "NOPE"}, {"channel": "sms"}, {"reason": " a "}):
        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.add(_row(uuid.uuid4(), **bad))
                db.flush()


def test_create_schema():
    ok = PaymentVoidRequestCreate(reason_code="DUPLICATE", reason="  cobrado dos veces ")
    assert ok.reason == "cobrado dos veces" and ok.channel == "web"
    assert PaymentVoidRequestCreate(reason_code="OTHER", reason="abc", channel="mobile").channel == "mobile"
    for bad in ({"reason": "  "}, {"reason": "ab"}, {"reason_code": "NOPE"}, {"channel": "telegram"},
                {"reason": "x" * 501}):
        with pytest.raises(ValidationError):
            PaymentVoidRequestCreate(**({"reason_code": "OTHER", "reason": "abc"} | bad))


def test_review_schemas():
    assert PaymentVoidReviewIn().note is None
    assert PaymentVoidReviewIn(note=" ok ").note == "ok"
    with pytest.raises(ValidationError):
        PaymentVoidRejectIn(note="  ")
    with pytest.raises(ValidationError):
        PaymentVoidRejectIn()


def test_out_schema_minimal():
    out = PaymentVoidRequestOut(
        id=uuid.uuid4(), status="PENDING", reason_code="OTHER", reason="r", channel="web",
        created_at=datetime.now(timezone.utc), order_id=uuid.uuid4(), payment_id=uuid.uuid4())
    assert out.amount_cents is None and out.refund_payment_id is None


def _create(**kw):
    from database_utils.models.isp import ClientServiceStatus  # noqa: F401
    return ClientServiceCreate(client_id=uuid.uuid4(), service_plan_id=uuid.uuid4(), **kw)


def test_client_service_override_and_cancel_fields():
    c = _create()
    assert c.override_overdue is False and c.override_note is None
    assert _create(override_overdue=True, override_note="  ok  ").override_note == "ok"
    assert _create(override_note="   ").override_note is None
    with pytest.raises(ValidationError):
        _create(override_note="x" * 501)
    u = ClientServiceUpdate()
    assert u.cancelled_at is None and u.cancel_note is None
    assert ClientServiceUpdate(cancel_note="  ").cancel_note is None
    with pytest.raises(ValidationError):
        ClientServiceUpdate(cancel_note="x" * 501)
