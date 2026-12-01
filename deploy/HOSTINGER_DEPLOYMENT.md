# SiteSeva Pro production deployment

The production layout uses `sitesevapro.in` for the React website/admin panel
and `api.sitesevapro.in` for FastAPI, REST, and notification WebSockets. A
Hostinger VPS is required because FastAPI, WebSockets, and the background
service need a persistent Python process; ordinary static/shared hosting is not
enough for this backend.

## Accounts and secrets required

- Hostinger VPS public IPv4 address and SSH root/sudo access.
- DNS control for `sitesevapro.in`.
- MongoDB Atlas connection string, with the VPS IP allowed in Network Access.
- Cloudinary credentials used by reports, documents, branding, and receipts.
- A long random JWT secret and final super-admin credentials.
- Meta WhatsApp Business account, approved message templates, permanent system
  user token, phone-number ID, app secret, and webhook verification token.
- AI provider key if AI insights and design generation must be enabled.
- Razorpay account in the intended mode, server-side Key ID/Key Secret, and a
  webhook secret. Do not place a Razorpay secret in the React build.

## DNS

Create these records in Hostinger hPanel after the VPS exists:

| Type | Name | Value |
| --- | --- | --- |
| A | `@` | VPS IPv4 |
| A | `api` | VPS IPv4 |
| CNAME | `www` | `sitesevapro.in` |

Wait for DNS propagation before requesting TLS certificates.

## VPS bootstrap (Ubuntu)

```bash
sudo apt update
sudo apt install -y git python3-venv python3-pip nginx certbot python3-certbot-nginx
sudo adduser --system --group --home /opt/siteseva siteseva
sudo mkdir -p /opt/siteseva /var/www/siteseva/frontend /etc/siteseva
sudo chown -R siteseva:siteseva /opt/siteseva
```

Upload or clone this repository into `/opt/siteseva`, then install the API:

```bash
sudo -u siteseva python3 -m venv /opt/siteseva/venv
sudo -u siteseva /opt/siteseva/venv/bin/pip install -r /opt/siteseva/backend/requirements.txt
sudo cp deploy/siteseva.env.example /etc/siteseva/backend.env
sudo chmod 600 /etc/siteseva/backend.env
```

Fill `/etc/siteseva/backend.env`, then install the service and Nginx config:

```bash
sudo cp deploy/siteseva-api.service /etc/systemd/system/
sudo cp deploy/nginx-siteseva.conf /etc/nginx/sites-available/siteseva
sudo ln -s /etc/nginx/sites-available/siteseva /etc/nginx/sites-enabled/siteseva
sudo nginx -t
sudo systemctl daemon-reload
sudo systemctl enable --now siteseva-api nginx
```

## Razorpay production setup

Keep `RAZORPAY_MODE=test` until an isolated test order completes. Set
`RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, and `RAZORPAY_WEBHOOK_SECRET` in
`/etc/siteseva/backend.env` (permissions `600`), then restart only the API:

```bash
sudo systemctl restart siteseva-api
sudo journalctl -u siteseva-api -n 100 --no-pager
```

In Razorpay Dashboard configure the webhook URL
`https://api.sitesevapro.in/api/payments/razorpay/webhook`, use the same webhook
secret, and subscribe to `payment.authorized`, `payment.captured`,
`payment.failed`, `order.paid`, and `refund.processed`. The Nginx API proxy must
pass the original POST body and `X-Razorpay-Signature` header unchanged. Send a
Razorpay test webhook and complete a test-mode checkout before switching both
keys and `RAZORPAY_MODE` to live. Never test against the production MongoDB
with test credentials.

For a controlled live rollout, leave `PAYMENTS_ENABLED=false` and
`PAYMENTS_CHECKOUT_ROLLOUT=disabled` after deploying this release. Signed
Razorpay webhooks, browser verification for already-created orders, payment
status polling, and refunds remain available in that state. To test a single
contractor account after live credentials are verified, set all of the
following server-side values, then restart the API during an approved window:

```ini
PAYMENTS_ENABLED=true
PAYMENTS_CHECKOUT_ROLLOUT=restricted
PAYMENTS_CHECKOUT_ALLOWED_USER_IDS=CONTRACTOR_USER_UUID_ONLY
RAZORPAY_MODE=live
RAZORPAY_KEY_ID=rzp_live_REPLACE_ME
RAZORPAY_KEY_SECRET=REPLACE_WITH_RAZORPAY_SERVER_SECRET
RAZORPAY_WEBHOOK_SECRET=REPLACE_WITH_RAZORPAY_WEBHOOK_SECRET
```

Do not use email addresses, phone numbers, test keys, or frontend flags as an
allowlist. The API verifies the authenticated immutable user id before it
creates every order. Change `PAYMENTS_CHECKOUT_ROLLOUT=public` only after the
restricted-account checkout, capture, webhook delivery, receipt, and admin
history have been reviewed. Set `PAYMENTS_ENABLED=false` to immediately stop
all new orders without interrupting safe reconciliation of existing payments.

## Subscription catalogue and launch offer

Set the pricing variables in `/etc/siteseva/backend.env` before restarting the
API. The backend is authoritative: React only displays `/api/subscription/catalog`.
Keep `FOUNDING_OFFER_ENABLED=false` until the owner approves the launch terms.
When enabled, the Super Admin panel can safely enable/disable the offer and
adjust its configured slot count. A slot is only redeemed after a verified
captured Premium payment; failed and abandoned checkout sessions expire their
temporary reservation and do not count as redemptions.

Run the additive subscription metadata migration on an Atlas restore first:

```bash
cd /opt/siteseva
sudo -u siteseva /opt/siteseva/venv/bin/python backend/scripts/migrate_subscription_pricing.py
# After review and backup only:
sudo -u siteseva /opt/siteseva/venv/bin/python backend/scripts/migrate_subscription_pricing.py --apply --confirm-db sitesevapro_prod
```

Do not run the apply command until the isolated restore dry-run has no
duplicate-claim, malformed-trial or ambiguous founding-slot blockers and the
full real-Mongo payment suite passes. Apply normalizes only missing, `null`, or
empty subscription catalogue versions; it does not alter historical prices,
payment records, invoices or existing customer expiry dates. It also replaces
the legacy Premium-trial-grant lease TTL index with a non-TTL recovery index,
so interrupted grant idempotency records cannot disappear before recovery.
Premium trials are granted by Super Admin,
last 15 days by default, and downgrade to Free limits at expiry without
deleting customer data.

AI credit packs are optional one-time purchases. Configure reviewed pack codes,
credits, INR amounts, display order and the global enable switch only through
the authenticated Super Admin catalogue after deployment; it is disabled by
default. The API snapshots the approved server-side pack on each order, verifies capture
and signature before incrementing a wallet, and stores a payment-id marker so
a browser retry or duplicate webhook cannot grant credits twice. Do not add
credit-pack prices to the React build or accept them from request bodies.

Before the restart, run the password-state migration against a staging copy first. It defaults to dry-run and never creates passwords or deletes records:

```bash
cd /opt/siteseva
sudo -u siteseva /opt/siteseva/venv/bin/python backend/scripts/migrate_password_setup.py
# Review the count, take an Atlas backup, then explicitly apply in the approved window:
sudo -u siteseva /opt/siteseva/venv/bin/python backend/scripts/migrate_password_setup.py --apply
```

Install Node.js 20 LTS or newer, then build the website/admin panel with the
production API and publish it:

```bash
cd /opt/siteseva/frontend
sudo -u siteseva npm ci
sudo -u siteseva env REACT_APP_BACKEND_URL=https://api.sitesevapro.in REACT_APP_META_PIXEL_ID=1461348082164441 REACT_APP_META_PIXEL_ENABLED=true npm run build
sudo rsync -a --delete build/ /var/www/siteseva/frontend/
```

`REACT_APP_META_PIXEL_ENABLED` is compiled into the static frontend. Leave it
unset or `false` to disable marketing measurement, and rebuild after changing
either Meta Pixel setting. The consent control prevents the Meta script from
loading until a visitor accepts it; do not add a static Meta Pixel snippet to
Nginx or `index.html`.

Once all three DNS names resolve to the VPS, issue HTTPS certificates:

```bash
sudo certbot --nginx -d sitesevapro.in -d www.sitesevapro.in
sudo certbot --nginx -d api.sitesevapro.in
```

## WhatsApp production setup

Complete `deploy/WHATSAPP_SETUP.md` before approving the first real contractor.
The webhook URL is `https://api.sitesevapro.in/api/whatsapp/webhook`. Subscribe
the Meta app to the WhatsApp `messages` webhook field so delivery receipts move
from `ACCEPTED` to `SENT`, `DELIVERED`, or `READ` in the super-admin panel.

## Verification

```bash
curl -fsS https://api.sitesevapro.in/api/
curl -I https://sitesevapro.in
sudo systemctl status siteseva-api --no-pager
sudo journalctl -u siteseva-api -n 100 --no-pager
```

Then test all four web roles, approve a sandbox contractor, complete activation via WhatsApp OTP, test Forgot password, and confirm
the WhatsApp delivery log in Super Admin → WhatsApp.
