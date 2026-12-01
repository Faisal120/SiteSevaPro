# Subscription pricing migration

This additive migration supports the four-plan catalogue and the founding-members offer. It never deletes customer data, resets wallets, reprices historical payments/invoices, rewrites legacy `PRO` plan identifiers, or changes a paid subscription's expiry.

## Target pricing

| Plan | Monthly amount |
| --- | ---: |
| Free | ₹0 |
| Starter | ₹499 |
| Premium | ₹1,499 |
| Enterprise | ₹4,999 |

The optional Founding Members commitment is Premium at ₹999 for its first three *successfully captured* manual monthly purchases, then ₹1,499. It is not recurring auto-debit functionality.

## Preconditions

1. Take and verify a MongoDB Atlas backup and test restore.
2. Stop if the target is production until an owner has approved the change window.
3. Use a service environment with `MONGO_URL` (or `MONGODB_URI`) and the exact target `DB_NAME` only. Do not use the developer `.env` by accident.
4. Run the dry-run against an isolated restore first and review malformed trial-expiry, empty catalogue-version, duplicate-claim and ambiguous founding-slot counts. Any reported blocker prevents apply mode before it changes documents or indexes.

```bash
cd /opt/siteseva
sudo -u siteseva /opt/siteseva/venv/bin/python backend/scripts/migrate_subscription_pricing.py
```

The script refuses writes by default. A reviewed production application requires both flags and exact database-name confirmation:

```bash
sudo -u siteseva /opt/siteseva/venv/bin/python backend/scripts/migrate_subscription_pricing.py \
  --apply --confirm-db sitesevapro_prod
```

## What it adds

- `catalog_version` on subscription documents missing it, `null`, or an empty string. A non-empty historic value is never overwritten.
- Missing fields on already-redeemed founding slots: the ₹999 offer price, ₹1,499 regular price, three-period duration, and durable applied-payment marker. Existing values are never overwritten.
- Additive indexes:
  - `founding_offer_company_claims.company_id` unique;
  - `founding_offer_company_claims(status, expires_at)`;
  - `premium_trial_credit_grants.trial_marker` unique;
  - `premium_trial_credit_grants(status, lease_expires_at)` recovery lookup (non-TTL);
  - `premium_trial_claims.company_id` unique;
  - `premium_trial_claims(status, lease_expires_at)`;
  - sparse-unique `design_transactions.premium_trial_marker`.

If founding-offer company claims or Premium-trial claims are duplicated, index creation is blocked and the report identifies the condition without changing data. Resolve those records under a reviewed data-change ticket, then rerun the dry-run.

Confirmed apply mode removes only the legacy TTL index on
`premium_trial_credit_grants.lease_expires_at`, if present. A TTL index could
delete an interrupted processing grant before exact-once recovery is complete.
It is replaced with the non-TTL lookup index above; no wallet, transaction,
payment, subscription, or customer data is deleted.

## Trial and promotion safety

- An active paid Starter, Premium, Enterprise, or legacy `PRO` agreement is never overwritten by a Premium trial.
- Trial activation first acquires a company-unique leased claim. A concurrent
  request is rejected; an expired/interrupted claim can resume only its own
  existing trial record. Trial credits use a separate durable company marker
  and can recover after a worker crash without a duplicate grant.
- Invalid/missing expiry data on a record explicitly marked as a Premium trial is downgraded to Free at entitlement evaluation; paid legacy records with malformed expiry are preserved for review rather than guessed at.
- The first promotion reservation consumes a numbered slot only after an explicit claim; later eligible periods are tied to the redeemed company commitment. Failed, abandoned, duplicate, or unverified orders do not consume a period.
- A captured payment whose reservation was replaced is retained as `REFUND_REVIEW_REQUIRED`; it is never silently lost or used to create an entitlement.

## Rollback

Application rollback is safe because all additions are backward-compatible fields/collections. Restore the prior release to stop interpreting the new metadata. Do **not** delete subscription, payment, invoice, project, or wallet history as rollback. Any data cleanup must be separately approved after an Atlas backup.
