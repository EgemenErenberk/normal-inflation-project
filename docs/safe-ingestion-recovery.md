# Safe ingestion failure recovery

## Incident and root cause

The December 2026 update stopped with `New or modified unsuccessful ingestion evidence in s88`. The loader commits each source independently. Run 28 failed at Git blob prefetch for source 52 of 70 after earlier sources had committed, although its counters recorded zero writes. The Git object and commit-graph inconsistency was corrected and commit-graph verification passed. The unsuccessful record remains in the catalog, so an unchanged archive baseline will continue to detect it on every retry.

- Run 28 started 2026-12-11 23:30 UTC. The commit was `6aa716196c7b57b7bafafc7078a6f00c91d023d6`.
- Run 29 started 2026-12-12 06:30 UTC. The commit was `23c4e74070917edc1b04dcf65629b07fac06bc11`. It succeeded after processing the remaining changed sources. It updated 16 sources and 127 changed files, wrote 61,330 daily prices, and reported 2026-12-05 as its earliest replay date. Period averages were refreshed and application logs reported catalog completion.
- Read-only reconciliation found 4,325 expected Git files and 4,374 database file records, with zero missing current files, zero current metadata mismatches, 49 extra historical files, and zero invalid filenames.

File reconciliation and application logs support an operator review. They do not independently establish raw-price consistency. With approval and a matching baseline, the archive rebuilds raw categories `07` and `08` from 2026-10-01 through the configured December cutoff. It applies ordinary incremental rules to the other schemas.

## Evidence contract

`observation_archive update --mode change-aware --recovery-evidence FILE` accepts an explicit version-1 JSON document. A version-2 compatible metadata baseline from the same endpoint and input configuration is required for new authorizations. The recognized Phase 4.6 catalog format remains compatible. Every newly observed failed run must match its own entry and every supplied new failed ID must be absent from the prior catalog. Reused IDs, changed rows already in the baseline, or unmatched failures block the update. One approval can name multiple failed runs covered by the same recovery run.

The following template is deliberately incomplete. Read exact values from the read-only catalog and obtain operator approval before use. The timestamps in the incident report are minute-level summaries. Use the exact stored values including fractional seconds and UTC offset. Use JSON `null` for a database NULL `data_date` and `YYYY-MM-DD` for a real date.

```json
{
  "format": 1,
  "recoveries": [
    {
      "schema": "s88",
      "raw_categories": ["07", "08"],
      "failed": [
        {
          "id": "28",
          "started_at": "<exact timestamptz for 28>",
          "finished_at": "<exact timestamptz for 28>",
          "data_date": "<exact date or replace with JSON null>",
          "git_commit": "6aa716196c7b57b7bafafc7078a6f00c91d023d6"
        }
      ],
      "recovery": {
        "id": "29",
        "started_at": "<exact timestamptz for 29>",
        "finished_at": "<exact timestamptz for 29>",
        "data_date": "<exact date or replace with JSON null>",
        "git_commit": "23c4e74070917edc1b04dcf65629b07fac06bc11"
      },
      "approval": {
        "operator": "<accountable operator identity>",
        "decision": "approve_full_schema_replay",
        "approved_at": "<operator approval timestamp with UTC offset>",
        "expires_at": "<operator expiry timestamp with UTC offset>"
      },
      "reconciliation": {
        "coverage_verified": true,
        "catalog_completed": true,
        "evidence": [
          "<incident or checks record with catalog completion logs and reconciliation results>"
        ],
        "known_exceptions": [
          "49 obsolete ingestion file records. Confirmed Minibus duplicate dates are outside the current window.",
          "File reconciliation did not establish complete raw-price consistency."
        ]
      }
    }
  ]
}
```

Read-only catalog lookup using the reviewed connection profile in `PGSERVICE`:

```bash
psql -X -v ON_ERROR_STOP=1 "service=$PGSERVICE" <<'SQL'
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TIME ZONE 'UTC';
SELECT id, started_at, finished_at, data_date, status, git_commit
FROM s88.ingestion_runs WHERE id IN (28, 29) ORDER BY id;
ROLLBACK;
SQL
```

Verify that the recovery followed all failed runs, positively account for the full affected scope, and link the underlying reconciliation and catalog logs. Set expiry to cover the approved extraction and validation window. The CLI trusts the identity and attestations supplied by whoever can provide this file. Keep the file under operator access controls, together with the incident review. The approval is not cryptographically signed. Approval details and exact captured run rows are recorded in the archive and changes manifests. Use reference IDs rather than credentials or sensitive log contents in the evidence.

Pending approvals must still be valid at activation. A committed approval can be omitted on later runs. The current preview catalog is still checked against its saved run rows on every change-aware update. Changes or deletions within the tracked fields block updating, and additional failed runs require separate evidence. The v2 catalog compares schema, run ID, start, finish, data date, status and Git commit. It does not capture diagnostic text or row counters. It does not infer from counters whether any prices were committed.

## Isolated December validation

Use a dedicated checkout of `feature/safe-ingestion-recovery`, a read-only PostgreSQL/FDW connection and an isolated state that already contains a copy of the eligible pre-failure archive generation with all 13 categories. Configure the isolated checkout's `backend/.env` with the same database host, port, database and role recorded by the baseline endpoint fingerprint. Point `state` only at an independently provisioned test directory. A new empty archive would not reproduce the comparison to the pre-failure baseline. Do not run these commands against an active archive. Check physical headroom before provisioning a copy.

```bash
work="$HOME/inflation-engine-phase47"
repo="$HOME/normal-inflation-project"
py="$repo/venv/bin/python"
state="$HOME/inflation-runtime/phase47-isolated/production-state"
evidence="$HOME/inflation-runtime/phase47-isolated/recovery-approved.json"
cutoff=2026-12-12  # Set to the last day actually covered by the intended replay.
run="phase47-$(date -u +%Y%m%dT%H%M%S)-$$"
test -f "$state/archive/current.json" && test -s "$evidence" || exit 1
cd "$work"
test "$(git branch --show-current)" = feature/safe-ingestion-recovery || exit 1
df -h "$state"

limited() {
  local step="$1"
  shift
  systemd-run --user --wait --pipe --unit="$run-$step" \
    -p WorkingDirectory="$work/backend" -p MemoryAccounting=yes -p CPUAccounting=yes \
    -p MemoryMax=300M -p MemorySwapMax=0 -p CPUQuota=50% -p RuntimeMaxSec=3h -p Nice=10 \
    --setenv=PYTHONPATH="$work" --setenv=PYTHONUNBUFFERED=1 --setenv=PGCONNECT_TIMEOUT=5 \
    --setenv=OMP_NUM_THREADS=1 --setenv=OPENBLAS_NUM_THREADS=1 "$py" "$@"
}

archive=backend.app.services.observation_archive
sources=(01 02 03 04 05 06 07 08 09 10 11 12 13)
limits=(--disk-mib 1536 --scratch-mib 768 --min-free-mib 256)
opts=(--state "$state" --base 2026-11 --until "$cutoff" --sources "${sources[@]}" \
      --timeout 60 --batch-rows 8192 "${limits[@]}" --keep 2)
limited baseline -m "$archive" validate --state "$state" > "$state/baseline-validation.log" || exit 1
limited recovery -m "$archive" update "${opts[@]}" --mode change-aware --recovery-evidence "$evidence" || exit 1
limited changes -m "$archive" changes --state "$state" || exit 1
limited validate -m "$archive" validate --state "$state" || exit 1
limited repeat -m "$archive" update "${opts[@]}" --mode change-aware || exit 1
limited preview -m backend.app.services.incremental_index --state "$state" --base 2026-11 \
  --until "$cutoff" --sources "${sources[@]}" --timeout 60 --batch-rows 8192 \
  --partition-rows 16000 "${limits[@]}" --archive-version current --allow-change-aware-preview
```

For an unchanged source catalog, the repeat should transfer zero observations. Verify both category start dates and the cutoff in `refreshed_scopes`, the recorded approval and run tuples, and `metadata_change_aware_preview`. Observe cgroup peak memory and swap in the unit output, CLI Python RSS and disk measurements, and filesystem headroom. For full reconciliation parity, run the same archive update in a separate isolated state using `--mode full` without evidence and compare the partition fingerprints at the same source state and cutoff. A mid-month cutoff only validates data available up to that day.

## Interruption, rollback and resource use

Unfinished ingestion, the latest unsuccessful run, an unsuccessful latest material run, unreadable sources, metadata drift, validation errors and resource-limit violations still block activation. The active pointer is changed atomically after candidate validation. Before the replay is sealed, failure cleanup under the archive lock removes only the temporary metadata SQLite paths. Raw replay work, existing versions and independent calculation checkpoints are retained. Abrupt termination can prevent immediate cleanup. An ordinary retry can replace disposable captures and a sealed replay is reverified against the current catalog before use.

Resume a sealed replay with the same arguments and evidence while its approval remains valid. If the evidence expires or the plan must change, stop the isolated updater, move its `archive/.work` aside after confirming no other operation holds the state lock, and obtain a fresh reviewed approval. Account for the quarantined files before starting another capture. To roll back an activation in the isolated state:

```bash
limited rollback -m "$archive" rollback --state "$state" --version "$previous_version"
```

Use the version recorded by baseline validation. Rolling back to before recovery restores that generation's failure checks. Retention policy and the existing checksum validations still apply.

Recovery uses the compact metadata format and the existing streaming verifier. The pre-capture and sealed verified metadata are hard links to one file. Recovery can require full-window price transfer and checkpoint disk space for the affected schema; it does not allocate a second full verification snapshot. The earlier format-2 synthetic benchmark measured 171.05 MiB per snapshot with 1,943,992 products. It was a metadata-only benchmark and cannot predict December price archive size. The resource-limited December recovery still requires separate validation.

The small Phase 4.7 Windows regression fixture replayed eight observations in 0.42 s, with 136.71 MiB peak process RSS and 137,693 sampled temporary bytes using apparent-byte accounting. These measurements include the local Python test process and exercise the archive paths. Production disk and cgroup usage require the isolated Linux run above.

## Upstream consistency and historical duplicates

The loader writes its success status before `catalog.py` runs. A successful row can therefore coexist with incomplete catalog work. The approval records operator-reviewed catalog completion as external evidence. The pre/post catalog checks can detect captured metadata changes. They cannot guarantee distributed FDW atomicity or detect untracked price edits, and exact incremental extraction stays disabled. The archive remains preview-only under the existing production publication guard.

The 49 obsolete-path records and the identical historical Minibus prices are described in [the upstream ingestion issue](upstream-ingestion-obsolete-transport-paths.md). The confirmed duplicate prices occurred from 2026-05-31 through 2026-06-05, outside the October–December replay. Historical work that covers those dates can be affected.
