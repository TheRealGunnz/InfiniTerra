"""How every source is doing: the one place they are checked.

The Discord status board asks for checks here (GET /api/sources, POST
/api/sources/check) and the configure page's "Test indexers" button shows the
same results. A check is one real search with InfiniTerra's own scraper, for
something the source is certain to carry."""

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
SLOW = 20        # seconds
PATIENCE = 35
# slow but working sources get longer (KissKH takes about 30 seconds)
_PATIENCE = {"kisskh": 55}
# Only the Discord status board starts checks (POST /api/sources/check needs
# its token): every 3 hours, and 30 minutes after a failure. These are the
# least time between two checks of a source, so a restarted bot can't check
# anything twice in a row. A passed source rests 2 hours, not just under 3: one
# that passed its 30-minute retry was skipped by the next round 2.5 hours on,
# went about 6 hours unchecked and greyed out on the configure page, which
# treats 4 hours as stale (TokyoTosho, 2026-12-28)
REST_OK = 2 * 3600
REST_FAILED = 30 * 60 - 5 * 60
# sources whose checks cost something: Orion's user keys allow 100 links a
# day, and each check uses one, so it is checked every 3 hours (8 a day),
# passed or failed
REST_ALWAYS = {"orion": 3 * 3600 - 10 * 60}

T, A, D = "Torrents", "Torrent addons", "Direct streams"
from .scrapers.runner import RUNNER as _RUNNER  # noqa: E402
# id -> (name, group); the ids are the providers of a configuration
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
    **{n: (label, D) for n, (label, _) in _RUNNER.items()},
}
NEEDS_KEY = {"torrentclaw", "orion"}
# run with the server's own account (a key or a login), for everyone: in "all
# indexers" whenever the server has it
HOST_KEY = {"pepetorrent", "rutracker", "extremlym"}


def paused(name: str) -> bool:
    """A source that needs a key is checked only when the host has its own."""
    s = get_settings()
    own = {"torrentclaw": s.torrentclaw_api_key, "orion": s.orion_api_key,
           "pepetorrent": s.pepetorrent_api_key,
           "rutracker": s.rutracker_user and s.rutracker_pass and s.flaresolverr_url,
           "extremlym": s.extremlym_user and s.extremlym_pass}
    return name in NEEDS_KEY | HOST_KEY and not own.get(name)

_MOVIE = ("The Shawshank Redemption 1994", "movie", "tt0111161", None, None)
_ANIME = ("One Piece", "series", "tt0388629", None, None)
_EXAMPLES = {
    **dict.fromkeys(("nyaa", "animetosho", "tokyotosho", "subsplease",
                     "nekobt"), _ANIME),
    "seadex": ("One Piece", "anime", "anilist:21", None, None),
    "tsukihime": ("One Piece", "series", "tt0388629", 1, 1),
    "eztv": ("Breaking Bad", "series", "tt0903747", None, None),
    "tamilmv": ("Oppenheimer", "movie", "tt15398776", None, None),
    "onelou": ("Oppenheimer", "movie", "tt15398776", None, None),
    "pepetorrent": ("Intouchables", "movie", "tt1675434", None, None),
    **dict.fromkeys(("pelispanda", "cinecalidad", "mejortorrent", "lamovie"),
                    ("Oppenheimer", "movie", "tt15398776", None, None)),
    **dict.fromkeys(("nnmclub", "megapeer", "bitru", "rutracker"),
                    ("Intouchables", "movie", "tt1675434", None, None)),
    "aniliberty": ("Naruto Shippuden", "series", None, None, None),
    "kimcartoon": ("One Piece", "series", None, 1, 1),
    "wcotv": ("The Wingfeather Saga", "series", None, 4, 7),
    "anipm": ("One Piece", "series", None, 1, 1),
    "miruro": ("Frieren: Beyond Journey's End", "series", "tt22248376", 1, 1),
    # provider runner sources: something each one carries
    "moviesdrives": ("Project Hail Mary", "movie", "tt12042730", None, None),
    # titles the user checked on each site by hand (2026-12-28)
    "hdhub4u": ("Ghost Soldier", "movie", "tt38686316", None, None),
    "4khdhub": ("Ghost Soldier", "movie", "tt38686316", None, None),
    "vidrock": ("Deadpool & Wolverine", "movie", "tt6263850", None, None),
    "cinejoy": ("The Batman", "movie", "tt1877830", None, None),
    "kisskh": ("Perfect Crown", "series", "tt39333617", 1, 1),
    **dict.fromkeys(("anikoto", "reanime"), ("One Piece", "series", "tt0388629", 1, 1)),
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
                  # an address may carry a search
                  "detail": re.sub(r"https?://([^\s/]+)\S*", r"\1", detail)[:160]}
    try:
        _FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows))
        tmp.replace(_FILE)
    except OSError as e:
        log.warning("could not save the source status: %s", e)


class _Recorder(httpx.AsyncHTTPTransport):
    """Scrapers turn every problem into "no results"; this keeps the reason."""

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
    from .scrapers.miruro import MiruroScraper
    from .scrapers.kimcartoon import KimCartoonScraper
    from .scrapers.wcotv import WCOTvScraper
    s = get_settings()
    direct = {"kimcartoon": lambda: KimCartoonScraper(s.kimcartoon_url),
              "wcotv": lambda: WCOTvScraper(s.wcotv_url),
              "anipm": lambda: AniPMScraper(s.anipm_url),
              "miruro": lambda: MiruroScraper(s.miruro_url),
              "hdhub": lambda: DirectAddonScraper(
                  "hdhub", hdhub_url(s.hdhub_url), reads_kitsu=False)}
    from .scrapers.runner import RUNNER, runner_scraper
    direct.update({n: (lambda n=n: runner_scraper(n, s.providers_url)) for n in RUNNER})
    if name == "orion":
        from .scrapers.addon import AddonScraper, orion_url
        return AddonScraper("orion", orion_url(s.orion_url, s.orion_api_key, 1),
                            reads_kitsu=False)
    if name in direct:
        return direct[name]()
    if name == "torrentio":
        # the main address alone: searches fail over to the mirrors, which
        # would hide it being down
        from .scrapers.addon import AddonScraper
        return AddonScraper(name, s.torrentio_url)
    return _build_scrapers(UserConfig(providers=[name]))[0]


async def local(name: str) -> tuple[bool, str]:
    """CometNet and the DMM library are ours: no search is needed."""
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
                    timeout=httpx.Timeout(_PATIENCE.get(name, PATIENCE), connect=10),
                    headers={"User-Agent": get_settings().http_user_agent}) as client:
                found = await asyncio.wait_for(_scraper(name).search(
                    client, *_EXAMPLES.get(name, _MOVIE)), _PATIENCE.get(name, PATIENCE))
        except (asyncio.TimeoutError, httpx.TimeoutException):
            timed_out = True
        except Exception as e:
            seen.problem = seen.problem or type(e).__name__
        if not found and name == "orion" and not timed_out:
            seen.problem = await _orion_error() or seen.problem
        timed_out = not found and (timed_out or seen.problem == "timeout")
        detail = "" if found else "It isn't answering in time" if timed_out \
            else seen.problem or "The search found nothing"
        took = time.monotonic() - began
        if found and _is_direct(name):
            # finding links isn't enough: one of them has to play
            from .playcheck import any_plays
            try:
                ok, why = await asyncio.wait_for(any_plays(found), 60)
            except asyncio.TimeoutError:
                ok, why = False, "timeout"
            if not ok:
                found, detail = [], f"Finds streams, but they don't play ({why})"
        _record(name, bool(found), took, detail, timed_out)


def _is_direct(name: str) -> bool:
    from .scrapers.runner import RUNNER
    return name in ("kimcartoon", "wcotv", "anipm", "miruro", "hdhub") or name in RUNNER


async def _orion_error() -> str | None:
    """Orion answers a bad key or a used-up limit with one stream that says
    so; the search drops it, so read it here."""
    from .scrapers.addon import orion_url
    st = get_settings()
    try:
        async with httpx.AsyncClient(timeout=PATIENCE) as client:
            r = await client.get(
                f"{orion_url(st.orion_url, st.orion_api_key, 1)}/stream/movie/tt0111161.json",
                headers={"User-Agent": st.http_user_agent})
            for x in r.json().get("streams", []):
                text = str(x.get("title") or "")
                if "ERROR" in text:
                    lines = [y.strip() for y in text.split("\n") if y.strip()]
                    return "Orion: " + (lines[1] if len(lines) > 1 else "error")
    except (httpx.HTTPError, ValueError):
        return None
    return None


def available(name: str) -> bool:
    s = get_settings()
    return name in SOURCES and (name != "dmm" or s.dmm_enabled) \
        and (name != "cometnet" or s.cometnet_enabled)


def every_provider() -> list[str]:
    """What "all indexers" means today: every source this server runs, but
    not those needing the user's own key, and Zilean only with the server's
    own address."""
    s = get_settings()
    zilean = bool(s.zilean_url and "localhost" not in s.zilean_url)
    return [n for n in SOURCES if available(n) and n not in NEEDS_KEY
            and not (n in HOST_KEY and paused(n)) and (n != "zilean" or zilean)]


# the language of a source's releases, where it isn't mostly English: on the
# status board each language's sources sit together, after the general ones
LANGUAGE = {
    "onelou": "Chinese", "sktorrent": "Czech/Slovak",
    "pepetorrent": "French", "tamilmv": "Indian",
    "cinecalidad": "Latino", "lamovie": "Latino",
    "rutor": "Russian", "nnmclub": "Russian", "megapeer": "Russian", "bitru": "Russian",
    "rutracker": "Russian", "aniliberty": "Russian",
    "pelispanda": "Spanish", "mejortorrent": "Spanish",
    "ilcorsaroviola": "Italian",
}
_GROUP_ORDER = {T: 0, A: 1, D: 2}


def _board_order(r: dict):
    """Within each group: the general sources A to Z, then each language's
    sources together, the languages A to Z and their sources A to Z."""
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
    """Checks the sources that are due, in the background. Returns the running
    checks of everything asked for."""
    out = []
    for name in dict.fromkeys(names):
        if not available(name) or paused(name):
            continue
        if name not in _checking:
            last = _load().get(name)
            rest = REST_ALWAYS.get(name) or (REST_OK if last and last["ok"] else REST_FAILED)
            if last and time.time() - last["checkedAt"] / 1000 < rest:
                continue
            task = _checking[name] = asyncio.create_task(_search(name))
            task.add_done_callback(lambda _, n=name: _checking.pop(n, None))
        out.append(_checking[name])
    return out
