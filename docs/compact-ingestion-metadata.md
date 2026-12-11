# Phase 4.5 compact ingestion metadata

## Audit and decisions

The supplied PostgreSQL/FDW run captured 1,943,992 products, 36,393 files and 108 runs across public, s119, s201 and s88. It took 139.78 s wall and 31.328 s CPU, with 167.2 MiB peak Python RSS and a 300.3 MiB cgroup peak. Its format-1 SQLite file was 560.34 MiB. The product table used 435.54 MiB and its per-product source index used 117.93 MiB. Keeping a retained generation and two full captures would require roughly 1,681 MiB in metadata alone, beyond the shared engine budget. These are operator-supplied measurements for the old live path.

Format 2 preserves the upstream projections, NULL prefix, read-only transactions, batch boundaries, source scope and ingestion run checks. SQLite stores schema and losslessly recoverable category/product IDs as integers. Noncanonical or oversized identifiers retain their original text. A bounded interning cache assigns reference IDs for source names, brands and exact packaging/classification tuples. A small unique source/category table replaces the per-product source index. Old and new membership lookups therefore retain their original conservative refresh scopes.

Product names and keys have a reversible compact body. Long common slug prefixes store the exact prefix length and original key suffix. A per-snapshot dictionary of at most 256 frequently occurring ASCII words from the first product batch encodes repeated name tokens. Other bodies use lossless zlib when smaller or the literal body. Each persisted dictionary decodes its own database. Equality compares exact scalar values and canonical decoded bodies, even when two snapshots use different dictionaries or dictionary ID sequences. Nothing uses a product hash as equality evidence.

## Streaming verification and lifecycle

Post-extraction verification opens a fresh read-only REPEATABLE READ PostgreSQL transaction. For each streamed record it checks the captured key and all fields directly against SQLite, then marks the local row ordinal. A one-bit-per-row bitmap detects duplicate delivery and missing rows, independent of delivery order. At the supplied cardinality this bitmap needs under 0.24 MiB. It does not materialize a post-extraction SQLite snapshot. Run status and unfinished-run checks execute in both visits, and the same FDW consistency limitations still apply.

Product lookups use groups of up to 200 keys per SQLite statement. Each group is left-joined to the captured products so a missing product has an explicit result, and each match is compared against the exact fields of its input record. This bounds lookup work without adding a table for all post-extraction rows.

One retained generation plus a new capture requires two complete metadata files, compared with three in format 1. With two older **different** retained databases and a fresh capture, three can still coexist. Unchanged archived metadata shares the prior inode. Sealed retry evidence, the staged capture and its candidate metadata share an inode. Resume first verifies the already sealed snapshot against a fresh stream. It then performs the standard post-check before activation. Failure before the atomic pointer change leaves the existing archive active. Failure after that change leaves the already validated generation active. Engine, candidate archive and metadata all remain inside the same physical disk budget, with one charge per inode. Publication eligibility remains blocked for change-aware previews and exact mode remains disabled.

Format-1 generations remain readable and rollback-capable. The new comparer refuses format 1. Start in a new isolated root, or use `--rebaseline-metadata` on an isolated copy of the old state to take a full authoritative price replay bracketed by format-2 metadata. This operation never converts older metadata or attaches current metadata to old price observations without a fresh replay. Keep the original production root untouched. A rollback to format 1 will require rebaselining again before continuing in format 2.

If verification disagrees with a sealed replay, retry after investigating the ingestion evidence. The failed check invalidates the replay seal and preserves the active generation. If the active metadata file itself is corrupt, use a validated retained archive or run a full reconciliation in a fresh isolated state.

## Isolated Linux validation

The first command measures only the metadata path under the existing resource limits. It requires a fresh isolated directory and writes no archive or publication pointer. Use the configured read-only tunnel and a checkout with the Phase 4.5 code.

```bash
repo="$HOME/normal-inflation-project"
work="$HOME/inflation-engine-test"
py="$repo/venv/bin/python"
runtime="$HOME/inflation-runtime"
run="phase45-$(date -u +%Y%m%dT%H%M%S)-$$"
probe="$runtime/$run-probe"
state="$runtime/$run-state"
mkdir -p "$runtime"

limited() {
  local label="$1"
  shift
  systemd-run --user --wait --pipe --unit="$run-$label" \
    -p WorkingDirectory="$repo/backend" -p MemoryAccounting=yes -p CPUAccounting=yes \
    -p MemoryMax=300M -p MemorySwapMax=0 -p CPUQuota=50% -p RuntimeMaxSec=3h -p Nice=10 \
    --setenv=PYTHONPATH="$work" --setenv=PYTHONUNBUFFERED=1 --setenv=PGCONNECT_TIMEOUT=5 \
    --setenv=OMP_NUM_THREADS=1 --setenv=OPENBLAS_NUM_THREADS=1 "$py" "$@"
}

limited metadata -m scripts.profile_compact_ingestion_metadata --mode compact --live-state "$probe" \
  --timeout 60 --disk-mib 1536 --scratch-mib 768 --min-free-mib 256
opts=(--state "$state" --base 2026-11 --until 2026-11-30 --timeout 60 \
      --disk-mib 1536 --scratch-mib 768 --min-free-mib 256 --keep 2)
limited baseline -m backend.app.services.observation_archive update "${opts[@]}" --mode change-aware
limited unchanged -m backend.app.services.observation_archive update "${opts[@]}" --mode change-aware
```

Record the systemd memory peak and swap, the CLI's Python peak and actual physical free space. For an interruption exercise, stop only an isolated test process after a replay seal and repeat with the same arguments. Verify that the previous active generation stays readable and that the replay resumes with zero price transfer when metadata still matches. Read [Phase 4.4](change-aware-extraction.md) for full-reconciliation equivalence and rollback commands. Do not install or restart production units. The format-1 live baseline is a historical measurement, not a simultaneous controlled comparison against the new path.

## Reproducible synthetic comparison

Run these separate commands from the checkout. Both use the same deterministic fixture, four schemas, counts matching the supplied live run, 2,800 recurring source identifiers, common retail labels, varying pack sizes and unique SKU-like names and keys. It includes equivalent slug forms and controlled NULL/empty values. Live product vocabulary and field length distributions are unknown. The benchmark exercises actual SQLite capture, comparison, verification and disk I/O locally, with simulated inputs. It uses dbstat where available and counts file B-tree pages otherwise.

```bash
python -m scripts.profile_compact_ingestion_metadata --mode legacy
python -m scripts.profile_compact_ingestion_metadata --mode compact
python -m pytest -q backend/tests
```

The 100,000-product smoke comparison used 2,000 files and 108 runs. The format-1 snapshot was 39,247,872 bytes and the compact snapshot 9,682,944 bytes. Metadata-only lifecycle size fell from 117,743,616 to 19,365,888 bytes. Both returned an empty refresh scope on unchanged metadata and the same full-history scope for category 06 after a controlled product classification edit.

### Full-cardinality synthetic run

Windows, 1,943,992 products, 36,393 files, 108 runs and four schemas. The measurements begin with one retained snapshot. They exclude price Parquet, PostgreSQL transfer and cgroup accounting.

| Metric | Format 1 | Format 2 |
| --- | ---: | ---: |
| Snapshot | 737.29 MiB | 171.05 MiB |
| Products | 573.86 MiB | 164.49 MiB |
| Product membership index/table | 157.41 MiB | 0.07 MiB |
| Format-2 dictionaries, codec, and dictionary index | — | 0.35 MiB |
| Files | 6.00 MiB | 6.13 MiB |
| Runs | 0.01 MiB | 0.01 MiB |
| Capture | 83.22 s | 68.41 s |
| Compare pre-capture with previous | 12.91 s | 15.14 s |
| Post-extraction verification | 118.91 s | 67.31 s |
| Metadata lifecycle wall time | 215.05 s | 150.86 s |
| Metadata lifecycle CPU | 201.16 s | 149.81 s |
| Peak Python RSS | 143.93 MiB | 138.88 MiB |
| Temporary metadata bytes in MiB | 1,474.58 | 171.05 |
| Total metadata lifecycle bytes in MiB | 2,211.87 | 342.10 |
| Complete snapshots in the measured lifecycle | 3 | 2 |

SQLite catalogue pages account for the rounding residual. Both runs returned no scope changes on unchanged data and a refresh from 2026-10-01 for category 06 after the controlled classification edit. The measured format-2 fixture is below 200 MiB. The source vocabulary and B-tree layout determine the actual reduction on the live catalogue. Wall times are local single runs, so CPU and disk behavior under the constrained Linux service still need measurement.
