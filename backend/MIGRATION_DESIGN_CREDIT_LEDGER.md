# Design-credit ledger migration

This additive migration supports source-aware AI credit display without changing any customer's available balance.

- It defaults to dry-run.
- Existing `credits` values are preserved exactly.
- A historical balance is labelled `legacy_unattributed_credits`; it is **not** guessed to be subscription, trial, promotional, or purchased credit.
- New purchases are recorded as `purchased_credits`; new trial and subscription grants record their own source fields.
- The migration first detects duplicate `design_wallets.company_id` values. An
  apply run refuses to make **any** changes when that required unique-index
  precondition is not met.
- It reports (and, only in confirmed apply mode, creates) the unique markers
  for wallet ownership, credit-payment IDs/orders, webhook event IDs, provider
  refund IDs, manual-adjustment idempotency keys and credit-transaction
  markers. Existing payment and wallet balances are never reset or reclassified.

Run against an isolated restore first:

```bash
cd /opt/siteseva
sudo -u siteseva /opt/siteseva/venv/bin/python backend/scripts/migrate_design_credit_ledger.py
```

Only after backup, restore verification, owner approval, and review of the dry-run report:

```bash
sudo -u siteseva /opt/siteseva/venv/bin/python backend/scripts/migrate_design_credit_ledger.py \
  --apply --confirm-db sitesevapro_prod
```

Review `index_blockers`, negative-wallet counts and the planned indexes in the
dry-run output before applying. The script creates additive indexes only.
Rollback is application rollback; do not delete wallets, payment records, or
credit transactions. A rollback leaves the additive fields and indexes intact,
which is safe for older application versions because they ignore them.
