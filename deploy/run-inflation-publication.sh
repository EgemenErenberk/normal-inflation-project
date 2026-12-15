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

if [[ "$mode" == research ]]; then
  cd "$db_work"
  exec "$python" -u -m backend.app.services.daily_research run "$runtime" "${INFLATION_ENGINE_STATE:-$engine}" "$base"
fi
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
"$python" -u -m backend.app.services.publish_inflation --state "$engine" --out "$publication" \
  --disk-mib "${INFLATION_PUBLICATION_DISK_MIB:-768}" --scratch-mib "${INFLATION_PUBLICATION_SCRATCH_MIB:-384}" \
  --min-free-mib "${INFLATION_MIN_FREE_MIB:-256}" --keep "${INFLATION_PUBLICATION_KEEP:-3}" "${preview[@]}"
