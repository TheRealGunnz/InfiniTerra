# InfiniTerra

Self-hosted torrent-scraping **Stremio addon** with debrid resolution.
InfiniTerra searches public indexers (and optional self-hosted ones) for
torrents matching what you're watching, checks your debrid services for cached
copies, and hands Stremio instant HTTPS streams — no P2P swarm involved at
playback.

## Features

- **Debrid services** — Torbox, Real-Debrid, AllDebrid, Premiumize,
  Debrid-Link, Offcloud, Debrider, Deepbrid, put.io, Torrin, and PikPak via
  StremThru. Real cache checks where the API allows; preference ordering and
  per-service caps.
- **Usenet streams** — Easynews global search emits ready-to-play streams,
  plus a native NNTP engine: any NNTP provider + Newznab indexer plays through
  built-in NNTP fetch, yEnc decode, and Range-aware HTTP playback. Handles
  direct-video NZBs, stored-method RAR volumes (native streaming), and
  compressed RARs (stage → `unar` → serve).
- **Movies, series, anime** — Cinemeta + Kitsu + AniList metadata, absolute
  episode & batch matching, SeaDex lookups via `anilist:` ids.
- **Config encrypted in the URL** — your API keys never appear in plaintext;
  a persistent `.infiniterra-secret` file keeps config tokens valid across
  restarts.
- **Configure webapp** at `/configure` — debrid keys, indexers, deep filters,
  TV/device presets, result caps, formatters, ordering.
- **Works as an AIOStreams source** — the bare `/manifest.json` emits raw
  `infoHash`/`sources` streams for AIOStreams Service Wrap to resolve.

## Quick start

```bash
python3 -m venv .venv && .venv/bin/pip install -e .
INFINITERRA_BASE_URL="http://localhost:8000" \
  .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **http://localhost:8000/configure**, fill in your debrid API key(s),
pick indexers, hit **Generate**, install the manifest URL in Stremio.

## Documentation

| Doc | Contents |
|---|---|
| [docs/SETUP-LINUX.md](docs/SETUP-LINUX.md) | Debian/Ubuntu + Fedora/RHEL, Docker and bare-Python paths, systemd unit |
| [docs/SETUP-MACOS.md](docs/SETUP-MACOS.md) | Docker Desktop and Homebrew paths, launchd plist |
| [docs/SETUP-WINDOWS.md](docs/SETUP-WINDOWS.md) | Docker Desktop + bare Python (winget), PowerShell commands |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | Every environment variable, file, and FlareSolverr companion setup |
| [deploy/DEPLOY.md](deploy/DEPLOY.md) | Production deployment, Cloudflare Tunnel, migration, hardening |

**Before any non-localhost deployment:** set `INFINITERRA_ADMIN_TOKEN` —
`/api/*` is gated by it and refuses to serve publicly without it (503).

The bare `http://localhost:8000/manifest.json` also installs — raw
torrent-source mode for AIOStreams, no debrid.

## Docker

```bash
cp .env.example .env          # then fill in the values below
docker compose up -d --build

# with optional Zilean + Jackett services:
docker compose --profile indexers up -d --build
```

Generate a persistent secret key:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

## Environment variables

All variables use the `INFINITERRA_` prefix and live in `.env` (copy
`.env.example`). Server-wide defaults — per-user overrides exist on the
configure page where noted.

| Var | Default | Purpose |
|---|---|---|
| `INFINITERRA_SECRET_KEY` | `.infiniterra-secret` file | Encryption key for config tokens. Set explicitly on public hosting; tokens break if it changes. |
| `INFINITERRA_BASE_URL` | `http://localhost:8000` | Public base used to build manifest/playback URLs. |
| `INFINITERRA_ALLOW_PRIVATE_UPSTREAMS` | `true` | Set `false` on public hosting — strict SSRF validation on user-supplied upstream URLs (zileanUrl, indexerManager). |
| `INFINITERRA_FLARESOLVERR_URL` | — | e.g. `http://localhost:8191/v1` — routes Cloudflare-challenged indexers through FlareSolverr. |
| `INFINITERRA_CF_BROWSER` | — | `firefox` — reads `cf_clearance` from your live Firefox cookie store (`cookies.sqlite`, read-only). Stays fresh automatically whenever you visit the challenged site in Firefox. |
| `INFINITERRA_CF_COOKIES` | — | Pasted `cf_clearance` cookies for non-Firefox setups: `domain~useragent~cookie`, comma-separated. The cookie is bound to your IP and the exact UA that solved it; paste a fresh one when it expires. |
| `INFINITERRA_TORRENTCLAW_API_KEY` | — | Server-wide TorrentClaw key (free at torrentclaw.com → profile → API key). Per-user key on the configure page takes precedence. |
| `INFINITERRA_*_URL` | varies | Indexer URL overrides — every provider domain is env-overridable (`INFINITERRA_NYAA_URL`, `INFINITERRA_TGX_URL`, `INFINITERRA_BT4G_URL`, …) for mirrors/blocked ISPs. |

### CometNet — P2P metadata network

Shares torrent **metadata** (hash, title, size — never files) between
Comet/InfiniTerra instances via signed gossip, protocol-compatible with
Comet's CometNet (SECP256K1 + MsgPack over WebSocket, v1.0).

| Var | Default | Purpose |
|---|---|---|
| `INFINITERRA_COMETNET_ENABLED` | `false` | Start the node. |
| `INFINITERRA_COMETNET_BOOTSTRAP_NODES` | `[]` | JSON list of public entry points, e.g. `'["wss://node.example:8765"]'`. Find them in the Comet community. |
| `INFINITERRA_COMETNET_PEERS` | `[]` | JSON list of manual `ws://`/`wss://` peers (your other instances, trusted friends). |
| `INFINITERRA_COMETNET_LISTEN_PORT` | `8765` | Port advertised to peers (used if you also run a standalone ws listener). |
| `INFINITERRA_COMETNET_ADVERTISE_URL` | — | Your public ws URL — required to accept inbound connections through a proxy. Inbound peers also reach `/cometnet/ws` on the main port. |
| `INFINITERRA_COMETNET_NODE_ALIAS` | — | Friendly name shared with peers. |
| `INFINITERRA_COMETNET_MAX_PEERS` | `50` | Max simultaneous peers. |
| `INFINITERRA_COMETNET_MODE` | `full` | `full` = share+receive+repropagate, `consumer` = receive+repropagate, `source` = share only, `leech` = receive only. |
| `INFINITERRA_COMETNET_KEYS_DIR` | `data/cometnet` | Where the node's SECP256K1 identity lives (losing it = new node, lost reputation). |
| `INFINITERRA_COMETNET_KEY_PASSWORD` | — | Encrypt the private key on disk. |

Torrents you discover are announced to peers; torrents arriving over gossip
are signature-verified, deduplicated, stored, and queryable as the `cometnet`
scraper source (automatically added when enabled). `/cometnet/stats` shows
peer/torrent counts.

### Cloudflare — three options, in fallback order

1. **`INFINITERRA_CF_BROWSER=firefox`** — simplest; reuses the clearance your
   browser already earns (IP+UA-bound, auto-fresh on every browser visit).
2. **`INFINITERRA_CF_COOKIES`** — same mechanism, manual paste; needed for
   Chromium browsers or remote servers without a browser.
3. **`INFINITERRA_FLARESOLVERR_URL`** — headless-browser service that solves
   challenges itself; required if you're not on the machine's browser:

   ```bash
   docker run -d -p 8191:8191 ghcr.io/flaresolverr/flaresolverr:latest
   ```

## Indexers

| Provider | Notes |
|---|---|
| knaben | meta-index API |
| tpb | tpb.party + thepiratebay.foundation mirrors (apibay is degraded; thepiratebay.org is a JS shell) |
| 1337x | 1337x.tube first, classic mirrors as fallback; CF-challenged mirrors auto-skip |
| yts | yts.bz API |
| eztv | imdb_id lookups only (their API has no text search) |
| nyaa | nyaa.si RSS, anime category |
| animetosho | RSS feed |
| tokyotosho | RSS feed |
| subsplease | JSON API |
| nekobt | nekobt.to Torznab endpoint |
| seadex | curated anime; driven by anilist ids internally |
| tsukihime | anime JSON API; looked up by AniList ID, plus a title search |
| therarbg | API |
| zilean | needs a self-hosted URL (configure-page field) |
| torrentclaw | aggregator; free API key required for magnets (configure-page field or env) |
| tgx | torrentgalaxy.net HTML |
| bitsearch | bitsearch.eu |
| limetorrents | limetorrents.fun |
| uindex | Cloudflare — needs CF_BROWSER/CF_COOKIES/FlareSolverr |
| bt4g | bt4gprx.com — same CF workaround |
| rutor | HTML |
| torrentdownloads | torrentdownloads.pro RSS |
| torlock | official Torznab API (`/torznab/api`, no key) |
| extto | extto.org (ext.to is CF'd) |
| torrentz | torrentz.cc meta-index |
| kickass | kickasstorrents.to |
| torrentio / torrentsdb / peerflix / mediafusion / meteor | other Stremio addons as sources |
| comet / stremthru_torz / cauldron | other Stremio addons as sources, set up for torrent results without a debrid key |
| orion | Orion addon; each user's own Orion key required (configure-page field) |
| kimcartoon / wcotv / anipm / hdhub | direct streams, played from the host without torrents or debrid |
| indexerManager | any Jackett/Prowlarr Torznab endpoint — 500+ indexers incl. private trackers (URL + key fields on the configure page) |
| addonSources | any extra `name\|url` addon exposing `/stream/{type}/{id}.json` |

## Configure page (`/configure`)

- **Services** — debrid API keys (per-service fields appear when selected).
- **Indexers** — checkbox list; zilean/torrentclaw reveal their required
  URL/key inputs only when enabled. Generation warns if a required field is
  empty.
- **Filters** — quality, resolution, encode, visual/audio tags, channels,
  release group, language, network, editions, stream type, service name,
  regex — each with included/excluded/preferred/required lists.
- **Ranges & limits** — size/seeders/date ranges, total results, per-indexer,
  per-release-group, per-quality, per-language, per-resolution caps.
- **Matching & dedup** — fuzzy matching strength, release-level dedup mode.
- **Sort** — reorderable sort keys (cached, service, quality, group, seeders,
  preferred, size, provider, resolution).
- **TV presets** — LG webOS, Samsung Tizen, Sony Bravia, TCL Google TV —
  populate included/excluded/preferred codec & tag lists from official specs.
- **Formatters** — named presets (Default, Google, Prism, Tamtaro, Torrentio,
  Torbox, Custom) or your own name/title template DSL.
- **Mode** — standalone (debrid streams), Usenet, raw P2P/AIOStreams output.

## How it works

```
Stremio ─► /{secret}/stream/{type}/{imdb|S:E}.json
            │
            ├─ decrypt config → metadata (title/year)
            ├─ fan out: enabled scrapers (async, per-scraper timeout)
            ├─ parse titles → match title/year + S/E → dedupe by infoHash
            ├─ filters: resolutions, excluded qualities, ranges, caps
            ├─ debrid cache-check (batched) → emit ⚡cached / ⏳uncached / P2P

Playback ─► /{secret}/playback/{svc}/{hash}/{fileIdx}
            └─ find/add magnet → select file → unrestrict → 302 provider CDN
```

Config is a `UserConfig` JSON → Fernet-encrypted → path segment. Nothing is
stored server-side; the URL *is* the credential — treat it like a password.

## Notes & caveats

- **Optional binaries for the NNTP engine** (already in the Docker image):
  `unar` enables compressed-RAR playback; `par2cmdline` enables PAR2 repair of
  incomplete posts. Without them those paths degrade gracefully.
- **Real-Debrid** removed its instant-availability API (Nov 2024) — streams
  show `⏳RD`; cached magnets still resolve instantly at click time.
- Stremio only accepts non-HTTPS addon URLs on localhost/desktop. For remote
  self-hosting put InfiniTerra behind a TLS reverse proxy.
- `scripts/resolve_debug.py` traces a debrid resolve step-by-step for support.
- Indexers scrape public sources only; what you watch is your responsibility.

## License

Copyright (C) 2026 TheRealGunnz

InfiniTerra is free software: you can redistribute it and/or modify it under
the terms of the GNU Affero General Public License as published by the Free
Software Foundation, version 3. If you run a modified version as a network
service, you must make its source available to its users. See
[LICENSE](LICENSE) for the full terms.
