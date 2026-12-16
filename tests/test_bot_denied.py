"""SG-06: a delegated chat token (`ch` claim) cannot use the web-only permissions."""
import asyncio

import pytest
from fastapi import HTTPException
from test_permission_uuid import _make_admin_user, _request_with_token

from database_utils.dependencies.auth import get_admin_user
from database_utils.utils import sessions
from database_utils.utils.jwt_utils import create_access_token
from database_utils.utils.logging_utils import request_channel_context
from database_utils.utils.permission_utils import (
    BOT_DENIED_PERMISSIONS, BOT_DENIED_PREFIXES, CHANNEL_NOT_ALLOWED_DETAIL,
    PermissionChecker, channel_denies, require_permission,
)

DENIED = sorted(BOT_DENIED_PERMISSIONS) + ["users.read", "users.update", "roles.create",
                                           "integrations.update"]


@pytest.fixture(autouse=True)
def _clean():
    sessions.clear_session_cache()
    yield
    request_channel_context.set(None)
    sessions.clear_session_cache()


def _call(db, perm, token):
    dep = require_permission(perm, lambda: db)
    return asyncio.run(dep(_request_with_token(token), db=db))


def test_constants():
    assert BOT_DENIED_PERMISSIONS == {"payments.void.approve", "payments.refund", "cash_sessions.review"}
    assert BOT_DENIED_PREFIXES == ("users.", "roles.", "integrations.")
    assert CHANNEL_NOT_ALLOWED_DETAIL["code"] == "CHANNEL_NOT_ALLOWED"


@pytest.mark.parametrize("perm", DENIED)
def test_delegated_token_denied_web_only_permissions(db, perm):
    user = _make_admin_user(db)  # ADMIN holds `*`: still denied through a chat token
    token = create_access_token(user, extra_claims={"ch": "telegram"})
    with pytest.raises(HTTPException) as exc:
        _call(db, perm, token)
    assert exc.value.status_code == 403 and exc.value.detail == CHANNEL_NOT_ALLOWED_DETAIL


@pytest.mark.parametrize("perm", ["tasks.create", "clients.read", "payments.void.request", "usersettings.read"])
def test_delegated_token_allowed_other_permissions(db, perm):
    user = _make_admin_user(db)
    token = create_access_token(user, extra_claims={"ch": "telegram"})
    assert _call(db, perm, token).id == user.id


@pytest.mark.parametrize("perm", DENIED)
def test_plain_token_unaffected(db, perm):
    user = _make_admin_user(db)
    assert _call(db, perm, create_access_token(user)).id == user.id


def test_get_admin_user_refuses_delegated(db):
    user = _make_admin_user(db)
    assert asyncio.run(get_admin_user(user)).id == user.id  # plain: admin passes
    request_channel_context.set("telegram")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(get_admin_user(user))
    assert exc.value.status_code == 403 and exc.value.detail == CHANNEL_NOT_ALLOWED_DETAIL


def test_has_permission_false_for_delegated_denied(db):
    user = _make_admin_user(db)
    assert PermissionChecker.has_permission(user, "payments.refund")
    request_channel_context.set("telegram")
    assert not PermissionChecker.has_permission(user, "payments.refund")
    assert not PermissionChecker.has_permission(user, "users.read")
    assert PermissionChecker.has_permission(user, "tasks.create")
    assert not PermissionChecker.has_any_permission(user, ["roles.read", "cash_sessions.review"])
    assert channel_denies("integrations.read") and not channel_denies("tasks.read")


def test_channel_denies_is_false_without_a_channel():
    assert not channel_denies("payments.refund")


def test_require_roles_refuses_delegated(db):
    from database_utils.dependencies.auth import require_roles
    user = _make_admin_user(db)
    check = require_roles(["ADMIN"])
    assert asyncio.run(check(user)).id == user.id  # plain: admin passes
    request_channel_context.set("telegram")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(check(user))
    assert exc.value.status_code == 403 and exc.value.detail == CHANNEL_NOT_ALLOWED_DETAIL
