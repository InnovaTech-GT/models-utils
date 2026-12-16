"""ul1_user_channel_link on a real Postgres. Needs PG_TEST_URL at the ul1 head."""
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


def _user(conn):
    co, u = uuid.uuid4(), uuid.uuid4()
    _x(conn, "INSERT INTO company (id, created_at, name, tier_id) "
             "SELECT :id, now(), :n, id FROM tier LIMIT 1", id=co, n=f"ul1-{co}")
    _x(conn, 'INSERT INTO "user" (id, created_at, name, email, age, password_hash, active, '
             "email_verified, company_id, is_super_admin) VALUES (:id, now(), 'u', :e, 30, 'x', "
             "true, true, :co, false)", id=u, e=f"{u}@ul1.test", co=co)
    return co, u


def _link(conn, co, u, **kw):
    row = {"id": uuid.uuid4(), "co": co, "u": u, "ch": "telegram", "s": "CODE", "ext": None} | kw
    _x(conn, "INSERT INTO user_channel_link (id, created_at, company_id, user_id, channel, status, "
             "external_id) VALUES (:id, now(), :co, :u, :ch, :s, :ext)", **row)


@pytest.fixture()
def conn():
    engine = sa.create_engine(os.environ["PG_TEST_URL"])
    with engine.connect() as connection:
        tx = connection.begin()
        yield connection
        tx.rollback()
    engine.dispose()


def _refused(conn, match, **kw):
    with conn.begin_nested() as sp:
        with pytest.raises(sa.exc.IntegrityError, match=match):
            _link(conn, **kw)
        sp.rollback()


def test_checks_channel_status(conn):
    co, u = _user(conn)
    _refused(conn, "ck_user_channel_link_channel", co=co, u=u, ch="sms")
    _refused(conn, "ck_user_channel_link_status", co=co, u=u, s="NOPE")


def test_one_live_link_per_external_id(conn):
    co, u1 = _user(conn)
    _, u2 = _user(conn)
    _link(conn, co, u1, s="ACTIVE", ext="99")
    _refused(conn, "uq_user_channel_link_external_live", co=co, u=u2, s="PENDING", ext="99")


def test_one_live_link_per_user(conn):
    co, u = _user(conn)
    _link(conn, co, u, s="CODE")
    _refused(conn, "uq_user_channel_link_user_live", co=co, u=u, s="PENDING", ext="1")


def test_revoked_rows_do_not_block_relink(conn):
    co, u = _user(conn)
    _link(conn, co, u, s="REVOKED", ext="7")
    _link(conn, co, u, s="REVOKED", ext="7")
    _link(conn, co, u, s="ACTIVE", ext="7")


def test_round_trip_removes_bot_families():
    ul1 = load("versions/ul1_user_channel_link.py", "ul1_user_channel_link")
    engine = sa.create_engine(os.environ["PG_TEST_URL"])
    with engine.connect() as c:
        ctx = MigrationContext.configure(c)

        def run(fn):
            with Operations.context(ctx), ctx.begin_transaction():
                getattr(ul1, fn)()

        with c.begin():
            co, u = _user(c)
            for t in ("bot", "web"):
                _x(c, "INSERT INTO auth_refresh_token (jti, family_id, user_id, company_id, client_type, "
                      "issued_at, expires_at) VALUES (:j, :f, :u, :co, :t, now(), now() + interval '1 day')",
                   j=uuid.uuid4().hex, f=uuid.uuid4(), u=u, co=co, t=t)
        try:
            run("downgrade")
            with c.begin():
                assert _x(c, "SELECT to_regclass('user_channel_link')").scalar() is None
                left = [r[0] for r in _x(c, "SELECT client_type FROM auth_refresh_token WHERE user_id = :u", u=u)]
                assert left == ["web"]
            run("upgrade")
            run("upgrade")
            with c.begin():
                assert _x(c, "SELECT to_regclass('user_channel_link')").scalar() is not None
        finally:
            with c.begin():
                _x(c, "DELETE FROM auth_refresh_token WHERE user_id = :u", u=u)
                _x(c, 'DELETE FROM "user" WHERE id = :u', u=u)
                _x(c, "DELETE FROM company WHERE id = :c", c=co)
    engine.dispose()
