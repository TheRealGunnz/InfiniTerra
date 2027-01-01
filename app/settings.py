import os
from functools import lru_cache
from pathlib import Path

from cryptography.fernet import Fernet
from pydantic_settings import BaseSettings, SettingsConfigDict


def _persisted_secret() -> str:
    """Stable encryption key across restarts — without it every restart
    invalidates all existing config tokens. Generated once, stored in
    .infiniterra-secret (env var INFINITERRA_SECRET_KEY overrides)."""
    path = Path(os.environ.get("INFINITERRA_SECRET_FILE") or ".infiniterra-secret")
    env = os.environ.get("INFINITERRA_SECRET_KEY", "").strip()
    if path.is_dir():
        raise RuntimeError(".infiniterra-secret is a DIRECTORY — mount the "
                           "real file or a new key is generated every restart "
                           "and all config URLs break")
    try:
        k = path.read_text().strip()
        if k:
            return k
    except OSError:
        pass
    k = env or Fernet.generate_key().decode()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(k)
    except OSError:
        pass
    return k


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="INFINITERRA_", extra="ignore")

    secret_key: str = _persisted_secret()

    base_url: str = "http://localhost:8000"
    # the live Cows addon the Fan Favorite option passes through to
    cows_url: str = "https://cows.infiniterra.live"
    # the landing page status the Fan Favorite indicators read
    status_url: str = "https://infiniterra.live/api/status"

    knaben_url: str = "https://api.knaben.org"
    kimcartoon_url: str = "https://kimcartoon.com.co"
    wcotv_url: str = "https://www.wco.tv"
    anipm_url: str = "https://anipm.pk"
    miruro_url: str = "https://miruro.cx"
    tpb_url: str = "https://thepiratebay.foundation"
    yts_url: str = "https://yts.bz"
    eztv_url: str = "https://eztvx.to"
    nyaa_url: str = "https://nyaa.si"
    animetosho_url: str = "https://feed.animetosho.net"
    tokyotosho_url: str = "https://www.tokyotosho.info"
    subsplease_url: str = "https://subsplease.org"
    nekobt_url: str = "https://nekobt.to"
    torrentclaw_url: str = "https://torrentclaw.to"
    torrentclaw_api_key: str | None = None
    cometnet_enabled: bool = False
    # API of a CometNet node that runs as its own service. When set, the
    # built-in node stays off and the other cometnet_* settings are unused.
    cometnet_url: str | None = None
    cometnet_bootstrap_nodes: list[str] = []
    cometnet_peers: list[str] = []
    cometnet_listen_port: int = 8765
    cometnet_advertise_url: str | None = None
    cometnet_node_alias: str | None = None
    cometnet_max_peers: int = 50
    cometnet_mode: str = "full"
    cometnet_keys_dir: str = "data/cometnet"
    cometnet_key_password: str | None = None
    cometnet_join: list[str] = []
    cometnet_trusted_pools: list[str] = []
    stremthru_url: str = "https://stremthru.13377001.xyz"
    torrentio_url: str = "https://torrentio.strem.fun"
    peerflix_url: str = "https://addon.peerflix.mov"
    # IlCorsaroViola (stremio-italia.eu): its database of ~4.8M torrents
    ilcorsaroviola_url: str = "https://icv.stremio-italia.eu"
    tgx_url: str = "https://torrentgalaxy.net"
    bitsearch_url: str = "https://bitsearch.eu"
    torrentdownloads_url: str = "https://www.torrentdownloads.pro"
    torlock_url: str = "https://torlock.com"
    extto_url: str = "https://extto.org"
    torrentz_url: str = "https://torrentz.cc"
    kickass_url: str = "https://katcr.to"
    limetorrents_url: str = "https://www.limetorrents.fun"
    uindex_url: str = "https://uindex.org"
    bt4g_url: str = "https://bt4gprx.com"
    rutor_url: str = "https://rutor.is"
    torrentcsv_url: str = "https://torrents-csv.com"
    sktorrent_url: str = "https://sktorrent.eu"
    tamilmv_url: str = "https://www.1tamilmv.nl"
    onelou_url: str = "https://www.1lou.me"
    pepetorrent_url: str = "https://portail.pepetorrent.org"
    pepetorrent_api_key: str | None = None
    rutracker_url: str = "https://rutracker.org"
    rutracker_user: str | None = None
    rutracker_pass: str | None = None
    extremlym_url: str = "https://extremlymtorrents.ws"
    extremlym_user: str | None = None
    extremlym_pass: str | None = None
    nnmclub_url: str = "https://nnmclub.to"
    megapeer_url: str = "https://megapeer.vip"
    bitru_url: str = "https://bitru.org"
    aniliberty_url: str = "https://aniliberty.top"
    pelispanda_url: str = "https://pelispanda.org"
    lamovie_url: str = "https://lamovie.org"
    cinecalidad_url: str = "https://www.cinecalidad.am"
    mejortorrent_url: str = "https://www48.mejortorrent.eu"
    mediafusion_url: str = "https://mediafusionfortheweebs.midnightignite.me"
    # Torrentio mirrors: asked only when torrentio_url fails (pipeline)
    torrentio_np_url: str = "https://torrentio.notprod.fyi"
    torrentio_ru_url: str = "https://torrentio.stremio.ru"
    meteor_url: str = "https://meteorfortheweebs.midnightignite.me"
    comet_url: str = "https://comet.feels.legal"
    stremthru_torz_url: str = "https://stremthru.13377001.xyz/stremio/torz"
    cauldron_url: str = "https://cauldron.forthewizards.uk"
    orion_url: str = "https://5a0d1888fa64-orion.baby-beamup.club"
    # the host's own Orion key: only for the status check (one link a check),
    # never for users' searches, which use their own key
    orion_api_key: str | None = None
    # the host's own FebBox client (febbox.com/open/clients): only for the
    # status check, never for users' searches, which use their own login
    febbox_secret_client_id: str | None = None
    febbox_client_secret: str | None = None
    # shared with the Gunnz bot: only it may start source checks
    status_token: str | None = None
    hdhub_url: str = "https://hdhub.thevolecitor.qzz.io"
    # the local provider runner (~/infiniterra-providers), see scrapers/runner.py
    providers_url: str = "http://127.0.0.1:52031"
    tsukihime_url: str = "https://api.tsukihime.org"
    dmm_enabled: bool = False
    # DMM's lists change many times a day; each sync pulls only what changed
    dmm_max_age_hours: int = 6
    # shared answers of every source (app/searchcache.py): a database file,
    # kept up to a day, oldest dropped first past the size cap
    search_cache_path: str = "/mnt/samsung/infiniterra-cache/search.db"
    search_cache_max_gb: float = 100.0
    dmm_zip: str | None = None
    flaresolverr_url: str | None = None
    cf_cookies: str | None = None
    cf_browser: str | None = None
    therarbg_url: str = "https://therarbg.com"
    zilean_url: str = "http://localhost:8181"
    allow_private_upstreams: bool = False
    # A key to hand out to users, for the configure page's Validate buttons and
    # formatter preview. It opens nothing else; change it whenever you like.
    member_key: str | None = None
    admin_token: str | None = None
    access_team_url: str | None = None
    access_aud_tag: str | None = None
    config_ttl: int = 0
    cinemeta_url: str = "https://v3-cinemeta.strem.io"
    stremio_addons_issuer: str | None = None
    stremio_addons_signature: str | None = None
    # TMDB key for the filters that compare titles in every language and look at
    # digital release dates.
    tmdb_api_key: str | None = None
    # Wikidata has those titles without a key, but only answers programs that
    # name a contact (an address or website), so it is asked only with this set
    lookup_contact: str | None = None

    staging_dir: str = ""
    http_timeout: float = 15.0
    scrape_deadline: float = 6.0
    # when a list has a limit, torrent sources are asked this many at a time,
    # in the user's source order, until there is enough
    source_batch: int = 5
    http_user_agent: str = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) "
                            "Gecko/20100101 Firefox/132.0")


@lru_cache
def get_settings() -> Settings:
    return Settings()
