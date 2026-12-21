# Production Nginx deployment

This runbook targets Debian or Ubuntu with systemd and the existing Uvicorn application on `127.0.0.1:8080`. Uvicorn serves the React build, SPA routes, /assets, /api/v1 and /health. Install only the production vhost. The repository’s older port-8000 and Docker vhosts serve a different topology.

## Preflight and installation

Obtain explicit operator approval before any production installation or configuration change. Confirm sufficient disk headroom for package indexes, package downloads, installation, and the existing workload’s 256 MiB physical reserve. If either prerequisite is missing, stop before installation. Keep the existing application and its rollback access available throughout cutover.

```sh
df -h / /var /var/log
free -m
sudo ss -lntp '( sport = :80 or sport = :443 or sport = :8080 )'
curl -fsS -H 'Host: enflasyonanalizi.com' http://127.0.0.1:8080/health
curl -fsS -H 'Host: enflasyonanalizi.com' http://127.0.0.1:8080/kategoriler -o /dev/null
sudo apt-get --no-install-recommends --assume-no install nginx
```

Review the package download and installed sizes against actual free space. Keep enough space for both, the existing workload, and its 256 MiB physical reserve. With approximately 453 MiB free, check again after any package index refresh. Use the supported distribution package with SSL support and Nginx 1.19.4 or newer for `ssl_reject_handshake`. An install may start the packaged default site. Keep public ingress controlled until the production vhost has passed validation. If another service owns port 80 or 443, resolve the conflict before installing.

```sh
sudo apt-get update  # only if the package indexes need refreshing
sudo apt-get --no-install-recommends --assume-no install nginx
df -h / /var
sudo apt-get install --no-install-recommends nginx
nginx -v
```

The application must accept loopback traffic. Keep the existing public port 8080 access, Uvicorn bind, and access rules in place until **both domain names pass all origin and public smoke tests**. After explicit operator sign-off, restrict public 8080 access while preserving loopback and any required operator path. Use the existing firewall or provider configuration for narrowly scoped TCP 80/443 rules covering current Cloudflare origin ranges and approved test sources. Record rule IDs and keep a working management session. Preserve SSH, PostgreSQL, database tunnels, and existing management ingress and egress. Apply individual rule changes and verify the preserved connections before closing the session. [Cloudflare origin IP restrictions](https://developers.cloudflare.com/fundamentals/concepts/cloudflare-ip-addresses/)

## Origin TLS and site activation

In Cloudflare **SSL/TLS → Origin Server**, provision an Origin CA certificate with both `enflasyonanalizi.com` and `www.enflasyonanalizi.com` in its SANs. On the operator side, generate or handle the key in a restricted location and transfer it securely. Keep certificate expiry in the operator’s inventory. An Origin CA certificate is trusted by Cloudflare on the origin connection. Direct browser visitors need a publicly trusted certificate. A publicly trusted full chain can also be installed at the same path. [Origin CA setup](https://developers.cloudflare.com/ssl/origin-configuration/origin-ca/) · [Full (strict) requirements](https://developers.cloudflare.com/ssl/origin-configuration/ssl-modes/full-strict/)

```sh
sudo install -d -o root -g root -m 0700 /etc/nginx/tls/enflasyonanalizi.com
sudo install -o root -g root -m 0644 /secure/path/origin.pem /etc/nginx/tls/enflasyonanalizi.com/origin.pem
sudo install -o root -g root -m 0600 /secure/path/origin.key /etc/nginx/tls/enflasyonanalizi.com/origin.key
sudo stat -c '%U:%G %a %n' /etc/nginx/tls/enflasyonanalizi.com /etc/nginx/tls/enflasyonanalizi.com/origin.{pem,key}
sudo openssl x509 -in /etc/nginx/tls/enflasyonanalizi.com/origin.pem -noout -dates -ext subjectAltName
sudo openssl x509 -in /etc/nginx/tls/enflasyonanalizi.com/origin.pem -pubkey -noout | openssl dgst -sha256
sudo openssl pkey -in /etc/nginx/tls/enflasyonanalizi.com/origin.key -pubout | openssl dgst -sha256

# The two public-key digests must match. The directory, certificate and key
# must be root:root with modes 0700, 0644 and 0600, respectively.

sudo nginx -T
sudo install -m 0644 deploy/nginx.production.conf /etc/nginx/sites-available/inflation-production
# Move the packaged default symlink aside only if it is the conflicting default.
sudo mv -T --no-clobber /etc/nginx/sites-enabled/default /etc/nginx/default.site.disabled
sudo ln -s /etc/nginx/sites-available/inflation-production /etc/nginx/sites-enabled/inflation-production
sudo nginx -t && sudo systemctl reload nginx   # use start if the package left it inactive
```

Record the enabled-site list and save copies of the current site files, symlinks and firewall/Cloudflare settings before changing them. On Debian and Ubuntu, inspect `nginx -T` for a packaged default on port 80, an existing TLS default, either production hostname, and an active `server_names_hash_bucket_size`. Include the production file once from the enclosing HTTP context. Keep one default listener per address and port. On a shared installation, preserve an existing intentional catch-all and resolve the conflicting default blocks in the installed copy. Preserve a single `server_names_hash_bucket_size` directive with a value of at least 64. If already set globally, reconcile the installed copy before validation. Inspect existing global headers and caching includes for duplicate Cache-Control rules on this host. Apply the origin tests before changing Cloudflare. The site listens on the supplied origin IPv4 address. Cloudflare can serve IPv6 at the edge.

## Cloudflare, headers, and cache

After origin TLS passes for both names, use **Full (strict)** with both DNS records proxied. HTTPS requests then use certificate validation from Cloudflare to the origin. Nginx redirects HTTP to HTTPS with a method-preserving 308 and retains the hostname, path, and query. Keep both hostnames functional. Review existing edge redirects and rules for loops. [Cloudflare Full (strict)](https://developers.cloudflare.com/ssl/origin-configuration/ssl-modes/full-strict/)

Nginx overwrites forwarded host, protocol, port, and address from the validated request and immediate peer. It strips the incoming Forwarded and Cloudflare client-IP aliases. The upstream sees the Cloudflare peer address for proxied requests. If Uvicorn uses proxy headers for redirects, verify it trusts only the loopback Nginx connection. Client-provided address chains are unnecessary for this configuration. [Nginx proxy headers](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_set_header)

HTML, the API, health, unlisted assets, and errors use `Cache-Control: no-store`. Nginx proxy caching is disabled. Only a query-free GET or HEAD for an explicitly allowlisted Vite asset can receive one-year immutable caching. The upstream must return HTTP 200 with JavaScript or CSS content, and responses that set cookies and requests with Authorization are excluded.

For each release, identify fingerprinted JavaScript and CSS filenames from the trusted Vite build output and verify that the files under the deployed `frontend/dist/assets` match that release. Compare SHA-256 checksums of the deployed files to the trusted build artifact. Hash-like spelling alone is insufficient. Keep every immutable URL tied to the same bytes across releases. Install a root-owned map fragment in `/etc/nginx/inflation-vite-assets/` from the verified list. Use an anchored, case-sensitive regex per asset, escaping dots, as in this illustrative entry.

```nginx
~^/assets/index-EXAMPLE1\.js$ 1;
```

Create the directory with root ownership and mode 0755, and install only the approved release fragment as mode 0644. Replace the previous release fragment atomically, then validate and reload Nginx. An empty directory or missing fragment keeps caching disabled. Keep the prior fragment for rollback.

Cloudflare can bypass cache for both hostnames throughout rollout. To cache at the edge after validation, use mutually exclusive rules. Make only GET or HEAD requests for exact verified asset URLs with no query or Authorization header eligible. Bypass every other request to these hostnames. Enable Origin Cache Control and respect the origin response headers. Avoid Edge TTL or status-code overrides and check Workers and inherited rules for caching errors or dynamic responses. Use the same exact list as Nginx, and purge any previously cached dynamic URLs introduced by earlier rules. [Cloudflare cache-control rules](https://developers.cloudflare.com/cache/concepts/cache-control/)

The current React configuration defaults to same-origin `/api/v1`. Verify the deployed build uses that value and real-data mode. Each hostname talking to its own API requires no CORS addition. Explicit cross-origin consumers need their exact origins in the existing `CORS_ORIGINS` setting. The React client also deduplicates requests for 60 seconds and disables focus revalidation.

## Resource use and log retention

Use the distribution’s `worker_processes auto` or one worker on this 1-vCPU host. The site uses a 1 MiB shared TLS session cache and a 20-second client keepalive. Proxy response buffering can use Nginx’s normal memory buffers. Proxy response temp files and cache files are disabled. This site disables access logs, including the HTTP redirect and default vhosts. Its application proxy errors go to the local syslog socket at warning level or above with the tag `inflation_nginx`.

Use read-only checks such as `test -S /dev/log`, `journalctl -t inflation_nginx -n 50`, `journalctl --disk-usage`, `du -sh /var/log/nginx` and `df -h /var/log`. Check whether rsyslog duplicates proxy warnings in the existing file logs. Track disk usage under the existing retention policy. Keep calculation and ingestion logs available and preserve the host’s journal and log rotation settings.

## Verification and rollback

Local Windows Nginx syntax validation passed with an empty allowlist and with a release map. Loopback smoke tests using a synthetic upstream and test certificate passed for both names, redirects, immutable GET and HEAD, dynamic routes, asset misses and errors, forwarded headers, and invalid hosts. The local test used temporary ports and a file in place of Linux syslog. The following Linux and Cloudflare checks are cutover checks. Keep the existing public 8080 route available throughout.

On the origin, validate the certificate and SNI directly. For Origin CA use the corresponding Cloudflare CA root from its documentation as `$origin_ca`. For a public certificate use the system trust store and omit `--cacert`.

```sh
for host in enflasyonanalizi.com www.enflasyonanalizi.com; do
  curl -fsS --cacert "$origin_ca" --resolve "$host:443:127.0.0.1" "https://$host/health"
  curl -sS --resolve "$host:80:127.0.0.1" -D - -o /dev/null "http://$host/kategoriler?probe=1"
done
```

After Cloudflare cutover, run the public smoke checks for both names.

```sh
for host in enflasyonanalizi.com www.enflasyonanalizi.com; do
  curl -fsS -D - -o /dev/null "https://$host/"
  curl -fsS -D - -o /dev/null "https://$host/kategoriler/01"
  curl -fsS -D - -o /dev/null "https://$host/api/v1/category-reference"
  curl -fsS "https://$host/health"
  curl -sS -D - -o /dev/null "https://$host/api/v1/unknown-nginx-probe"
  curl -sS -D - -o /dev/null "https://$host/assets/unknown-nginx-probe.js"
  curl -fsS -D - -o /dev/null "https://$host/icon.svg"
  curl -fsS -D - -o /dev/null "https://$host$verified_asset"
  curl -sS -D - -o /dev/null "http://$host/kategoriler?probe=1"
done
```

Set `verified_asset` to one of the verified paths from the active Vite build before running the loop. Expect HTML on the SPA paths, JSON on the API path, and a redirect to the same HTTPS hostname and query. Confirm JS or CSS content and `public, max-age=31536000, immutable` for the allowlisted asset, and `no-store` for the HTML, API, health, unlisted asset and both 404s. Repeat the checks to verify Cloudflare serves no cache hit for the no-store responses. Confirm an invalid origin hostname is rejected and the browser loads the dashboard on both hostnames without mixed-content errors. A 503 from /health can mean the application’s database check failed. Compare with the loopback endpoint. Cloudflare 526 indicates origin certificate validation failed.

After both hostnames pass all checks and the operator approves retirement of the direct route, apply the scoped public 8080 restriction. Recheck both domains and the preserved management and database connections.

### Rollback

| Situation | Action |
| --- | --- |
| Validation fails before start or reload | Leave the existing Nginx process and public 8080 route in service. Remove the newly enabled symlink if it was added, restore saved site links and the prior map if touched, then run `sudo nginx -t`. |
| Fresh install and cutover fails | Keep or restore public 8080 first. Restore the prior Cloudflare and ingress state, unlink the new site, and stop Nginx with `sudo systemctl stop nginx` if it was installed solely for this cutover. If enabled solely for this cutover, disable it with `sudo systemctl disable nginx`. Keep certificates and backups for diagnosis. |
| Existing Nginx and cutover fails | Restore saved site files, enabled links, global directive settings and the cache allowlist. Run `sudo nginx -t && sudo systemctl reload nginx`. Confirm the other sites still work. |
| Partial cutover | Keep or restore 8080 first. Revert only the Cloudflare rules, SSL mode and scoped firewall/provider rules changed during this cutover. Restore the prior origin configuration and verify both hostnames, direct 8080 and management/database connectivity. Keep the previous origin route reachable throughout. |

If the packaged default was moved aside, restore that exact symlink only when the original path is vacant. When reverting a cache change, restore the matching Cloudflare and Nginx allowlists and purge any affected edge entries. Keep Origin CA endpoints proxied during rollback. Verify the prior application route and /health, and keep Uvicorn and its loopback endpoint available for diagnosis.
