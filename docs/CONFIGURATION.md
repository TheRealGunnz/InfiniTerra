# InfiniTerra settings

Settings go in `.env` next to `docker-compose.yml` (copy `.env.example`).
Each one starts with `INFINITERRA_`. Restart the server after changing them:
`docker compose up -d`.

Everything a user picks on the configure page (services, keys, sources,
filters, formatter, playback) is saved with their configuration, not here.

## The ones you need

| Setting | What it does |
|---|---|
| `INFINITERRA_BASE_URL` | The address people reach the server at. Install links are built from it. `http://localhost:8000` for this computer only, `https://your.domain` when public. |
| `INFINITERRA_ADMIN_TOKEN` | Your own password for the admin API. With it unset, the server only answers admin requests from itself, and refuses them entirely when `BASE_URL` isn't local. |
| `INFINITERRA_MEMBER_KEY` | The access key for the configure page. It is needed to make a new configuration and to check service keys. Change it whenever you like: existing installs keep working. |

## Going public

| Setting | What it does |
|---|---|
| `TUNNEL_TOKEN` | The Cloudflare Tunnel token, for `docker compose --profile tunnel`. (No `INFINITERRA_` in front.) |
| `INFINITERRA_PORT` | Docker only: the address and port the server listens on. Default `127.0.0.1:8000` (this computer only). |
| `INFINITERRA_ACCESS_TEAM_URL` | Optional: a Cloudflare Access team address. Access logins then also count as admin. |
| `INFINITERRA_ACCESS_AUD_TAG` | The Access application's AUD tag, needed with the team address. |
| `INFINITERRA_STREMIO_ADDONS_ISSUER` | For a listing on stremio-addons.net: the issuer it gives you (`https://stremio-addons.net`). |
| `INFINITERRA_STREMIO_ADDONS_SIGNATURE` | The signature it gives you. Both are added to every manifest. |

## Sources

| Setting | What it does |
|---|---|
| `INFINITERRA_FLARESOLVERR_URL` | A FlareSolverr or Byparr address, for the sites behind Cloudflare checks. With Docker's `solver` profile: `http://flaresolverr:8191/v1`. |
| `INFINITERRA_CF_BROWSER` | `firefox`: reuse the Cloudflare pass of a Firefox profile on the same computer instead. |
| `INFINITERRA_CF_COOKIES` | Or paste Cloudflare passes yourself: `domain~useragent~cookie`, comma-separated. |
| `INFINITERRA_TORRENTCLAW_API_KEY` | A TorrentClaw key for users who don't set their own. |
| `INFINITERRA_TMDB_API_KEY` | A TMDB key for users who don't set their own. It lets title matching use titles in every language and find digital release dates. |
| `INFINITERRA_LOOKUP_CONTACT` | A web or mail address. Wikidata only answers programs that name one; with it set, title matching also asks Wikidata. |
| `INFINITERRA_ZILEAN_URL` | The Zilean server used when a user picks Zilean without their own address. |
| `INFINITERRA_STREMTHRU_URL` | The default StremThru server. |
| `INFINITERRA_DMM_ENABLED` | `true` to download and search the DMM hashlist (about 2 GB). |
| `INFINITERRA_DMM_MAX_AGE_HOURS` | How often the hashlist is refreshed. Default `24`. |
| `INFINITERRA_ALLOW_PRIVATE_UPSTREAMS` | `true` lets users point Zilean, Jackett/Prowlarr, NzbDAV, AltMount or StremThru at addresses on your home network. Only for a server nobody else uses. |
| `INFINITERRA_<SOURCE>_URL` | Every source's address can be changed, for mirrors or blocked domains: `INFINITERRA_NYAA_URL`, `INFINITERRA_TPB_URL`, `INFINITERRA_TGX_URL`, `INFINITERRA_TORRENTIO_URL` and so on. |
| `INFINITERRA_COWS_URL` | The Cows addon the Fan Favorite option passes through to. Default `https://cows.infiniterra.live`. |

## CometNet

CometNet shares torrent details (never files) between Comet and InfiniTerra
servers. It is off by default.

| Setting | What it does |
|---|---|
| `INFINITERRA_COMETNET_ENABLED` | `true` to take part. |
| `INFINITERRA_COMETNET_URL` | The address of a CometNet node you run separately. When set, InfiniTerra uses it instead of its own node. |
| `INFINITERRA_COMETNET_BOOTSTRAP_NODES` | Public nodes to join, as a JSON list: `["wss://node.example"]`. |
| `INFINITERRA_COMETNET_PEERS` | Nodes you always connect to, as a JSON list. |
| `INFINITERRA_COMETNET_ADVERTISE_URL` | Your public `wss://` address, to accept connections from others (they reach `/cometnet/ws`). |
| `INFINITERRA_COMETNET_NODE_ALIAS` | A name shown to other nodes. |
| `INFINITERRA_COMETNET_MAX_PEERS` | Default `50`. |
| `INFINITERRA_COMETNET_MODE` | `full` (share and receive), `consumer` (receive and pass on), `source` (share only) or `leech` (receive only). |
| `INFINITERRA_COMETNET_KEY_PASSWORD` | Encrypts the node's private key on disk. |

## Other

| Setting | What it does |
|---|---|
| `INFINITERRA_SECRET_KEY` | The key that signs playback links. Normally made and kept for you (in the Docker volume, or `.infiniterra-secret`). |
| `INFINITERRA_HTTP_TIMEOUT` | Seconds to wait for one service or site. Default `15`. |
| `INFINITERRA_SCRAPE_DEADLINE` | Seconds a search waits for sources before answering. Default `6`. |
| `INFINITERRA_STAGING_DIR` | Where RAR Usenet releases are unpacked. Must be on disk, not in memory. |

## Where things are kept

Configurations are saved in `data/cfgs/` (the `infiniterra-data` Docker
volume), one file each. Back it up to keep everyone's install links working
when you move servers. `data/` also holds the DMM hashlist and the CometNet
identity.
