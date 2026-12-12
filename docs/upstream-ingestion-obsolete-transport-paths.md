# Retired transport paths leave historical records in ingestion tables

## Observed behavior

Read-only reconciliation of schema `s88` after runs 28 and 29 found 49 historical ingestion file records for these retired paths:

- `07_Transport/PublicTransportation/Ferry/Datas`
- `07_Transport/PublicTransportation/Minibus/Datas`
- `07_Transport/PublicTransportation/Taxi/Datas`
- `07_Transport/PublicTransportation/Train/Datas`

The current Git tree expected 4,325 files. The database had 4,374 ingestion file records. There were zero missing current files, zero mismatched current file records, and zero invalid filenames.

Minibus was the only retired source with raw prices. The old and replacement Minibus sources each had 33,762 prices and 5,627 products. Read-only SQL found 33,762 overlapping product-day records, all with identical prices, and zero differing prices. The affected days were 2026-05-31 through 2026-06-05.

## Impact and expected behavior

If both sources are eligible, calculations covering those dates could count the same product-day twice, inflate observed-product or coverage counts, or change item-level weighting. The effect on any specific historical inflation result has yet to be measured. The confirmed overlap falls outside the October–December 2026 archive window.

Review how path moves and retirements propagate from ingestion files to product and price records. Define how the loader should retire or reconcile an old source while preserving the legitimate observation history and source identity. Verify behavior for repeat ingestion, moves, historical replays and interrupted source updates, and compare historical calculation inputs before and after any migration. Phase 4.7 leaves the upstream records and product matching untouched.
