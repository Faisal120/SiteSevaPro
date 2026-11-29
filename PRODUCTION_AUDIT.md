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
