# InfiniTerra

InfiniTerra is a Stremio addon you can host yourself. When you open a movie,
episode or anime in Stremio, it searches dozens of torrent sites, anime
trackers, Usenet indexers, other Stremio addons and direct-stream sites at
once. It checks which results your debrid or Usenet service can play right
away, filters and sorts them the way you set it up, and hands Stremio a short,
clean list that plays at once.

A public instance runs at **https://stremio.infiniterra.live**. Access keys
are handed out in the [InfiniTerra Discord](https://discord.gg/QuJUH68FUY).

## What it does

- **Searches everywhere at once.** General torrent sites (Knaben, The Pirate
  Bay, 1337x, YTS, EZTV, TorrentGalaxy, BitSearch, LimeTorrents and more),
  anime trackers (Nyaa, AnimeTosho, SubsPlease, SeaDex and more), other
  Stremio addons (Comet, Torrentio, MediaFusion, Meteor and more), aggregators
  (TheRARBG, Zilean, TorrentClaw, the DMM hashlist, CometNet) and direct
  streams for cartoons and anime. Your own Jackett or Prowlarr, Newznab
  indexers and any extra Stremio addon can be added too.
- **Plays through your services.** TorBox, Real-Debrid, AllDebrid,
  Premiumize, Debrid-Link, Offcloud, Debrider, EasyDebrid, Deepbrid, Torrin,
  put.io, Seedr, PikPak and StremThru for torrents. Easynews, TorBox, NzbDAV,
  AltMount, StremThru Newz or your own NNTP provider for Usenet. Without a
  service, results play peer-to-peer. Video never passes through the server:
  the player is sent straight to your service.
- **Filters, sorts and formats like AIOStreams.** Every filter AIOStreams
  has: resolutions, qualities, codecs, HDR and audio tags, languages, seeders,
  size, bitrate, age, regex, stream expressions, title, year and episode
  matching, result limits and duplicate removal. Sort orders can differ for
  movies, series, anime, cached and uncached results. Results are written
  with AIOStreams' formatter language and its presets, or your own template.
- **Gunnz Preferred Build.** One button sets up filters, sorting and playback
  for smart TVs and binge-watching: up to 9 results, 3 for each of the top
  resolutions, that start playing at once, with a direct link as the last
  fallback.
- **TV presets.** LG webOS, Samsung Tizen, Sony Bravia, TCL and Hisense
  presets remove what your TV model can't play, from the makers' own
  specifications.
- **Binge-friendly playback.** Auto-play of the next episode, "Are you still
  there?", the next episode readied on your debrid service in advance, and
  the top results readied before you click.
- **Fan Favorite.** Adds the live Cows 24/7 stream to Stremio.
- **Edits from Stremio.** The **Configure** button on the installed addon
  opens your settings to change and save, with your saved keys kept hidden.
  No reinstalling.
- **Works inside AIOStreams.** The AIOStreams preset button makes a
  configuration that returns plain torrents for AIOStreams to resolve with
  Service Wrap.

## Hosting your own server

You need:

- A computer that stays on: Windows 10 or 11, a recent macOS, or Linux.
- 2 GB of free memory and 5 GB of free disk space.
- For other devices (TVs, phones, other computers) to use it: a domain name
  on a free Cloudflare account. Stremio only accepts addon addresses that
  start with `https://`, except on the computer it runs on.

Docker is the simplest way on every system: it brings everything InfiniTerra
needs, and restarts the server whenever the computer starts.

### Step 1: Install Docker and Git

**Windows**

1. Open **PowerShell** as administrator (right-click Start, then
   **Terminal (Admin)**) and run:
   ```powershell
   winget install -e --id Docker.DockerDesktop
   winget install -e --id Git.Git
   ```
2. Restart the computer.
3. Open **Docker Desktop**, accept its terms, and let it finish starting
   (it may ask to install WSL; say yes and restart again if asked).
4. In Docker Desktop, open **Settings → General** and turn on **Start Docker
   Desktop when you sign in**.

**macOS**

1. Download Docker Desktop for your Mac (Apple chip or Intel) from
   https://www.docker.com/products/docker-desktop/, open the `.dmg` and drag
   Docker into **Applications**.
2. Open **Docker** from Applications, accept its terms and let it finish
   starting.
3. In Docker Desktop, open **Settings → General** and turn on **Start Docker
   Desktop when you sign in to your computer**.
4. Open **Terminal** and run `git --version`. If macOS offers to install the
   command line developer tools, click **Install**.

**Linux** (Debian, Ubuntu, Fedora and most others)

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo systemctl enable --now docker
sudo usermod -aG docker $USER
sudo apt install -y git        # Fedora: sudo dnf install -y git
```

Log out and back in so the `docker` group applies.

### Step 2: Download InfiniTerra

Open a terminal (PowerShell on Windows, Terminal on macOS) and run:

```bash
git clone https://github.com/TheRealGunnz/InfiniTerra.git
cd InfiniTerra
```

### Step 3: Create your settings

Copy the example settings:

```bash
cp .env.example .env           # Windows PowerShell: copy .env.example .env
```

Make two random keys by running this twice and copying each result:

```bash
docker run --rm python:3.12-slim python -c "import secrets; print(secrets.token_urlsafe(24))"
```

Open `.env` in a text editor (`notepad .env` on Windows, `open -e .env` on
macOS, `nano .env` on Linux) and fill in:

```ini
INFINITERRA_BASE_URL=http://localhost:8000
INFINITERRA_ADMIN_TOKEN=<first random key>
INFINITERRA_MEMBER_KEY=<second random key>
```

The member key is what you and your users type in before making a
configuration. The admin token is only for you.

### Step 4: Start the server

```bash
docker compose up -d --build
```

The first start takes a few minutes. Then open
**http://localhost:8000/configure** in a browser on the same computer. When
it asks for an access key, paste your member key.

To see what the server is doing: `docker compose logs -f infiniterra`
(Ctrl+C to stop watching). To stop it: `docker compose down`.

### Step 5: Set it up and install it in Stremio

1. On the **Sources** tab, add your debrid or Usenet service and its key
   (or none, for peer-to-peer), and pick where to search. **Test indexers**
   shows which ones answer.
2. Optional: on the **Filters** tab, press **Gunnz Preferred Build**, or
   pick your TV under **TV preset**.
3. Optional: choose how results look on **Formatter** and how playback
   works on **Mode**.
4. Press **Generate manifest URL**, then **Open in Stremio** (or copy the
   address into Stremio's addon search).

Later, the **Configure** button on InfiniTerra in Stremio's addon list
brings you back to your settings.

### Step 6: Make it reachable from other devices

This gives your server an `https://` address through a free Cloudflare
Tunnel, without opening any ports on your router.

1. Add your domain to a free Cloudflare account (https://dash.cloudflare.com)
   and switch its nameservers to Cloudflare's, as Cloudflare shows you.
2. In Cloudflare, open **Zero Trust → Networks → Tunnels → Create a tunnel**,
   pick **Cloudflared**, and name it `infiniterra`.
3. On the install page, copy the long token after `--token` (any of the
   commands shows it). You don't need to run the command.
4. Under **Public hostname** (called **Published application routes** in
   newer dashboards), add one: subdomain `stremio` (or anything),
   your domain, service type **HTTP**, URL `infiniterra:8000`. Save.
5. In `.env`, set:
   ```ini
   INFINITERRA_BASE_URL=https://stremio.your-domain.com
   TUNNEL_TOKEN=<the token>
   ```
6. Restart with the tunnel:
   ```bash
   docker compose --profile tunnel up -d
   ```

Your server is now at `https://stremio.your-domain.com/configure`. Make new
configurations from that address, so their install links use it too.

In Cloudflare, also worth turning on: **Security → Bots → Bot Fight Mode**,
and a rate limit rule (for example 300 requests a minute per IP).

### Optional: sites behind Cloudflare checks

A few sources (UIndex, BT4G and some mirrors) need a browser to get past
Cloudflare's checks. To include them, add this line to `.env`:

```ini
INFINITERRA_FLARESOLVERR_URL=http://flaresolverr:8191/v1
```

and start with the solver too (add `--profile tunnel` if you use the tunnel):

```bash
docker compose --profile solver up -d
```

### Updating

```bash
git pull
docker compose up -d --build
```

Configurations are kept in a Docker volume, so install links keep working
across updates and restarts.

### Without Docker (Linux and macOS)

You need Python 3.12 or newer (`sudo apt install python3 python3-venv` on
Debian or Ubuntu, `brew install python@3.12` on macOS). Optional, for RAR
Usenet releases: `unar` and `par2` (`apt install unar par2` or
`brew install unar par2`).

```bash
git clone https://github.com/TheRealGunnz/InfiniTerra.git
cd InfiniTerra
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
cp .env.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(24))"
```

Put the keys in `.env` as in Step 3, then start it:

```bash
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --env-file .env
```

For a public address, install `cloudflared` from
https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
and use `http://localhost:8000` as the tunnel's service URL in Step 6.

## Good to know

- Install links (`https://your-server/<id>/manifest.json`) are private: anyone
  holding one can stream through that configuration's services. The private
  editor link you get when saving (ending in `#edit=…`) also shows the saved
  keys.
- The access-key screen links to the InfiniTerra Discord. On your own
  server, give your users your member key yourself.
- Real-Debrid, AllDebrid and Debrid-Link no longer offer cache checks, so
  their results show as not checked; cached ones still play at once. Through
  StremThru they can be checked.
- The StremThru server you choose receives the keys you give it.
- What you watch is your responsibility.

## Documentation

| Document | What's in it |
|---|---|
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | Every setting in `.env` |
| [docs/FILTERS.md](docs/FILTERS.md) | Filters, sorting and the Gunnz Preferred Build |
| [docs/FORMATTER.md](docs/FORMATTER.md) | How results are written, and the presets |
| [docs/MODE.md](docs/MODE.md) | Auto-play, readying results and other playback options |

## Credits

The filtering, sorting and formatting are based on
[AIOStreams](https://github.com/Viren070/AIOStreams) by **Viren070**,
licensed under the GNU AGPL-3.0. Thank you.

## License

GNU Affero General Public License v3.0. See [LICENSE](LICENSE).
