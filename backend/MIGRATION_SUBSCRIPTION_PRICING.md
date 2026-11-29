# Subscription pricing migration

The Starter plan and the new commercial catalogue are additive. Existing
subscription, payment and invoice records are not deleted or repriced.

## Before applying

1. Take and verify a MongoDB Atlas backup.
2. Run this script against an isolated restore first.
3. Confirm that `DB_NAME` names the intended database. The script defaults to
   dry-run and refuses writes unless `--apply --confirm-db <DB_NAME>` are both
   supplied.

```bash
cd /opt/siteseva
sudo -u siteseva /opt/siteseva/venv/bin/python backend/scripts/migrate_subscription_pricing.py
sudo -u siteseva /opt/siteseva/venv/bin/python backend/scripts/migrate_subscription_pricing.py --apply --confirm-db sitesevapro_prod
```

The migration only adds `catalog_version` and legacy-plan metadata where
needed. It does not rewrite an existing paid subscription's amount, expiry,
plan identifier, applied payment list, invoices, or transaction history.
Legacy `PRO` identifiers remain readable and are interpreted as Premium by the
catalogue; they are not silently rewritten.

## Rollback

Application rollback is safe because the new fields are additive. Restore the
previous backend version to stop using them. If a field cleanup is ever needed,
use a reviewed, database-specific change ticket after an Atlas backup; do not
delete subscriptions, payments, invoices, sites, or design-wallet history.
