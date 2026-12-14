#!/usr/bin/env bash
set -euo pipefail

runtime="${INFLATION_RUNTIME:-$HOME/inflation-runtime}"
work="${INFLATION_CODE_ROOT:-$HOME/normal-inflation-project}"
db_work="${INFLATION_DB_WORKDIR:-$HOME/normal-inflation-project/backend}"
python="${INFLATION_PYTHON:-$HOME/normal-inflation-project/venv/bin/python}"
base="${INFLATION_BASE:-2026-11}"
engine="$runtime/production-state"
publication="$runtime/publication"
mode="${INFLATION_PUBLICATION_MODE:-official}"
case "$mode" in
  official|research) ;;
  *) echo "Unsupported INFLATION_PUBLICATION_MODE: $mode" >&2; exit 2 ;;
esac
export PYTHONPATH="$work" PYTHONUNBUFFERED=1 PGCONNECT_TIMEOUT=5
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1

mkdir -p "$runtime"
exec 9>"$runtime/inflation-pipeline.lock"
flock -n 9
cutoff="${INFLATION_CUTOFF:-}"
if [[ -z "$cutoff" && -f "$engine/.pending/plan.json" ]]; then
  cutoff="$("$python" -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["window"]["until"])' \
    "$engine/.pending/plan.json")"
fi
cutoff="${cutoff:-$(date +%F)}"
# Keep the existing backend/.env resolution for the read-only tunnel.
cd "$db_work"
sources=()
if [[ -n "${INFLATION_SOURCES:-}" ]]; then
  read -r -a selected <<< "$INFLATION_SOURCES"
  sources=(--sources "${selected[@]}")
fi
preview=()
if [[ "${INFLATION_ALLOW_PARTIAL:-0}" == 1 ]]; then
  preview=(--allow-partial)
fi
"$python" -u -m backend.app.services.incremental_index --state "$engine" --base "$base" --until "$cutoff" \
  --timeout "${INFLATION_STATEMENT_TIMEOUT:-30}" --disk-mib "${INFLATION_ENGINE_DISK_MIB:-1280}" \
  --scratch-mib "${INFLATION_ENGINE_SCRATCH_MIB:-768}" --min-free-mib "${INFLATION_MIN_FREE_MIB:-256}" \
  --keep-versions "${INFLATION_ENGINE_KEEP_VERSIONS:-2}" "${sources[@]}"
if [[ "$mode" == research ]]; then
  : "${INFLATION_RESEARCH_ROOT:?Configure the research publication bundle root}"
  version="$("$python" -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["version"])' "$engine/current.json")"
  stage="$(mktemp -d "$runtime/.research-export.XXXXXXXX")"
  trap 'rm -f -- "$stage/candidate.json" "$stage/run.lock"; rmdir -- "$stage"' EXIT
  weights=()
  if [[ -n "${INFLATION_WEIGHT_YEAR:-}" || -n "${INFLATION_WEIGHTS_PATH:-}" ]]; then
    weights=(--weight-year "${INFLATION_WEIGHT_YEAR:?}" --weights-path "${INFLATION_WEIGHTS_PATH:?}")
  fi
  bootstrap=()
  if [[ ! -f "$INFLATION_RESEARCH_ROOT/current.json" ]]; then
    bootstrap=(--active-export "${INFLATION_ACTIVE_EXPORT:?}" --active-state "${INFLATION_ACTIVE_STATE:?}")
    if [[ -n "${INFLATION_ACTIVE_HISTORY:-}" ]]; then
      bootstrap+=(--active-history "$INFLATION_ACTIVE_HISTORY")
    fi
  fi
  "$python" -u -m backend.app.services.preliminary_export --state "$engine" --engine-version "$version" \
    --output "$stage/candidate.json" --comparison-month "${cutoff:0:7}" "${weights[@]}" \
    --scratch-mib "${INFLATION_PUBLICATION_SCRATCH_MIB:-384}" --min-free-mib "${INFLATION_MIN_FREE_MIB:-256}"
  "$python" -u -m backend.app.services.preliminary_rollover publish-preliminary --root "$INFLATION_RESEARCH_ROOT" \
    --next-state "$engine" --next-export "$stage/candidate.json" --as-of "$cutoff" "${bootstrap[@]}" \
    --min-free-mib "${INFLATION_MIN_FREE_MIB:-256}" --bundle-mib "${INFLATION_RESEARCH_BUNDLE_MIB:-32}"
  exit
fi
"$python" -u -m backend.app.services.publish_inflation --state "$engine" --out "$publication" \
  --disk-mib "${INFLATION_PUBLICATION_DISK_MIB:-768}" --scratch-mib "${INFLATION_PUBLICATION_SCRATCH_MIB:-384}" \
  --min-free-mib "${INFLATION_MIN_FREE_MIB:-256}" --keep "${INFLATION_PUBLICATION_KEEP:-3}" "${preview[@]}"
