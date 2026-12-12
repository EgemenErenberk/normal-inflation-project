# Phase 4.8 streaming archive replay

## Failure and design

The supplied Phase 4.7 incident reached 1,610,776,576 managed bytes against a budget of 1,610,612,736. The managed ceiling stopped extraction for source 09 in November after 22 of 33 source-month checkpoints. The filesystem still had 679,702,528 free bytes, above its 268,435,456-byte reserve. The active pointer stayed on the existing generation. Approximately 787 MiB of committed archive and 431 MiB of unsealed replay remained. The reported cgroup peak was about 300.9 MiB. These figures are incident evidence.

Price extraction already divides the date range into nonoverlapping queries. Foreign sources use ranges of up to seven days and public sources use a source-month query. Results within a query have no guaranteed day ordering. After the query finishes, the archive compares completed daily partitions with the committed generation. Daily keys are raw source, observation day and canonical division. The incremental engine's monthly extraction keys substitute the month for the day. The archive never passes daily fingerprints to the monthly reuse API.

Comparison retains logical row order and multiplicity, including duplicate rows. File and logical fingerprints of matching committed partitions are verified before fresh Parquet is replaced by hardlinks. A difference in logical row order conservatively leaves the fresh files in place. Changed and new days remain staged, and a successful authoritative query with no rows for a former partition removes it at assembly. Each existing source-month still computes its normal monthly fingerprint. Hardlinked days bypass compaction. A known Phase 4.7 byte-level input contract can supply the previous archive and an otherwise identical sealed plan. Other input contract mismatches retain their existing checks.

## Resume and resources

The whole replay still requires matching pre/post ingestion metadata, fresh ingestion state checks, an active recovery approval when needed, and candidate integrity checks before pointer activation. An already sealed matching replay resumes without another price query after fresh metadata verification. The seal includes its Parquet inventory, scope and metadata checksum. The plan also binds endpoint, input contract, previous version, calendar, source scope and recovery evidence. An expired pending approval still blocks activation. The existing preview-only, exact-mode and production publication rules apply.

After an unsealed interruption, PostgreSQL/FDW cannot establish that the earlier price queries belonged to the new run's snapshot. The updater starts a fresh metadata bracket and discards stale unsealed replay captures before requerying prices. A `partition.json` alone cannot authorize query-free resume. No product, price, or ingestion record is written to PostgreSQL.

The managed budget includes committed files retained for rollback, the compact metadata capture, changed/new partitions, the current query range and its scratch database, plus archive bookkeeping. Phase 4.8 reduces temporary duplicate Parquet; it still needs room for those unavoidable files. A large public source-month or high revision rate can still exhaust the budget. Any such failure preserves the previous pointer. Disk accounting deduplicates inodes, reports allocated blocks on Linux and uses apparent file sizes on Windows if block counts are unavailable. Temporary accounting excludes inodes already present in committed versions. The CLI also samples filesystem free space independently. These are sampled peaks, and unrelated writes on the same mount can affect free space.

## Existing 431 MiB of Phase 4.7 work

During local review leave the original directory untouched. On a later authorized isolated retry, confirm the updater is stopped, the copied state has a valid committed active version, and its old `archive/.work/fresh.json` is absent. If logs or replay files must be retained, copy the desired evidence to a separate filesystem with enough space. Renaming the directory on the same mount does not recover disk space.

Phase 4.8 replaces the incompatible **unsealed** Phase 4.7 work plan under the archive lock. An already sealed replay needs separate review and can resume with the identical plan and approval if compatible. Keep `archive/current.json`, `archive/versions`, and the calculation engine's `.pending` intact. Never copy individual Phase 4.7 source-month captures into a new replay as trusted input.

## Isolated Linux validation after review

Provision a reviewed checkout and an independently copied pre-failure archive with all 13 sources. Configure that checkout's `backend/.env` for the approved read-only database endpoint and role recorded in the baseline. Prepare authorized evidence using [the recovery runbook](safe-ingestion-recovery.md). Use separate diagnostic and reference storage if retaining the old replay or running independent full reconciliation would exceed headroom on the validation mount.

```bash
work="$HOME/inflation-engine-phase48"
py="$work/venv/bin/python"
state="$HOME/inflation-runtime/phase48-isolated/state"
evidence="$HOME/inflation-runtime/phase48-isolated/recovery-approved.json"
prefix="phase48-$(date -u +%Y%m%dT%H%M%S)-$$"
test "$(git -C "$work" branch --show-current)" = feature/streaming-replay-optimization || exit 1
test -f "$state/archive/current.json" && test -s "$evidence" || exit 1
df -B1 "$state"
du -B1 -s "$state"

limited() {
  local label="$1"
  shift
  systemd-run --user --wait --pipe --unit="$prefix-$label" \
    -p WorkingDirectory="$work/backend" -p MemoryAccounting=yes -p CPUAccounting=yes \
    -p MemoryMax=300M -p MemorySwapMax=0 -p CPUQuota=50% -p RuntimeMaxSec=3h \
    --setenv=PYTHONPATH="$work" --setenv=PYTHONUNBUFFERED=1 --setenv=PGCONNECT_TIMEOUT=5 \
    --setenv=OMP_NUM_THREADS=1 --setenv=OPENBLAS_NUM_THREADS=1 "$py" "$@"
}

archive=backend.app.services.observation_archive
sources=(01 02 03 04 05 06 07 08 09 10 11 12 13)
limits=(--disk-mib 1536 --scratch-mib 768 --min-free-mib 256)
opts=(--state "$state" --base 2026-11 --until 2026-12-11 --sources "${sources[@]}" \
      --timeout 60 --batch-rows 8192 "${limits[@]}")
limited before -m "$archive" validate --state "$state" || exit 1
limited replay -m "$archive" update "${opts[@]}" --mode change-aware --recovery-evidence "$evidence" || exit 1
limited after -m "$archive" validate --state "$state" || exit 1
limited audit -m "$archive" changes --state "$state" || exit 1
limited preview -m backend.app.services.incremental_index --state "$state" --base 2026-11 \
  --until 2026-12-11 "${limits[@]}" --batch-rows 8192 --partition-rows 16000 \
  --archive-version current --allow-change-aware-preview
df -B1 "$state"
du -B1 -s "$state"
```

Verify recovery scopes and manifest evidence, and check the memory and swap figures reported by systemd. Compare CLI sampled disk, filesystem metrics and transport counts. When the source stays stable and storage is sufficient, run the same archive command on a separate isolated root with `--mode full` and no recovery evidence. Compare fingerprints and preview outputs. For an interruption rehearsal stop only the isolated unit. A retry of an unsealed run queries prices again. To test rollback use `observation_archive rollback --state "$state" --version "$previous_version"` with the version captured by the earlier validation.

## Reproducible benchmark

Use the same Phase 4.8 script from outside each target checkout. The actual target engine, Parquet and archive run locally. Database queries are simulated with two foreign source groups, reverse day order in each query, duplicates, one revision, one removed day and new December observations. The ninth price query is interrupted before returning observations. Both implementations start from a separate baseline and independently reconcile against a full reference.

```bash
script=/absolute/path/to/phase48/scripts/profile_streaming_replay.py
(cd /absolute/path/to/phase47 && PYTHONPATH="$PWD" python "$script" --rows-per-day 512 > phase47.json)
(cd /absolute/path/to/phase48 && PYTHONPATH="$PWD" python "$script" --rows-per-day 512 > phase48.json)
```

Local Windows run against `1fb0271` and Phase 4.8, with 513 rows per source-day including one duplicate. Storage figures are sampled, inode-deduplicated apparent bytes. Both runs used the same benchmark instrumentation. Wall times are single local observations with other verification work running.

| Metric | Phase 4.7 | Phase 4.8 |
| --- | ---: | ---: |
| Peak managed bytes during retry | 2,620,451 | 1,627,600 |
| Peak temporary unique bytes during retry | 1,477,815 | 484,964 |
| Peak temporary unique bytes before interruption | 318,666 | 134,947 |
| Committed archive bytes after retry, including rollback version | 1,472,738 | 1,476,834 |
| Minimum filesystem free bytes sampled during retry | 5,801,967,616 | 5,779,484,672 |
| Hardlinked replay files present at interruption | 0 | 51 |
| Retry price queries / transferred observations | 24 / 73,359 | 24 / 73,359 |
| Interruption price queries / transferred observations | 9 / 26,676 | 9 / 26,676 |
| Reused / rewritten / deleted daily partitions on activation | 120 / 23 / 1 | 120 / 23 / 1 |
| Retry wall / CPU seconds | 16.00 / 14.27 | 30.26 / 29.11 |
| Interrupted attempt wall / CPU seconds | 3.41 / 3.23 | 9.10 / 8.63 |
| Retry process peak RSS, MiB | 136.07 | 135.80 |

The early reuse saved about 38% of peak managed storage and 67% of temporary unique storage on retry. The retained archive sizes differed by 4 KiB and transferred input counts were equal. Both matched the independent full archive fingerprints. Earlier hashing and more frequent budget measurements add local overhead. The change needs isolated Linux measurement of allocated blocks, query time, cgroup memory and CPU under the specified resource limits.
