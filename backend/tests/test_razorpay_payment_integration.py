"""Real-Mongo integration tests for payment fulfilment durability.

Set MONGO_INTEGRATION_URL to an isolated disposable MongoDB database server to
run these tests. The suite fails closed when it is absent so it cannot quietly
turn a required real-database check into a skipped test.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from motor.motor_asyncio import AsyncIOMotorClient

os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27018")
os.environ.setdefault("DB_NAME", "sitesevapro_razorpay_test")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret")
os.environ.setdefault("SUPER_ADMIN_EMAIL", "admin@testing.sitesevapro.in")
os.environ.setdefault("SUPER_ADMIN_PASSWORD", "not-a-production-password")

from services import razorpay_payment_service as payment_module
from services import subscription_service as subscription_module
from services import design_credit_payment_service as credit_module
from services.plan_catalog import plan_details
from scripts import migrate_design_credit_ledger as credit_ledger_migration
from scripts import migrate_subscription_pricing as pricing_migration


def run(loop: asyncio.AbstractEventLoop, awaitable):
    """Run every integration coroutine on the Motor client's dedicated loop."""
    return loop.run_until_complete(awaitable)


class _NonClosingMongoClient:
    """Lets a migration test reuse its disposable fixture client safely."""

    def __init__(self, client):
        self._client = client

    @property
    def admin(self):
        return self._client.admin

    def __getitem__(self, name):
        return self._client[name]

    def close(self):
        # The fixture owns cleanup after assertions have read the database.
        return None


@pytest.fixture
def mongo_event_loop():
    """A fresh registered loop, unaffected by other tests' ``asyncio.run`` calls."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        yield loop
    finally:
        # Keep the loop registered until all dependent fixture teardown has
        # completed; pytest tears down mongo_db before this fixture.
        asyncio.set_event_loop(None)
        loop.close()


def integration_url() -> str:
    url = os.getenv("MONGO_INTEGRATION_URL", "").strip()
    if not url:
        pytest.fail(
            "MONGO_INTEGRATION_URL is required and must reference an isolated MongoDB instance",
            pytrace=False,
        )
    return url


@pytest.fixture
def mongo_db(monkeypatch, mongo_event_loop):
    # Motor 3/Python 3.12 no longer obtains a fallback event loop in the main
    # thread. Create/register ours first and bind this client to it explicitly.
    client = AsyncIOMotorClient(
        integration_url(),
        io_loop=mongo_event_loop,
        serverSelectionTimeoutMS=3000,
    )
    database = client[f"siteseva_payment_it_{uuid.uuid4().hex}"]
    database_ready = False
    try:
        run(mongo_event_loop, client.admin.command("ping"))
        database_ready = True
        run(mongo_event_loop, database.subscription_payments.create_index("id", unique=True))
        run(mongo_event_loop, database.subscription_payments.create_index("razorpay_order_id", unique=True, sparse=True))
        run(mongo_event_loop, database.subscription_payments.create_index("razorpay_payment_id", unique=True, sparse=True))
        run(mongo_event_loop, database.subscription_fulfilment_locks.create_index("company_id", unique=True))
        run(mongo_event_loop, database.subscription_credit_grants.create_index("payment_id", unique=True))
        run(mongo_event_loop, database.design_transactions.create_index("subscription_payment_id", unique=True, sparse=True))
        run(mongo_event_loop, database.notifications.create_index("dedupe_key", unique=True, sparse=True))
        run(mongo_event_loop, database.razorpay_webhook_events.create_index("event_id", unique=True))
        run(mongo_event_loop, database.razorpay_refunds.create_index("razorpay_refund_id", unique=True))
        run(mongo_event_loop, database.founding_offer_slots.create_index("id", unique=True))
        run(mongo_event_loop, database.founding_offer_company_claims.create_index("company_id", unique=True))
        run(mongo_event_loop, database.premium_trial_credit_grants.create_index("trial_marker", unique=True))
        run(mongo_event_loop, database.premium_trial_credit_grants.create_index([("status", 1), ("lease_expires_at", 1)]))
        run(mongo_event_loop, database.premium_trial_claims.create_index("company_id", unique=True))
        run(mongo_event_loop, database.design_transactions.create_index("premium_trial_marker", unique=True, sparse=True))
        run(mongo_event_loop, database.subscription_settings.create_index("id", unique=True))
        run(mongo_event_loop, database.design_credit_payments.create_index("id", unique=True))
        run(mongo_event_loop, database.design_credit_payments.create_index("razorpay_order_id", unique=True, sparse=True))
        run(mongo_event_loop, database.design_credit_payments.create_index("razorpay_payment_id", unique=True, sparse=True))
        run(mongo_event_loop, database.design_wallets.create_index("company_id", unique=True))
        run(mongo_event_loop, database.design_transactions.create_index("credit_purchase_payment_id", unique=True, sparse=True))
        run(mongo_event_loop, database.design_credit_webhook_events.create_index("event_id", unique=True))
        run(mongo_event_loop, database.design_credit_refunds.create_index("razorpay_refund_id", unique=True))
        run(mongo_event_loop, database.design_credit_adjustments.create_index("idempotency_key", unique=True))
        run(mongo_event_loop, database.design_credit_adjustments.create_index("adjustment_id", unique=True))
        run(mongo_event_loop, database.design_transactions.create_index("manual_adjustment_id", unique=True, sparse=True))

        monkeypatch.setattr(payment_module, "db", database)
        monkeypatch.setattr(subscription_module, "db", database)
        monkeypatch.setattr(credit_module, "db", database)
        monkeypatch.setattr(payment_module.razorpay_gateway, "mode", lambda: "test")
        async def audit_noop(*_args, **_kwargs):
            return None
        monkeypatch.setattr(credit_module.audit_repository, "log", audit_noop)

        async def ensure_wallet(company_id: str):
            await database.design_wallets.update_one(
                {"company_id": company_id},
                {"$setOnInsert": {"company_id": company_id, "credits": 0}},
                upsert=True,
            )
            return await database.design_wallets.find_one({"company_id": company_id})

        monkeypatch.setattr(payment_module.design_wallet_service, "balance", ensure_wallet)
        yield database
    finally:
        if database_ready:
            run(mongo_event_loop, client.drop_database(database.name))
        client.close()


def payment(payment_id: str, company_id: str = "company-1", *, status: str = "PENDING") -> dict:
    return {
        "id": payment_id,
        "company_id": company_id,
        "user_id": "contractor-1",
        "plan": "PREMIUM",
        "amount": 1499,
        "amount_paise": 149900,
        "currency": "INR",
        "razorpay_mode": "test",
        "razorpay_order_id": f"order_{payment_id}",
        "status": status,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def provider(record: dict) -> dict:
    return {
        "id": f"pay_{record['id']}",
        "order_id": record["razorpay_order_id"],
        "amount": record["amount_paise"],
        "currency": "INR",
        "status": "captured",
        "method": "upi",
    }


def test_concurrent_browser_and_webhook_fulfil_once(mongo_db, mongo_event_loop, monkeypatch):
    async def scenario():
        record = payment("concurrent")
        await mongo_db.subscription_payments.insert_one(record)
        service = payment_module.RazorpayPaymentService()
        async def fetch(_payment_id):
            return provider(record)
        monkeypatch.setattr(payment_module.razorpay_gateway, "fetch_payment", fetch)
        monkeypatch.setattr(payment_module.razorpay_gateway, "verify_payment_signature", lambda *_args: None)
        webhook_payload = {"payload": {"payment": {"entity": {"id": "pay_concurrent", "order_id": record["razorpay_order_id"]}}}}
        results = await asyncio.gather(
            service.verify_browser_payment(record["razorpay_order_id"], "pay_concurrent", "test-signature", {"id": record["user_id"], "company_id": record["company_id"]}),
            service.handle_webhook("payment.captured", "evt-concurrent", webhook_payload),
            return_exceptions=True,
        )
        # A racing webhook can return retryable 503 while the browser worker
        # owns the lease. Re-delivery must complete it, never grant twice.
        if isinstance(results[1], HTTPException):
            await service.handle_webhook("payment.captured", "evt-concurrent", webhook_payload)
        # The losing caller may observe FULFILLING; a subsequent status poll
        # is the supported recovery mechanism.
        await service.status(record["id"], {"company_id": record["company_id"]})
        stored = await mongo_db.subscription_payments.find_one({"id": record["id"]})
        subscription = await mongo_db.subscriptions.find_one({"company_id": record["company_id"]})
        wallet = await mongo_db.design_wallets.find_one({"company_id": record["company_id"]})
        assert stored["status"] == "CAPTURED"
        assert subscription["applied_payment_ids"] == [record["id"]]
        assert wallet["subscription_credit_grant_ids"] == [record["id"]]
        assert wallet["credits"] == plan_details("PREMIUM")["monthly_design_credits"]
        assert await mongo_db.notifications.count_documents({"dedupe_key": f"subscription-activated:{record['id']}"}) == 1
    run(mongo_event_loop, scenario())


def test_duplicate_event_and_failed_retry_are_recoverable(mongo_db, mongo_event_loop, monkeypatch):
    async def scenario():
        record = payment("event-retry")
        await mongo_db.subscription_payments.insert_one(record)
        service = payment_module.RazorpayPaymentService()
        attempts = {"count": 0}

        async def fetch(_payment_id):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise HTTPException(502, "provider unavailable")
            return provider(record)

        monkeypatch.setattr(payment_module.razorpay_gateway, "fetch_payment", fetch)
        payload = {"payload": {"payment": {"entity": {"id": "pay_event-retry", "order_id": record["razorpay_order_id"]}}}}
        with pytest.raises(HTTPException):
            await service.handle_webhook("payment.captured", "evt-retry", payload)
        failed = await mongo_db.razorpay_webhook_events.find_one({"event_id": "evt-retry"})
        assert failed["status"] == "FAILED"
        assert failed["attempts"] == 1
        second = await service.handle_webhook("payment.captured", "evt-retry", payload)
        duplicate = await service.handle_webhook("payment.captured", "evt-retry", payload)
        # An out-of-order failure must not replace the verified capture.
        await service.handle_webhook("payment.failed", "evt-late-failure", payload)
        assert second["duplicate"] is False
        assert duplicate["duplicate"] is True
        assert (await mongo_db.subscription_payments.find_one({"id": record["id"]}))["status"] == "CAPTURED"
    run(mongo_event_loop, scenario())


def test_interrupted_credit_grant_and_failed_payment_recover(mongo_db, mongo_event_loop):
    async def scenario():
        record = payment("recovery", status="FAILED")
        record["razorpay_payment_id"] = "pay_recovery"
        await mongo_db.subscription_payments.insert_one(record)
        # Simulate a crash after credit increment but before grant/audit finish.
        await mongo_db.design_wallets.insert_one({"company_id": record["company_id"], "credits": 250, "subscription_credit_grant_ids": [record["id"]]})
        await mongo_db.subscription_credit_grants.insert_one({"payment_id": record["id"], "company_id": record["company_id"], "credits": 250, "status": "PROCESSING", "processing_lease_expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)})
        service = payment_module.RazorpayPaymentService()
        result = await service._record_and_fulfil(record, provider(record), "WEBHOOK")
        stored = await mongo_db.subscription_payments.find_one({"id": record["id"]})
        wallet = await mongo_db.design_wallets.find_one({"company_id": record["company_id"]})
        grant = await mongo_db.subscription_credit_grants.find_one({"payment_id": record["id"]})
        assert result["status"] == "CAPTURED"
        assert stored["status"] == "CAPTURED"
        assert wallet["credits"] == 250
        assert grant["status"] == "APPLIED"
        assert await mongo_db.design_transactions.count_documents({"subscription_payment_id": record["id"]}) == 1
    run(mongo_event_loop, scenario())


def test_concurrent_renewals_preserve_both_months(mongo_db, mongo_event_loop):
    async def scenario():
        first, second = payment("renew-a"), payment("renew-b")
        await mongo_db.subscription_payments.insert_many([first, second])
        service = payment_module.RazorpayPaymentService()
        await asyncio.gather(
            service._record_and_fulfil(first, provider(first), "BROWSER"),
            service._record_and_fulfil(second, provider(second), "WEBHOOK"),
        )
        # Retry the one which observed the company lease while the other ran.
        for item in (first, second):
            await service.status(item["id"], {"company_id": item["company_id"]})
        subscription = await mongo_db.subscriptions.find_one({"company_id": first["company_id"]})
        assert set(subscription["applied_payment_ids"]) == {first["id"], second["id"]}
        expiry = datetime.fromisoformat(subscription["expires_at"])
        assert expiry >= datetime.now(timezone.utc) + timedelta(days=59)
    run(mongo_event_loop, scenario())


def test_test_live_mode_isolation(mongo_db, mongo_event_loop, monkeypatch):
    record = payment("mode")
    monkeypatch.setattr(payment_module.razorpay_gateway, "mode", lambda: "live")
    with pytest.raises(HTTPException) as error:
        run(mongo_event_loop, payment_module.RazorpayPaymentService()._validate_provider_payment(record, provider(record), record["razorpay_order_id"]))
    assert error.value.status_code == 409


def test_duplicate_and_out_of_order_refunds_are_recorded_once(mongo_db, mongo_event_loop):
    async def scenario():
        record = payment("refund", status="PENDING")
        record["razorpay_payment_id"] = "pay_refund"
        await mongo_db.subscription_payments.insert_one(record)
        service = payment_module.RazorpayPaymentService()
        partial = {"id": "rfnd-partial", "payment_id": "pay_refund", "amount": 100000, "currency": "INR"}

        # A refund before capture remains pending and is applied as part of
        # durable captured-payment fulfilment instead of being dropped.
        await service._record_refund(partial, "test")
        assert (await mongo_db.razorpay_refunds.find_one({"razorpay_refund_id": "rfnd-partial"}))["status"] == "RECEIVED"
        await service._record_and_fulfil(record, provider(record), "WEBHOOK")
        after_partial = await mongo_db.subscription_payments.find_one({"id": record["id"]})
        assert after_partial["refund_amount_paise"] == 100000
        assert after_partial["refund_status"] == "PARTIAL"
        assert after_partial["status"] == "CAPTURED"

        # Different Razorpay webhook event ids may carry the same provider
        # refund. The provider refund id—not the webhook event—is the durable
        # financial dedupe boundary.
        payload = {"payload": {"refund": {"entity": partial}}}
        await service.handle_webhook("refund.processed", "evt-refund-duplicate-a", payload)
        await service.handle_webhook("refund.processed", "evt-refund-duplicate-b", payload)
        assert (await mongo_db.subscription_payments.find_one({"id": record["id"]}))["refund_amount_paise"] == 100000

        full_remainder = {"id": "rfnd-remainder", "payment_id": "pay_refund", "amount": 49900, "currency": "INR"}
        await service._record_refund(full_remainder, "test")
        completed = await mongo_db.subscription_payments.find_one({"id": record["id"]})
        assert completed["refund_amount_paise"] == record["amount_paise"]
        assert completed["refund_status"] == "FULL"
        assert completed["status"] == "REFUND_REVIEW_REQUIRED"
        assert await mongo_db.razorpay_refunds.count_documents({"razorpay_payment_id": "pay_refund"}) == 2
    run(mongo_event_loop, scenario())


def test_refund_crash_after_atomic_total_is_recovered_without_second_increment(mongo_db, mongo_event_loop, monkeypatch):
    async def scenario():
        record = payment("refund-crash", status="CAPTURED")
        record["razorpay_payment_id"] = "pay_refund-crash"
        await mongo_db.subscription_payments.insert_one(record)
        service = payment_module.RazorpayPaymentService()
        refund = {"id": "rfnd-crash", "payment_id": record["razorpay_payment_id"], "amount": 100000, "currency": "INR"}
        original = service._mark_refund_applied
        calls = {"count": 0}

        async def crash_once(*args):
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("simulated process crash")
            await original(*args)

        monkeypatch.setattr(service, "_mark_refund_applied", crash_once)
        with pytest.raises(RuntimeError):
            await service._record_refund(refund, "test")
        after_crash = await mongo_db.subscription_payments.find_one({"id": record["id"]})
        assert after_crash["refund_amount_paise"] == 100000
        assert after_crash["refund_count"] == 1
        await mongo_db.razorpay_refunds.update_one(
            {"razorpay_refund_id": refund["id"]},
            {"$set": {"processing_lease_expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)}},
        )
        await service._apply_pending_refunds(after_crash)
        completed = await mongo_db.subscription_payments.find_one({"id": record["id"]})
        refund_row = await mongo_db.razorpay_refunds.find_one({"razorpay_refund_id": refund["id"]})
        assert completed["refund_amount_paise"] == 100000
        assert completed["refund_count"] == 1
        assert completed["applied_refund_ids"] == [refund["id"]]
        assert refund_row["status"] == "APPLIED"
    run(mongo_event_loop, scenario())


def test_concurrent_partial_refunds_and_overflow_are_consistent(mongo_db, mongo_event_loop):
    async def scenario():
        record = payment("refund-concurrent", status="CAPTURED")
        record["razorpay_payment_id"] = "pay_refund-concurrent"
        await mongo_db.subscription_payments.insert_one(record)
        service = payment_module.RazorpayPaymentService()
        first = {"id": "rfnd-concurrent-a", "payment_id": record["razorpay_payment_id"], "amount": 70000, "currency": "INR"}
        second = {"id": "rfnd-concurrent-b", "payment_id": record["razorpay_payment_id"], "amount": 70000, "currency": "INR"}
        await asyncio.gather(service._record_refund(first, "test"), service._record_refund(second, "test"))
        partially_refunded = await mongo_db.subscription_payments.find_one({"id": record["id"]})
        assert partially_refunded["refund_amount_paise"] == 140000
        assert partially_refunded["refund_count"] == 2
        assert set(partially_refunded["applied_refund_ids"]) == {first["id"], second["id"]}

        overflow = {"id": "rfnd-overflow", "payment_id": record["razorpay_payment_id"], "amount": 20000, "currency": "INR"}
        await service._record_refund(overflow, "test")
        final = await mongo_db.subscription_payments.find_one({"id": record["id"]})
        overflow_row = await mongo_db.razorpay_refunds.find_one({"razorpay_refund_id": overflow["id"]})
        assert final["refund_amount_paise"] == 140000
        assert final["refund_amount_paise"] <= final["amount_paise"]
        assert overflow_row["status"] == "REJECTED_OVERFLOW"
    run(mongo_event_loop, scenario())


def test_order_reconciliation_recovers_captured_attempt_without_browser_payment_id(mongo_db, mongo_event_loop, monkeypatch):
    async def scenario():
        record = payment("order-only", status="PENDING")
        await mongo_db.subscription_payments.insert_one(record)
        service = payment_module.RazorpayPaymentService()
        failed_attempt = {"id": "pay_failed", "order_id": record["razorpay_order_id"], "amount": record["amount_paise"], "currency": "INR", "status": "failed"}
        monkeypatch.setattr(payment_module.razorpay_gateway, "fetch_order_payments", lambda _order: asyncio.sleep(0, result=[failed_attempt, provider(record)]))
        result = await service.status(record["id"], {"company_id": record["company_id"]})
        stored = await mongo_db.subscription_payments.find_one({"id": record["id"]})
        assert result["status"] == "CAPTURED"
        assert stored["razorpay_payment_id"] == "pay_order-only"
        assert stored["status"] == "CAPTURED"
    run(mongo_event_loop, scenario())


def test_reconciliation_is_fair_and_still_works_when_new_checkout_is_disabled(mongo_db, mongo_event_loop, monkeypatch):
    async def scenario():
        first, second = payment("reconcile-a"), payment("reconcile-b")
        await mongo_db.subscription_payments.insert_many([first, second])
        service = payment_module.RazorpayPaymentService()
        monkeypatch.setenv("PAYMENTS_ENABLED", "false")
        monkeypatch.setattr(payment_module.razorpay_gateway, "fetch_order_payments", lambda order: asyncio.sleep(0, result=[provider(first if order == first["razorpay_order_id"] else second)]))
        one = await service.reconcile_pending(limit=1)
        two = await service.reconcile_pending(limit=1)
        assert one["recovered"] == 1
        assert two["recovered"] == 1
        assert await mongo_db.subscription_payments.count_documents({"status": "CAPTURED"}) == 2
    run(mongo_event_loop, scenario())


def test_catalogue_starter_limits_and_premium_trial_lifecycle(mongo_db, mongo_event_loop, monkeypatch):
    async def scenario():
        service = subscription_module.SubscriptionService()
        monkeypatch.setenv("PREMIUM_TRIAL_ENABLED", "true")
        monkeypatch.setenv("PREMIUM_TRIAL_DAYS", "15")
        monkeypatch.setenv("PREMIUM_TRIAL_AI_CREDITS", "250")
        trial = await service.activate_premium_trial("trial-company", "admin-1")
        assert trial["plan"] == "PREMIUM"
        assert trial["trial"] is True
        entitlements = await service.entitlements("trial-company")
        assert entitlements["trial_days_remaining"] in {14, 15}
        assert entitlements["max_sites"] is None
        wallet = await mongo_db.design_wallets.find_one({"company_id": "trial-company"})
        assert wallet["credits"] == 250
        with pytest.raises(HTTPException):
            await service.activate_premium_trial("trial-company", "admin-1")

        await mongo_db.subscriptions.update_one(
            {"company_id": "trial-company"},
            {"$set": {"expires_at": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(), "trial_expiry": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()}},
        )
        expired = await service.effective_subscription("trial-company")
        assert expired["plan"] == "FREE"
        assert expired["status"] == "ACTIVE"
        assert expired["trial"] is False

        await mongo_db.subscriptions.insert_one({"id": "starter-sub", "company_id": "starter-company", "plan": "STARTER", "status": "ACTIVE"})
        starter = await service.entitlements("starter-company")
        assert starter["max_sites"] == 3
        assert starter["max_supervisors"] == 5
        assert starter["monthly_design_credits"] == 0
    run(mongo_event_loop, scenario())


def test_trial_never_replaces_paid_or_legacy_pro_and_malformed_trial_downgrades(mongo_db, mongo_event_loop, monkeypatch):
    async def scenario():
        service = subscription_module.SubscriptionService()
        monkeypatch.setenv("PREMIUM_TRIAL_ENABLED", "true")
        for company_id, plan, amount in (("paid-premium", "PREMIUM", 1499), ("legacy-pro", "PRO", 2999)):
            await mongo_db.subscriptions.insert_one({
                "id": f"sub-{company_id}", "company_id": company_id, "plan": plan,
                "status": "ACTIVE", "amount": amount,
                "expires_at": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
                "applied_payment_ids": [f"historic-{company_id}"],
            })
            with pytest.raises(HTTPException) as error:
                await service.activate_premium_trial(company_id, "admin-1")
            assert error.value.status_code == 409
            preserved = await mongo_db.subscriptions.find_one({"company_id": company_id})
            assert preserved["plan"] == plan
            assert preserved["amount"] == amount
            assert preserved["applied_payment_ids"] == [f"historic-{company_id}"]

        await mongo_db.subscriptions.insert_one({
            "id": "bad-trial", "company_id": "bad-trial", "plan": "PREMIUM", "status": "ACTIVE",
            "trial": True, "trial_type": "PREMIUM", "trial_expiry": "not-a-date", "amount": 0,
        })
        downgraded = await service.effective_subscription("bad-trial")
        assert downgraded["plan"] == "FREE"
        assert downgraded["trial"] is False
        assert downgraded["trial_expiry_invalid"] is True
    run(mongo_event_loop, scenario())


def test_concurrent_trial_activation_grants_credits_exactly_once(mongo_db, mongo_event_loop, monkeypatch):
    async def scenario():
        monkeypatch.setenv("PREMIUM_TRIAL_ENABLED", "true")
        monkeypatch.setenv("PREMIUM_TRIAL_AI_CREDITS", "250")
        service = subscription_module.SubscriptionService()
        results = await asyncio.gather(
            service.activate_premium_trial("concurrent-trial", "admin-1"),
            service.activate_premium_trial("concurrent-trial", "admin-2"),
            return_exceptions=True,
        )
        assert sum(not isinstance(result, Exception) for result in results) == 1
        assert sum(isinstance(result, HTTPException) and result.status_code == 409 for result in results) == 1
        wallet = await mongo_db.design_wallets.find_one({"company_id": "concurrent-trial"})
        assert wallet["credits"] == 250
        assert await mongo_db.design_transactions.count_documents({"premium_trial_marker": "premium-trial:concurrent-trial"}) == 1
        assert await mongo_db.premium_trial_credit_grants.count_documents({"trial_marker": "premium-trial:concurrent-trial", "status": "APPLIED"}) == 1
    run(mongo_event_loop, scenario())


def test_expired_trial_claim_recovers_without_changing_original_trial_or_granting_twice(mongo_db, mongo_event_loop, monkeypatch):
    async def scenario():
        monkeypatch.setenv("PREMIUM_TRIAL_ENABLED", "true")
        monkeypatch.setenv("PREMIUM_TRIAL_AI_CREDITS", "250")
        started = datetime.now(timezone.utc) - timedelta(minutes=2)
        expiry = started + timedelta(days=15)
        await mongo_db.premium_trial_claims.insert_one({
            "company_id": "recovered-trial", "claim_id": "trial-claim-recovery", "actor_id": "admin-1",
            "status": "PROCESSING", "created_at": started.isoformat(),
            "lease_expires_at": datetime.now(timezone.utc) - timedelta(seconds=1),
        })
        await mongo_db.subscriptions.insert_one({
            "id": "subscription:recovered-trial", "company_id": "recovered-trial", "plan": "PREMIUM",
            "status": "ACTIVE", "trial": True, "trial_type": "PREMIUM", "amount": 0,
            "premium_trial_used_at": started.isoformat(), "premium_trial_claim_id": "trial-claim-recovery",
            "trial_started_at": started.isoformat(), "trial_expiry": expiry.isoformat(), "expires_at": expiry.isoformat(),
        })
        result = await subscription_module.SubscriptionService().activate_premium_trial("recovered-trial", "admin-2")
        assert result["premium_trial_claim_id"] == "trial-claim-recovery"
        assert result["trial_started_at"] == started.isoformat()
        assert result["trial_expiry"] == expiry.isoformat()
        wallet = await mongo_db.design_wallets.find_one({"company_id": "recovered-trial"})
        assert wallet["credits"] == 250
        assert await mongo_db.design_transactions.count_documents({"premium_trial_marker": "premium-trial:recovered-trial"}) == 1
        claim = await mongo_db.premium_trial_claims.find_one({"company_id": "recovered-trial"})
        assert claim["status"] == "APPLIED"
        with pytest.raises(HTTPException) as error:
            await subscription_module.SubscriptionService().activate_premium_trial("recovered-trial", "admin-3")
        assert error.value.status_code == 409
    run(mongo_event_loop, scenario())


def test_stale_trial_worker_cannot_finish_or_release_a_taken_over_lease(mongo_db, mongo_event_loop, monkeypatch):
    async def scenario():
        monkeypatch.setenv("PREMIUM_TRIAL_ENABLED", "true")
        service = subscription_module.SubscriptionService()
        first = await service._claim_premium_trial("fenced-trial", "admin-1")
        await mongo_db.premium_trial_claims.update_one(
            {"company_id": "fenced-trial"},
            {"$set": {"lease_expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)}},
        )
        recovered = await service._claim_premium_trial("fenced-trial", "admin-2")
        assert recovered and recovered["lease_id"] != first["lease_id"]
        assert await service._finish_trial_claim(first, "APPLIED") is False
        current = await mongo_db.premium_trial_claims.find_one({"company_id": "fenced-trial"})
        assert current["lease_id"] == recovered["lease_id"]
        assert current["status"] == "PROCESSING"
        assert await service._finish_trial_claim(recovered, "APPLIED") is True
        assert (await mongo_db.premium_trial_claims.find_one({"company_id": "fenced-trial"}))["status"] == "APPLIED"
    run(mongo_event_loop, scenario())


def test_founding_offer_capacity_is_atomic_and_only_redeemed_after_success(mongo_db, mongo_event_loop):
    async def scenario():
        await mongo_db.subscription_settings.insert_one({"id": "commercial", "founding_offer": {"enabled": True, "max_redemptions": 10, "price_inr": 999, "billing_periods": 3, "reservation_minutes": 60}})
        service = subscription_module.SubscriptionService()
        reservations = await asyncio.gather(*[
            service.reserve_founding_offer(f"company-{number}", f"payment-{number}", requested=True)
            for number in range(11)
        ])
        claimed = [(number, reservation) for number, reservation in enumerate(reservations) if reservation]
        assert len(claimed) == 10
        assert await mongo_db.founding_offer_slots.count_documents({"status": "REDEEMED"}) == 0
        for number, reservation in claimed:
            assert await service.redeem_founding_offer({"id": f"payment-{number}", "company_id": f"company-{number}", "promotion": {"slot_id": reservation["slot_id"], "membership": False}})
        assert await mongo_db.founding_offer_slots.count_documents({"status": "REDEEMED"}) == 10
        assert await service.reserve_founding_offer("company-extra", "payment-extra", requested=True) is None
    run(mongo_event_loop, scenario())


def test_founding_offer_has_three_successful_paid_periods_and_preserves_snapshotted_terms(mongo_db, mongo_event_loop):
    async def scenario():
        await mongo_db.subscription_settings.insert_one({"id": "commercial", "founding_offer": {"enabled": True, "max_redemptions": 10, "price_inr": 999, "billing_periods": 3, "reservation_minutes": 60}})
        service = subscription_module.SubscriptionService()
        first = await service.reserve_founding_offer("member-company", "period-1", requested=True)
        assert first and first["period"] == 1 and first["price_inr"] == 999
        assert await service.redeem_founding_offer({"id": "period-1", "company_id": "member-company", "promotion": {"slot_id": first["slot_id"], "membership": False}})
        # Public settings can later be disabled; the earned company commitment
        # still retains its original three paid-period terms.
        await service.update_commercial_settings({"enabled": False, "price_inr": 1200, "billing_periods": 1}, "admin")
        second = await service.reserve_founding_offer("member-company", "period-2", requested=False)
        assert second and second["period"] == 2 and second["price_inr"] == 999
        assert await service.redeem_founding_offer({"id": "period-2", "company_id": "member-company", "promotion": {"slot_id": first["slot_id"], "membership": True}})
        third = await service.reserve_founding_offer("member-company", "period-3", requested=False)
        assert third and third["period"] == 3 and third["price_inr"] == 999
        assert await service.redeem_founding_offer({"id": "period-3", "company_id": "member-company", "promotion": {"slot_id": first["slot_id"], "membership": True}})
        assert await service.reserve_founding_offer("member-company", "period-4", requested=False) is None
        slot = await mongo_db.founding_offer_slots.find_one({"id": first["slot_id"]})
        assert slot["promotion_periods_redeemed"] == 3
        assert set(slot["promotion_applied_payment_ids"]) == {"period-1", "period-2", "period-3"}
    run(mongo_event_loop, scenario())


def test_concurrent_first_offer_requests_for_one_company_get_one_slot(mongo_db, mongo_event_loop):
    async def scenario():
        await mongo_db.subscription_settings.insert_one({"id": "commercial", "founding_offer": {"enabled": True, "max_redemptions": 10, "price_inr": 999, "billing_periods": 3, "reservation_minutes": 60}})
        service = subscription_module.SubscriptionService()
        reservations = await asyncio.gather(*[
            service.reserve_founding_offer("same-company", f"same-payment-{index}", requested=True)
            for index in range(4)
        ])
        assert sum(reservation is not None for reservation in reservations) == 1
        assert await mongo_db.founding_offer_company_claims.count_documents({"company_id": "same-company"}) == 1
        assert await mongo_db.founding_offer_slots.count_documents({"company_id": "same-company", "status": "RESERVED"}) == 1
    run(mongo_event_loop, scenario())


def test_delayed_capture_for_replaced_promotion_is_refund_review_not_entitlement(mongo_db, mongo_event_loop):
    async def scenario():
        now = datetime.now(timezone.utc)
        await mongo_db.founding_offer_slots.insert_one({
            "id": "founding-premium:1", "company_id": "late-company", "status": "REDEEMED",
            "price_inr": 999, "billing_periods": 3, "promotion_periods_redeemed": 1,
            "promotion_applied_payment_ids": ["period-1"], "pending_payment_id": "replacement",
            "pending_expires_at": now + timedelta(minutes=30),
        })
        old = payment("late-payment", "late-company", status="FULFILLING")
        old.update({"promotion": {"slot_id": "founding-premium:1", "membership": True}, "fulfilment_lease_id": "lease", "fulfilment_lease_expires_at": now + timedelta(minutes=5)})
        await mongo_db.subscription_payments.insert_one(old)
        result = await payment_module.RazorpayPaymentService()._fulfil(old, "lease")
        assert result["status"] == "REFUND_REVIEW_REQUIRED"
        stored = await mongo_db.subscription_payments.find_one({"id": "late-payment"})
        assert stored["status"] == "REFUND_REVIEW_REQUIRED"
        assert stored["refund_review_reason"] == "PROMOTION_RESERVATION_UNAVAILABLE"
        assert await mongo_db.subscriptions.count_documents({"company_id": "late-company"}) == 0
    run(mongo_event_loop, scenario())


def test_server_uses_catalogue_amounts_for_starter_and_founding_premium(mongo_db, mongo_event_loop, monkeypatch):
    async def scenario():
        service = payment_module.RazorpayPaymentService()
        monkeypatch.setattr(payment_module.razorpay_gateway, "require_checkout_enabled", lambda _user: None)
        monkeypatch.setattr(payment_module.razorpay_gateway, "mode", lambda: "test")
        monkeypatch.setattr(payment_module.razorpay_gateway, "public_key_id", lambda: "rzp_test_catalogue")
        async def create_order(payload):
            return {"id": f"order_{payload['receipt']}"}
        monkeypatch.setattr(payment_module.razorpay_gateway, "create_order", create_order)
        user = {"id": "starter-user", "company_id": "starter-company"}
        starter = await service.create_order("STARTER", user)
        assert starter["amount"] == 49_900
        stored_starter = await mongo_db.subscription_payments.find_one({"id": starter["payment_id"]})
        assert stored_starter["amount"] == 499
        assert stored_starter["amount_paise"] == 49_900

        await mongo_db.subscription_settings.insert_one({"id": "commercial", "founding_offer": {"enabled": True, "max_redemptions": 10, "price_inr": 999, "billing_periods": 3, "reservation_minutes": 60}})
        premium = await service.create_order("PREMIUM", {"id": "premium-user", "company_id": "premium-company"}, founding_offer=True)
        assert premium["amount"] == 99_900
        stored_premium = await mongo_db.subscription_payments.find_one({"id": premium["payment_id"]})
        assert stored_premium["amount"] == 999
        assert stored_premium["promotion"]["code"] == "FOUNDING_PREMIUM"
    run(mongo_event_loop, scenario())


def test_credit_pack_uses_server_price_and_grants_once_after_verified_capture(mongo_db, mongo_event_loop, monkeypatch):
    async def scenario():
        await mongo_db.design_credit_settings.insert_one({"id": "design-credit-purchases", "enabled": True, "packs": [{"code": "DESIGN_50", "name": "50 AI design credits", "credits": 50, "price_inr": 499, "amount_paise": 49_900, "currency": "INR", "active": True, "display_order": 10}]})
        monkeypatch.setattr(credit_module.razorpay_gateway, "require_checkout_enabled", lambda _user: None)
        monkeypatch.setattr(credit_module.razorpay_gateway, "mode", lambda: "test")
        monkeypatch.setattr(credit_module.razorpay_gateway, "public_key_id", lambda: "rzp_test_credits")
        monkeypatch.setattr(credit_module.razorpay_gateway, "verify_payment_signature", lambda *_args: None)
        async def create_order(_payload): return {"id": "order_credit_1"}
        async def fetch_payment(_payment_id): return {"id": "pay_credit_1", "order_id": "order_credit_1", "amount": 49_900, "currency": "INR", "status": "captured", "method": "upi"}
        monkeypatch.setattr(credit_module.razorpay_gateway, "create_order", create_order)
        monkeypatch.setattr(credit_module.razorpay_gateway, "fetch_payment", fetch_payment)
        service = credit_module.DesignCreditPaymentService()
        user = {"id": "credit-user", "company_id": "credit-company"}
        order = await service.create_order("DESIGN_50", user)
        assert order["amount"] == 49_900
        first = await service.verify("order_credit_1", "pay_credit_1", "signature", user)
        second = await service.verify("order_credit_1", "pay_credit_1", "signature", user)
        wallet = await mongo_db.design_wallets.find_one({"company_id": "credit-company"})
        assert first["status"] == "CAPTURED"
        assert second["idempotent"] is True
        assert wallet["credits"] == 50
        assert await mongo_db.design_transactions.count_documents({"credit_purchase_payment_id": order["payment_id"]}) == 1
    run(mongo_event_loop, scenario())


def test_credit_purchase_expired_fulfilment_lease_recovers_wallet_marker_once(mongo_db, mongo_event_loop):
    async def scenario():
        record = {
            "id": "credit-recovery", "company_id": "credit-recovery-company", "user_id": "contractor-1",
            "kind": "AI_CREDIT_PURCHASE", "pack_code": "DESIGN_50", "credits": 50,
            "amount": 149, "amount_paise": 14900, "currency": "INR", "razorpay_mode": "test",
            "razorpay_order_id": "order_credit-recovery", "razorpay_payment_id": "pay_credit-recovery",
            "status": "FULFILLING", "fulfilment_lease_expires_at": datetime.now(timezone.utc) - timedelta(seconds=1),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await mongo_db.design_credit_payments.insert_one(record)
        # Simulated crash after the guarded wallet increment, before the
        # design transaction/payment finalisation.
        await mongo_db.design_wallets.insert_one({"company_id": record["company_id"], "credits": 50, "purchased_credits": 50, "credit_purchase_payment_ids": [record["id"]]})
        service = credit_module.DesignCreditPaymentService()
        result = await service._fulfil(record)
        wallet = await mongo_db.design_wallets.find_one({"company_id": record["company_id"]})
        stored = await mongo_db.design_credit_payments.find_one({"id": record["id"]})
        assert result["status"] == "CAPTURED"
        assert stored["status"] == "CAPTURED"
        assert wallet["credits"] == 50
        assert await mongo_db.design_transactions.count_documents({"credit_purchase_payment_id": record["id"]}) == 1
    run(mongo_event_loop, scenario())


def test_credit_refund_before_capture_is_retained_for_review_after_fulfilment(mongo_db, mongo_event_loop):
    async def scenario():
        record = {
            "id": "credit-refund", "company_id": "credit-refund-company", "user_id": "contractor-1",
            "kind": "AI_CREDIT_PURCHASE", "pack_code": "DESIGN_50", "credits": 50,
            "amount": 149, "amount_paise": 14900, "currency": "INR", "razorpay_mode": "test",
            "razorpay_order_id": "order_credit-refund", "razorpay_payment_id": "pay_credit-refund",
            "status": "PENDING", "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await mongo_db.design_credit_payments.insert_one(record)
        service = credit_module.DesignCreditPaymentService()
        await service._record_refund({"id": "rfnd-credit-pre", "payment_id": "pay_credit-refund", "amount": 14900, "currency": "INR"}, "test")
        provider_row = {"id": "pay_credit-refund", "order_id": record["razorpay_order_id"], "amount": 14900, "currency": "INR", "status": "captured", "method": "upi"}
        result = await service._record_and_fulfil(record, provider_row, "WEBHOOK")
        assert result["status"] == "REFUND_REVIEW_REQUIRED"
        assert (await mongo_db.design_credit_refunds.find_one({"razorpay_refund_id": "rfnd-credit-pre"}))["status"] == "REVIEW_REQUIRED"
        assert (await mongo_db.design_wallets.find_one({"company_id": record["company_id"]}))["credits"] == 50
    run(mongo_event_loop, scenario())


def test_credit_refunds_are_per_refund_idempotent_and_cannot_exceed_capture(mongo_db, mongo_event_loop):
    async def scenario():
        record = {
            "id": "credit-refund-cap", "company_id": "credit-refund-cap-company", "user_id": "contractor-1",
            "kind": "AI_CREDIT_PURCHASE", "pack_code": "DESIGN_50", "credits": 50,
            "amount": 149, "amount_paise": 14900, "currency": "INR", "razorpay_mode": "test",
            "razorpay_order_id": "order_credit-refund-cap", "razorpay_payment_id": "pay_credit-refund-cap",
            "status": "CAPTURED", "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await mongo_db.design_credit_payments.insert_one(record)
        service = credit_module.DesignCreditPaymentService()
        # Different webhook event IDs may legitimately carry the same refund.
        await asyncio.gather(
            service._record_refund({"id": "rfnd-credit-a", "payment_id": "pay_credit-refund-cap", "amount": 8000, "currency": "INR"}, "test"),
            service._record_refund({"id": "rfnd-credit-a", "payment_id": "pay_credit-refund-cap", "amount": 8000, "currency": "INR"}, "test"),
        )
        await service._record_refund({"id": "rfnd-credit-over", "payment_id": "pay_credit-refund-cap", "amount": 8000, "currency": "INR"}, "test")
        stored = await mongo_db.design_credit_payments.find_one({"id": record["id"]})
        assert stored["refund_amount_paise"] == 8000
        assert stored["refund_count"] == 1
        assert len(stored["refund_ids"]) == 1
        overflow = await mongo_db.design_credit_refunds.find_one({"razorpay_refund_id": "rfnd-credit-over"})
        assert overflow["status"] == "REVIEW_REQUIRED"
        assert overflow["review_reason"] == "REFUND_AMOUNT_EXCEEDS_CAPTURE"
    run(mongo_event_loop, scenario())


def test_manual_credit_adjustment_is_idempotent_and_catalog_write_is_all_or_nothing(mongo_db, mongo_event_loop):
    async def scenario():
        service = credit_module.DesignCreditPaymentService()
        await mongo_db.design_credit_settings.insert_one({
            "id": "design-credit-purchases", "enabled": False,
            "packs": [{"code": "OLD", "name": "Old", "credits": 1, "price_inr": 1, "amount_paise": 100, "currency": "INR", "active": False, "display_order": 1}],
        })
        with pytest.raises(HTTPException):
            await service.update_catalog(enabled=True, packs=[
                {"code": "DUP", "name": "First", "credits": 10, "price_inr": 10, "display_order": 1},
                {"code": "DUP", "name": "Second", "credits": 20, "price_inr": 20, "display_order": 2},
            ], actor_id="admin-1")
        unchanged = await mongo_db.design_credit_settings.find_one({"id": "design-credit-purchases"})
        assert unchanged["enabled"] is False
        assert unchanged["packs"][0]["code"] == "OLD"

        results = await asyncio.gather(
            service.manual_adjustment("adjust-company", 25, "Approved correction", "admin-1", "adjustment-request-0001"),
            service.manual_adjustment("adjust-company", 25, "Approved correction", "admin-1", "adjustment-request-0001"),
        )
        assert all(result["credits"] == 25 for result in results)
        wallet = await mongo_db.design_wallets.find_one({"company_id": "adjust-company"})
        assert wallet["credits"] == 25
        assert await mongo_db.design_credit_adjustments.count_documents({"idempotency_key": "adjustment-request-0001", "status": "APPLIED"}) == 1
        assert await mongo_db.design_transactions.count_documents({"company_id": "adjust-company", "type": "MANUAL_ADJUSTMENT"}) == 1
    run(mongo_event_loop, scenario())
