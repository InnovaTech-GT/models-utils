"""pv1_payment_void_request on a real Postgres. Needs PG_TEST_URL at the pv1 head."""
import os
import uuid

import pytest
import sqlalchemy as sa
from _mi_helpers import load
from alembic.migration import MigrationContext
from alembic.operations import Operations

pytestmark = [
    pytest.mark.pg,
    pytest.mark.skipif(not os.getenv("PG_TEST_URL"), reason="PG_TEST_URL not set"),
]


def _x(conn, sql, **params):
    return conn.execute(sa.text(sql), params)


@pytest.fixture()
def conn():
    engine = sa.create_engine(os.environ["PG_TEST_URL"])
    with engine.connect() as connection:
        tx = connection.begin()
        yield connection
        tx.rollback()
    engine.dispose()


def _seed_payment(conn):
    co, cl, order, pay = (uuid.uuid4() for _ in range(4))
    _x(conn, "INSERT INTO company (id, created_at, name, tier_id) "
             "SELECT :id, now(), :n, id FROM tier LIMIT 1", id=co, n=f"pv1-{co}")
    _x(conn, "INSERT INTO client (id, created_at, name, company_id) VALUES (:id, now(), 'c', :co)",
       id=cl, co=co)
    _x(conn, 'INSERT INTO "order" (id, created_at, total, paid, company_id, client_id) '
             "VALUES (:id, now(), 1, false, :co, :cl)", id=order, co=co, cl=cl)
    _x(conn, "INSERT INTO payment (id, created_at, company_id, order_id, kind, amount_cents, method, paid_at) "
             "VALUES (:id, now(), :co, :o, 'PAYMENT', 100, 'CASH', now())", id=pay, co=co, o=order)
    return co, order, pay


def _void(conn, co, order, pay, **kw):
    cols = {"id": uuid.uuid4(), "co": co, "o": order, "p": pay, "rc": "OTHER", "r": "duplicado",
            "s": "PENDING", "ch": "web"} | kw
    _x(conn, "INSERT INTO payment_void_request (id, created_at, company_id, order_id, payment_id, "
             "reason_code, reason, status, channel) VALUES (:id, now(), :co, :o, :p, :rc, :r, :s, :ch)",
       **cols)


def test_single_pending_per_payment(conn):
    co, order, pay = _seed_payment(conn)
    _void(conn, co, order, pay, s="REJECTED")
    _void(conn, co, order, pay)
    with conn.begin_nested() as sp:
        with pytest.raises(sa.exc.IntegrityError, match="uq_payment_void_request_pending"):
            _void(conn, co, order, pay)
        sp.rollback()


@pytest.mark.parametrize("bad,name", [
    ({"rc": "NOPE"}, "ck_payment_void_request_reason_code"),
    ({"s": "NOPE"}, "ck_payment_void_request_status"),
    ({"ch": "sms"}, "ck_payment_void_request_channel"),
    ({"r": " a "}, "ck_payment_void_request_reason_len"),
])
def test_checks(conn, bad, name):
    co, order, pay = _seed_payment(conn)
    with conn.begin_nested() as sp:
        with pytest.raises(sa.exc.IntegrityError, match=name):
            _void(conn, co, order, pay, **bad)
        sp.rollback()


def test_permissions_granted_admin_and_collector(conn):
    rows = {(r[0], r[1]) for r in _x(conn, (
        "SELECT r.name, p.name FROM role_permission rp JOIN role r ON r.id = rp.role_id "
        "JOIN permission p ON p.id = rp.permission_id "
        "WHERE p.name LIKE 'payments.void.%' AND r.company_id IS NULL"))}
    assert rows == {("ADMIN", "payments.void.request"), ("ADMIN", "payments.void.approve"),
                    ("COLLECTOR", "payments.void.request")}


def test_downgrade_roundtrip():
    pv1 = load("versions/pv1_payment_void_request.py", "pv1_payment_void_request")
    engine = sa.create_engine(os.environ["PG_TEST_URL"])
    with engine.connect() as c:
        ctx = MigrationContext.configure(c)

        def run(fn):
            with Operations.context(ctx), ctx.begin_transaction():
                getattr(pv1, fn)()

        run("downgrade")
        with c.begin():
            assert _x(c, "SELECT to_regclass('payment_void_request')").scalar() is None
            assert _x(c, "SELECT count(*) FROM permission WHERE name LIKE 'payments.void.%'").scalar() == 0
        run("upgrade")
        run("upgrade")
        with c.begin():
            assert _x(c, "SELECT count(*) FROM permission WHERE name LIKE 'payments.void.%'").scalar() == 2
    engine.dispose()
