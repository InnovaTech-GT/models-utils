"""ak1_api_keys (SG-03): auth_refresh_token takes api/bot rows and a name."""
import uuid
from datetime import timedelta

import pytest
from _mi_helpers import load
from sqlalchemy import CheckConstraint, create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from database_utils.database import Base
from database_utils.models.auth import (
    API_KEY_CLIENT_TYPE_CHECK, REFRESH_CLIENT_TYPES, Company, RefreshToken, Tier, User,
)
from database_utils.utils.timezone_utils import now_gt


def test_revision_chain_and_check_text():
    m = load("versions/ak1_api_keys.py", "ak1_api_keys")
    assert m.revision == "ak1_api_keys" and m.down_revision == "pv1_payment_void_request"
    assert len(m.revision) <= 32
    check = next(c for c in RefreshToken.__table__.constraints if isinstance(c, CheckConstraint))
    assert m.CHECK == API_KEY_CLIENT_TYPE_CHECK == str(check.sqltext)
    assert REFRESH_CLIENT_TYPES == ("web", "mobile", "api", "bot")
    assert m.NAME == check.name


def test_sqlite_accepts_api_name():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[
        Tier.__table__, Company.__table__, User.__table__, RefreshToken.__table__])
    db = sessionmaker(bind=engine)()
    tier = Tier(name="T", price=0.0)
    db.add(tier)
    db.flush()
    co = Company(name="C", tier_id=tier.id)
    db.add(co)
    db.flush()
    user = User(name="U", email="u@example.com", age=1, password_hash="x", company_id=co.id)
    db.add(user)
    db.flush()

    def row(jti, client_type, **kw):
        return RefreshToken(jti=jti, family_id=uuid.uuid4(), user_id=user.id, company_id=co.id,
                            client_type=client_type, expires_at=now_gt() + timedelta(days=1), **kw)

    db.add_all([row("a", "api", name="mi laptop"), row("b", "bot"), row("c", "web")])
    db.flush()
    assert db.get(RefreshToken, "a").name == "mi laptop" and db.get(RefreshToken, "c").name is None
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.add(row("d", "cli"))
            db.flush()
    db.close()
