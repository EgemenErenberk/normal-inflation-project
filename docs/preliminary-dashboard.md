# Preliminary inflation dashboard

The dashboard reads one versioned JSON artifact and does not depend on price extraction or an engine run at request time. It uses validated common-basket RMS headline comparisons and the existing category comparison methodology. The category view leaves unavailable annual, cumulative and index values blank. The headline exposes previous-period standalone coverage as null. The category export suppresses a zero reported for the period before the reference month when standalone coverage has not been established. Common-basket coverage is still reported independently.

## Export on calculation server 119

Use the reviewed checkout and its Python environment. The source root must still contain the specified committed engine and its committed archive. The exporter checks archive inventory, source scope and input hardlinks, and uses the existing independent matching and total checks. It creates a bounded, automatically cleaned SQLite workspace next to the output and replaces the JSON only after validation. Run this command manually after review. No scheduler is required.

```bash
repo="$HOME/normal-inflation-project"
state="$HOME/inflation-runtime/phase47-isolated/production-state"
out="$HOME/inflation-runtime/preliminary-dashboard/dashboard.json"
py="$repo/venv/bin/python"
test -x "$py" && test -d "$state" || exit 1
systemd-run --user --wait --pipe --unit="preview-export-$(date +%s)" \
  -p WorkingDirectory="$repo" -p MemoryAccounting=yes -p CPUAccounting=yes \
  -p MemoryMax=300M -p MemorySwapMax=0 -p CPUQuota=50% \
  --setenv=PYTHONUNBUFFERED=1 --setenv=OMP_NUM_THREADS=1 --setenv=OPENBLAS_NUM_THREADS=1 \
  "$py" -m backend.app.services.preliminary_export \
  --state "$state" --engine-version 9c1416968202420a8f4b43211288d101 \
  --output "$out" --batch-rows 4096 --scratch-mib 384 --min-free-mib 256 || exit 1
jq '{archive_version, reference_period, observation_start, observation_cutoff, calculated_at,
     comparisons: [.comparisons[] | {previous,current,status,monthly_pct,common_coverage_pct,
                    common_items,excluded_items,tracked_product_series,observed_through}],
     categories: (.categories | keys | length)}' "$out"
```

Verify archive `120e718bdb684d15ab57e282f0769ca3`, cutoff 2026-12-11 and 13 categories. Match the unrounded monthly results against the approved server diagnostics. November should be `provisional` and December `partial_window`. Record cgroup memory and disk headroom during the first export. The recorded local tests do not measure the real 119 export footprint.

## Deploy to the existing web host after approval

Transfer only the generated JSON using the approved artifact transfer process if the API host is separate from 119. Use a staging pathname on the web host and ensure the backend service account can read the destination. Keep the existing database, official publication and proxy settings for the other pages. The repository's Nginx configuration already proxies `/api/` with the full request path.

```bash
artifact="$HOME/staged-preview-dashboard.json"
repo="$HOME/normal-inflation-project"
jq -e '.format == 1 and (.comparisons | length >= 2) and (.categories | length == 13)' "$artifact" || exit 1
sudo install -d -m 0755 /srv/inflation-data/preview
sudo install -m 0644 "$artifact" /srv/inflation-data/preview/dashboard.json.next
sudo mv /srv/inflation-data/preview/dashboard.json.next /srv/inflation-data/preview/dashboard.json

# Merge this setting into the API service environment. Preserve existing values.
sudo systemctl edit inflation-backend
# In the systemd editor:
# [Service]
# Environment=PRELIMINARY_EXPORT_PATH=/srv/inflation-data/preview/dashboard.json
sudo systemctl daemon-reload
sudo systemctl restart inflation-backend
curl -fsS http://127.0.0.1:8000/api/v1/preview/meta
curl -fsS 'http://127.0.0.1:8000/api/v1/preview/comparisons?start=2026-10&end=2026-12'

cd "$repo/frontend"
npm ci || exit 1
VITE_PRELIMINARY_DASHBOARD=true VITE_USE_MOCK_DATA=false VITE_API_BASE_URL=/api/v1 npm run build || exit 1
if [[ -f /var/www/inflation/index.html ]]; then
  sudo cp /var/www/inflation/index.html "/var/www/inflation/index.backup.$(date +%s).html"
fi
sudo rsync -a --exclude=index.html dist/ /var/www/inflation/
sudo install -m 0644 dist/index.html /var/www/inflation/.preview-index.html
sudo mv /var/www/inflation/.preview-index.html /var/www/inflation/index.html
```

Use the deployment's actual service name and document root if they differ from the repository runbook. Use the Node version supported by the installed Vite release. Verify `/api/v1/preview/categories?start=2026-10&end=2026-12` through the reverse proxy, then check the headline selector, partial-month label, category detail and market endpoints in the browser. Ingestion freshness stays on `/api/v1/meta`; source observation dates and engine calculation time come from the preview artifact. To roll back the UI, serve the preceding frontend index or rebuild with `VITE_PRELIMINARY_DASHBOARD=false`. To roll back preview data, place the last approved JSON at the same path by atomic rename.
