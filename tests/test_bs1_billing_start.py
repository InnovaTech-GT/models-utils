"""bs1_billing_start_date (doc 78): client_service.billing_start_date, the
display-only billing_start property and the backdated-create schemas."""
import uuid
from datetime import date, datetime, timezone

import pytest
from _mi_helpers import load
from pydantic import ValidationError
from sqlalchemy import Date

from database_utils.models.isp import ClientService
from database_utils.schemas.billing_due import (
    BackdatePreviewOut, BillingStartIn, RegeneratePeriodRequest, RegeneratePeriodResponse,
)
from database_utils.schemas.client_service import ClientServiceCreate, ClientServiceOut
from database_utils.schemas.order import OrderLastPaymentOut


def _bs1():
    return load("versions/bs1_billing_start_date.py", "bs1_billing_start_date")


def test_revision_chain():
    m = _bs1()
    assert m.revision == "bs1_billing_start_date" and m.down_revision == "ow1_onu_web"
    assert len(m.revision) <= 32


def test_migration_is_additive_with_lock_timeout():
    body = open(_bs1().__file__).read()
    upgrade = body.split("def upgrade")[1].split("def downgrade")[0]
    for forbidden in ("drop_", "DROP", "UPDATE", "NOT NULL", "DEFAULT"):
        assert forbidden not in upgrade
    assert "SET lock_timeout = '5s'" in upgrade
    assert "ADD COLUMN IF NOT EXISTS billing_start_date DATE" in upgrade


def test_column_is_nullable_date():
    col = ClientService.__table__.c["billing_start_date"]
    assert isinstance(col.type, Date) and col.nullable
    assert col.default is None and col.server_default is None


def test_billing_start_property():
    assert ClientService(billing_start_date=date(2026, 6, 3)).billing_start == date(2026, 6, 3)
    # 2026-11-01 03:00 UTC is still Oct 31 in Guatemala (UTC-6)
    cs = ClientService(created_at=datetime(2026, 11, 1, 3, tzinfo=timezone.utc))
    assert cs.billing_start == date(2026, 10, 31)
    assert ClientService().billing_start is None


def _base():
    return {"client_id": uuid.uuid4(), "service_plan_id": uuid.uuid4()}


def test_old_create_payload_unchanged():
    c = ClientServiceCreate(**_base())
    assert c.start_date is None and c.network_managed is False
    assert c.cpe_device_type_id is None and c.cpe_serial is None
    assert c.paid_period_dates == [] and c.installation_fee_paid is False


def test_create_explicit_falsy_and_serial_strip():
    c = ClientServiceCreate(**_base(), start_date=None, network_managed=False,
                            cpe_device_type_id=None, cpe_serial="  ", paid_period_dates=[],
                            installation_fee_paid=False)
    assert c.cpe_serial is None
    c = ClientServiceCreate(**_base(), start_date="2026-06-03", cpe_serial=" ZTEG1234 ",
                            paid_period_dates=["2026-06-03"], installation_fee_paid=True)
    assert c.start_date == date(2026, 6, 3) and c.cpe_serial == "ZTEG1234"
    assert c.paid_period_dates == [date(2026, 6, 3)]
    with pytest.raises(ValidationError):
        ClientServiceCreate(**_base(), cpe_serial="X" * 65)


def test_out_schemas_expose_new_fields():
    assert {"billing_start_date", "billing_start"} <= set(ClientServiceOut.model_fields)
    p = OrderLastPaymentOut(id=uuid.uuid4(), paid_at=datetime.now(timezone.utc),
                            method="LEGACY", reference="PREVIOUS")
    assert p.reference == "PREVIOUS"
    assert OrderLastPaymentOut(id=uuid.uuid4(), paid_at=datetime.now(timezone.utc),
                               method="CASH").reference is None


def test_billing_due_schemas():
    assert RegeneratePeriodRequest(period_dates=[]).paid_period_dates == []
    assert RegeneratePeriodResponse(generated_orders=[], failed_periods=[], success_count=0,
                                    failure_count=0).paid_order_ids == []
    assert BillingStartIn(billing_start_date="2026-06-03").note is None
    with pytest.raises(ValidationError):
        BillingStartIn(billing_start_date="2026-06-03", note="x" * 501)
    out = BackdatePreviewOut(periods=[], period_amount_cents=15000, installation_fee_cents=None,
                             next_generation_date=datetime(2026, 12, 3, tzinfo=timezone.utc),
                             billing_day=3)
    assert out.billing_day == 3
