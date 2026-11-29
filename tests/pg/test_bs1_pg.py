"""bs1_billing_start_date on a real Postgres (doc 78): the upgrade adds a
nullable DATE that leaves existing rows NULL, the downgrade drops it, and both
are idempotent. Each test runs in one rolled-back transaction, so the database
is left as found (it may be at bs1 head or one revision behind)."""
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


@pytest.fixture()
def conn():
    engine = sa.create_engine(os.environ["PG_TEST_URL"])
    with engine.connect() as connection:
        tx = connection.begin()
        yield connection
        tx.rollback()
    engine.dispose()


def _x(conn, sql, **params):
    return conn.execute(sa.text(sql), params)


def _run(conn, fn):
    bs1 = load("versions/bs1_billing_start_date.py", "bs1_billing_start_date")
    with Operations.context(MigrationContext.configure(conn)):
        getattr(bs1, fn)()


def _column(conn):
    return _x(conn, "SELECT data_type, is_nullable, column_default FROM information_schema.columns "
                    "WHERE table_name = 'client_service' AND column_name = 'billing_start_date'"
              ).first()


def _service(conn):
    co, cl, plan, svc = (uuid.uuid4() for _ in range(4))
    _x(conn, "INSERT INTO company (id, created_at, name, tier_id) "
             "SELECT :id, now(), :n, id FROM tier LIMIT 1", id=co, n=f"bs1-{co}")
    _x(conn, "INSERT INTO client (id, created_at, name, company_id) VALUES (:id, now(), 'c', :co)",
       id=cl, co=co)
    _x(conn, "INSERT INTO service_plan (id, created_at, updated_at, name, plan_type, price, "
             "is_active, company_id) VALUES (:id, now(), now(), 'p', 'FIBER', 1, true, :co)",
       id=plan, co=co)
    _x(conn, "INSERT INTO client_service (id, created_at, updated_at, company_id, client_id, "
             "service_plan_id) VALUES (:id, now(), now(), :co, :cl, :pl)",
       id=svc, co=co, cl=cl, pl=plan)
    return svc


def test_round_trip_existing_rows_stay_null(conn):
    _run(conn, "downgrade")
    _run(conn, "downgrade")  # idempotent
    assert _column(conn) is None
    svc = _service(conn)  # an existing row from before the column

    _run(conn, "upgrade")
    _run(conn, "upgrade")  # idempotent
    assert tuple(_column(conn)) == ("date", "YES", None)
    assert _x(conn, "SELECT billing_start_date FROM client_service WHERE id = :id",
              id=svc).scalar() is None
    _x(conn, "UPDATE client_service SET billing_start_date = '2026-06-03' WHERE id = :id", id=svc)

    _run(conn, "downgrade")
    assert _column(conn) is None
