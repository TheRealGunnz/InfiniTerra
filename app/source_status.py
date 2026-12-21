import asyncio
import json
import logging
import re
import time
from pathlib import Path

import httpx

from .config_model import UserConfig
from .settings import get_settings

log = logging.getLogger("infiniterra.sources")
_FILE = Path("data/source-status.json")
SLOW = 20
PATIENCE = 35
REST_OK = 10 * 60
REST_FAILED = 4 * 60

T, A, D = "Torrents", "Torrent addons", "Direct streams"
SOURCES = {
    "knaben": ("Knaben", T), "tpb": ("The Pirate Bay", T),
    "therarbg": ("TheRARBG", T), "tgx": ("TorrentGalaxy", T),
    "eztv": ("EZTV", T), "yts": ("YTS", T), "x1337x": ("1337x", T),
    "bitsearch": ("Bitsearch", T), "limetorrents": ("LimeTorrents", T),
    "uindex": ("UIndex", T), "bt4g": ("BT4G", T), "rutor": ("Rutor", T),
    "torrentdownloads": ("TorrentDownloads", T), "torlock": ("Torlock", T),
    "extto": ("ExtTo", T), "torrentz": ("Torrentz", T),
    "kickass": ("Kickass Torrents", T), "nyaa": ("Nyaa", T),
    "animetosho": ("AnimeTosho", T), "tokyotosho": ("TokyoTosho", T),
    "subsplease": ("SubsPlease", T), "nekobt": ("nekoBT", T),
    "seadex": ("SeaDex", T), "tsukihime": ("TsukiHime", T),
    "zilean": ("Zilean", T), "torrentclaw": ("TorrentClaw", T),
    "dmm": ("DMM Hashlists", T), "cometnet": ("CometNet", T),
    "comet": ("Comet", A), "torrentio": ("Torrentio", A),
    "torrentio_np": ("Torrentio (notprod)", A),
    "torrentio_ru": ("Torrentio (stremio.ru)", A),
    "torrentsdb": ("TorrentsDB", A), "peerflix": ("Peerflix", A),
    "meteor": ("Meteor", A), "mediafusion": ("MediaFusion", A),
    "stremthru_torz": ("StremThru Torz", A), "cauldron": ("Cauldron", A),
    "orion": ("Orion", A),
    "kimcartoon": ("KimCartoon", D), "wcotv": ("WCO", D),
    "anipm": ("AniPM", D), "hdhub": ("HdHub", D),
}
NEEDS_KEY = {"torrentclaw", "orion"}

_MOVIE = ("The Shawshank Redemption 1994", "movie", "tt0111161", None, None)
_ANIME = ("One Piece", "series", "tt0388629", None, None)
_EXAMPLES = {
    **dict.fromkeys(("nyaa", "animetosho", "tokyotosho", "subsplease",
                     "nekobt"), _ANIME),
    "seadex": ("One Piece", "anime", "anilist:21", None, None),
    "tsukihime": ("One Piece", "series", "tt0388629", 1, 1),
    "eztv": ("Breaking Bad", "series", "tt0903747", None, None),
    "kimcartoon": ("One Piece", "series", None, 1, 1),
    "wcotv": ("Gravity Falls", "series", None, 1, 1),
    "anipm": ("One Piece", "series", None, 1, 1),
}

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


class _Recorder(httpx.AsyncHTTPTransport):
    def __init__(self):
        super().__init__()
        self.problem = ""

    async def handle_async_request(self, request):
        try:
            r = await super().handle_async_request(request)
        except httpx.TimeoutException:
            self.problem = "timeout"
            raise
        except httpx.HTTPError:
            self.problem = "Can't connect"
            raise
        if r.status_code >= 400:
            self.problem = f"HTTP {r.status_code}"
        return r


def _scraper(name: str):
    from .pipeline import _build_scrapers
    from .scrapers.addon import DirectAddonScraper, hdhub_url
    from .scrapers.anipm import AniPMScraper
    from .scrapers.kimcartoon import KimCartoonScraper
    from .scrapers.wcotv import WCOTvScraper
    s = get_settings()
    direct = {"kimcartoon": lambda: KimCartoonScraper(s.kimcartoon_url),
              "wcotv": lambda: WCOTvScraper(s.wcotv_url),
              "anipm": lambda: AniPMScraper(s.anipm_url),
              "hdhub": lambda: DirectAddonScraper(
                  "hdhub", hdhub_url(s.hdhub_url), reads_kitsu=False)}
    if name in direct:
        return direct[name]()
    return _build_scrapers(UserConfig(providers=[name]))[0]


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


async def _search(name: str) -> None:
    async with _limit:
        began = time.monotonic()
        if name in ("dmm", "cometnet"):
            ok, detail = await local(name)
            return _record(name, ok, time.monotonic() - began, "" if ok else detail)
        seen = _Recorder()
        found, timed_out = [], False
        try:
            async with httpx.AsyncClient(
                    transport=seen, follow_redirects=False,
                    timeout=httpx.Timeout(PATIENCE, connect=10),
                    headers={"User-Agent": get_settings().http_user_agent}) as client:
                found = await asyncio.wait_for(_scraper(name).search(
                    client, *_EXAMPLES.get(name, _MOVIE)), PATIENCE)
        except (asyncio.TimeoutError, httpx.TimeoutException):
            timed_out = True
        except Exception as e:
            seen.problem = seen.problem or type(e).__name__
        timed_out = not found and (timed_out or seen.problem == "timeout")
        detail = "" if found else "It isn't answering in time" if timed_out \
            else seen.problem or "The search found nothing"
        _record(name, bool(found), time.monotonic() - began, detail, timed_out)


def available(name: str) -> bool:
    s = get_settings()
    return name in SOURCES and (name != "dmm" or s.dmm_enabled) \
        and (name != "cometnet" or s.cometnet_enabled)


def statuses() -> list[dict]:
    rows = _load()
    return [{"id": name, "label": label, "group": group,
             "needsKey": name in NEEDS_KEY, "checking": name in _checking,
             **rows.get(name, {})}
            for name, (label, group) in SOURCES.items() if available(name)]


def row(name: str) -> dict | None:
    return _load().get(name)


def start(names: list[str]) -> list[asyncio.Task]:
    out = []
    for name in dict.fromkeys(names):
        if not available(name) or name in NEEDS_KEY:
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
