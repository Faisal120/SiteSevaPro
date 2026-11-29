"""Meta WhatsApp Cloud API webhook and admin delivery visibility."""
from __future__ import annotations

import hashlib
import hmac
import os

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from core import db, require_roles
from services.outbound_notification_service import outbound_notification_service


router = APIRouter(prefix="/api", tags=["WhatsApp"])


@router.get("/whatsapp/webhook", response_class=PlainTextResponse)
async def verify_webhook(
    mode: str | None = Query(default=None, alias="hub.mode"),
    token: str | None = Query(default=None, alias="hub.verify_token"),
    challenge: str | None = Query(default=None, alias="hub.challenge"),
):
    expected = os.getenv("WHATSAPP_WEBHOOK_VERIFY_TOKEN", "")
    if not expected or mode != "subscribe" or not hmac.compare_digest(token or "", expected):
        raise HTTPException(403, "Webhook verification failed")
    return challenge or ""


@router.post("/whatsapp/webhook")
async def whatsapp_webhook(request: Request):
    raw = await request.body()
    app_secret = os.getenv("WHATSAPP_APP_SECRET", "").strip()
    signature = request.headers.get("x-hub-signature-256", "")
    if not app_secret:
        raise HTTPException(503, "Webhook signature verification is not configured")
    expected = "sha256=" + hmac.new(app_secret.encode(), raw, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(signature, expected):
        raise HTTPException(401, "Invalid webhook signature")

    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(400, "Invalid webhook payload")
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value") or {}
            for status in value.get("statuses", []):
                errors = status.get("errors") or []
                provider_error = errors[0] if errors and isinstance(errors[0], dict) else None
                if status.get("id") and status.get("status"):
                    await outbound_notification_service.update_provider_status(
                        status["id"],
                        status["status"],
                        status.get("timestamp"),
                        provider_error,
                    )
    return {"ok": True}


@router.get("/admin/whatsapp/status")
async def whatsapp_status(_: dict = Depends(require_roles("SUPER_ADMIN"))):
    required = {
        "access_token": bool(
            os.getenv("WHATSAPP_ACCESS_TOKEN") or os.getenv("WHATSAPP_API_TOKEN")
        ),
        "phone_number_id": bool(os.getenv("WHATSAPP_PHONE_NUMBER_ID")),
        "verify_token": bool(os.getenv("WHATSAPP_WEBHOOK_VERIFY_TOKEN")),
        "app_secret": bool(os.getenv("WHATSAPP_APP_SECRET")),
    }
    return {
        "configured": all(required.values()),
        "requirements": required,
        "api_version": os.getenv("WHATSAPP_API_VERSION", "v27.0"),
        "templates": {
            "account_approved": os.getenv("WHATSAPP_ACCOUNT_APPROVED_TEMPLATE", "siteseva_account_approved"),
            "credentials": os.getenv(
                "WHATSAPP_CREDENTIALS_TEMPLATE",
                "siteseva_account_credentials",
            ),
            "password_reset": os.getenv(
                "WHATSAPP_PASSWORD_RESET_TEMPLATE",
                "siteseva_password_reset",
            ),
            "approval": os.getenv(
                "WHATSAPP_APPROVAL_TEMPLATE",
                "siteseva_approval_update",
            ),
        },
        "template_languages": {
            "account_approved": os.getenv("WHATSAPP_ACCOUNT_APPROVED_TEMPLATE_LANGUAGE") or os.getenv("WHATSAPP_TEMPLATE_LANGUAGE", "en"),
            "credentials": os.getenv("WHATSAPP_ACTIVATION_TEMPLATE_LANGUAGE") or os.getenv("WHATSAPP_TEMPLATE_LANGUAGE", "en"),
            "password_reset": os.getenv("WHATSAPP_PASSWORD_RESET_TEMPLATE_LANGUAGE") or os.getenv("WHATSAPP_TEMPLATE_LANGUAGE", "en"),
            "approval": os.getenv("WHATSAPP_APPROVAL_TEMPLATE_LANGUAGE") or os.getenv("WHATSAPP_TEMPLATE_LANGUAGE", "en"),
        },
        # A phone-number lookup confirms the sending number, not a template's
        # approval/category/body contract. This explicit reminder prevents an
        # HTTP 200 lookup from being mistaken for template validation.
        "template_contract": {
            "account_approved": {"body_text_parameters": 3, "authentication_button": False},
            "credentials": {"body_text_parameters": 1, "authentication_copy_code_button_index": 0},
            "password_reset": {"body_text_parameters": 1, "authentication_copy_code_button_index": 0},
            "approval": {"body_text_parameters": 3, "authentication_button": False},
            "meta_manager_confirmation_required": True,
        },
    }


@router.get("/admin/whatsapp/deliveries")
async def whatsapp_deliveries(
    status: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    _: dict = Depends(require_roles("SUPER_ADMIN")),
):
    query = {"status": status.upper()} if status else {}
    projection = {
        "_id": 0,
        "id": 1,
        "event": 1,
        "status": 1,
        "recipient_masked": 1,
        "template_name": 1,
        "provider_message_id": 1,
        "last_error": 1,
        "provider_http_status": 1,
        "provider_error_code": 1,
        "provider_error_subcode": 1,
        "provider_fbtrace_id": 1,
        "diagnostics_sanitized": 1,
        "attempts": 1,
        "created_at": 1,
        "updated_at": 1,
    }
    records = await db.outbound_notifications.find(
        query,
        projection,
    ).sort("created_at", -1).limit(limit).to_list(limit)
    for record in records:
        # New records contain only a persisted mask. Safely support historic
        # records while their old raw recipient field is retained for audit.
        phone = record.pop("to", "")
        record["recipient"] = record.pop("recipient_masked", None) or (
            f"{phone[:3]}••••••{phone[-3:]}" if len(phone) >= 6 else "••••"
        )
        if not record.pop("diagnostics_sanitized", False) and record.get("last_error"):
            # Historic rows may pre-date the response-sanitisation boundary.
            # Do not expose a provider-supplied legacy error body to the UI.
            record["last_error"] = "Legacy provider failure recorded; detailed provider text is intentionally hidden."
    return records
