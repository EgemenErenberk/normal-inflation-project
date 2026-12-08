# Phase 4.2.2 observation archive and PostgreSQL reconciliation

## Architecture audit

The existing PostgreSQL path streams bounded batches with a server-side cursor. Public tables use a date/category-filtered join. Foreign tables read prices in chunks of at most seven days, resolve product IDs in bounded batches, and retain a bounded LRU and SQLite metadata cache. The logic retains duplicate rows and maps canonical COICOP before daily Parquet staging. It does not persist stable raw observation identifiers in its eight-field downstream contract. Existing price conversion and product normalization are preserved.

Phase 4.2.1 retained successful input files under each engine generation's `inputs/source-NN/<canonical-division>/<day>` and used hardlinks for checkpoints. The temporary extraction could resume after a sealed successful transaction. A new reconciliation still queried the whole required history. The archive uses the same readers, staging, bounded engine, immutable files, allocated-block accounting and writer lock. It has an independent activation pointer, so an extraction can finish without recalculating inflation or modifying the active publication.

The initial production-like extraction of approximately 44 minutes was reported by the operator for a previous run. It is not a controlled comparison with this implementation. The supplied +0.576556112886073% and earlier +0.5705450383% came from different snapshots and are not benchmark expectations.

## PostgreSQL capabilities

| Capability | Evidence and status |
| --- | --- |
| Date, source and category range | Verified in repository queries and bounded public/FDW tests. Server-side predicate pushdown and remote index usage require a live plan. |
| Product identifier | Repository joins `raw_product_id` to `raw_products.id` within source/schema/category. Global stability and metadata revision semantics are unverified. |
| Stable observation ID | Not in the current extraction contract. Availability and update/delete semantics require live verification. |
| Creation, modification, ingestion timestamps or batches | No verified application contract covering all sources and historical edits. Inventory with catalog queries. |
| Commit-ordered watermark, cursor ties, out-of-order commits | No verified cursor across sources. Sequence values, xmax/xmin and WAL offsets are not application cursors. |
| Delete/tombstone, COICOP and product metadata histories | No verified feed. Exact mode is disabled. |
| Query index and FDW plans | Requires live verification. A smaller response does not demonstrate fewer remote pages scanned. |
| Completeness | A successful source query confirms query completion, not provider completeness or an economically complete month. |
| Snapshots | One local read-only REPEATABLE READ transaction per capture; remote isolation and mapping require audit. No global distributed snapshot claim. |

The Windows development environment had no listener on the default local tunnel port and the configured read-only catalog connection timed out. No live catalog, execution plan, PostgreSQL traffic, Linux cgroup memory or production runtime was measured. The following diagnostic SQL is read-only, with catalog inspection and a plan without execution. Use a short, authorized example range and the operator's configured connection.

```sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '5s';
SELECT table_schema, table_name, column_name, data_type
FROM information_schema.columns
WHERE table_schema IN ('public','s88','s119','s201')
  AND (table_name IN ('raw_prices','raw_products') OR
       table_name ~ '(ingest|revision|change|audit|tombstone)');
SELECT n.nspname, c.relname, w.fdwname, s.srvname
FROM pg_foreign_table f JOIN pg_class c ON c.oid=f.ftrelid
JOIN pg_namespace n ON n.oid=c.relnamespace
JOIN pg_foreign_server s ON s.oid=f.ftserver
JOIN pg_foreign_data_wrapper w ON w.oid=s.srvfdw
WHERE c.relname IN ('raw_prices','raw_products');
SELECT schemaname, tablename, indexdef FROM pg_indexes
WHERE schemaname IN ('public','s88','s119','s201') AND tablename IN ('raw_prices','raw_products');
EXPLAIN (VERBOSE, COSTS OFF)
SELECT raw_product_id, price_date, price FROM s88.raw_prices
WHERE category='08' AND price_date >= DATE '2026-11-24' AND price_date < DATE '2026-12-01'
  AND price > 0 AND price::text NOT IN ('NaN','Infinity');
ROLLBACK;
```

Inspect `Remote SQL` for both category and date predicates. Remote indexes generally are not enumerated by the central database catalog. Require the owner to attest commit-order, ties, snapshot boundary, stable scoped identifiers, idempotent replay, deletes with old location, and old/new metadata and COICOP membership. Future exact mode must store and advance the cursor in the same immutable manifest committed by the archive pointer. The current cursor is null and exact requests fail closed.

## Storage and guarantees

- The root is the existing engine state root. `archive/versions/<id>/inputs` retains existing source, canonical division and day paths. A day is the authoritative replacement unit. It handles multiplicity, deletions of entire days, and reclassification without a row-ID assumption. Reused days are linked to the prior immutable Parquet files. Zstandard and existing per-day compaction avoid many small files where schemas and disk capacity permit.
- `archive.json` format 1 records the outcome, window, per-source counts, input contract, provenance, extraction guarantee, nullable cursor, logical partition fingerprints and byte SHA-256 inventory. `changes.json` is itself checksummed. It records prior/new versions, wall-clock bounds, source scope, authoritative refresh window, reused/rewritten/deleted partitions and affected groups, days, months and canonical divisions. Unknown row changes, products and individual items are null. A movement affects both locations when both are refreshed. A successful full recovery from a corrupt prior archive flags all canonical divisions for invalidation. Fingerprints preserve order and multiplicity. A physical query order change can conservatively invalidate a partition.
- A single state lock serializes extraction, calculation, rollback and retention. The candidate is synced and validated before atomic `archive/current.json` replacement. During checkpoint recovery, completed Parquet checksums are validated. If the PostgreSQL transaction never sealed, a new transaction revalidates saved source-month partitions via the existing fallback. A sealed capture can finish without reopening PostgreSQL. If activation fails, the old archive stays current. Retention defaults to two versions and protects a generation pinned by a pending engine plan. An already committed engine retains hardlinks independent of archive retention. Operators reading files directly must hold the state lock or work from an immutable copy.
- The engine and archive share a 1.536 MiB budget, accounting once per inode using allocated blocks on Linux. Publication keeps its existing separate budget while also checking the actual filesystem reserve. Archive construction and calculation check the configurable free floor and working footprint. Physical space consumed by an external source root is reflected in filesystem free space. Temporary peak is sampled, including shared work files. Root filesystem contention can invalidate benchmark headroom.
- **Full** rereads the supported extraction window and replaces queried days, including successful empty results. No failed source is committed. This is the correctness baseline and periodic audit.
- **Recent** rereads only the explicitly configured days and preserves earlier data. It requires a prior archive from the same configured endpoint and compatible input contract, with no unqueried hole. An insertion, deletion, update or reclassification outside the refreshed dates can remain stale. Even after successful validation, the archive remains provisional. This phase refuses to activate an engine result from a provisional archive, and the publication metadata loader also refuses provisional provenance. A subsequent successful full reconciliation can make the archive eligible. No default recent window is selected. For uniform data a 3-day window transfers least, while 7/14/30 days progressively accommodate longer ingestion delays at greater cost. Only a full audit covers arbitrary history.
- **Bootstrap** reuses the completed engine's daily input cache. It verifies version, source scope, base/window, method settings, normalization and COICOP inputs, byte inventory in the new archive, and old logical fingerprints. Monthly product averages alone are insufficient. The old state does not attest a PostgreSQL origin or history cursor. Bootstrap can feed the engine immediately. Recent mode needs a full capture from the intended endpoint or an explicit `--confirm-bootstrap-origin` attestation backed by operator records. This attestation does not create a change cursor. Existing TÜİK weights and formulas remain in the publication layer and are not inferred from daily Parquet.

The endpoint identity fingerprints connection configuration. The operator must confirm that the SSH tunnel still terminates at the intended upstream database before using recent mode.

## Isolated Linux runbook

Set the worktree to Phase 4.2.2. The commands create a separate root, with no writes to the existing Phase 4.2.1 engine or publication. For the bootstrap source, use an immutable committed engine version with a present daily `inputs` cache. The Python environment and database settings come from the existing checkout.

```bash
repo="$HOME/normal-inflation-project"
work="$HOME/inflation-engine-test"
runtime="$HOME/inflation-runtime"
state="$runtime/phase422-isolated/production-state"
old="$runtime/phase42-validation/production-state"
py="$repo/venv/bin/python"
active="$("$py" -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$old/current.json")"
cd "$repo/backend"
export PYTHONPATH="$work" PYTHONUNBUFFERED=1 PGCONNECT_TIMEOUT=5
common=(--state "$state" --base 2026-11 --until 2026-11-30 --timeout 60
        --disk-mib 1536 --scratch-mib 768 --min-free-mib 256)
unit="inflation-archive-$(date -u +%Y%m%dT%H%M%S)-$$"

run_archive() {
  local label="$1"
  shift
  systemd-run --user --wait --pipe --unit="$unit-$label" \
    -p WorkingDirectory="$repo/backend" -p MemoryAccounting=yes -p CPUAccounting=yes \
    -p MemoryMax=300M -p MemorySwapMax=0 -p CPUQuota=50% -p RuntimeMaxSec=3h -p Nice=10 \
    --setenv=PYTHONPATH="$work" --setenv=PYTHONUNBUFFERED=1 --setenv=PGCONNECT_TIMEOUT=5 \
    --setenv=OMP_NUM_THREADS=1 --setenv=OPENBLAS_NUM_THREADS=1 "$py" "$@"
}

run_archive bootstrap -m backend.app.services.observation_archive update "${common[@]}" \
  --mode bootstrap --engine-version "$old/versions/$active"
"$py" -m backend.app.services.observation_archive validate --state "$state"
run_archive full -m backend.app.services.observation_archive update "${common[@]}" --mode full
run_archive recent -m backend.app.services.observation_archive update "${common[@]}" --mode recent --recent-days 7
"$py" -m backend.app.services.observation_archive changes --state "$state"

# Reconcile fully before calculation or pass an explicit retained full version ID.
run_archive reconcile -m backend.app.services.observation_archive update "${common[@]}" --mode full
run_archive calculate -m backend.app.services.incremental_index "${common[@]}" --archive-version current
```

Before Linux acceptance, compare actual price/metadata transport counters, query profiles using date plans, time, SQLite or staging disk pressure, and peak cgroup memory. To verify full-versus-recent equivalence use the same controlled database inputs and ensure changes are confined to the refreshed window. Validate separate roots with the original source data and compare product, item, category and preliminary results at `1e-12` tolerance. Use test publication paths only. No service/timer installation is required.

If bootstrap fails, keep the source version unchanged. Investigate the mismatching manifest or use a new isolated root with full extraction. If update fails, repeat identical parameters to retain a sealed capture or inspect its error. If a verified rollback is necessary, run `python -m backend.app.services.observation_archive rollback --state <isolated-root> --version <retained-id>`. Engine and publication pointers do not change on archive rollback. Use `gc --state <isolated-root> --keep 2` for bounded retention. Do not manually change shared Parquet files.

## Synthetic benchmark and tests

Windows, two simulated sources, 61 days, 100.040 observations. Queries and transferred rows below represent the fixture adapter, not PostgreSQL/FDW packets or database work. The benchmark exercises real Parquet and archive I/O. All no-change runs reused 122 partitions and rewrote zero.

| Run | Rows | Simulated reads | Fetch (s) | Total (s) | CPU (s) | Peak process MiB | Temp peak bytes | Persistent bytes | Manifest (s) | Validation (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Initial full | 100040 | 122 | 3.14 | 5.94 | 4.92 | 132.27 | 938811 | 877432 | 1.77 | 0.93 |
| No change full | 100040 | 122 | 2.51 | 4.87 | 4.64 | 132.80 | 1731844 | 959374 | 1.38 | 0.88 |
| Recent 3 days | 4920 | 6 | 0.50 | 1.77 | 1.67 | 133.09 | 918842 | 959407 | 0.28 | 0.89 |
| Recent 7 days | 11480 | 14 | 0.69 | 2.07 | 1.89 | 133.11 | 980282 | 956761 | 0.41 | 0.86 |
| Recent 14 days | 22960 | 28 | 0.88 | 2.32 | 2.22 | 133.11 | 1073468 | 957311 | 0.49 | 0.82 |
| Recent 30 days | 49200 | 60 | 1.40 | 2.94 | 2.77 | 133.15 | 1294652 | 958461 | 0.67 | 0.74 |

Run on Windows with `python -m scripts.profile_observation_archive --products 820` or `--products 8200 --windows 7`. Run tests from the checkout with `python -m pytest -q backend/tests`. The controlled regression exercises duplicate observations, update/deletion, late arrivals, COICOP changes, whole-history audits, valid and rejected bootstrap, rollback-safe activation failures, retained partitions and publication equivalence. No exact cursor ties or duplicate deliveries can be exercised until a supported source feed exists. No production throughput guarantee follows from the synthetic runs.

At 1.000.400 synthetic observations, a no-change full refresh versus a 7-day refresh used 122 versus 14 simulated reads and transferred 1.000.400 versus 114.800 mock rows. Fetch time was 22.18 versus 1.46 seconds, total wall time 37.13 versus 4.98 seconds, CPU 35.02 versus 4.70 seconds and peak process memory 140.84 versus 141.70 MiB. Manifest generation took 13.16 versus 1.85 seconds and validation 1.63 versus 1.50 seconds. Sampled temporary footprint was 7.082.522 versus 3.962.705 bytes and persistent footprint 3.649.778 versus 3.649.980 bytes. Both reused all 122 partitions. The simulated adapter does not emulate full mode's PostgreSQL source-month checkpoint reuse.

`--products 820 --windows 7 --edits` simulated insertion, deletion and a metadata correction across three days, transferring 11.480 rows and rewriting three partitions in 2.38 seconds. A subsequent full audit discovered a historical correction and a late arrival outside that window, transferring 100.041 rows and rewriting two partitions in 7.33 seconds. These are local archive jobs with mocked database input.

At 2.000.800 synthetic observations (`--products 16400 --windows 7`), the initial full run took 37.67 seconds. The unchanged full versus 7-day refresh used 122 versus 14 simulated reads, transferred 2.000.800 versus 229.600 mock rows, and both reused 122 partitions. Fetch was 29.36 versus 2.26 seconds, total wall time 54.90 versus 8.00 seconds, CPU 51.94 versus 7.41 seconds, and peak process memory 146.42 versus 150.09 MiB. Sampled temporary footprint was 13.353.692 versus 7.236.983 bytes, and persistent footprint 6.550.454 versus 6.550.656 bytes. Manifest generation took 23.53 versus 3.32 seconds and validation 1.84 versus 2.14 seconds.

## Scope notes and Phase 4.2.3

Previous-month coverage in the November-base publication summarizes available item *levels*, and the engine emits item levels starting at its reference month. An October level of zero coverage does not mean no October observations, as the independently validated October–November product links show. The engine also uses a post-month completeness grace period, so November 30 can still be provisional. Category 12 and any ineligible observations retain the existing thresholds. A null source audit remains unknown completeness at provider level.

Phase 4.2.3 can use changed source/date/division partitions as lower bounds on invalidation. A changed source's cadence can alter thresholds for other dates. Product identity and quantity splitting can affect a whole series. Reassignment affects old and new items, and item links or bridges can affect subsequent period levels. This phase retains existing division-level recomputation and validates whole archive provenance before calculation.
