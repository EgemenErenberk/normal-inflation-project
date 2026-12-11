# Phase 4.4 change-aware extraction

## Audit and contract

The compact engine consumes the existing daily Parquet layout `source-category / canonical-division / day`. A source category can contain several stores and cannot be replaced by a store-specific or raw-product-specific query. Existing price conversion, eligibility, COICOP routing, duplicate retention, product normalization, period links and publication logic remain in use. The change-aware path composes the existing authoritative PostgreSQL extractor, which retains server-side streaming, source filtering and seven-day FDW chunks. DiskBudget accounts for archive, candidate metadata, engine state and staging in the same root and deduplicates hardlinks.

The operator supplied the PostgreSQL capability audit dated 11 December 2026. `ingestion_files` contained 19,644 public, 5,972 s119, 6,678 s201 and 4,099 s88 records, or 36,393 total. These are supplied observations. A local read-only catalog probe timed out. The repository's `CATEGORY_SCHEMA_MAP` supplies schema assignments. Capture opens read-only transactions, reads required columns from each participating schema and fails closed on missing columns, unreadable FDW data or unavailable permissions.

The loader replays prices per source from the earliest changed file date and may update product classification retroactively. Source transactions commit separately. File hashes and run evidence provide useful invalidation inputs, while a run ID, Git hash, date or timestamp alone cannot prove source completeness or supply a commit-ordered cursor.

## Metadata and authoritative replacement

Each preview generation contains `ingestion.sqlite` with an explicit schema version, byte checksum, input contract, endpoint and category mapping in `archive.json`. SQLite receives bounded streams of file path/source/date/blob, schema/category-scoped product ID and identity/eligibility fields, and ingestion run evidence. Null and empty text remain distinguishable. The catalogue diff uses exact values rather than hash-only row IDs. `last_seen` and `first_seen` are excluded from product comparison because existing price extraction and eligibility queries do not use those columns.

- New, modified, removed or moved files mark the earliest old/new replay date. Source membership is resolved against both product catalogs. Unknown membership widens the refresh to the participating categories in that schema.
- A new, removed or changed product marks both its old and new categories across the full supported window. This includes ambiguous-product removal, identity changes and COICOP reassignment. The archive then compares old and new canonical divisions.
- A material successful run can widen the categories in its schema from the run date. Removed or modified historical run evidence can widen to the whole supported window. A successful run with a null date contributes no date-based invalidation.
- Cutoff extensions query all newly requested days for the complete source scope. Each planned category/day range is read authoritatively through the cutoff. A successful empty response removes stale days. Historical unaffected Parquet is shared through hardlinks.
- Under identical metadata and calendar, no price query runs and the current archive ID remains unchanged. The engine can reuse complete matching calculations. The mode still reads the relevant metadata twice.

## Consistency and failures

The metadata snapshots before and after extraction use new read-only transactions with fresh visibility. Both must agree. A running ingestion, failed latest run, failed latest material run, or newly visible failed run evidence prevents commit. Failed upstream partial commits can require an operator audit even if a later job succeeds. The bracket detects visible catalogue and run changes, not arbitrary raw-price writes lacking metadata or a truly global cross-FDW snapshot. Do not interpret success as a provider completeness guarantee.

If a process stops before activation, the old archive remains current. Sealed replay files may be reused only after validating their inventory and comparing the saved metadata against a fresh snapshot. A fresh post-check still runs afterwards. Candidate observation and metadata files commit together through the archive pointer. There is no separately advanced cursor. Exact mode remains disabled.

The guarantee is `metadata_change_aware_preview`. Explicit `--allow-change-aware-preview` allows calculations in an isolated state, while the unchanged publication guard rejects the provenance. The 300 MiB, swap-free, 50% CPU, 1.536 MiB disk and 256 MiB free-floor figures are live validation limits. Metadata snapshots add bounded SQLite work and may exceed the available quota before or after replay. Restore headroom or use full reconciliation in a separate root. Do not increase resource limits as a substitute for measurement.

## Isolated Linux runbook

Use the prior archived state for rollback or full reconciliation only. A format-1 archive with no ingestion metadata requires a fresh full, metadata-bracketed baseline when selecting the new mode. No old snapshot is relabeled. Use a separate runtime directory and the existing read-only client configuration.

```bash
repo="$HOME/normal-inflation-project"
work="$HOME/inflation-engine-test"
runtime="$HOME/inflation-runtime/phase44-isolated/production-state"
py="$repo/venv/bin/python"
run="phase44-$(date -u +%Y%m%dT%H%M%S)-$$"
opts=(--state "$runtime" --base 2026-11 --until 2026-11-30 --timeout 60 \
      --disk-mib 1536 --scratch-mib 768 --min-free-mib 256 --keep 3)
limited() {
  local phase="$1"
  shift
  systemd-run --user --wait --pipe --unit="$run-$phase" \
    -p WorkingDirectory="$repo/backend" -p MemoryAccounting=yes -p CPUAccounting=yes \
    -p MemoryMax=300M -p MemorySwapMax=0 -p CPUQuota=50% -p RuntimeMaxSec=3h -p Nice=10 \
    --setenv=PYTHONPATH="$work" --setenv=PYTHONUNBUFFERED=1 --setenv=PGCONNECT_TIMEOUT=5 \
    --setenv=OMP_NUM_THREADS=1 --setenv=OPENBLAS_NUM_THREADS=1 "$py" "$@"
}
limited baseline -m backend.app.services.observation_archive update "${opts[@]}" --mode change-aware
limited repeat -m backend.app.services.observation_archive update "${opts[@]}" --mode change-aware
limited preview -m backend.app.services.incremental_index --state "$runtime" --base 2026-11 \
  --until 2026-11-30 --disk-mib 1536 --min-free-mib 256 --archive-version current --allow-change-aware-preview
cd "$work"
PYTHONPATH="$work" "$py" -m backend.app.services.observation_archive changes --state "$runtime"
```

Run the same archive command in another isolated state root using `--mode full` to establish the authoritative comparison. For a controlled match, use the same source state and cutoff and verify ingestion inactivity across both runs. Compare observation multiplicities, canonical division outputs and independent inflation checks. Use a live plan from the existing [read-only SQL runbook](incremental-db-extraction.md#postgresql-capabilities) to confirm category/date pushdown and remote scan cost. Add catalogue checks for each schema's `ingestion_files` and `ingestion_runs`, and verify loader run status vocabulary, schema-scoped IDs and possible out-of-band edits with the database owner. Inspect peak cgroup memory and actual transport counters separately from Python RSS.

For an interrupted job, repeat with the same arguments. For an incompatible or corrupt metadata generation, use a new isolated root or roll back to a validated retained generation with `observation_archive rollback --state <isolated-root> --version <id>`. Full mode remains available. With a change-aware current archive the most recent full archive is retained for rollback even if it falls outside normal retention. Directories tied to the previously successful production-like run must remain untouched. No production service or timer is required.

## Controlled benchmark

Run `python -m scripts.profile_change_aware_archive --products 820` from the checkout. The fixture models two source categories over 61 days, a file change affecting two days and a metadata no-change run. SQL responses, including the count of returned rows and price queries, are simulated. Parquet, SQLite differencing, archive activation and compact calculation are real local operations. Compare the changed scopes to identical full-input snapshots. Use the Linux runbook for real PostgreSQL/FDW and cgroup measurements.

| Metric | Changed full | Changed preview | Unchanged preview |
| --- | ---: | ---: | ---: |
| Price rows | 100.040 | 1.640 | 0 |
| Price query simulations | 122 | 2 | 0 |
| Metadata rows in both captures | 0 | 3.286 | 3.286 |
| Extraction and pre/post checks | 4.15 s | 1.41 s | Included in total |
| Archive total | 6.77 s | 2.47 s | 2.00 s |
| Archive CPU | 6.36 s | 2.42 s | 1.97 s |
| Process lifetime RSS peak | 158.69 MiB | 158.69 MiB | 158.69 MiB |
| Sampled temporary bytes | 1.714.695 | 1.185.045 | 308.733 |
| Persistent archive bytes | 970.443 | 1.279.834 | 1.031.556 |
| Reused / rewritten / deleted partitions | 120 / 2 / 0 | 120 / 2 / 0 | 122 / 0 / 0 |
| Recalculated divisions | 01 | 01 | none |
| Calculation wall time | 9.81 s | 10.29 s | 3.18 s |

The first preview baseline took 6.43 seconds with 100.040 price rows and 3.286 metadata rows. The smaller extraction was the measurable benefit in this fixture. The subsequent calculation continued to use existing division-level invalidation in both modes. No live FDW workload, network bytes or cgroup peak was measured.

The real metadata reader issues six statements per participating schema per snapshot: three streamed tables and three ingestion-state probes. This design-level count excludes transaction setup and prices/price-enrichment queries. The benchmark's synthetic catalog adapter does not execute those statements.
