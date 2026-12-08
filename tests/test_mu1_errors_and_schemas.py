"""MU-1 (6.45.0): handle_exceptions re-raise, request_id on 5xx bodies, 422
`path`, optional-field defaults (CL-04), InventoryItemUpdate.device_type_id
(IN-05) and the public wait_seconds (cluster 02)."""
import importlib
import inspect
import json
import pkgutil
import types
import typing
import uuid

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel
from sqlalchemy.exc import DataError, IntegrityError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

import database_utils.schemas as schemas_pkg
from database_utils.middleware.logging_middleware import LoggingMiddleware
from database_utils.schemas.client import ClientCreate
from database_utils.schemas.company import CompanyCreate
from database_utils.schemas.inventory import InventoryItemUpdate
from database_utils.schemas.playbook import _wait_seconds, wait_seconds
from database_utils.utils import exception_handlers as eh
from database_utils.utils.error_handling import handle_exceptions


# ---------------------------------------------------------------- handle_exceptions

@pytest.mark.parametrize("exc", [
    IntegrityError("s", {}, Exception("uq_x")), OperationalError("s", {}, Exception("x")),
    DataError("s", {}, Exception("x"))])
async def test_db_errors_are_reraised(exc):
    @handle_exceptions
    async def route():
        raise exc

    with pytest.raises(type(exc)):
        await route()


# ---------------------------------------------------------------- ASGI app

def _app():
    app = FastAPI()
    app.add_exception_handler(StarletteHTTPException, eh.http_exception_handler)
    app.add_exception_handler(RequestValidationError, eh.validation_exception_handler)
    app.add_exception_handler(IntegrityError, eh.integrity_error_handler)
    app.add_exception_handler(Exception, eh.general_exception_handler)
    app.add_middleware(LoggingMiddleware)

    class Step(BaseModel):
        path: str

    class Body(BaseModel):
        definition: dict
        steps: list[Step] = []

    @app.post("/body")
    async def body(b: Body):
        return {}

    @app.get("/integrity")
    @handle_exceptions
    async def integrity():
        raise IntegrityError("s", {}, Exception("duplicate key value"))

    @app.get("/decorated")
    @handle_exceptions
    async def decorated():
        raise RuntimeError("secret detail")

    @app.get("/undecorated")
    async def undecorated():
        raise RuntimeError("secret detail")

    return app


async def _call(method, path, body=None):
    raw = json.dumps(body).encode() if body is not None else b""
    sent = []
    scope = {"type": "http", "method": method, "path": path, "raw_path": path.encode(), "query_string": b"",
             "headers": [(b"content-type", b"application/json")], "client": ("1.2.3.4", 1),
             "server": ("t", 80), "scheme": "http", "http_version": "1.1", "root_path": ""}
    received = [{"type": "http.request", "body": raw, "more_body": False}]

    async def receive():
        return received.pop(0) if received else {"type": "http.disconnect"}

    async def send(msg):
        sent.append(msg)

    try:
        await _app()(scope, receive, send)
    except RuntimeError:
        pass  # ServerErrorMiddleware re-raises after answering
    start = next(m for m in sent if m["type"] == "http.response.start")
    data = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], {k.decode().lower(): v.decode() for k, v in start["headers"]}, json.loads(data)


async def test_integrity_route_is_409_not_500():
    status, _h, body = await _call("GET", "/integrity")
    assert status == 409 and body["error"]["code"] == 409
    assert "constraint" in body["error"]


async def test_decorated_500_carries_the_request_id():
    status, headers, body = await _call("GET", "/decorated")
    assert status == 500
    assert body["error"]["request_id"] == headers["x-request-id"]
    assert "secret detail" not in json.dumps(body)


async def test_undecorated_500_carries_the_request_id():
    status, _h, body = await _call("GET", "/undecorated")
    assert status == 500
    uuid.UUID(body["error"]["request_id"])


async def test_4xx_has_no_request_id():
    _s, _h, body = await _call("POST", "/body", {"definition": 1})
    assert "request_id" not in body["error"]


async def test_422_path_is_dotted_and_field_unchanged():
    _s, _h, body = await _call("POST", "/body", {"definition": 1})
    d = body["error"]["details"][0]
    assert (d["path"], d["field"]) == ("definition", "definition")


async def test_422_nested_field_named_path_keeps_its_prefix():
    _s, _h, body = await _call("POST", "/body", {"definition": {}, "steps": [{"path": 5}]})
    d = body["error"]["details"][0]
    assert (d["path"], d["field"]) == ("steps.0.path", "path")


# ---------------------------------------------------------------- optional defaults (CL-04)

def test_client_and_company_create_need_only_a_name():
    ClientCreate(name="X")
    CompanyCreate(name="X")


def _required_none_fields():
    """Fields a class declares itself that admit None yet have no default."""
    hits = set()
    for mod in pkgutil.iter_modules(schemas_pkg.__path__):
        m = importlib.import_module(f"database_utils.schemas.{mod.name}")
        for name, cls in inspect.getmembers(m, inspect.isclass):
            if cls.__module__ != m.__name__ or not issubclass(cls, BaseModel):
                continue
            if not name.endswith(("Base", "Create", "Update")):
                continue
            for f in cls.__dict__.get("__annotations__", {}):
                info = cls.model_fields.get(f)
                if info is None or not info.is_required():
                    continue
                ann = info.annotation
                if ann is type(None) or (typing.get_origin(ann) in (typing.Union, types.UnionType)
                                         and type(None) in typing.get_args(ann)):
                    hits.add(f"{name}.{f}")
    return hits


def test_no_schema_requires_a_nullable_field():
    # OrderBase.client_id: a deliberate legacy exception.
    assert _required_none_fields() <= {"OrderBase.client_id"}


def test_meta_check_catches_a_planted_required_nullable(monkeypatch):
    from typing import Optional

    class PlantedBase(BaseModel):
        foo: Optional[str]

    class PlantedCreate(PlantedBase):
        pass

    monkeypatch.setattr(schemas_pkg.client, "PlantedBase", PlantedBase, raising=False)
    monkeypatch.setattr(schemas_pkg.client, "PlantedCreate", PlantedCreate, raising=False)
    PlantedBase.__module__ = PlantedCreate.__module__ = schemas_pkg.client.__name__
    hits = _required_none_fields()
    assert "PlantedBase.foo" in hits and "PlantedCreate.foo" not in hits


# ---------------------------------------------------------------- IN-05 / wait_seconds

def test_inventory_update_accepts_device_type_id():
    tid = uuid.uuid4()
    assert InventoryItemUpdate(device_type_id=str(tid)).device_type_id == tid
    assert InventoryItemUpdate().device_type_id is None
    assert "device_type_id" not in InventoryItemUpdate().model_dump(exclude_unset=True)


def test_wait_seconds_public_with_private_alias():
    step = {"wait_until": {"tries": 3, "interval_seconds": 20}}
    assert wait_seconds(step) == 60 == _wait_seconds(step)
    assert wait_seconds({}) == 0
