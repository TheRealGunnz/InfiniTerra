import asyncio
import json
import logging
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .cache import TTLCache
from .settings import get_settings

log = logging.getLogger("infiniterra.sources")
_FILE = Path("data/source-status.json")
SLOW = 20
PATIENCE = 35
_PING = 20
REST_OK = 2 * 3600
REST_FAILED = 30 * 60 - 5 * 60
from .scrapers.sitereaders import ANITUBE, GNULA, RETRO
from .scrapers.streamhub import BASE as STREAMHUB_BASE
from .scrapers.x1337x import _MIRRORS as X1337X_MIRRORS

T, A, D = "Torrents", "Torrent addons", "Direct streams"
from .scrapers.runner import RUNNER as _RUNNER
from .scrapers.streamhub import ANIME as _SH_ANIME, GROUPS as _GROUPS, STREAMHUB as _STREAMHUB
SOURCES = {
    "knaben": ("Knaben", T), "tpb": ("The Pirate Bay", T),
    "therarbg": ("TheRARBG", T), "tgx": ("TorrentGalaxy", T),
    "eztv": ("EZTV", T), "yts": ("YTS", T), "x1337x": ("1337x", T),
    "bitsearch": ("Bitsearch", T), "limetorrents": ("LimeTorrents", T),
    "uindex": ("UIndex", T), "bt4g": ("BT4G", T), "rutor": ("Rutor (Russian)", T),
    "torrentdownloads": ("TorrentDownloads", T), "torlock": ("Torlock", T),
    "extto": ("ExtTo", T), "torrentz": ("Torrentz", T),
    "kickass": ("Kickass Torrents", T), "torrentcsv": ("Torrents-CSV", T),
    "extremlym": ("ExtremlymTorrents", T),
    "sktorrent": ("SkTorrent (Czech/Slovak)", T), "tamilmv": ("1TamilMV (Indian)", T),
    "onelou": ("1lou (Chinese)", T),
    "pepetorrent": ("Pepetorrent (French)", T),
    "nnmclub": ("NNM-Club (Russian)", T), "rutracker": ("Rutracker (Russian)", T),
    "megapeer": ("MegaPeer (Russian)", T), "bitru": ("Bitru (Russian)", T),
    "aniliberty": ("AniLiberty (Russian anime)", T),
    "pelispanda": ("PelisPanda (Spanish)", T), "cinecalidad": ("Cinecalidad (Latino)", T),
    "lamovie": ("LaMovie (Latino)", T),
    "mejortorrent": ("MejorTorrent (Spanish)", T), "nyaa": ("Nyaa", T),
    "animetosho": ("AnimeTosho", T), "tokyotosho": ("TokyoTosho", T),
    "subsplease": ("SubsPlease", T), "nekobt": ("nekoBT", T),
    "seadex": ("SeaDex", T), "tsukihime": ("TsukiHime", T),
    "zilean": ("Zilean", T), "torrentclaw": ("TorrentClaw", T),
    "dmm": ("DMM Hashlists", T), "cometnet": ("CometNet", T),
    "comet": ("Comet", A), "torrentio": ("Torrentio", A),
    "peerflix": ("Peerflix", A), "ilcorsaroviola": ("IlCorsaroViola (Italian)", A),
    "meteor": ("Meteor", A), "mediafusion": ("MediaFusion", A),
    "stremthru_torz": ("StremThru Torz", A), "cauldron": ("Cauldron", A),
    "orion": ("Orion", A),
    "kimcartoon": ("KimCartoon (anime)", D), "wcotv": ("WCO", D),
    "anipm": ("AniPM", D), "miruro": ("Miruro (anime)", D), "hdhub": ("HdHub", D),
    "plex": ("Plex (free, with ads)", D), "atlantic": ("Atlantic", D),
    "febbox": ("FebBox", D),
    **{n: (label, D) for n, (label, _) in _RUNNER.items()},
    **{sid: (name if lang == "English" else f"{name} ({lang})",
             D if head == "English" else head)
       for head, rows in _GROUPS.items() for sid, name, _, lang in rows},
}
NEEDS_KEY = {"torrentclaw", "orion", "febbox"}
HOST_KEY = {"pepetorrent", "rutracker", "extremlym"}


def paused(name: str) -> bool:
    s = get_settings()
    own = {"torrentclaw": s.torrentclaw_api_key, "orion": s.orion_api_key,
           "febbox": s.febbox_secret_client_id and s.febbox_client_secret,
           "pepetorrent": s.pepetorrent_api_key,
           "rutracker": s.rutracker_user and s.rutracker_pass and s.flaresolverr_url,
           "extremlym": s.extremlym_user and s.extremlym_pass}
    return name in NEEDS_KEY | HOST_KEY and not own.get(name)

_SITES = {
    "tpb": ("https://apibay.org",), "seadex": ("https://seadex.moe",),
    "x1337x": tuple(f"https://{d}" for d in X1337X_MIRRORS),
    "plex": ("https://watch.plex.tv",), "febbox": ("https://api.febbox.com",), "atlantic": ("https://atlantic.bz",),
    "4khdhub": ("https://4khdhub.lol",), "moviesdrives": ("https://new5.moviesdrive.cyou",),
    "hdhub4u": ("https://new19.hdhub4u.cl",), "cinejoy": ("https://api.wing.st",),
    "vidrock": ("https://vidrock.net",), "anikoto": ("https://anikoto.cz",),
    "reanime": ("https://reanime.to",),
    "kisskh": ("https://kisskh.do", "https://kisskh.co", "https://kisskh.id"),
    "cs-gnulahd": (GNULA,), "cs-retrotve": (RETRO,), "anitube": (ANITUBE,),
}


def sites(name: str) -> tuple[str, ...]:
    if name in _SITES:
        return _SITES[name]
    if name in _STREAMHUB:
        return (STREAMHUB_BASE,)
    s = get_settings()
    url = getattr(s, f"{name}_url", None)
    return (url,) if url else ()


_rows: dict[str, dict] | None = None
_checking: dict[str, asyncio.Task] = {}
_limit = asyncio.Semaphore(6)


def _load() -> dict[str, dict]:
    global _rows
    if _rows is None:
        try:
            _rows = {k: v for k, v in json.loads(_FILE.read_text()).items()
                     if k in SOURCES}
        except (OSError, ValueError, AttributeError):
            _rows = {}
    return _rows


def _record(name: str, ok: bool, took: float, detail: str = "",
            timed_out: bool = False) -> None:
    rows = _load()
    rows[name] = {"ok": ok, "checkedAt": int(time.time() * 1000),
                  "took": int(took * 1000), "slow": timed_out or took >= SLOW,
                  "detail": re.sub(r"https?://([^\s/]+)\S*", r"\1", detail)[:160]}
    try:
        _FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows))
        tmp.replace(_FILE)
    except OSError as e:
        log.warning("could not save the source status: %s", e)


async def local(name: str) -> tuple[bool, str]:
    if name == "dmm":
        def filled():
            from . import dmm
            conn = dmm._db()
            try:
                return conn.execute("SELECT max(rowid) FROM dmm").fetchone()[0]
            finally:
                conn.close()
        ok = bool(await asyncio.to_thread(filled))
        return ok, "The library is ready" if ok else "The library is still empty"
    from .cometnet import get_node, remote
    try:
        if remote.remote_url():
            async with httpx.AsyncClient() as client:
                d = await remote.stats(client)
        else:
            node = get_node()
            d = node.stats() if node else {"peers": 0, "torrents": 0}
    except (httpx.HTTPError, ValueError):
        return False, "The CometNet node isn't answering"
    return d["peers"] > 0, f"{d['peers']} peers · {d['torrents']:,} torrents"


async def _answers(client: httpx.AsyncClient, url: str) -> str:
    u = urlsplit(url)
    try:
        async with client.stream("GET", f"{u.scheme}://{u.netloc}/") as r:
            challenged = "cf-mitigated" in r.headers
            return "" if r.status_code < 500 or challenged else f"HTTP {r.status_code}"
    except httpx.TimeoutException:
        return "It isn't answering in time"
    except (httpx.HTTPError, ValueError):
        return "Can't connect"


_pinged = TTLCache(ttl=300, maxsize=256)


async def ping(name: str) -> tuple[bool, str]:
    urls = list(sites(name))
    if not urls:
        return False, "No address is set for it"
    async with httpx.AsyncClient(
            follow_redirects=True, timeout=httpx.Timeout(_PING, connect=10),
            headers={"User-Agent": get_settings().http_user_agent}) as client:
        async def one(url):
            task = _pinged.get(url)
            if task is None:
                task = asyncio.ensure_future(_answers(client, url))
                _pinged.put(url, task)
            return await asyncio.shield(task)
        why = ""
        for url in urls:
            why = await one(url)
            if not why:
                break
        if not why and name in _RUNNER:
            own = f"{get_settings().providers_url}/{name}/manifest.json"
            why = await _answers(client, own) and "InfiniTerra's source runner is down"
    return not why, why


async def _febbox() -> tuple[bool, str]:
    from . import febbox
    s = get_settings()
    login = febbox.Login(s.febbox_secret_client_id, s.febbox_client_secret)
    try:
        async with httpx.AsyncClient(timeout=_PING) as client:
            await febbox.call(client, login, "file_list", parent_id=0, page=1,
                              pagelimit=1, order="update_desc")
    except febbox.FebBoxError as e:
        return False, str(e)
    return True, ""


async def _search(name: str) -> None:
    async with _limit:
        began = time.monotonic()
        ok, detail = await (local(name) if name in ("dmm", "cometnet")
                            else _febbox() if name == "febbox" else ping(name))
        _record(name, ok, time.monotonic() - began, "" if ok else detail,
                detail == "It isn't answering in time")


def available(name: str) -> bool:
    s = get_settings()
    return name in SOURCES and (name != "dmm" or s.dmm_enabled) \
        and (name != "cometnet" or s.cometnet_enabled)


def every_provider() -> list[str]:
    s = get_settings()
    zilean = bool(s.zilean_url and "localhost" not in s.zilean_url)
    return [n for n in SOURCES if available(n) and n not in NEEDS_KEY
            and not (n in HOST_KEY and paused(n)) and (n != "zilean" or zilean)]


LANGUAGE = {
    "onelou": "Chinese", "sktorrent": "Czech/Slovak",
    "pepetorrent": "French", "tamilmv": "Indian",
    "cinecalidad": "Latino", "lamovie": "Latino",
    "rutor": "Russian", "nnmclub": "Russian", "megapeer": "Russian", "bitru": "Russian",
    "rutracker": "Russian", "aniliberty": "Russian",
    "pelispanda": "Spanish", "mejortorrent": "Spanish",
    "ilcorsaroviola": "Italian",
    **{n: lang for n, (_, _, lang) in _STREAMHUB.items() if lang != "English"},
}
_GROUP_ORDER = {T: 0, A: 1, D: 2,
                **{head: 3 + i for i, head in enumerate(h for h in _GROUPS if h != "English")}}


def _board_order(r: dict):
    lang = LANGUAGE.get(r["id"])
    return (_GROUP_ORDER.get(r["group"], 9), lang is not None, lang or "",
            r["label"].casefold())


def statuses() -> list[dict]:
    rows = _load()
    out = [{"id": name, "label": label, "group": group, "language": LANGUAGE.get(name),
            "needsKey": paused(name), "checking": name in _checking,
            **rows.get(name, {})}
           for name, (label, group) in SOURCES.items() if available(name)]
    return sorted(out, key=_board_order)


def row(name: str) -> dict | None:
    return _load().get(name)


def start(names: list[str]) -> list[asyncio.Task]:
    out = []
    for name in dict.fromkeys(names):
        if not available(name) or paused(name):
            continue
        if name not in _checking:
            last = _load().get(name)
            rest = REST_OK if last and last["ok"] else REST_FAILED
            if last and time.time() - last["checkedAt"] / 1000 < rest:
                continue
            task = _checking[name] = asyncio.create_task(_search(name))
            task.add_done_callback(lambda _, n=name: _checking.pop(n, None))
        out.append(_checking[name])
    return out
