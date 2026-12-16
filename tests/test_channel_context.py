"""SG-06: delegated chat tokens: extra claims, request channel context, audit `via`."""
import asyncio
import uuid
from datetime import timedelta

import pytest
from starlette.concurrency import run_in_threadpool
from test_permission_uuid import _make_admin_user, _request_with_token

from database_utils.models.auth import AuditLog, RefreshToken
from database_utils.utils import sessions
from database_utils.utils.audit_utils import create_audit_log
from database_utils.utils.jwt_utils import RESERVED_CLAIMS, create_access_token, decode_token
from database_utils.utils.logging_utils import (
    clear_request_context, request_channel, request_channel_context,
)
from database_utils.utils.permission_utils import require_permission
from database_utils.utils.timezone_utils import now_gt


@pytest.fixture(autouse=True)
def _clean():
    sessions.clear_session_cache()
    yield
    request_channel_context.set(None)
    sessions.clear_session_cache()


def _user(**kw):
    return type("U", (), {"id": uuid.uuid4(), "roles": [], "company_id": None,
                          "is_super_admin": False, **kw})


def test_extra_claims_in_token():
    token = create_access_token(_user(), expires_minutes=15, sid=uuid.uuid4(),
                                extra_claims={"ch": "telegram"})
    payload = decode_token(token)
    assert payload["ch"] == "telegram" and payload["type"] == "access"
    assert "ch" not in decode_token(create_access_token(_user()))


@pytest.mark.parametrize("claim", sorted(RESERVED_CLAIMS))
def test_reserved_claim_refused(claim):
    with pytest.raises(ValueError, match=claim):
        create_access_token(_user(), extra_claims={claim: "x"})


def _family(db, user):
    fam = uuid.uuid4()
    db.add(RefreshToken(jti=uuid.uuid4().hex, family_id=fam, user_id=user.id, company_id=user.company_id,
                        client_type="bot", expires_at=now_gt() + timedelta(days=1)))
    db.commit()
    return fam


def test_check_session_sets_and_clears_channel(db):
    user = _make_admin_user(db)
    fam = _family(db, user)
    delegated = decode_token(create_access_token(user, sid=fam, extra_claims={"ch": "telegram"}))
    plain = decode_token(create_access_token(user, sid=fam))
    sessions.check_session(db, delegated)
    assert request_channel() == "telegram"
    sessions.check_session(db, plain)  # no carry-over to the next request
    assert request_channel() is None
    sessions.check_session(db, delegated)
    clear_request_context()
    assert request_channel() is None


def test_audit_details_via_telegram(db):
    user = _make_admin_user(db)
    create_audit_log(db, user.id, "x.a", "x", details={"k": 1})
    request_channel_context.set("telegram")
    create_audit_log(db, user.id, "x.b", "x", details={"k": 1})
    create_audit_log(db, user.id, "x.c", "x")
    rows = {r.action: r.details for r in db.query(AuditLog).all()}
    assert rows["x.a"] == {"k": 1}
    assert rows["x.b"] == {"k": 1, "via": "telegram"}
    assert rows["x.c"] == {"via": "telegram"}


def test_async_dependency_channel_visible_in_sync_endpoint(db):
    """The channel is set by an async dependency (require_permission) and must be
    readable from a sync endpoint, which FastAPI runs through run_in_threadpool
    (a copy of the request's context). No TestClient: it needs httpx2."""
    user = _make_admin_user(db)
    fam = _family(db, user)
    dep = require_permission("clients.read", lambda: db)

    async def request(extra):
        token = create_access_token(user, sid=fam, extra_claims=extra)
        await dep(_request_with_token(token), db=db)
        return await run_in_threadpool(request_channel)  # the "sync endpoint"

    assert asyncio.run(request({"ch": "telegram"})) == "telegram"
    assert asyncio.run(request(None)) is None
