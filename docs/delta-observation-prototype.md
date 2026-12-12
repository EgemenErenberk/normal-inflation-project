# Phase 4.9 ordered observation delta prototype

This experiment runs outside the archive and calculation pipeline. It takes one daily partition as an ordered list of immutable base Parquet files and one ordered authoritative stream. It never writes to the input paths, changes archive manifests or queries PostgreSQL. A delta is valid only for the exact base passed to the reader. This prototype does not provide a persistent archive descriptor or activation protocol.

The writer represents unchanged spans with a keep command, removed spans with a skip command, and additions with ordered rows in a small Parquet file. The reader replays those commands against the immutable base in one layer. The alignment window defaults to 32 rows per input and its size is also bounded by a byte threshold. The full and insert writers buffer at most about 1 MiB of row data each plus Arrow and writer overhead. Parquet is read in bounded batches. One extraordinarily wide row or input layout can still demand more decoder memory before the application checks it, so the isolated Linux process has a hard cgroup limit. The prototype accepts the observation schema's primitive date, numeric, Boolean and string types and rejects unsupported encodings or nonfinite values. No types are silently cast. Physical column ordering can differ.

When the edit estimate exceeds 128 KiB, the prototype reconstructs the already consumed output prefix from the base prefix and tentative edits, then continues on the same authoritative iterator. This may reread the relevant **base prefix**. The authoritative stream is consumed once by the writer and there is no full base rescan. The benchmark separately opens the input again to verify output equality after timing. Full fallback and new days use Zstandard level 6. The edit estimate can reject a delta that might compress well, and it is not an exact cost comparison with a hypothetical full output. The experiment leaves room for a limited edit file to coexist with the fallback write. Disk accounting checks actual blocks at write boundaries and preflights estimated batch allocation. Filesystem changes made by other processes and encoder/footer overhead can affect sampled peaks.

## Local benchmark

One Windows run, 160,000 base observations, three deletions and two additions. The benchmark groups the same stream into equal-sized writes for the two full variants, using the same Zstandard codec with default or explicit level 6. It isolates codec and representation effects and does not reproduce every production staging fragment. Windows reported apparent bytes. The byte count for the delta is additional output storage and excludes the 682,800-byte existing base. Sampled temporary bytes include the output being written. Timings and process peak RSS exclude the independent read-back phase.

| Representation | Output bytes | Peak temporary bytes | Peak RSS | CPU | Wall | Commands |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Full, default Zstandard | 683,063 | 683,063 | 89.36 MiB | 2.44 s | 2.61 s | 0 |
| Full, Zstandard 6 | 677,001 | 677,001 | 88.92 MiB | 2.22 s | 2.30 s | 0 |
| Ordered delta | 2,460 | 2,460 | 85.79 MiB | 3.50 s | 3.66 s | 9 |

All three decoded to the same 159,999 ordered observations. These results describe one synthetic day. They do not predict the representation of the six live November days or the storage required by the entire archive.

## Measure the six real days on 119

Place the two prototype scripts in the `scripts/` directory of an isolated checkout and use its existing Python environment. Use the actual six previously measured day numbers in `days`. Keep the failed replay idle while measuring, because an archive retry can remove its unsealed captures. The CLI uses completed captures only. Include all canonical divisions present on either side, including a new division or an emptied one. Each invocation works in its own temporary directory outside the archive and removes its outputs on normal completion. Use a disk-backed scratch directory with enough headroom. An abruptly killed unit may leave its own `delta-bench-*` scratch directory behind.

```bash
repo="$HOME/inflation-engine-phase49"
py="$repo/venv/bin/python"
state="$HOME/inflation-runtime/production-state"
scratch="$HOME/inflation-runtime"
read -r -a days -p 'Six measured YYYY-MM-DD dates, separated by spaces: '
[[ ${#days[@]} == 6 ]] || exit 1
for day in "${days[@]}"; do
  [[ "$day" =~ ^2026-11-(0[1-9]|[12][0-9]|30)$ ]] || exit 1
done
test -x "$py" && test -d "$scratch" && test -r "$state/archive/current.json" || exit 1
test -d "$state/archive/.work" && test ! -e "$state/archive/.work/fresh.json" || exit 1
findmnt -T "$scratch"
df -h "$scratch" "$state"
active=$("$py" -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' \
         "$state/archive/current.json") || exit 1
[[ "$active" =~ ^[0-9a-f]{32}$ ]] || exit 1
base="$state/archive/versions/$active/inputs/source-09"
shopt -s nullglob
captures=("$state"/archive/.work/replay-*/captures/09-2026-11/partition.json)
[[ ${#captures[@]} == 1 ]] || { echo 'Expected one completed November source-09 capture'; exit 1; }
fresh="${captures[0]%/partition.json}/source-09"
[[ -d "$base" && -d "$fresh" ]] || exit 1

for day in "${days[@]}"; do
  mapfile -t divisions < <(
    for dir in "$base"/*/"$day" "$fresh"/*/"$day"; do
      [[ -d "$dir" ]] && basename "$(dirname "$dir")"
    done | sort -u
  )
  [[ ${#divisions[@]} -gt 0 ]] || { echo "No partition for $day"; exit 1; }
  for division in "${divisions[@]}"; do
    args=()
    [[ ! -d "$base/$division/$day" ]] || args+=(--base-dir "$base/$division/$day")
    [[ ! -d "$fresh/$division/$day" ]] || args+=(--fresh-dir "$fresh/$division/$day")
    for mode in full level6 delta; do
      echo "$day division=$division mode=$mode"
      systemd-run --user --wait --pipe --unit="delta49-$(date +%s%N)" \
        -p WorkingDirectory="$repo" -p MemoryAccounting=yes -p CPUAccounting=yes \
        -p MemoryMax=300M -p MemorySwapMax=0 -p CPUQuota=50% -p RuntimeMaxSec=20min \
        --setenv=PYTHONDONTWRITEBYTECODE=1 --setenv=PYTHONUNBUFFERED=1 \
        --setenv=OMP_NUM_THREADS=1 --setenv=OPENBLAS_NUM_THREADS=1 \
        "$py" -m scripts.profile_delta_observation_storage "${args[@]}" \
          --mode "$mode" --temp-parent "$scratch" --disk-mib 128 --min-free-mib 256 || exit 1
    done
  done
done
```

Record each result and the unit's memory and CPU metrics. On Linux the script reports allocated blocks for base, output and sampled temporary storage. A `delta` request may report `full` and `fallback: true`. Those samples count at their full output size. Check `ordered_equal` in every result before comparing storage. The benchmark has no access to the production publication path.
