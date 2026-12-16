"""ot1_office_terminate on a real Postgres. Needs PG_TEST_URL at the ot1 head or
later. The round trip commits; it cleans up and always ends upgraded."""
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

NAME = "ck_task_office_action"


def _x(conn, sql, **params):
    return conn.execute(sa.text(sql), params)


def _company(conn):
    co = uuid.uuid4()
    _x(conn, "INSERT INTO company (id, created_at, name, tier_id) "
             "SELECT :id, now(), :n, id FROM tier LIMIT 1", id=co, n=f"ot1-{co}")
    return co


def _task(conn, co, **cols):
    base = {"id": uuid.uuid4(), "co": co}
    names = ["id", "created_at", "updated_at", "name", "company_id", "position"]
    vals = [":id", "now()", "now()", "'t'", ":co", "0"]
    for k, v in cols.items():
        names.append(k)
        vals.append(f":{k}")
        base[k] = v
    _x(conn, f"INSERT INTO task ({','.join(names)}) VALUES ({','.join(vals)})", **base)
    return base["id"]


@pytest.fixture()
def conn():
    engine = sa.create_engine(os.environ["PG_TEST_URL"])
    with engine.connect() as connection:
        tx = connection.begin()
        yield connection
        tx.rollback()
    engine.dispose()


def test_terminate_requested_accepted(conn):
    _task(conn, _company(conn), office_action="TERMINATE_REQUESTED")


def test_terminate_requested_with_job_kind_refused(conn):
    co = _company(conn)
    with conn.begin_nested() as sp:
        with pytest.raises(sa.exc.IntegrityError, match=NAME):
            _task(conn, co, office_action="TERMINATE_REQUESTED", job_kind="REMOVE")
        sp.rollback()


def test_downgrade_refuses_while_rows_exist_and_round_trip():
    ot1 = load("versions/ot1_office_terminate.py", "ot1_office_terminate")
    engine = sa.create_engine(os.environ["PG_TEST_URL"])
    with engine.connect() as c:
        ctx = MigrationContext.configure(c)

        def run(fn):
            with Operations.context(ctx), ctx.begin_transaction():
                getattr(ot1, fn)()

        with c.begin():
            co = _company(c)
            t = _task(c, co, office_action="TERMINATE_REQUESTED")
        try:
            with pytest.raises(RuntimeError, match=r"1 TERMINATE_REQUESTED task"):
                run("downgrade")
            with c.begin():
                _x(c, "DELETE FROM task WHERE id = :i", i=t)
            run("downgrade")
            with c.begin():
                assert "TERMINATE_REQUESTED" not in _x(
                    c, "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :n "
                       "AND conrelid = 'task'::regclass", n=NAME).scalar()
            run("upgrade")
            run("upgrade")
            with c.begin():
                row = _x(c, "SELECT convalidated, pg_get_constraintdef(oid) FROM pg_constraint "
                            "WHERE conname = :n AND conrelid = 'task'::regclass", n=NAME).one()
            assert row[0] is True and "TERMINATE_REQUESTED" in row[1]
        finally:
            with c.begin():
                _x(c, "DELETE FROM task WHERE company_id = :c", c=co)
                _x(c, "DELETE FROM company WHERE id = :c", c=co)
    engine.dispose()
