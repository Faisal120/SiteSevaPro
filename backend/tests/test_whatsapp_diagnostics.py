"""Regression tests for sanitized Meta WhatsApp delivery diagnostics.

Provider HTTP calls are always replaced here: these tests must never send a
real WhatsApp message. The real Mongo payment integration suite remains a
separate required test and is not mocked by this file.
"""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.testclient import TestClient

os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27017")
os.environ.setdefault("DB_NAME", "siteseva_whatsapp_test")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret")
os.environ.setdefault("SUPER_ADMIN_EMAIL", "admin@testing.sitesevapro.in")
os.environ.setdefault("SUPER_ADMIN_PASSWORD", "not-a-production-password")

from api import whatsapp as whatsapp_api
from api import admin as admin_api
from services import outbound_notification_service as outbound_module


class _Cursor:
    def __init__(self, rows):
        self.rows = rows

    def sort(self, *_args):
        return self

    def limit(self, limit):
        self.rows = self.rows[:limit]
        return self

    async def to_list(self, _limit):
        return [dict(row) for row in self.rows]


class _Notifications:
    def __init__(self):
        self.rows: list[dict] = []

    async def insert_one(self, document):
        self.rows.append(dict(document))

    async def find_one(self, query, _projection=None):
        for row in self.rows:
            if query.get("id") and row.get("id") != query["id"]:
                continue
            if query.get("dedupe_key") and row.get("dedupe_key") != query["dedupe_key"]:
                continue
            wanted = query.get("status")
            if isinstance(wanted, dict) and row.get("status") not in wanted.get("$in", []):
                continue
            if query.get("provider_message_id") and row.get("provider_message_id") != query["provider_message_id"]:
                continue
            return dict(row)
        return None

    async def update_one(self, query, update):
        row = await self.find_one(query)
        if not row:
            return
        original = next(item for item in self.rows if item["id"] == row["id"])
        original.update(update.get("$set", {}))
        for key in update.get("$unset", {}):
            original.pop(key, None)

    def find(self, query, _projection=None):
        rows = [
            row for row in self.rows
            if not query.get("status") or row.get("status") == query["status"]
        ]
        return _Cursor(rows)


class _Db:
    def __init__(self):
        self.outbound_notifications = _Notifications()


class _Users:
    def __init__(self, user):
        self.user = dict(user)
        self.insert_calls = 0

    async def find_one(self, query, _projection=None):
        if self.user.get("id") == query.get("id") and self.user.get("role") == query.get("role"):
            return dict(self.user)
        return None

    async def update_one(self, query, update):
        if self.user.get("id") == query.get("id"):
            self.user.update(update.get("$set", {}))


class _AdminDb:
    def __init__(self, user):
        self.users = _Users(user)


@dataclass
class _Response:
    status_code: int
    body: dict

    @property
    def ok(self):
        return 200 <= self.status_code < 300

    @property
    def content(self):
        return b"{}"

    def json(self):
        return self.body


def _configure(monkeypatch):
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "test-access-token")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "123456789")
    monkeypatch.setenv("WHATSAPP_TEMPLATE_LANGUAGE", "en")


def _send(service):
    return service.send_template(
        event="ACCOUNT_APPROVED",
        phone="+919876543210",
        template_name="siteseva_account_approved",
        values=["Contractor", "Company", "login-id"],
    )


def test_meta_error_is_sanitized_and_persisted_without_raw_response(monkeypatch):
    _configure(monkeypatch)
    database = _Db()
    monkeypatch.setattr(outbound_module, "db", database)
    raw_message = "OAuth token secret-token-value must never be retained"
    monkeypatch.setattr(
        outbound_module.requests,
        "post",
        lambda *_args, **_kwargs: _Response(401, {"error": {"message": raw_message, "code": 190, "error_subcode": 463, "fbtrace_id": "Abc_123-xyz"}}),
    )
    result = asyncio.run(_send(outbound_module.OutboundNotificationService()))
    stored = database.outbound_notifications.rows[0]
    assert result["status"] == "FAILED"
    assert stored["provider_http_status"] == 401
    assert stored["provider_error_code"] == 190
    assert stored["provider_error_subcode"] == 463
    assert stored["provider_fbtrace_id"] == "Abc_123-xyz"
    assert stored["last_error"] == "Meta rejected the WhatsApp access token. Check the token and its permissions."
    assert raw_message not in str(stored)
    assert "9876543210" not in str(stored)


def test_successful_delivery_stores_only_safe_provider_metadata(monkeypatch):
    _configure(monkeypatch)
    database = _Db()
    monkeypatch.setattr(outbound_module, "db", database)
    monkeypatch.setattr(outbound_module.requests, "post", lambda *_args, **_kwargs: _Response(200, {"messages": [{"id": "wamid.safe-provider-id"}]}))
    result = asyncio.run(_send(outbound_module.OutboundNotificationService()))
    stored = database.outbound_notifications.rows[0]
    assert result["status"] == "ACCEPTED"
    assert stored["provider_http_status"] == 200
    assert stored["provider_message_id"] == "wamid.safe-provider-id"
    assert "to" not in stored
    assert stored["recipient_masked"] != "+919876543210"


def test_template_contract_error_does_not_make_a_provider_request(monkeypatch):
    _configure(monkeypatch)
    database = _Db()
    monkeypatch.setattr(outbound_module, "db", database)
    calls = {"count": 0}

    def post(*_args, **_kwargs):
        calls["count"] += 1
        raise AssertionError("provider must not be called for an invalid template contract")

    monkeypatch.setattr(outbound_module.requests, "post", post)
    result = asyncio.run(outbound_module.OutboundNotificationService().send_template(
        event="ACCOUNT_APPROVED",
        phone="+919876543210",
        template_name="siteseva_account_approved",
        values=["missing", "parameters"],
    ))
    assert result["status"] == "INVALID_TEMPLATE"
    assert calls["count"] == 0


def test_retry_then_success_clears_transient_meta_error(monkeypatch):
    _configure(monkeypatch)
    database = _Db()
    monkeypatch.setattr(outbound_module, "db", database)
    responses = [
        _Response(500, {"error": {"code": 131000, "message": "raw transient provider detail"}}),
        _Response(200, {"messages": [{"id": "wamid.retry-success"}]}),
    ]
    monkeypatch.setattr(outbound_module.requests, "post", lambda *_args, **_kwargs: responses.pop(0))
    original_sleep = asyncio.sleep
    monkeypatch.setattr(outbound_module.asyncio, "sleep", lambda *_args: original_sleep(0))
    result = asyncio.run(_send(outbound_module.OutboundNotificationService()))
    stored = database.outbound_notifications.rows[0]
    assert result["status"] == "ACCEPTED"
    assert stored["attempts"] == 2
    assert stored["provider_http_status"] == 200
    assert "provider_error_code" not in stored
    assert "last_error" not in stored


def test_whatsapp_diagnostics_endpoint_requires_super_admin(monkeypatch):
    database = _Db()
    database.outbound_notifications.rows.append({
        "id": "delivery-1", "event": "ACCOUNT_APPROVED", "status": "FAILED",
        "recipient_masked": "+919••••••210", "template_name": "siteseva_account_approved",
        "provider_http_status": 400, "provider_error_code": 132000,
        "provider_error_subcode": 2494073, "provider_fbtrace_id": "Trace_123",
        "last_error": "The template parameter count does not match Meta's approved template.",
        "created_at": "2026-01-01T00:00:00+00:00", "updated_at": "2026-01-01T00:00:00+00:00",
    })
    monkeypatch.setattr(whatsapp_api, "db", database)
    app = FastAPI()
    app.include_router(whatsapp_api.router)
    route = next(route for route in app.routes if getattr(route, "path", "") == "/api/admin/whatsapp/deliveries")
    dependency = route.dependant.dependencies[0].call
    assert any("SUPER_ADMIN" in cell.cell_contents for cell in dependency.__closure__ or ())
    with TestClient(app) as client:
        assert client.get("/api/admin/whatsapp/deliveries").status_code == 401
        app.dependency_overrides[dependency] = lambda: {"role": "SUPER_ADMIN", "id": "admin"}
        response = client.get("/api/admin/whatsapp/deliveries")
    assert response.status_code == 200
    record = response.json()[0]
    assert record["provider_error_code"] == 132000
    assert record["provider_fbtrace_id"] == "Trace_123"
    assert "to" not in record
    assert record["last_error"] == "Legacy provider failure recorded; detailed provider text is intentionally hidden."


def test_admin_resend_only_creates_a_new_delivery_attempt_not_an_account(monkeypatch):
    database = _AdminDb({
        "id": "contractor-1", "role": "CONTRACTOR", "password_setup_required": True,
        "password_hash": "existing-hash", "company_id": "company-1",
    })
    monkeypatch.setattr(admin_api, "db", database)

    async def resend(_user):
        return {"id": "delivery-resend", "status": "FAILED", "event": "ACCOUNT_APPROVED"}

    async def audit(*_args, **_kwargs):
        return None

    monkeypatch.setattr(admin_api.outbound_notification_service, "send_account_approved", resend)
    monkeypatch.setattr(admin_api.audit_repository, "log", audit)
    result = asyncio.run(admin_api.resend_contractor_credentials("contractor-1", {}))
    assert result["success"] is True
    assert database.users.insert_calls == 0
    assert database.users.user["password_hash"] == "existing-hash"
    assert database.users.user["credential_delivery_id"] == "delivery-resend"
