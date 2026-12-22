# Phase 6.1 · Live-compatible COICOP release

**Local compatibility PASS. Awaiting separate deployment approval.** This supersedes the Phase 5 and Phase 6 deployment paths and overlay. Do not use their backend ZIPs or manifests.

## Reviewed package

Use only the three files together from the ignored local directory `.demo-data/frontend-phase61/release/`. Every manifest entry is [byte length, SHA-256]. The manifest has 53 exact live Git blobs for backend/app, backend/requirements.txt and two reference CSVs, plus a required absence check for the new module. The payload has 36 files. The references are preflight checks only.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| backend-overlay.zip | 9611 | 928f7caee5e95cdb6bb6ddf7dfd42c3f27cbfc8728d4bd6039c71ffe1182015b |
| frontend.zip | 309995 | 4f67feb73a3ce902d022ec0f1e8a04ff940bb694b06bb4083ad8bbe7955318a5 |
| manifest.json | 13104 | 8ba8d65d6739330c752ae63a67b01f613501337e6daea6824e91696beae1b6a5 |

- Exact live parent `c2b0e4a0c6286c82b2a846d3ac0531bfadd1156d`. The approved router is from `04cc5d840c392c3fff438757b5ccdafbe9525902`. The only other overlay file is the locally corrected Explorer service. No engine, CSV, publication, test or configuration files are shipped.
- A fresh build from `b943ab02152d531ea90155b51f3dbd92e9a73df4` matched all 34 frontend paths and bytes. The prior frontend ZIP is unchanged.
- Modern readers retain the two native optional fields. When both model fields are absent the Explorer checks format 1 history and the configured export, including the active rollover paths. It rejects duplicate JSON keys, partial model support, unreadable evidence and non-null research_weights or provisional_ingestion_recoveries anywhere in those documents, even an explicit empty array. This conservative rule can withhold otherwise readable months. Only successful file checks are cached by path and filesystem identity. A populated result must bind to the same record from the checksum-validating reader. A changed or unverifiable legacy record, including an unprovable last-good fallback, returns HTTP 503. Existing endpoints retain their original reader behavior.
- A verified legacy record retains its weight identity, year and closure flag. Null weight status and an empty dependency list mean no recorded evidence. They do not certify ingestion recovery. This is a compatibility boundary for the two identified fields, not support for arbitrary future schemas. New evidence requires a compatible reader and policy review. Publication changes during reads or filesystem identity changes may require retry. The raw check adds file reads on cold access and file metadata checks on warm access. Live peak memory was not measured.

## Local evidence

The ignored directory `.demo-data/frontend-phase61/` contains live, candidate and control logs and response hashes. The live and corrected candidate used the exact live application bytes. The second corrected overlay ran on the approved modern application. Four copied inputs were verified against originals. In-process FastAPI requests used isolated Python imports, blocked DB connections and external networking, and explicit snapshot paths. No ingestion, publication or inflation calculation job ran.

- All 23 baseline publication/reference requests matched the corrected legacy candidate by HTTP status, history status header and response body SHA-256. All 22 Explorer requests matched the modern control. Both months passed roots, search, contribution rankings, node and history. October-only, mixed history, a future missing period, empty and bilingual searches, code search and unknown-code 404 were exercised. Each month rendered 752 nodes, verified parent contributions and checked all 13 division rates and contributions against the stored item evidence within 1e-10.
- November Jevons +0.04416763386943322%, index 100.04416763386944 accepted closed. December +0.6126353610930344%, index 100.65707358150571 provisional. October base 100. RMS monthly rates and the recorded digests remained unchanged. No independent RMS policy was available.
- 62 modern backend tests passed. The shared compatibility suite on the legacy candidate passed eight with one modern-only test skipped. All 25 frontend tests and type checking passed. No new frontend code.
- The rehearsal used a frontend rebuilt from the live commit as the prior static set. It checked 23 baseline responses, then 45 with the backend alone, 45 with the new frontend and 23 after full rollback. Each step verified SPA responses and every asset. All 60 original application/reference/static files matched after rollback. This did not test actual production services, real server RAM, proxy caches, an active rollover pointer or an on-host backup.

## Authoritative paths

| Purpose | Path |
| --- | --- |
| Active WorkingDirectory and code root | /home/egemens045220/inflation-dual-method |
| Existing router | /home/egemens045220/inflation-dual-method/backend/app/api/router.py |
| New service module | /home/egemens045220/inflation-dual-method/backend/app/services/coicop_explorer.py |
| Served static directory | /home/egemens045220/inflation-dual-method/frontend/dist |
| Existing interpreter | /home/egemens045220/normal-inflation-project/venv/bin/python |
| Existing database environment | Under /home/egemens045220/normal-inflation-project, retain the configured EnvironmentFile unchanged |
| Proposed private work area | /home/egemens045220/inflation-runtime/phase61 |
| Proposed stage and backup | stage/ and rollback/ under that work area, preserving paths relative to the active root |

Never place code, frontend, stage or rollback files in the environment project. Do not copy, print or source the environment file. Retain the actual service unit, environment and all external publication settings.

## Operator preflight after separate authorization

The following examples have not been run on the host. Use a fresh work area. Place only the three reviewed release files under its release/ directory. Verify the actual unit's WorkingDirectory, MainPID and memory limits with its existing systemd manager. Stop if the root, actual source bytes, unit, prior static files or publication evidence are uncertain.

```bash
set -eu
repo=/home/egemens045220/inflation-dual-method
work=/home/egemens045220/inflation-runtime/phase61
py=/home/egemens045220/normal-inflation-project/venv/bin/python
cd "$repo"
test "$(pwd -P)" = "$repo"
test "$(git rev-parse HEAD)" = c2b0e4a0c6286c82b2a846d3ac0531bfadd1156d
git status --short -- backend/app backend/requirements.txt data frontend
df -BM "$repo" "$work"
du -sk "$repo/frontend/dist" "$repo/backend/app/api/router.py"
free -m
systemctl list-units --type=service --all | grep -Ei 'inflation|uvicorn'
systemctl --user list-timers --all | grep -i inflation || true
"$py" -m pip check
"$py" -I -B - "$work/release" <<'PY'
from pathlib import Path
import hashlib, json, sys, zipfile
root = Path.cwd()
release = Path(sys.argv[1])
def check(ok, name):
    if not ok:
        raise SystemExit(f"Preflight failed for {name}")
def info(data):
    return [len(data), hashlib.sha256(data).hexdigest()]
raw = (release/'manifest.json').read_bytes()
check(info(raw)[1] == '8ba8d65d6739330c752ae63a67b01f613501337e6daea6824e91696beae1b6a5', 'manifest')
m = json.loads(raw)
check(str(root) == m['root'], root)
for name, expected in m['preflight'].items():
    p = root/name
    check(p.resolve() == p and info(p.read_bytes()) == expected, name)
for name in m['must_be_absent']:
    p = root/name
    check(not p.exists() and not p.is_symlink(), name)
seen = set()
for name in ('backend-overlay.zip', 'frontend.zip'):
    path = release/name
    check(info(path.read_bytes()) == m[name], name)
    with zipfile.ZipFile(path) as z:
        for item in z.namelist():
            check(item not in seen and item in m['payload'] and info(z.read(item)) == m['payload'][item], item)
            seen.add(item)
check(seen == set(m['payload']), 'file set')
print('Verified live baseline and both ZIPs')
PY
```

Check actual active month, cutoff, revision digests and prior URLs before switching. Confirm the active raw history and dashboard are still compatible and readable without changing any publication file. Stop for unsupported non-null legacy evidence. The supplied 444 MiB free left 188 MiB beyond the 256 MiB reserve. ZIPs total 319606 bytes. Unpacked payload is 1006853 bytes. Allow for the actual previous dist, staging, rollback, bytecode, filesystem allocation and logs. Recheck physical usage and reserve throughout. The supplied 413 MiB available RAM already reflects the running approximately 201 MiB backend. Avoid simultaneous API instances, on-host builds and overlapping daily runs. An inactive service does not guarantee its timer will stay inactive.

## Authorized cutover and rollback sequence

1. Require same-filesystem staging, a verified backup and a controlled maintenance window. Extract only the manifest payload to `$work/stage`. Verify every staged byte. Preserve the existing owner, permissions and complete prior static set. Back up `$repo/backend/app/api/router.py` at `$work/rollback/backend/app/api/router.py` and `$repo/frontend/dist` at `$work/rollback/frontend/dist`. Verify backups and record that the new module was absent. Retain previous hashed assets for open tabs using the site's approved asset strategy.
2. With the confirmed API unit stopped under its existing manager, install only the service module followed by the router at the active paths above. Use atomic same-filesystem file replacements. Start the same unit with the previous frontend first. Verify existing responses and the populated candidate checks below. Stop on any mismatch. No live unit name or service-management command is inferred here.
3. In the controlled window switch the complete staged frontend to `$repo/frontend/dist`. Verify HTML, assets, same-origin API, both domain names, deep links, menu navigation and browser cache behavior. Retain the prior release.
4. On failure stop the same API unit. Move the candidate dist aside if switched, restore the verified complete previous dist to `$repo/frontend/dist`, restore the previous router to `$repo/backend/app/api/router.py` and quarantine only the newly installed Explorer module outside the code root. Verify original hashes, start the original unit, compare recorded baseline URLs, revisions and HTML. Do not run the candidate-only checks against the old router. Leave active publication, policy, archive, database and automation untouched.

### Read-only origin checks

Run the first block before and after cutover and after rollback. Compare its recorded results for the same publication. Check the actual current month separately if it differs from this fixture.

```bash
set -euo pipefail
base=http://127.0.0.1:8080
curl -fsS --max-time 15 "$base/" | grep -F '/assets/'
curl -fsS --max-time 15 "$base/api/v1/preview/history/meta" | jq -e '.history_status=="current"'
curl -fsS --max-time 15 "$base/api/v1/preview/history/revisions?start=2026-11&end=2026-12" | jq -e 'map([.period,.revision.digest])'
curl -fsS --max-time 15 "$base/api/v1/preview/history/research-series?start=2026-11&end=2026-12" | jq -e 'map([.period,.primary.monthly_pct,.primary.level,.primary.revision_digest,.alternative.monthly_pct])'
```

Candidate only, after authorization and backend activation. Check both historical months against accepted evidence. An empty response alone is insufficient.

```bash
/home/egemens045220/normal-inflation-project/venv/bin/python -I -B - <<'PY'
import json, math, urllib.request
def get(path):
    with urllib.request.urlopen('http://127.0.0.1:8080/api/v1/preview/'+path, timeout=15) as response:
        assert response.headers['X-Inflation-History-Status'] == 'current'
        return json.load(response)
for month in ('2026-11', '2026-12'):
    span = '?start='+month+'&end='+month
    digest = get('history/revisions'+span)[0]['revision']['digest']
    point = get('history/research-series'+span)[0]['primary']
    roots = get('coicop?period='+month)
    search = get('coicop/search?q=ekmek&limit=30&period='+month)
    ranks = get('coicop/contributions?level=7&limit=3&period='+month)
    detail = get('coicop/0111311?period='+month)
    history = get('coicop/0111311/history'+span)
    assert len(roots)==13 and search and ranks['positive'] and ranks['negative']
    assert detail['node']['code']=='0111311' and len(history)==1
    assert digest==point['revision_digest']
    for row in roots+search+ranks['positive']+ranks['negative']+[detail['node']]+history:
        assert row['period']==month and row['revision_digest']==digest
        assert isinstance(row['provisional_ingestion_recoveries'],list)
    assert abs(math.fsum(r['contribution_pp'] for r in roots)-point['monthly_pct'])<1e-10
    print(month,digest,point['monthly_pct'],'PASS')
PY
```
