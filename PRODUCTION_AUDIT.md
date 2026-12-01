# SiteSeva Pro production audit

Audit date: 2026-11-25. Scope: backend, React web, `mobile`, `studio-mobile`, deployment files, repository history metadata, and local automated verification. No production server, Hostinger account, real payment, Meta, Firebase, Cloudinary, or production database was changed.

## Fixed in this audit

| Severity | Finding | Location | Fix | Verification |
| --- | --- | --- | --- | --- |
| Critical | Public OpenAI floor-plan test endpoint could spend provider credits without authentication. | `backend/main.py` | Removed `/api/test-openai`. | Source scan; backend compile passed. |
| Critical | Gemini configuration used a credential-shaped string as an environment-variable name. | `backend/services/gemini_floorplanner.py` | Uses `GEMINI_API_KEY`; returns a configuration error only when the feature is invoked. | Backend compile passed. |
| High | Contact form showed success without storing or sending an enquiry. | `frontend/src/pages/Contact.jsx` | Added authenticated-independent, validated, rate-limited enquiry endpoint and super-admin in-app notification. | React production build passed. Live DB test intentionally not run. |
| High | Fake weather, delay, material, labour and cashflow predictions were displayed as real data. | `frontend/src/components/siteDetails/tabs/AITab.jsx`, `frontend/src/components/siteDetails/AISiteInsight.jsx` | Removed dummy defaults; shows truthful empty state and connects chat/prompts to authenticated `/api/ai-assistant` APIs. | React production build passed. |
| High | AI tab accepted `ai` while component read `insights`. | `frontend/src/components/siteDetails/SiteDetailsTabs.jsx` | Corrected prop to `insights`. | React production build passed. |
| High | `/api/auth/profile` could return the current document shape, including internal fields. | `backend/api/launch.py` | Added explicit `ProfileOut` safe response model. | Backend compile passed. |
| High | CORS default allowed every origin. | `backend/main.py` | Replaced wildcard fallback with local development plus official production origins; production requires `CORS_ORIGINS`. | Source review. |
| High | Startup logged failure but still reported success in production. | `backend/main.py` | Production validates required configuration and MongoDB readiness, then fails startup if unavailable. | Static verification only; starting against the configured remote database was intentionally declined. |
| High | Production webhook could accept unsigned callbacks if the secret was absent. | `backend/api/whatsapp.py` | Production returns 503 until app secret is configured; configured webhooks require a valid Meta HMAC signature. | Backend compile passed. |
| High | UPI ID had a source-code fallback; collection could be shown without verified business configuration. | `backend/v2.py`, `backend/api/design_wallet.py`, `frontend/src/lib/constants.js` | Removed fallback; APIs return 503 if business UPI config is missing; UTR duplicate checks added. | Backend compile passed. |
| High | Password-reset code consumption was not atomic. | `backend/services/auth_service.py` | Correct code is atomically claimed before password change; invalid attempts increment atomically; expired/superseded codes cannot be reused. | Existing account-security tests passed. |
| Critical | Contractor/team provisioning generated and delivered plaintext temporary passwords over WhatsApp. | `backend/services/provisioning_service.py`, `backend/main.py`, `backend/api/admin.py`, `backend/services/outbound_notification_service.py` | Replaced with Login ID notifications; accounts start in `PASSWORD_SETUP_REQUIRED` and choose their password only after WhatsApp OTP verification. Resend actions no longer change passwords. | 17 backend unit tests passed; Meta delivery needs sandbox testing. |
| High | Activation/reset OTPs were not purpose-bound or protected by one-time password-set authorization. | `backend/services/auth_challenge_service.py`, `backend/services/account_security.py`, `backend/main.py` | Added HMAC-hashed account/purpose/challenge-bound OTPs, configurable expiry/cooldown/limits, TTL cleanup and atomic verify/consume. | Unit tests cover hash binding and template components; isolated Mongo integration remains required. |
| High | Login, registration, reset, enquiry and AI endpoints lacked IP throttling. | `backend/services/rate_limit.py`, `backend/api/auth.py`, `backend/api/public.py`, `backend/api/ai_assistant.py` | Added conservative in-process limits and 429 retry responses. | Backend compile passed. Redis is required before multi-worker scale-out. |
| Medium | React Query Devtools were rendered in production. | `frontend/src/provider/QueryProvider.jsx` | Rendered only outside production. | React production build passed. |
| Medium | PostHog project key/session recording was hard-coded without consent handling. | `frontend/public/index.html` | Removed the injected tracker; analytics remains disabled until owner supplies consent-aware configuration. | React production build passed. |
| Medium | Marketing metadata and crawler files were incomplete. | `frontend/public/index.html`, `frontend/public/robots.txt`, `frontend/public/sitemap.xml` | Added accurate generic title/description/Open Graph, robots and sitemap. | React production build passed. |
| High | Legacy `mobile` release build silently used debug signing. Studio release could also fall back to debug. | `mobile/android/app/build.gradle.kts`, `studio-mobile/android/app/build.gradle.kts` | Release/bundle task now requires configured keystore values. Existing application IDs are unchanged. | Flutter analyze passed; release bundle not attempted without owner keystore. |
| Medium | Legacy mobile release default URL was a local emulator endpoint. | `mobile/lib/core/api_client.dart` | Default points to `https://api.sitesevapro.in/api`; local development can still override with `--dart-define`. | Flutter analyze passed. |
| Medium | Prices/credits were duplicated and the UI advertised 10/50 while the backend used 250/1000. | `backend/services/plan_catalog.py`, `backend/main.py`, `backend/v2.py`, `frontend/src/lib/constants.js` | Added backend canonical catalogue; payment API derives values from it; UI copy now matches 250/1000. | Backend compile and React build passed. |
| Medium | Free trial data existed but expiry was not enforced by the subscription repository. | `backend/repositories/subscription_repository.py`, `backend/services/site_service.py` | Trial gets `expires_at`; expired subscriptions become `EXPIRED`; site writes are blocked while data remains readable. | Static verification; isolated DB expiry test remains required. |

## Confirmed unresolved / requires owner or external service

| Severity | Issue | Why it remains open |
| --- | --- | --- |
| Critical | A real secret was present in the local ignored backend environment file and secret-pattern scanning found historical candidate material. | Values were not displayed or changed. Rotate all backend environment credentials, Cloudinary, AI, MongoDB, Meta and Firebase service-account credentials before launch; use a history-rewrite procedure only after owner approval. |
| Critical | No isolated MongoDB test database was supplied. | Endpoint, IDOR, trial expiry, UTR, Cloudinary authorization and transaction tests cannot safely run against the configured remote database. |
| Medium | Mongo-backed rate-limit counting is not transactionally exact at extreme concurrency. | It survives restarts/workers, but a Redis atomic counter remains preferable before high-volume horizontal scaling. |
| High | Payment approval changes subscription/wallet/payment in separate Mongo operations. | Existing claim prevents duplicate request approval, but true cross-collection atomicity requires a MongoDB replica-set transaction and an isolated integration test. |
| High | WhatsApp Authentication Copy Code payload cannot be certified locally. | Meta production template approval, phone ID, access token, webhook callback and test recipient consent are required. |
| High | Cloudinary documents use stored URLs and redirect downloads. | Private delivery/signed URLs must be enabled and tested with real Cloudinary credentials; do not treat a stored `secure_url` as a complete access-control boundary. |
| High | Legal/business policy pages and support contact ownership are not owner-approved. | Footer currently contains unverified support addresses and legal links do not have approved legal text. Do not publish policy claims until the owner provides registered entity, address, GST, support email, refund terms and privacy contact. |
| Medium | Subscription limits are only partially enforced. | Site expiry and site-count enforcement are implemented; supervisor, storage and every feature/write endpoint still need isolated integration coverage before a paid launch. |
| Medium | Mobile and web do not yet consume one generated plan-catalogue artifact. | Backend is canonical for payment and plan API; React marketing feature copy remains presentation metadata and Flutter has no catalogue consumer in the scanned routes. |

## Test result

| Check | Result |
| --- | --- |
| `backend/venv/bin/python -m compileall -q .` | Passed |
| `backend/venv/bin/pytest -q` | Passed: 17 tests; 1 third-party deprecation warning |
| `frontend/npm run build` | Passed; production assets regenerated |
| `mobile/flutter analyze` | Passed: no issues |
| `studio-mobile/flutter analyze` | Passed: no issues |
| Fresh remote-database startup and API mutation tests | Not run: safety guard prevented connecting the configured external database without isolated credentials |
| `mobile/flutter test` | Passed: all tests passed |
| `studio-mobile/flutter test` | Passed: all tests passed |
| Android release bundle | Not run: release signing credentials intentionally unavailable |

## Subscription pricing follow-up — 2026-11-29

| Severity | Finding | Location | Fix | Verification |
| --- | --- | --- | --- | --- |
| Critical | An active paid Premium or legacy `PRO` agreement could be replaced by a free Premium trial because earlier eligibility treated `PREMIUM` as trial-compatible. | `backend/services/subscription_service.py` | Paid amount/active-plan checks now reject trial activation before mutation; historical plan, expiry, payments, credits and invoices are untouched. | Targeted backend suite: 53 passed. Real-Mongo regression additions require rerun in an isolated reachable MongoDB instance. |
| High | Trial credit allocation had no separate durable grant state after trial subscription activation. | `backend/services/subscription_service.py`, `backend/main.py` | Added leased, unique trial-credit grant and wallet/transaction marker recovery. | Static review and targeted unit tests; real-Mongo crash/concurrency test is present but unexecuted in this environment. |
| High | The founding-members offer only discounted one payment and could not preserve three billing periods when public settings changed. | `backend/services/subscription_service.py`, `backend/services/razorpay_payment_service.py` | Added company-level commitment, three-period applied-payment tracking and terms snapshots. Later manual renewals use the earned ₹999 terms; failed/abandoned orders do not count. | Targeted suite passed; real-Mongo three-period/concurrency tests are present but blocked locally. |
| High | A delayed captured payment after a promotion reservation had been replaced could lose financial traceability. | `backend/services/razorpay_payment_service.py` | It now becomes `REFUND_REVIEW_REQUIRED` without entitlement or credit side effects. | Real-Mongo regression test added; not run after local socket access became unavailable. |

### Current unresolved verification

- The full real-Mongo payment integration suite must be rerun against an isolated database before production rollout. This environment currently cannot open the previously-local MongoDB test port, so no integration test was skipped or replaced with mocks.
- Backend catalogue enforcement is incomplete for storage quotas and several non-AI feature routes. It must be completed or accurately constrained in plan marketing before paid launch.
- `AI_CREDIT_PACKS_JSON` is intentionally empty by default. Owner-approved pack quantities/prices, live Razorpay credentials, webhook configuration and a controlled rollout remain required before selling design credits.

## Dashboard and AI-credit follow-up — 2026-11-30

| Severity | Finding | Location | Fix | Verification |
| --- | --- | --- | --- | --- |
| High | Dashboard content was nested in a large secondary card below a sticky header, producing excessive spacing and narrow-screen overflow. | `frontend/src/layouts/DashboardLayout.jsx`, `frontend/src/index.css` | Converted to one app scroll surface and shared responsive page/table/action primitives. | Production build passed. Browser automation was unavailable for screenshot verification. |
| High | Site list response schema omitted canonical budget/date/ledger fields even though site detail had them, causing the list to render absent end dates. | `backend/models/site.py`, `backend/services/site_service.py`, `frontend/src/pages/Sites.jsx` | List now serializes canonical date/budget fields and tenant-scoped financial ledger totals. | Backend compilation and frontend build passed; isolated Mongo route test remains required. |
| High | AI credit packs were environment-only and lacked Super Admin catalogue control. | `backend/services/design_credit_payment_service.py`, `backend/api/design_wallet.py` | Added globally disabled-by-default database catalogue, server-side validation, immutable payment snapshots, admin configuration and audited manual adjustments. | Focused backend suite passed; real-Mongo payment tests are blocked by local socket restrictions. |
| Medium | Payments UI labelled receipts less expenses as profit and lacked auditable correction actions. | `frontend/src/pages/Payments.jsx`, `backend/services/payment_service.py` | Relabelled as net cash balance; added tenant-scoped edit and soft-void APIs with audit records. | Production build passed. |

## Final credit-payment hardening — 2026-12-01

| Severity | Finding | Location | Fix | Verification |
| --- | --- | --- | --- | --- |
| Critical | An AI-credit payment could remain `FULFILLING` after a process crash following its guarded wallet increment, before its transaction or final payment state was written. | `backend/services/design_credit_payment_service.py` | Expired fulfilment leases now resume safely. The durable wallet payment marker prevents another increment; retries recreate only the missing transaction/final state. | New real-Mongo regression test added; execution is blocked by sandbox denial of the isolated MongoDB socket. |
| High | A refund event received before/during fulfilment was durable but not individually committed to the payment’s refund total. | `backend/services/design_credit_payment_service.py` | Added per-provider-refund leases and payment-side refund markers. The guarded increment is recoverable after a crash, rejects cumulative overflow and moves refunds to explicit review without silently reversing credits. | New real-Mongo duplicate/overflow/pre-capture refund tests added; execution blocked as above. |
| High | Super Admin pack edits could partially validate/write pack documents. | `backend/services/design_credit_payment_service.py`, `backend/api/design_wallet.py` | Entire request is validated before one atomic replacement of the single live catalogue document. Manual adjustments now require a unique idempotency key plus durable adjustment/transaction audit markers. | Focused Python suite: 53 passed. Real-Mongo catalogue/idempotency test added but blocked by unavailable isolated MongoDB. |
| High | Unique idempotency protections depended on deployment startup and did not have migration preflight coverage. | `backend/main.py`, `backend/scripts/migrate_design_credit_ledger.py` | Added required unique/TTL indexes and duplicate-wallet preflight. Migration remains dry-run by default and refuses apply before mutating when duplicate wallets exist. | Static compilation passed; dry run requires an isolated or approved restore. |

### 2026-12-01 verification result

- `backend/venv/bin/python -m compileall -q backend`: passed.
- Focused backend security/pricing/authentication/migration/WhatsApp suite: **53 passed, 0 failed** (10 third-party/deprecation warnings).
- `frontend/npm test -- --watchAll=false --runInBand`: **8 passed, 0 failed**.
- `frontend/npm run build`: passed.
- The complete backend command recorded **53 passed, 23 errors**. All 23 are intentionally fail-closed real-Mongo integration fixtures: no `MONGO_INTEGRATION_URL` was supplied. A subsequent explicit attempt against `mongodb://127.0.0.1:27018` failed before test execution because this sandbox denies local socket connections (`PermissionError: Operation not permitted`). No production database was contacted and these tests were not replaced with mocks.

## VPS real-Mongo follow-up — 2026-12-01

The Hostinger isolated-disposable MongoDB run against commit `1f54c39` reported **68 passed, 2 failed, 6 errors**. It did not use production MongoDB.

| Severity | Finding | Fix | Local verification |
| --- | --- | --- | --- |
| Critical | Two concurrent first-time Premium-trial requests could both succeed because the legacy `subscriptions` collection does not enforce unique `company_id`, so competing upserts could each create/update an eligible document. | Added `premium_trial_claims`, keyed by a unique company index and protected by a processing lease. Only the lease owner can create or resume its trial; expired claims recover the same immutable trial record and its existing credit marker. | Focused suite: 53 passed. New real-Mongo tests cover concurrent activation and interrupted-claim recovery; they require VPS rerun. |
| Medium | Public catalogue route-contract test imported `main` without providing values required only for Cloudinary module configuration. | The test now supplies inert monkeypatched Cloudinary values before import; production startup validation is unchanged. | `test_public_catalog_route_has_no_auth_dependency` passed locally. |
| Infrastructure | Six VPS integration tests lost their disposable MongoDB connection. | No application code was changed to mask these errors. Investigate the VPS Docker/MongoDB logs, memory limit, OOM events, replica/container health and test-container lifecycle separately. | Still requires VPS execution after infrastructure remediation. |

## Release-blocker hardening follow-up — 2026-12-01

| Severity | Finding | Fix | Verification |
| --- | --- | --- | --- |
| High | Pricing used light-only hardcoded text/surface utilities. In dark mode, broad global utility overrides could produce white text on pale surfaces. | Replaced page-local colour utilities with scoped Pricing design tokens for text, borders, cards, offer banner and links. Added responsive grid/spacing and sticky-header-safe section spacing. | Frontend tests and production build passed. Browser automation was unavailable, so 375/768/1024/1440 visual inspection still requires staging browser rerun. |
| High | The UI advertised Founding Members when the authoritative catalogue reported `enabled: false` or no remaining slots. | Added a fail-closed availability guard: it renders the offer only when the catalogue is loaded, error-free, explicitly enabled and has `remaining > 0`. | Added disabled, enabled, sold-out, loading and failed-catalogue frontend coverage. |
| Critical | Trial claim recovery had no fencing token; a stale worker could finish a claim after an expired lease was taken over. | Each trial claim now has a lease ID, all release/finalize operations are lease-owned, and Premium-trial activation shares the paid subscription fulfilment company lock. | New real-Mongo stale-worker fencing regression added; requires VPS execution. |
| High | Pricing migration could mutate records before discovering malformed trials/ambiguous slots, and did not normalize null/empty catalogue versions. | Migration now preflights every blocker before writes, repairs only missing/null/empty catalogue versions, and replaces the unsafe grant TTL with a non-TTL recovery index in confirmed apply mode. | Python compilation and focused tests passed; isolated real-Mongo migration rerun is still required. |
| Medium | Reserved `example.test` Super Admin configuration could be provisioned and later fail login response serialization. | Startup validates the configured Super Admin email before any write; tests use a syntactically valid synthetic domain and validate successful `TokenOut` serialization. | Focused backend suite passed. |

### 2026-12-01 local verification

- Focused backend suite: **54 passed, 0 failed** (10 deprecation/third-party warnings).
- Frontend suite: **11 passed, 0 failed**.
- CRACO production build: passed.
- Full local backend command: **54 passed, 25 setup errors**. Every error is a fail-closed real-Mongo fixture without `MONGO_INTEGRATION_URL`; it was not skipped or replaced by mocks.
