# SiteSeva Pro production readiness

This document is a launch checklist, not confirmation that third-party integrations are live.

## Current implementation

- Web production API base: `https://api.sitesevapro.in/api` (set at build time with `REACT_APP_BACKEND_URL=https://api.sitesevapro.in`).
- Studio Flutter release API: `https://api.sitesevapro.in/api`; legacy mobile release default is now the same.
- Dummy site AI cards were removed. Marketing previews must be labelled illustrative if any are introduced later.
- Removed production test endpoint: `/api/test-openai`.
- Public contact enquiries persist in `contact_enquiries`; Super Admin receives in-app notification and can read `GET /api/admin/enquiries`.
- Account activation and password reset: OTPs are hashed, account/purpose/challenge-bound, valid for ten minutes, max five verification attempts and max five hourly requests; a verified OTP grants a ten-minute, single-use password authorization. Password changes increment `password_version` and invalidate JWTs carrying the prior version. Existing valid-password users are not forced through activation.
- Approval and team creation now send Login ID only via `siteseva_account_approved`; no endpoint generates or sends a plaintext password. Admin/team resend endpoints preserve active passwords and ask active users to use recovery.
- Trial/paid subscription: free account receives 30-day expiry; expiry changes status to `EXPIRED`; new-site creation is blocked while current data remains readable. Broader write-limit enforcement remains a launch blocker.
- Canonical backend plan configuration: `backend/services/plan_catalog.py`: Free ₹0, Starter ₹499, Premium ₹1,499 and Enterprise ₹4,999 per manual monthly purchase. Legacy `PRO` records remain readable as Premium without rewriting their historical amount or expiry.
- The Founding Members offer is server-authoritative: the first 10 redeemed company commitments receive Premium at ₹999 for their first three successfully captured monthly payments, then ₹1,499. It is not automatic recurring billing. Reservations, applied payment IDs and company claims are durable; an impossible late capture is retained for refund review rather than silently fulfilled.
- Super Admin can grant one configurable 15-day Premium trial per eligible company. A unique, leased company trial claim rejects concurrent activation while allowing an expired interrupted claim to resume its original trial/credit marker. Active paid Starter, Premium, Enterprise and legacy PRO subscriptions cannot be overwritten. Trial-credit allocation is durable and replay-safe; expiry downgrades access to Free without deleting sites, documents, finance or labour records.
- Trial claims are fenced with a lease ID and share the paid-subscription company lock. A stale worker cannot finalize, reject, or release a claim after a recovery worker takes it over.
- AI design-credit purchasing is now administered through the authenticated Super Admin catalogue (`design_credit_settings` and `design_credit_packs`), globally disabled by default. Suggested pack prices are not active commercial offers until the owner saves and enables them. Existing `AI_CREDIT_PACKS_JSON` should not be relied upon for new production sales.
- Credit purchases use payment kind `AI_CREDIT_PURCHASE`, immutable server-side pack snapshots, company-bound Razorpay order/signature/capture verification and payment-idempotent wallet markers. Provider refunds are recorded for review and never silently deduct already-consumed credits.
- Credit fulfilment uses an expiring lease plus a wallet-side payment marker: a crash after incrementing the wallet resumes transaction creation and payment finalisation without a second grant. Provider refund IDs have their own durable marker/lease, are capped at the captured amount, and enter refund review rather than silently revoking consumed credits.
- Super Admin catalogue edits validate every pack before one atomic settings-document write. Manual wallet adjustments require an idempotency key and retain durable adjustment and transaction audit markers.
- The dashboard app shell uses one scroll surface below its sticky header and shared responsive primitives. Payments are tenant-scoped, soft-voided with audit logs, and show net cash balance rather than unsupported accounting profit.

## Required production environment

Copy `deploy/siteseva.env.example` to `/etc/siteseva/backend.env`, replace every placeholder, set mode 600 and owner `siteseva`. Required secrets include MongoDB, JWT/reset secrets, Super Admin password, Cloudinary, business UPI identity, WhatsApp Meta values, and Firebase service account path. Keep the Firebase JSON at `/etc/siteseva/firebase-service-account.json`, owned by `siteseva:siteseva`, mode 600; never commit it.

`APP_ENV=production` fails API startup if mandatory settings or MongoDB readiness are unavailable. Production docs/OpenAPI are disabled. The public readiness endpoint is `GET /api/health/ready`; liveness is `GET /api/health/live`.

## Hostinger VPS deployment

1. Create Ubuntu VPS, use SSH keys, create non-login service user, allow only ports 22/80/443 with UFW, and disable password SSH after key access is tested.
2. Set DNS: `@` and `api` A records to the VPS IPv4; `www` CNAME to `sitesevapro.in`.
3. Follow `deploy/HOSTINGER_DEPLOYMENT.md`: install Python, Nginx, Certbot and Node.js 20 LTS; clone to `/opt/siteseva`; create venv; run `npm ci` and production build.
4. Install `deploy/siteseva-api.service` and `deploy/nginx-siteseva.conf`; run `nginx -t`; start service; issue Certbot certificates for root, www and api.
5. Verify `curl -fsS https://api.sitesevapro.in/api/health/ready`, website HTTPS, WebSocket notifications, four-role login, isolated tenant operations and a sandbox WhatsApp delivery.

Use MongoDB Atlas automated backups and test a point-in-time restore before launch. Configure `logrotate` for Nginx and systemd journal retention, plus external uptime monitoring for the website and `/api/health/ready`. Keep a dated encrypted database backup before each deploy. Rollback: restore the prior tagged release, rebuild frontend, restart `siteseva-api`, and only restore database data if a tested migration requires it.

## WhatsApp, notifications and consent

Create/approve Meta templates listed in `deploy/WHATSAPP_SETUP.md`, use a permanent system-user token, configure the signed webhook URL, and test with an opted-in test recipient. Production rejects unsigned webhooks. Authentication Copy Code templates must be checked in Meta because component/button requirements vary by approved template; do not enable reset delivery until the exact template payload is confirmed. Add explicit SMS/WhatsApp and marketing consent capture plus per-user notification preferences before sending non-transactional messages.

## Android release

The application IDs remain `com.siteseva.siteseva` (legacy mobile) and `com.nexa.siteseva` (Studio mobile). Release/bundle tasks require `android/key.properties` or `SITESEVA_KEYSTORE_*`; no debug-signing fallback remains. Store keystores outside Git and back them up securely. Build with `flutter build appbundle --release --dart-define=API_BASE_URL=https://api.sitesevapro.in/api` only after Firebase production configuration is verified.

## Launch blockers

- Owner-approved Privacy Policy, Terms, Refund/Cancellation Policy, registered entity name/address/GST and confirmed support contacts.
- Isolated MongoDB test database, test users and non-production Cloudinary/Meta/Firebase credentials.
- Rotation of all potentially exposed credentials and a review of Git history by the owner/security lead.
- Meta template approval, WhatsApp consent and webhook delivery test.
- MongoDB transaction strategy for payment/wallet atomicity, Redis-backed rate limiting for multi-worker deployment, and full tenant/IDOR integration suite.
- Cloudinary private assets/signed delivery verification.
- Full Flutter tests and signed Android bundle test.
- **Subscription enforcement gap:** site creation, supervisor capacity and designated AI/design endpoints enforce catalogue entitlements. There is not yet a universal backend feature middleware for every labour, expense, vendor, client-portal, report/PDF and storage write path. Do not market a restriction as technically enforced until those routes receive isolated integration coverage.
- **Payment acceptance:** before enabling checkout, configure valid live Razorpay credentials, webhook secret and explicit rollout state; test a captured live-mode transaction in the approved controlled rollout. The implementation intentionally does not claim auto-renewal.
- **AI-credit sale readiness:** run `backend/scripts/migrate_design_credit_ledger.py` against an isolated restore; Super Admin must explicitly configure/enable packs, and the real-Mongo credit fulfilment/concurrency suite must pass before customers can buy credits.
- **Current verification blocker:** the complete real-Mongo integration suite includes 23 payment/pricing/credit tests and fails closed unless `MONGO_INTEGRATION_URL` points to an isolated database. The current sandbox blocks the requested local MongoDB socket, so this suite has not run against a real MongoDB server after the final credit recovery changes. Do not enable credit checkout until it passes.
- **VPS rerun required:** an isolated Hostinger run at commit `1f54c39` reported 68 passed, 2 failed and 6 infrastructure errors. The Premium-trial concurrency and test-only Cloudinary configuration failures are fixed in this tree, but the disposable MongoDB disconnects must be diagnosed and the entire real-Mongo suite rerun before release approval.
- **Pricing validation:** the public offer CTA is fail-closed against `/api/subscription/catalog`; it remains hidden for disabled, sold-out, loading and failed catalogue states. Do not turn on `FOUNDING_OFFER_ENABLED` or credit-pack sales during this release.

Do not deploy or migrate production data until these blockers are accepted or closed.
