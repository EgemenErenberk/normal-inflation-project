# Phase 5.2 monthly preview rollover

The final review adds independent next-month preview publication and an optional approved headline policy. See [the preliminary headline index review](preliminary-headline-index-review.md) for the distinct provisional and closed levels and weights policy.

## Calendar and observation window

The current archive and calculation engine bind each state root to its reference month. The bounded engine opens the month before that reference and computes through the cutoff. It carries observations forward for up to seven days under the existing product rules, and its monthly-source classification depends on observed days in the months supplied. The preliminary comparison validates matched product links, including the direct link into the reference month. The workflow retains those rules and does not infer that a rolling run reproduces a result from a larger history.

For an open month the next root uses the previous calendar month plus the current month to the chosen cutoff. Closing a month uses the existing reference and waits seven calendar days after month end. In steady operation this is the previous month, the closing month, and seven days of the following month. For the initial November-reference December closure it is October through December plus January 1–7. January 7, 2027 is the first calendar-valid December closing cutoff under these settings. Calendar readiness does not guarantee observations, acceptable coverage or a successful engine result.

## Manual workflow

1. Plan using the last accepted dashboard. Keep the old archive and engine versions available. If a dashboard already has a history file, provide it as `--active-history`.
2. Prepare a committed closing engine/archive pair for the specified closing cutoff and a committed next pair in a separate state root. Use the existing resource-bounded engine and appropriate recovery evidence. The rollover command itself makes no price queries, writes no source state, and performs no engine calculation or cleanup. It checks immutable archived overlap through partition fingerprints. Separate archive roots still require the existing preparation and extraction process. There is no cross-reference archive seeding or zero-query rollover in this implementation.
3. Export the closing result with `--closing-month YYYY-MM`, using the closing year's weights, to a separate JSON filename. Export the next pair to a different filename. Supply `--weight-year YEAR --weights-path PATH` for a new weight year. A missing or mislabeled weight file is a hard stop. Rollover compares artifacts to their committed engine/archive provenance before accepting them.
4. Run the plan with both pairs to inspect retention and drift. The command checks old-to-closing historical days and closing-to-next overlap. Compact ingestion catalog changes dated before the retained start are listed by month. Undated source/ingestion changes and product metadata changes are flagged as uncertain. If an archive has no comparable compact metadata, the report explicitly flags that limitation. Direct price edits with no metadata signal cannot be detected outside retained observations.
5. If drift is present, review it separately before activation. The review JSON must contain `active_archive`, `closing_archive`, `next_archive`, the printed `drift_sha256`, `reviewer` and a written `disposition`. An approval records the unresolved effects and dispositions for operator follow-up. It does not silently revise prior months or authorize backfill.
6. Activate the pair. This requires a usable completed close and a usable adjacent new comparison. The existing history importer enforces the revision and reviewed-index rules. The new dashboard and full history become visible through one atomic pointer. The old standalone dashboard and existing history remain untouched. Repeating an already active request reuses the same generation.

```bash
rt="$HOME/inflation-runtime"
py=./venv/bin/python
roll="$rt/preview-rollover"
active="$rt/preliminary-dashboard/dashboard.json"
old_state="$rt/phase47-isolated/production-state"
closing_state="$rt/closing-candidate/state"
next_state="$rt/january-candidate/state"
closing="$rt/closing-candidate/december.json"
next="$rt/january-candidate/january.json"

"$py" -m backend.app.services.preliminary_rollover plan --root "$roll" \
  --active-export "$active" --as-of 2027-01-11

# After preparing both committed candidates, set the actual engine IDs and
# the verified 2027 CSV. Do not use an old table as a placeholder.
test -n "$closing_engine" && test -n "$next_engine" && test -r "$weights_2027" || exit 1
"$py" -m backend.app.services.preliminary_export \
  --state "$closing_state" --engine-version "$closing_engine" \
  --output "$closing" --closing-month 2026-12 --scratch-mib 384 --min-free-mib 256 || exit 1
"$py" -m backend.app.services.preliminary_export \
  --state "$next_state" --engine-version "$next_engine" --output "$next" \
  --weight-year 2027 --weights-path "$weights_2027" --scratch-mib 384 --min-free-mib 256 || exit 1

opts=(--root "$roll" --active-export "$active" --active-state "$old_state" \
      --closing-state "$closing_state" --closing-export "$closing" \
      --next-state "$next_state" --next-export "$next" --as-of 2027-01-11)
"$py" -m backend.app.services.preliminary_rollover plan "${opts[@]}"
# Add --active-history PATH when bootstrapping from an existing history,
# --drift-review PATH if the report requires it, and the relevant
# --closing-index-review/--next-index-review PATH if an export has index levels.
"$py" -m backend.app.services.preliminary_rollover activate "${opts[@]}"
```

Configure `PRELIMINARY_ROLLOVER_ROOT` only for a reviewed, activated root. With this variable absent, the existing preview paths continue to work. The preview API reads the bundle pointed to by `current.json`. Official publication keeps its existing paths and eligibility criteria. To roll back a later activation, run `preliminary_rollover rollback --root PATH --version ID` using the retained bundle ID. Rollback verifies both JSON checksums before changing the pointer. Before the first activated bundle, return to the separate legacy paths.

## Weight transitions and index links

The exporter reads one weight CSV snapshot and records the SHA-256 of exactly those bytes. It checks that every weight belongs to the selected year and that the calculation reference is in that year. Default weights remain the repository's 2026 table. A December close may use January observation days for the waiting window while exporting only December under 2026 weights. For a January export, December observations supply the preceding product comparator. January's aggregation uses an explicitly supplied, correctly identified January weight-year table. The repository does not provide proven 2027 weights or a cross-year link. The current chain workflow rejects a weight hash transition. Supporting one requires separately reviewed boundary and rebasing evidence, which is outside this phase.

The existing item index chains eligible item links from its reference and can distinguish nonadjacent bridges. The category index helper also attaches a level to eligible consecutive completed windows. The preliminary headline requires its own comparability evidence across rolling roots. The headline uses weighted common-basket RMS relatives. Categories use weighted Jevons item relatives. A reviewer must independently establish the index target population, item and product-link continuity, missing-item treatment, compatible weights and methods, and any relevant source or calculation-window changes for each approved link.

The reviewed chain draft CLI accepts one `--link-review PATH` per series and combines them into a single candidate. Each review JSON contains `export_sha256` for the exact source, `reviewer`, `coverage_basis`, `series`, `base_period` and a `links` map keyed by period. Each non-anchor entry has a positive `relative` and an `evidence` reference. The tool checks supplied relatives against the appropriate closed monthly result and validates the prior chain. It uses 100 at the approved anchor and computes `I(t) = I(t-1) × relative`. For extension, `--history PATH` supplies the already accepted predecessor. The index base can stay fixed when the calculation reference advances.

The draft does not activate or approve its own output. The Phase 5.1 index review must attest the *draft's* exact bytes and list the approved series/base under `chain_bases`, in addition to its other fields. Each link pins the predecessor level and calculation provenance. Period queries validate links back to the anchor. Revising an earlier monthly record invalidates unreconciled downstream links even if the requested chart begins later. Legacy reviewed fixed-base levels remain supported by the Phase 5.1 ratio rules. Incomplete months never extend a chain. No real validated levels were produced by the work in this phase because the necessary compatible link evidence and closed months were not supplied.

## Disk, retention and future automation

The dry run reports existing per-root allocated unique bytes, filesystem free bytes and retained-version candidates. On Linux accounting uses allocated blocks and deduplicates hardlinks. The report protects current and newest versions, engine/archive references, pending checkpoint references, the latest full-reconciliation fallback, and IDs referenced by accepted history. Unreferenced candidates need confirmation of external readers and rollback dependencies before any separate cleanup. The workflow deletes no committed archive or engine version.

Activation copies only compact JSON. A local synthetic December-to-January activation with three retained history months measured 46,847 apparent bytes for the staged bundle before recording its final byte count. It caps the bundle at 32 MiB by default and checks for the 256 MiB free floor plus twice the configured bundle budget before staging. This is modeled reservation, not a benchmark or a guarantee that separate archive preparation will fit. The existing archive/extraction and export scratch limits still govern candidate preparation. Preparing two input windows may require simultaneous retained Parquet, metadata and engine artifacts. The live 119 footprint is unmeasured for this workflow. Use the dry-run report on the actual mount before preparing additional states.

Phase 5.3 requires an authorized candidate-preparation procedure and measured disk headroom, vetted weight files per year, a closing/ingestion-readiness policy, and a process for reviewing out-of-window drift and chain compatibility. The job must retain the previous bundle through verification, serialize writers, resume from known checkpoint identities and record telemetry and failures. It must stop on missing weights, unreviewed drift or lost provenance. Scheduling, external notifications and archive cleanup remain separate decisions.
