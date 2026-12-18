# InfiniTerra — Configuration Reference

Every variable the app reads. `INFINITERRA_ADMIN_TOKEN` is required for
any non-localhost deployment.

## Environment variables (.env)

| Variable | Required | Default | What it does |
|---|---|---|---|
| `INFINITERRA_ADMIN_TOKEN` | **YES (public)** | unset | Bearer gate on admin `/api/*` routes (validate-key, server-info, uptime, indexer-test, format-preview) and `/cometnet/stats`. `/api/config` is intentionally public — it is what the Configure page uses to mint manifest URLs for your users. Generate with `openssl rand -base64 32`. Without it + non-localhost base_url → admin API returns 503 (fail-closed). |
| `INFINITERRA_BASE_URL` | YES | `http://localhost:8000` | Public URL of this instance — manifests + playback URLs are built from it. Must match what clients resolve. |
| `INFINITERRA_SECRET_KEY` | no | `.infiniterra-secret` file | Fernet key for config-token encryption. Prefer the file: multi-line file supports key rotation (line 1 encrypts, all lines decrypt). |
| `INFINITERRA_CONFIG_TTL` | no | `0` | Seconds until emitted config tokens expire. `0` = never. Rotation via multiple secret lines. |
| `INFINITERRA_ACCESS_TEAM_URL` | no | unset | Cloudflare Access team URL — when set, Access JWTs are verified (`iss` must match). Pair with bearer (belt + suspenders). |
| `INFINITERRA_ACCESS_AUD_TAG` | required if team URL set | unset | Access application AUD tag — JWT `aud` claim must match. |
| `INFINITERRA_ZILEAN_URL` | no | `http://localhost:8181` | Zilean metadata-search endpoint. User-overridable per-config too. |
| `INFINITERRA_KNABEN_URL` | no | `https://api.knaben.org` | Knaben API base. |
| `INFINITERRA_COMET_URL` | no | `https://comet.feels.legal` | Comet instance used as a torrent source. |
| `INFINITERRA_STREMTHRU_TORZ_URL` | no | `https://stremthru.13377001.xyz/stremio/torz` | StremThru Torz instance used as a torrent source. |
| `INFINITERRA_CAULDRON_URL` | no | `https://cauldron.forthewizards.uk` | Cauldron instance used as a torrent source. |
| `INFINITERRA_ORION_URL` | no | `https://5a0d1888fa64-orion.baby-beamup.club` | Orion addon used as a torrent source. Each user supplies their own Orion key. |
| `INFINITERRA_HDHUB_URL` | no | `https://hdhub.thevolecitor.qzz.io` | HdHub addon used as a direct-stream source. |
| `INFINITERRA_TSUKIHIME_URL` | no | `https://api.tsukihime.org` | TsukiHime API used as an anime torrent source. |
| `INFINITERRA_STREMTHRU_URL` | no | official | Default StremThru endpoint. Per-config services can point elsewhere; private-IP targets rejected unless `allow_private_upstreams`. |
| `INFINITERRA_DMM_ENABLED` | no | `false` | Enable the DMM hashlist for P2P discovery (git-incremental updates). |
| `INFINITERRA_DMM_ZIP` | no | unset | Seed DMM from a local zip instead of git clone (one-time import). |
| `INFINITERRA_FLARESOLVERR_URL` | no | unset | FlareSolverr endpoint (e.g. `http://flaresolverr:8191`) — solves Cloudflare-blocked indexers. Env-only, never user-configurable. |
| `INFINITERRA_CF_COOKIES` | no | unset | Manual `domain=ua|cookie` lines for Cloudflare-bypassed indexers (alternative to FlareSolverr). |
| `INFINITERRA_CF_BROWSER` | no | unset | Read `cf_clearance` from a local Firefox profile's cookies.sqlite (read-only access). |
| `INFINITERRA_STAGING_DIR` | no | `~/infiniterra-staging` | Disk dir for NZB/RAR extraction staging. Docker: `/app/rar-tmp`. Must NOT be tmpfs for large archives. |
| `INFINITERRA_UPSTREAM_TIMEOUT` | no | `15` | Per-upstream HTTP timeout (seconds). |
| `INFINITERRA_HTTP_USER_AGENT` | no | `InfiniTerra/<ver>` | Outbound UA for scraper/metadata calls. |
| `INFINITERRA_PROXY_URL` | no | unset | Route outbound HTTP through a proxy. |
| `INFINITERRA_ALLOW_PRIVATE_UPSTREAMS` | no | `false` | Dev escape-hatch: permits private/loopback upstream URLs (disable SSRF guard). **Never enable in production.** |

## Files the app needs

| Path | Purpose | Permissions |
|---|---|---|
| `.infiniterra-secret` | Fernet key material (auto-generated on first run if absent) | `600` |
| `deploy/.env` | All variables above | `600` |
| `data/` | DMM db, runtime state | uid-1000 writable |
| `deploy/rar-tmp` | Extraction staging | uid-1000 writable |

## Per-user config (the `/configure` page)

Everything else is per-config-token, not per-server: scraper sources, debrid
services + keys, NNTP providers, indexers (Torznab/Newznab), filters, result
limits, resolution orders, formatters, device presets, Easynews. Configs are
encrypted into the manifest URL itself — no server-side user accounts.

## FlareSolverr (optional companion)

```yaml
flaresolverr:
  image: ghcr.io/flaresolverr/flaresolverr:v3.3.21
  networks: [internal]
  environment: { LOG_LEVEL: warning, CAPTCHA_SOLVER: none }
  deploy: { resources: { limits: { memory: 1G } } }
  security_opt: [ no-new-privileges ]
  cap_drop: [ ALL ]
```

Solves are cached per-domain and shared across all users — one solve serves
everyone until Cloudflare rotates it.

## Manifest URLs + inline edits

`POST /api/config` mints a short config id — manifests look like
`https://host/JqFMTeA6pkDe/manifest.json` (12 chars). Configs persist in
`data/cfgs/` so the same URL survives restarts — **back up `data/cfgs/`**
with the rest of `data/` when migrating hosts.

Stremio's Configure button opens `/{id}/configure`, which loads the stored
config (API keys/passwords masked as `__it_keep__` — leaving them untouched
preserves the stored values) and saves edits back to the **same** manifest
URL. No reinstall needed after changes.

Long encrypted-token manifests still resolve — anything minted before this
feature or by third-party tools keeps working.
