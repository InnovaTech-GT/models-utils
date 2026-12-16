"""ak1_api_keys on a real Postgres: the CHECK takes api/bot and refuses the rest,
and the downgrade deletes api/bot rows (keeps web), restores the two-value CHECK,
and the upgrade brings back a VALIDATED four-value CHECK. Needs PG_TEST_URL at
the ak1 head or later; the round trip commits and always ends upgraded."""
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

NAME = "ck_auth_refresh_token_client_type"


def _x(conn, sql, **params):
    return conn.execute(sa.text(sql), params)


def _user(conn):
    co, u = uuid.uuid4(), uuid.uuid4()
    _x(conn, "INSERT INTO company (id, created_at, name, tier_id) "
             "SELECT :id, now(), :n, id FROM tier LIMIT 1", id=co, n=f"ak1-{co}")
    _x(conn, 'INSERT INTO "user" (id, created_at, name, email, age, password_hash, active, '
             "email_verified, company_id, is_super_admin) VALUES (:id, now(), 'u', :e, 30, 'x', "
             "true, true, :co, false)", id=u, e=f"{u}@ak1.test", co=co)
    return co, u


def _token(conn, co, u, client_type, **kw):
    jti = kw.pop("jti", uuid.uuid4().hex)
    _x(conn, "INSERT INTO auth_refresh_token (jti, family_id, user_id, company_id, client_type, "
             "issued_at, expires_at, name) VALUES (:j, :f, :u, :co, :t, now(), now() + interval '1 day', :n)",
       j=jti, f=uuid.uuid4(), u=u, co=co, t=client_type, n=kw.get("name"))
    return jti


@pytest.fixture()
def conn():
    engine = sa.create_engine(os.environ["PG_TEST_URL"])
    with engine.connect() as connection:
        tx = connection.begin()
        yield connection
        tx.rollback()
    engine.dispose()


def test_check_accepts_api_and_bot(conn):
    co, u = _user(conn)
    _token(conn, co, u, "api", name="laptop")
    _token(conn, co, u, "bot")


def test_check_refuses_other(conn):
    co, u = _user(conn)
    with conn.begin_nested() as sp:
        with pytest.raises(sa.exc.IntegrityError, match=NAME):
            _token(conn, co, u, "cli")
        sp.rollback()


def test_round_trip_deletes_api_rows():
    ak1 = load("versions/ak1_api_keys.py", "ak1_api_keys")
    engine = sa.create_engine(os.environ["PG_TEST_URL"])
    with engine.connect() as c:
        ctx = MigrationContext.configure(c)

        def run(fn):
            with Operations.context(ctx), ctx.begin_transaction():
                getattr(ak1, fn)()

        with c.begin():
            co, u = _user(c)
            api, bot, web = (_token(c, co, u, t) for t in ("api", "bot", "web"))
        try:
            run("downgrade")
            with c.begin():
                left = {r[0] for r in _x(c, "SELECT jti FROM auth_refresh_token WHERE user_id = :u", u=u)}
                assert left == {web}
                assert "'api'" not in _x(
                    c, "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :n", n=NAME).scalar()
            run("upgrade")
            run("upgrade")
            with c.begin():
                row = _x(c, "SELECT convalidated, pg_get_constraintdef(oid) FROM pg_constraint "
                            "WHERE conname = :n", n=NAME).one()
            assert row[0] is True and all(f"'{v}'" in row[1] for v in ("web", "mobile", "api", "bot"))
        finally:
            with c.begin():
                _x(c, "DELETE FROM auth_refresh_token WHERE user_id = :u", u=u)
                _x(c, 'DELETE FROM "user" WHERE id = :u', u=u)
                _x(c, "DELETE FROM company WHERE id = :c", c=co)
    engine.dispose()
