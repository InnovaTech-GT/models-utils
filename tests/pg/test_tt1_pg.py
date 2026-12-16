"""tt1_task_types on a real Postgres: the widened CHECKs validate, CANCELLED and
plan-change rows are accepted/refused as designed, the permission is granted to
ADMIN only, the downgrade refuses while CANCELLED / NETWORK_PLAN_CHANGE / PLAN_CHANGE rows
exist, and downgrade/upgrade round-trips to VALIDATED constraints.

Needs PG_TEST_URL at the tt1 head. The round trip commits, so it cleans up and
always ends upgraded."""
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

CHECKS = ("ck_task_status", "ck_task_office_action", "ck_task_target_plan")


def _x(conn, sql, **params):
    return conn.execute(sa.text(sql), params)


def _company(conn):
    co = uuid.uuid4()
    _x(conn, "INSERT INTO company (id, created_at, name, tier_id) "
             "SELECT :id, now(), :n, id FROM tier LIMIT 1", id=co, n=f"tt1-{co}")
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


def test_checks_are_validated_and_have_the_new_values(conn):
    rows = dict(_x(conn, "SELECT conname, convalidated FROM pg_constraint "
                         "WHERE conrelid = 'task'::regclass AND conname = ANY(:n)",
                   n=list(CHECKS)).all())
    assert rows == dict.fromkeys(CHECKS, True)
    assert "'CANCELLED'" in _x(conn, "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                                     "WHERE conname = 'ck_task_status'").scalar()


def test_cancelled_accepted_and_unknown_status_refused(conn):
    co = _company(conn)
    _task(conn, co, status="CANCELLED")
    with conn.begin_nested() as sp:
        with pytest.raises(sa.exc.IntegrityError, match="ck_task_status"):
            _task(conn, co, status="NOPE")
        sp.rollback()


def test_target_plan_refused_on_a_fault_task(conn):
    co = _company(conn)
    plan = uuid.uuid4()
    _x(conn, "INSERT INTO service_plan (id, created_at, updated_at, name, plan_type, price, "
             "is_active, kind, company_id) VALUES (:id, now(), now(), 'p', 'FIBER', 1, true, "
             "'SERVICE', :co)", id=plan, co=co)
    _task(conn, co, office_action="NETWORK_PLAN_CHANGE", target_service_plan_id=plan)
    _task(conn, co, job_kind="PLAN_CHANGE", target_service_plan_id=plan)
    with conn.begin_nested() as sp:
        with pytest.raises(sa.exc.IntegrityError, match="ck_task_target_plan"):
            _task(conn, co, job_kind="FAULT", target_service_plan_id=plan)
        sp.rollback()


def test_task_type_job_kind_check_and_set_null(conn):
    co = _company(conn)
    tt = uuid.uuid4()
    _x(conn, "INSERT INTO task_type (id, created_at, updated_at, company_id, key, name, job_kind) "
             "VALUES (:id, now(), now(), :co, 'k', 'n', 'FAULT')", id=tt, co=co)
    t = _task(conn, co, task_type_id=tt)
    _x(conn, "DELETE FROM task_type WHERE id = :i", i=tt)
    assert _x(conn, "SELECT task_type_id FROM task WHERE id = :i", i=t).scalar() is None
    with conn.begin_nested() as sp:
        with pytest.raises(sa.exc.IntegrityError, match="ck_task_type_job_kind"):
            _x(conn, "INSERT INTO task_type (id, created_at, updated_at, company_id, key, name, "
                     "job_kind) VALUES (:id, now(), now(), :co, 'k2', 'n', 'PLAN_CHANGE')",
               id=uuid.uuid4(), co=co)
        sp.rollback()


def test_permission_is_admin_only(conn):
    holders = {r[0] for r in _x(conn, (
        "SELECT r.name FROM role_permission rp JOIN role r ON r.id = rp.role_id "
        "JOIN permission p ON p.id = rp.permission_id "
        "WHERE p.name = 'client_services.downgrade' AND r.company_id IS NULL"))}
    assert holders == {"ADMIN"}


def test_round_trip_and_downgrade_refusals():
    tt1 = load("versions/tt1_task_types.py", "tt1_task_types")
    engine = sa.create_engine(os.environ["PG_TEST_URL"])
    with engine.connect() as c:
        ctx = MigrationContext.configure(c)

        def run(fn):
            with Operations.context(ctx), ctx.begin_transaction():
                getattr(tt1, fn)()

        with c.begin():
            co = _company(c)
            cancelled = _task(c, co, status="CANCELLED")
        try:
            with pytest.raises(RuntimeError, match=r"1 CANCELLED task"):
                run("downgrade")
            with c.begin():
                _x(c, "DELETE FROM task WHERE id = :i", i=cancelled)
                order = _task(c, co, office_action="NETWORK_PLAN_CHANGE")
            with pytest.raises(RuntimeError, match=r"1 NETWORK_PLAN_CHANGE task"):
                run("downgrade")
            with c.begin():
                _x(c, "DELETE FROM task WHERE id = :i", i=order)
                field_order = _task(c, co, job_kind="PLAN_CHANGE")
            with pytest.raises(RuntimeError, match=r"1 PLAN_CHANGE task"):
                run("downgrade")
            with c.begin():
                _x(c, "DELETE FROM task WHERE id = :i", i=field_order)
            run("downgrade")
            with c.begin():
                assert _x(c, "SELECT to_regclass('task_type')").scalar() is None
            run("upgrade")
            run("upgrade")
            with c.begin():
                valid = _x(c, "SELECT array_agg(convalidated) FROM pg_constraint "
                              "WHERE conrelid = 'task'::regclass AND conname = ANY(:n)",
                           n=list(CHECKS)).scalar()
            assert valid == [True] * 3
        finally:
            with c.begin():
                _x(c, "DELETE FROM task WHERE company_id = :c", c=co)
                _x(c, "DELETE FROM company WHERE id = :c", c=co)
    engine.dispose()
