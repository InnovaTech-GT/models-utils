"""is1_inventory_stock_unassigned on a real Postgres (IN-14): the CHECK refuses
an IN_STOCK item holding a client, the upgrade refuses while a dirty row exists,
and downgrade/upgrade round-trip to a VALIDATED constraint.

The round trip commits (the upgrade's VALIDATE runs in an autocommit block), so
it cleans its rows up and always ends with the CHECK re-applied."""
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

NAME = "ck_inventory_item_stock_unassigned"


def _x(conn, sql, **params):
    return conn.execute(sa.text(sql), params)


def _seed(conn):
    """Company, client and an INSTALLED item held by the client; returns ids."""
    co, cl, t, item = (uuid.uuid4() for _ in range(4))
    _x(conn, "INSERT INTO company (id, created_at, name, tier_id) "
             "SELECT :id, now(), :n, id FROM tier LIMIT 1", id=co, n=f"is1-{co}")
    _x(conn, "INSERT INTO client (id, created_at, name, company_id, code) "
             "VALUES (:id, now(), 'c', :co, :code)", id=cl, co=co, code=cl.hex[:8].upper())
    _x(conn, "INSERT INTO device_type (id, created_at, updated_at, name, company_id, "
             "category_id, is_serialized) SELECT :id, now(), now(), 'is1-type', :co, id, true "
             "FROM device_category LIMIT 1", id=t, co=co)
    _x(conn, "INSERT INTO inventory_item (id, created_at, updated_at, company_id, device_type_id, "
             "network_attached, status, client_id) "
             "VALUES (:id, now(), now(), :co, :t, false, 'INSTALLED', :cl)", id=item, co=co, t=t, cl=cl)
    return {"co": co, "cl": cl, "t": t, "item": item}


@pytest.fixture()
def conn():
    engine = sa.create_engine(os.environ["PG_TEST_URL"])
    with engine.connect() as connection:
        tx = connection.begin()
        yield connection
        tx.rollback()
    engine.dispose()


def test_check_refuses_in_stock_with_client(conn):
    ids = _seed(conn)
    with conn.begin_nested() as sp:
        with pytest.raises(sa.exc.IntegrityError, match=NAME):
            _x(conn, "UPDATE inventory_item SET status = 'IN_STOCK' WHERE id = :i", i=ids["item"])
        sp.rollback()
    _x(conn, "UPDATE inventory_item SET status = 'IN_STOCK', client_id = NULL WHERE id = :i",
       i=ids["item"])


def test_round_trip_and_precheck():
    is1 = load("versions/is1_inventory_stock_unassigned.py", "is1_inventory_stock_unassigned")
    engine = sa.create_engine(os.environ["PG_TEST_URL"])
    with engine.connect() as c:
        ctx = MigrationContext.configure(c)

        def run(fn):
            with Operations.context(ctx), ctx.begin_transaction():
                getattr(is1, fn)()

        with c.begin():
            ids = _seed(c)
        try:
            run("downgrade")
            run("downgrade")
            with c.begin():
                _x(c, "UPDATE inventory_item SET status = 'IN_STOCK' WHERE id = :i", i=ids["item"])
            with pytest.raises(RuntimeError, match=r"1 IN_STOCK .*--apply S first"):
                run("upgrade")
            with c.begin():
                _x(c, "UPDATE inventory_item SET client_id = NULL WHERE id = :i", i=ids["item"])
            run("upgrade")
            run("upgrade")
            with c.begin():
                valid = _x(c, "SELECT array_agg(convalidated) FROM pg_constraint WHERE conname = :n",
                           n=NAME).scalar()
            assert valid == [True]
        finally:
            with c.begin():
                _x(c, "DELETE FROM inventory_item WHERE id = :i", i=ids["item"])
            run("upgrade")
            with c.begin():
                _x(c, "DELETE FROM device_type WHERE id = :i", i=ids["t"])
                _x(c, "DELETE FROM client WHERE id = :i", i=ids["cl"])
                _x(c, "DELETE FROM company WHERE id = :i", i=ids["co"])
    engine.dispose()
