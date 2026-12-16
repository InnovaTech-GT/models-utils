"""ul1_user_channel_link (SG-06): model, partial uniques, CHECKs, revision."""
import uuid

import pytest
from _mi_helpers import load
from sqlalchemy.exc import IntegrityError

from database_utils.models.auth import LINK_CHANNELS, LINK_STATUSES, UserChannelLink


def test_revision_chain_and_constants_match_model():
    m = load("versions/ul1_user_channel_link.py", "ul1_user_channel_link")
    assert m.revision == "ul1_user_channel_link" and m.down_revision == "ot1_office_terminate"
    assert len(m.revision) <= 32
    assert m.LINK_CHANNELS == LINK_CHANNELS and m.LINK_STATUSES == LINK_STATUSES
    assert LINK_STATUSES == ("CODE", "PENDING", "ACTIVE", "REVOKED")


def _link(user=None, **kw):
    base = dict(company_id=uuid.uuid4(), user_id=user or uuid.uuid4(), channel="telegram", status="CODE")
    return UserChannelLink(**(base | kw))


def _refused(db, link):
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.add(link)
            db.flush()


def test_checks(db):
    _refused(db, _link(channel="sms"))
    _refused(db, _link(status="NOPE"))


def test_one_live_link_per_external_id(db):
    co = uuid.uuid4()
    db.add(_link(company_id=co, status="ACTIVE", external_id="99"))
    db.flush()
    _refused(db, _link(company_id=co, status="PENDING", external_id="99"))
    db.add(_link(company_id=uuid.uuid4(), status="ACTIVE", external_id="99"))  # other company
    db.flush()


def test_one_live_link_per_user(db):
    u = uuid.uuid4()
    db.add(_link(user=u, status="CODE"))
    db.flush()
    _refused(db, _link(user=u, status="PENDING", external_id="1"))


def test_revoked_rows_do_not_block_relink(db):
    u, co = uuid.uuid4(), uuid.uuid4()
    db.add(_link(user=u, company_id=co, status="REVOKED", external_id="7"))
    db.add(_link(user=u, company_id=co, status="REVOKED", external_id="7"))
    db.flush()
    db.add(_link(user=u, company_id=co, status="ACTIVE", external_id="7"))
    db.flush()
