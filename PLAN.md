# InfiniTerra — Build Plan

Self-hostable Stremio addon that scrapes torrent indexers and resolves streams
through debrid services, modeled on Debridio / Torrentio / Comet. Includes a
`/configure` webapp that produces per-user manifest URLs.

## Reference architecture (how Debridio works)

> Status note (2026-11-28): Debridio announced shutdown today. This project
> is now a self-hosted *replacement* for a dead service, not just a study clone —
> the gap it fills is real.

- Stateless addon: `{base64_config}` is a path segment in every URL:
  `/{cfg}/manifest.json`, `/{cfg}/stream/{type}/{id}.json`
- Debridio's real config schema (from Comet's client): `api_key`, `provider`,
  `providerKey`, `disableUncached`, `maxSize`, `maxReturnPerQuality`,
  `resolutions[]`, `excludedQualities[]`
- Server-side pipeline per stream request: IMDB id → title/year → scrape
  indexers → parse/match titles → dedupe by infoHash → debrid cache check →
  filter → return streams with `url` pointing at the addon's own playback
  endpoint (`.../{infoHash}/{fileIdx}`) which lazily resolves the debrid link
  and 302-redirects to the CDN.
- Stream objects: multiline `title` (`Name.mkv\n💾 size 👤 seeds ⚙️ tracker`),
  `name` = short label + cache marker.

## Locked decisions

| Decision | Choice |
|---|---|
| Stack | Python 3.12 + FastAPI + uvicorn + httpx (async) |
| Debrid | `DebridService` ABC; Torbox first, then AllDebrid / Premiumize / EasyDebrid, Real-Debrid last (no cache-check API since Nov 2024 → optimistic addMagnet probe or DMM-presence proxy) |
| Indexers | Public APIs (Knaben, TPB/apibay, YTS, EZTV, Nyaa RSS, TheRarBg) + self-hosted Zilean + Jackett/Prowlarr Torznab passthrough |
| Config | Encrypted blob in URL (MediaFusion pattern): `POST /api/config` → Fernet/AES encrypt with server `SECRET_KEY` → `/{secret_str}/manifest.json` |

## Request pipeline (`/{secret}/stream/{type}/{id}.json`)

1. Decode + decrypt `secret` → `UserConfig` (pydantic, lru_cache)
2. Parse id: `tt...` (movie) or `tt:S:E` (series); reject non-IMDB ids
3. Cinemeta lookup → canonical title + year (cached)
4. Fan out `asyncio.gather` across enabled scrapers → `Torrent{infoHash, title, size, seeders, tracker}`
5. PTT-parse titles → `{title, year, seasons[], episodes[], resolution, codec, quality}`
   - Resolution is ALWAYS normalized, never raw-matched. Canonical enum:
     `2160p, 1440p, 1080p, 720p, 480p, 360p, unknown`. Aliases: `4k|uhd|ultra.hd`→`2160p`,
     `2k`→`1440p`, `1080i`→`1080p`; no token → `unknown`. Resolution never appears
     in indexer queries — it only post-filters parsed titles.
6. Match vs Cinemeta title+year; series require S/E or season-pack
7. Dedupe by infoHash (merge trackers, keep best seeders)
8. Apply config filters (resolutions, excludedQualities, maxSizeGB, language)
9. Batch cache-check per debrid service (≤100 hashes/call)
10. Rank: cached → resolution → seeders; cap per-resolution
11. Emit streams:
    - cached debrid → `url = /{secret}/playback/{svc}/{hash}/{fileIdx}` , `name = "InfiniTerra\n[⚡ TB+] 1080p"`, `behaviorHints = {bingeGroup, filename, videoSize}`
    - uncached (if allowed) → same url, `⏳` marker
    - P2P mode (if enabled) → `infoHash + fileIdx + sources`, `notWebReady: true`
12. Cache response (~15 min) keyed by sha256(secret + type + id)

## Module layout

```
infiniterra/
├── app/
│   ├── main.py                 # app factory, middleware, router registration
│   ├── settings.py             # env config (SECRET_KEY, indexer URLs, API keys)
│   ├── routes/
│   │   ├── stremio.py          # /manifest.json variants, /stream
│   │   ├── playback.py         # /{secret}/playback/{svc}/{hash}/{fileIdx}
│   │   ├── configure.py        # GET /configure page
│   │   └── api.py              # POST /api/config (encrypt), POST /api/validate-key
│   ├── crypto.py               # encrypt/decrypt user config (Fernet)
│   ├── config_model.py         # UserConfig pydantic model
│   ├── metadata/cinemeta.py    # IMDB→title/year lookup, cached
│   ├── scrapers/
│   │   ├── base.py             # Scraper ABC
│   │   ├── knaben.py tpb.py yts.py eztv.py nyaa.py therarbg.py
│   │   ├── zilean.py           # POST {zilean}/dmm/search
│   │   └── torznab.py          # Jackett (combined) + Prowlarr (per-indexer)
│   ├── parsing/
│   │   ├── titles.py           # PTT wrapper
│   │   └── matching.py         # title/year + S/E matching, season packs
│   ├── debrid/
│   │   ├── base.py             # check_cached(hashes), resolve(hash, file_idx, season, episode)
│   │   ├── torbox.py alldebrid.py premiumize.py easydebrid.py realdebrid.py
│   ├── pipeline.py             # orchestration steps 3–11
│   ├── cache.py                # aiosqlite TTL cache (→ Redis optional)
│   └── webapp/                 # Jinja2 template + static JS for /configure
├── tests/
├── Dockerfile
├── docker-compose.yml          # app + optional zilean + jackett + redis
├── pyproject.toml
└── PLAN.md
```

## Config schema (encrypted payload)

```json
{
  "debridServices": [{"service": "torbox", "apiKey": "..."}],
  "enableTorrent": false,
  "disableUncached": true,
  "resolutions": ["2160p","1440p","1080p","720p","480p"],  // accepts alias "4k"→2160p
  "excludedQualities": ["cam","ts","scr"],
  "maxSizeGB": 20,
  "maxReturnPerQuality": 5,
  "providers": ["knaben","zilean","tpb","yts","eztv","nyaa","therarbg"],
  "languages": ["en"],
  "sort": "cached-resolution-seeders",
  "indexerManager": {"type": "jackett|prowlarr", "url": "...", "apiKey": "..."}
}
```

## Key API details

- **Knaben v2**: `GET api.knaben.org/v2/search?q=&sf=title&t=&o=seeders&d=desc&s=150` (~0.5 rps)
- **apibay**: `GET apibay.org/q.php?q=&cat=200`
- **YTS**: `GET yts.mx/api/v2/list_movies.json?query_term={imdb}` (movies)
- **EZTV**: `GET eztvx.to/api/get-torrents?imdb_id={n}` (series, imdb only)
- **Nyaa**: `GET nyaa.si/?page=rss&q=&c=1_2` (nyaa:infoHash in RSS)
- **TheRarBg**: `GET therarbg.com/api/v1/search/?q=` or `/title/{imdb}/`
- **Zilean**: `POST {url}/dmm/search {"queryText": title}` (port 8181, self-hosted)
- **Jackett**: `GET {url}/api/v2.0/indexers/all/results/torznab/api?apikey=&t=search&q=` (also t=tvsearch&imdbid=)
- **Prowlarr**: `GET {url}/api/v1/search?query=&type=search` (X-Api-Key header)
- **Torbox**: `GET /v1/api/torrents/checkcached?hash={csv}&list_files=true`; `POST /v1/api/torrents/createtorrent`; `GET /v1/api/torrents/requestdl?token=&torrent_id=&file_id=&redirect=true`
- **AllDebrid**: `POST /v4/magnet/instant`, `POST /v4/magnet/upload`, `POST /v4/link/unlock`
- **Premiumize**: `/api/cache/check?items[]=`, `POST /api/transfer/directdl`
- **EasyDebrid**: `POST /link/lookup`, `POST /link/generate`
- **Real-Debrid**: `POST /torrents/addMagnet`, `POST /torrents/selectFiles/{id}`, `GET /torrents/info/{id}`, `POST /unrestrict/link` (no instantAvailability → probe or mark unknown)
- **Cinemeta**: `GET https://v3-cinemeta.strem.io/meta/{type}/{imdb}.json`

## Playback endpoint flow

`GET /{secret}/playback/{svc}/{hash}/{fileIdx}?s=&e=` →
service.resolve(): add magnet (or reuse existing torrent id cached by hash) →
select target file (fileIdx, else S/E match, else largest video file) →
unrestrict/requestdl → cache resolved CDN URL (TTL ~3h minus margin) → 302.

## Milestones

1. **M1 — Skeleton**: FastAPI app, crypto/config codec, manifest.json, Knaben scraper, P2P streams end-to-end in Stremio (localhost)
2. **M2 — Scraper suite**: all public-API scrapers, Cinemeta, PTT matching, dedupe/filter/rank
3. **M3 — Debrid**: ABC + Torbox + playback/302; AllDebrid/Premiumize/EasyDebrid; RD probe
4. **M4 — Webapp**: `/configure` page, key validation, encrypted config emission, `stremio://` install button
5. **M5 — Torznab + Zilean**: Jackett/Prowlarr config fields, Zilean docker-compose service
6. **M6 — Hardening**: caching layer, rate-limit politeness, tests, Dockerfile, README/demo
7. **M7 — Anime (stretch)**: accept `kitsu:` ids; kitsu.io API → romaji/en/ja
   titles + episode count (cached); optional kitsu→imdb map via Fribb/anime-lists
   JSON; new scrapers AnimeTosho + SeaDex + SubsPlease RSS; `anitopy` parser +
   absolute-episode matcher (`- 28`, `01~28`, batches). All downstream pipeline
   (dedupe/debrid/playback) reuses unchanged.

## Testing / verification

- Unit: crypto round-trip, config model, PTT corpus, matching (S/E, packs), dedupe
- Integration: recorded-response scraper tests; `/stream` snapshot for a known IMDB id
- Manual: `stremio://localhost:8000/{secret}/manifest.json` install; play movie + episode; verify 302 to debrid CDN
- Note: non-localhost Stremio installs need HTTPS — document Caddy / cloudflared option in README

## AIOStreams integration mode

AIOStreams wraps addons via a configured manifest URL, then applies its own
parse→filter→resolve→format pipeline. To let AIOStreams config supersede ours:

- `emitRawStreams` preset in config: no debrid resolution, `enableTorrent: true`,
  `disableUncached: false`, all resolutions, no caps — addon acts as pure
  scraper; AIOStreams resolves with its own debrid keys.
- Keep playback URL shape `/{secret}/playback/{svc}/{hash}/{fileIdx}`
  (hash second-to-last, like Debridio) so AIOStreams can extract
  hash/fileIdx even from resolved URLs.
- Emit Torrentio-convention titles (`💾 size 👤 seeders ⚙️ tracker`) +
  `behaviorHints.{bingeGroup,filename,videoSize}` so AIOStreams' stream
  parser picks up metadata automatically.
- `/configure` gets a one-click "AIOStreams preset" producing the permissive
  manifest URL to paste into AIOStreams.
- Always return `{"streams": []}` (never 5xx) on failures — AIOStreams treats
  addon errors as scraper failure.
- Note: AIOStreams supersedes filtering/resolution/formatting only; our
  provider/scraper set is still fixed by the pasted config.

## Explicitly out of scope (MVP)

- Meta/catalog/subtitles resources (Cinemeta already serves meta; focus on `stream`)
- Anime kitsu ids in MVP — promoted to stretch milestone M7 (see above)
- Multi-user accounts/auth — config IS the credential; add optional `CONFIG_PAGE_PASSWORD`
