# Phase 5 release readiness

> Historical QA record. For the live host use the [Phase 6.1 package, active paths and rollback plan](coicop-live-compatibility.md). The Phase 5 backend overlay and manifest are superseded.

**NO-GO for production.** Local publication QA passed. The deployed API predates the Explorer. A frontend-only rollout would break research navigation. The supplied market cases passed locally. The live application baseline, available capacity and rollback set have not been verified. Keep the current release active.

Reviewed on `feature/frontend-redesign` at `475561f` plus local edits. Scope follows [the redesign plan](frontend-redesign-plan.md). Local evidence paths below are relative to `.demo-data/frontend-phase5/`. This ignored directory is outside the distribution and must stay local. No production requests, production DB, jobs or service changes were used.

## Fixes retained and verified

- Calendar-only cutoffs shifted one day west of UTC. The shared formatter and price axis use UTC calendar dates. Timestamps retain local time. The Los Angeles test distinguishes 11 December from a timestamp falling on 10 December locally.
- The homepage lost the history status and could silently omit mismatched divisions. Shared publication reads now surface stale status, reject mismatching rows and refresh the publication and failed section on retry. The categories link preserves the month. Research and Explorer reuse the status handling.
- Technical views could combine separately loaded comparisons, levels, category details and cumulative results across a revision change. The technical loader compares bounded revision sets and history headers before and after requests. Comparisons are checked against the versioned Jevons and RMS series and available cutoff. Period requests use the parent signature. A conflict hides the affected results and offers retry. Base labels require actual index values.
- Price history previously hid a single observation and lacked a dated chart alternative. The retained fix separates empty, one-point and multi-point states, exposes observations in a table and disables chart animation. Recorded data revealed repeated month-only labels, a line crossing missing dates and a stale selection after filtering. Dates now use elapsed time with day labels, visible markers and gaps. Prior selections clear on a filter, page or range change.

The technical guard costs four revision reads on a complete cold technical view. It cannot prove a transaction across HTTP calls. A change and rollback between reads or a change invisible to the available digests could escape detection on legacy unversioned responses. Matching public rows use their actual month and digest. A stale response can only be identified when the API supplies the history status. Preserve that header through the proxy.

## Local validation

- Windows, Node 22, Python 3.13, headless Chrome, loopback FastAPI at 127.0.0.1 port 8127. The isolated viewer blocked DB connections and used the four original local files. Market metadata is a separately recorded response. Failed requests, mismatches, delayed responses and stale headers were deliberately exercised locally.
- From frontend, `node --experimental-strip-types --test tests/*.test.mjs` passed 25/25. `npm run typecheck` and `npm run build` passed. No configured lint script. Build environment used `VITE_API_BASE_URL=/api/v1`, `VITE_PRELIMINARY_DASHBOARD=true` and `VITE_USE_MOCK_DATA=false`. No server-side Node installation is required.
- From repository root, `python -m pytest -q -p no:cacheprovider backend/tests/test_coicop_explorer.py backend/tests/test_reference_api.py backend/tests/test_preliminary_history.py backend/tests/test_preliminary_index_policy.py backend/tests/test_dual_method_inflation.py backend/tests/test_preliminary_inflation_api.py` passed 53/53 on rerun. This is the relevant backend suite.
- `git diff --check HEAD` and `git diff --check 04cc5d8` passed. Windows line-ending warnings only. No backend, data or deploy changes from 04cc5d8, including calculation, ingestion, archive and publication. No dependency changes. Before adding new files Git reports 17 modified files (+217/−116) against HEAD and 54 tracked files (+2250/−538) against 04cc5d8. Add the new 32-line technicalPublication.ts guard and this report. Local release and diagnostics are ignored. No tracked .demo-data files.
- SHA-256 recheck against `../homepage-phase2/snapshot-hashes.csv` passed for history.json, jevons-export.json, jevons-policy.json and meta.json. Export identity, both revision digests, cutoff, methodology contract and weight digest matched. No independent academic approval inferred from internal review.

## Browser and visual review

Chrome exercised 1920, 1440, 1024, 768, 390 and 320 CSS pixels. Desktop and mobile screenshots were reviewed together. No document overflow or clipping of the checked tick labels was observed. Dense mobile lists stack and sparse historical windows retain deliberate gaps. The images are full-page PNGs. Replace W with 1440 or 390. See also check-1440.png and check-390.png for overview crops.

| View | Result | Screenshot |
| --- | --- | --- |
| Home | Latest primary, dashed provisional segment, five ranges, missing months, tables, movers, links, loading, failure, retry | homepage/after-W.png |
| Categories | All division links and numbers, metric ordering, month selection, unavailable period | remaining-pages/categories-W.png |
| Division | Coverage, weights, child month links, history | remaining-pages/category-detail-W.png |
| Explorer | Roots, ranking selectors at all five levels, no recursive tree download | explorer/explorer-W.png |
| Search | Turkish keyboard search, English and code queries, empty results, back/forward, UTF-8 BOM and scoped CSV blob | extra/search-W.png |
| Hierarchy and item | Direct navigation through 01, 011, 0111, 01113, 0111311, weights, history windows 6/12/24/36, zero, gaps, invalid code and retry | extra/branch-W.png and explorer/item-W.png |
| Research | Both months, chart ranges, index, contributions, timestamps, RMS and revision disclosures | remaining-pages/research-W.png |
| Technical views | Category and comparison loads, status and revision conflicts, retry | extra/category-tech-W.png and extra/research-tech-W.png |
| Prices | Query URL, input, error and retry UI. Five products, sorting, matching filters, history, empty result. Live price pagination unverified | market-shots/prices-W.png, history-W.png, empty-W.png |
| Sources | Error UI. Recorded groups, filters, sorting, expansion and local paging passed | market-shots/sources-W.png, sources-search-W.png |
| Methodology | Content, internal anchors and keyboard navigation | remaining-pages/methodology-W.png |
| Unknown route | SPA fallback and home action | access-and-races/unknown-W.png |

Reload preserved selected URLs on home, research, Explorer and item views. A late bread search did not replace petrol. A late November category response did not replace December. A genuine November result served to December was rejected. A separate fault injection corrupted just one digest in the same month and the category view rejected it. Matching last-good data displayed a warning. Technical views rejected a conflicting comparison and changed revision sets, then recovered. See homepage, explorer, remaining-pages, stale, controls, extra and access-and-races logs ending in `-results.txt`.

Accessibility checks included keyboard skip navigation, visible focus, Escape/menu focus restoration, named search, headings, main landmark, period selector and status in Chrome's accessibility tree. Disclosures and numeric alternatives were checked on publication pages. Signs and labels distinguish direction. Reduced motion disabled pulsing. Actual isolated Chrome zoom at 200% gave a 321 CSS pixel Explorer viewport without overflow. Selected normal text contrast ratios were ink/white 14.85, muted/background 6.50, subtle/muted surface 5.22, accent/tint 4.91, increase/tint 5.82 and warning/tint 6.49. No interactive screen reader speech session was available in headless QA. These checks do not certify every contrast state, every control combination, native CSV saving or assistive technology behavior. Market replay details follow below.

## Statistical reconciliation

October 2026 base 100. Both months are revision 2. Observation cutoff 11 December, calculation 13 December, separate recorded last successful ingestion 22 December 2026. A later ingestion does not extend the publication. Jevons is the primary research series. RMS is an experimental comparison. The research level is not official CPI.

| Month | Jevons % | RMS % | Index | Status | Common coverage % | Items |
| --- | ---: | ---: | ---: | --- | ---: | ---: |
| November | 0.04416763 | 0.58524031 | 100.04416763 | Accepted closed | 77.49114654 | 370 |
| December | 0.61263536 | 1.07991023 | 100.65707358 | Provisional | 92.57962868 | 411 |

For each division the independent calculation summed included item weight times published monthly percentage and divided by included division weight for the rate or by all included weight for contribution. All 26 rate/contribution pairs matched within 1e-10. Summed contribution minus headline was −1.39e−17 pp in November and zero in December. Browser checks also compared displayed coverage, rates and contributions with API rows. No missing division needed a fallback in these two root sets. Code review confirmed the category-basket fallback label and separate official reference, allocated, covered and normalized weights. Seven-digit allocations are explicitly identified as allocated. Gaps and unavailable contributions stay missing.

| Item | November % / pp | December % / pp |
| --- | ---: | ---: |
| Bread 0111311 | 0.712373 / 0.004449 | 3.835462 / 0.020048 |
| Whole milk 0114111 | 1.876960 / 0.012600 | 3.004919 / 0.016885 |
| Petrol 0722201 | — / — | 5.952522 / 0.079493 |
| Cucumber 0117222 | 22.327203 / 0.063895 | 31.839167 / 0.076266 |
| Electricity 0451001 | 0 / 0 | — / — |

## Recorded market replay — passed for the supplied requests

The five user-supplied captures under `.demo-data/market-api-captures/` were served byte-for-byte on 127.0.0.1 port 8135. The viewer blocks SQLAlchemy connections. It compares the entire decoded query including duplicate keys and returns HTTP 409 on an unrecorded market request. Negative checks rejected a different page size, offset, history start and extra retailer parameter. No live requests were issued. SHA-256 checks against market-before.csv passed for all nine inputs. All are ignored and untracked. The real-mode bundle audit checked module paths, exact file content, sample identifiers, viewer addresses and test-only asset paths.

**Scope of the browser test.** Sources ran from the rebuilt production distribution. The price page uses a separate local Vite test build. Its range provider pins December 2026 and its unsearched price query requests five rows. The production presets have no single-month option and the normal page requests 26 rows including a probe. The selected default 1-year preset remains visible in price screenshots. Only the printed December range was requested. No production date preset or pagination behavior was changed. This confirms rendering and interactions with exact recorded requests, not an end-to-end successful default production price query.

| GET under /api/v1 | Verified evidence |
| --- | --- |
| retailers | 367 records, Migros selected from recorded options |
| prices?start=2026-12&end=2026-12&retailer_id=migros&category=01&limit=5&offset=0 | Five food records. Checked names, COICOP, units, dates and amounts. Price sorting on desktop and mobile. Both positive and negative changes and a measured zero. |
| products/10000124395/history?start=2026-12&end=2026-12 | Muz Yerli Kg, Migros, 0116121, 1000 g. TRY 79.00 on 10–12 December and TRY 103.95 on 15–18 December. Change +31.58%. All seven dated table rows and dots, two separate line segments, proportional spacing and tooltips on the 10th, 15th and 18th. No recorded value on the 13th or 14th. |
| prices?start=2026-12&end=2026-12&retailer_id=migros&category=01&q=ekmek&limit=26&offset=0 | Genuine empty array. Searching from selected banana clears its history. Clearing search restores the five rows without restoring the old selection. |
| sources | 535 sources in 13 groups. 425 active, 100 delayed, 10 unknown and zero inactive. Food disclosure showed 24 then 2 rows using client-side paging over the single recorded array. Checked count sorting, Migros search, status filtering, no matches and filter reset. |

Chrome passed the six widths above. See market-results.txt, market-shots/ and screenshots.zip. No fabricated products, pagination responses or interpolated observations. The chart uses a null drawing break between nonadjacent observations. This also leaves isolated markers for sparse observations. Longer ranges and single-price history were not tested with additional captures. Unverified cases include other retailer/category or date combinations, live market freshness, the standard successful 26-row request and next price page, other product histories, native touch and screen reader speech. The five-row capture cannot establish whether more products exist.

### Corrected capture helper for reference

The local capture-market.ps1 helper below explicitly enumerates parsed JSON. The prior empty array could count as a single null result. Offline parser tests returned 0, 5, 367 and 535 records respectively and one history object. The stored sample and history were separately supplied. The original bread-only helper stops on no matches. No additional capture is requested. Do not rerun against existing files.

```powershell
Set-Location "$HOME\normal-inflation-project"
$ErrorActionPreference = 'Stop'
$api = 'https://enflasyonanalizi.com/api/v1'
$dir = '.demo-data/market-api-captures'
git check-ignore -q "$dir/prices.json"
if ($LASTEXITCODE -ne 0) { throw 'Capture directory is not ignored' }
New-Item -ItemType Directory -Force -Path $dir | Out-Null

function Save-MarketSample([string]$Route, [string]$File, [string[]]$Query = @()) {
    $path = Join-Path $dir $File
    if (Test-Path -LiteralPath $path) { throw "Already exists: $path" }
    $opts = @('--disable','--proto','=https','--get','--fail','--silent','--show-error',
              '--connect-timeout','8','--max-time','30','--max-filesize','2097152',
              '--header','Accept: application/json','--output',$path,'--write-out','%{http_code}')
    foreach ($pair in $Query) { $opts += @('--data-urlencode',$pair) }
    $status = curl.exe @opts "$api/$Route"
    if ($LASTEXITCODE -ne 0 -or $status -ne '200') { throw "GET $Route failed. Check any partial file." }
    $parsed = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($item in $parsed) { $item }
}

$shops = @(Save-MarketSample 'retailers' 'retailers.json')
$sources = @(Save-MarketSample 'sources' 'sources.json')
if (!$sources.Count) { throw 'No source rows' }
$shop = $shops | Where-Object { $_.name -match 'Migros' } | Select-Object -First 1
if (!$shop.id) { throw 'Choose one known food retailer from retailers.json. Stop here.' }
$dates = @('start=2026-12','end=2026-12')
$filters = $dates + @("retailer_id=$($shop.id)",'category=01','q=ekmek','limit=26')
$rows = @(Save-MarketSample 'prices' 'prices.json' ($filters + 'offset=0'))
if (!$rows.Count) { throw 'No matching prices. Do not broaden automatically.' }
$visible = @($rows | Select-Object -First 25)
$product = $visible | Where-Object { $_.firstPrice -ne $_.price } | Select-Object -First 1
if (!$product) { $product = $visible[0] }
$productCode = [string]$product.productId
if ($productCode -notmatch '^[0-9]+$') { throw 'No numeric product ID' }
$history = Save-MarketSample "products/$productCode/history" "history-$productCode.json" $dates
if ($history.productId -ne $productCode -or $history.displayName -ne $product.displayName -or
    $history.coicopCode -ne $product.coicopCode -or $history.retailerName -ne $product.retailerName -or
    $history.unit -ne $product.unit) { throw 'History identity mismatch' }
if ($null -eq $history.observations -or @($history.observations).Count -lt 2) { Write-Warning 'Multi-point chart still pending' }
if ($rows.Count -eq 26) {
    $next = @(Save-MarketSample 'prices' 'prices-offset25.json' ($filters + 'offset=25'))
    if (!$next.Count -or $next[0].productId -ne $rows[25].productId) { Write-Warning 'Page boundary changed' }
}
Get-ChildItem -LiteralPath $dir -Filter '*.json' | Get-FileHash -Algorithm SHA256
```

## Performance and security

Real-mode build, individual JavaScript files compressed with gzip level 6. Route sizes count incremental static dependencies beyond home. Shared chunks overlap. The dashboard chunk supports the alternate legacy route. These are file measurements, not measured network traffic.

| JS group | Bytes | Gzip bytes |
| --- | ---: | ---: |
| Initial home | 740060 | 224609 |
| All JS | 930463 | 293731 |
| Additional categories | 89984 | 33106 |
| Research | 53044 | 20029 |
| Explorer | 50118 | 18325 |
| Prices | 35115 | 12771 |
| Sources | 21761 | 8059 |
| About | 6850 | 2389 |
| Legacy dashboard | 70915 | 25884 |

Phase 4 recorded 739168 initial and 926851 total raw JS bytes. Growth is 892 and 3612 bytes. Recompressing the Phase 4 audit copy without map directives at level 6 gave approximately 224316 and 292534 gzip bytes including trailing newlines. The large shared chart library remains the main initial cost.

Observed cold API calls per direct navigation in extra-results.txt were home 6, categories 5, division 6, Explorer roots 4, search 3, branch or item 4, research 6, methodology 1, each technical detail 10. No full-tree fetch or recurring revalidation loop seen during these checks. Only the technical revision reads repeated deliberately. No live load or long-running memory measurement was performed.

The isolated manifest and sourcemap build matched production JS payloads after removing map comments. All referenced chunks and index assets resolved. Production contains **0 maps, 0 map bytes**. No mock, fixture, snapshot, test or capture modules found. Static scans found no credential signatures, Windows runtime paths or loopback API destinations. React Router includes two generic localhost URL fallbacks. The application resolves /api/v1 against the page origin. Browser logs confirmed same-origin requests. The scan covers common patterns and module names, not a guarantee against arbitrary secrets. Never ship bundle-audit, release diagnostics or repository snapshots.

## Candidate manifest and rollback

The local release directory contains the following review files. ZIP paths are repository-relative. In manifest.json each entry is [bytes, SHA-256]. The payload map lists every file and the preflight map covers the expected existing backend/app, backend/requirements.txt and both references. Use Git LF bytes to avoid Windows newline conversion. Check hashes again after transfer.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| release/frontend.zip | 309995 | 4f67feb73a3ce902d022ec0f1e8a04ff940bb694b06bb4083ad8bbe7955318a5 |
| release/backend-overlay.zip | 36555 | 7a0d279fc9d68912d80f896148d18c15ff84beb32cf47d619c7ce34c142b71d3 |
| release/manifest.json | 13934 | c16abfbea3a63e44e67718901eb34039438502c91f7047ba0d9ddbe4649e68e7 |

- Static release is all 34 files under frontend/dist, 971328 bytes unpacked. Include index.html, icons, CSS and every hashed chunk together.
- Backend overlay is 132059 bytes unpacked from 04cc5d840c392c3fff438757b5ccdafbe9525902. Runtime changes are backend/app/api/router.py and backend/app/services/coicop_explorer.py. The new test file is excluded. Included data/coicop_hierarchy.csv and data/weights/2026_weights.csv are unchanged verification copies. Do not overwrite active references. The 2026 SHA-256 d56d793dab0af516271a1fba26c5c9fc71219a52d45e71b4586f3ad8883c6c72 matches the Jevons policy.
- This is a conditional overlay for parent 84cc1647ae3a87d1029cb2adccaa8b34d313620a only. Verify deployed source, requirements, reference bytes, package versions and imports including common_basket, publish_inflation, preliminary_history and preliminary_index_policy. If they differ, stop for compatibility review. Do not copy this router onto an unknown deployment.

### Operator gates after separate approval

1. Review remaining price-query limitations. Confirm exact server baseline, active publication identity, existing FastAPI/Uvicorn systemd working directory and static path. Review [Nginx deployment notes](nginx-production-deployment.md). Keep existing proxy and service configuration. Verify RAM headroom on the 960 MiB host and physical free space for staging, retained releases, logs and ongoing jobs above the 256 MiB reserve. No cleanup to make space.
2. Preserve a verified, complete prior application and matching frontend including lazy chunks. Keep external publication pointers, snapshots, policy and environment untouched. Stage a separate complete candidate locally built and hash-checked. Keep old hashed URLs reachable for open tabs. If the deployment cannot safely switch complete release roots, stop.
3. Before exposing the new frontend verify the candidate API in isolation, including health, metadata, revisions, research series, COICOP roots, search, contributions, detail and history. Compare the same active revision. Test same-origin SPA refreshes, static MIME types, index/API no-store and cache behavior of changed hashes. Confirm both domain names. Promote compatible backend and frontend together only after acceptance and separate operator authorization.
4. On missing endpoints, stale assets, revision discrepancy, regression or resource pressure, halt promotion. If already switched, select the preserved previous complete release, restore the earlier service target through the approved procedure and verify health, old routes, hashes, publication identity and chart values. Keep old assets available. Never revert or rewrite the publication history as part of code rollback.

Local rehearsal extracted and verified ZIP contents in memory and staged the prior backend plus a saved pre-redesign frontend and the candidate in a fresh local rollback directory keyed by the updated manifest. The first reuse of the old rehearsal folder correctly failed the exact file-set check because it still contained old hashed chunks. Use separate clean release directories. An atomic local pointer switched old → candidate → old. File hashes and index links passed at each step. This only exercises file integrity. Live service reloads, cache behavior, production baseline, the actual production rollback copy and available disk remain unverified. No release approval is implied.
