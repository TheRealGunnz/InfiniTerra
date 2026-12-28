"""Sources TorrentsDB also reads (2026-12-23), each checked to work without an
account: Torrents-CSV (general, JSON API), SkTorrent (Czech/Slovak), 1TamilMV
(Indian languages, forum) and Torrent9 (French); ExtremlymTorrents, with a
throwaway account (2026-12-28); and the pacing the regional sources share. Never raise: [] on failure.
Base URLs are env-overridable (app/settings.py), as these sites move."""

import asyncio
import html as _html
import re
import time
import urllib.parse

import httpx

from .base import Scraper, Torrent, hash_from_magnet, hash_from_torrent, parse_size
from ..urlvalidate import bounded_get

_MAX_DETAIL = 6
# a season/episode code, or a year; the site searches can't take them, and the
# pipeline always asks the plain name as well
_EPISODE = re.compile(r"\bS\d{1,2}(E\d{1,3})?\b", re.I)
_YEAR = re.compile(r"\b(19|20)\d{2}\b")


# a site that answers "too many requests", or an empty page, is left alone for
# a while (its Retry-After, at least two minutes) instead of asked again; each
# limit in a row doubles the wait, up to an hour, as some sites (SkTorrent)
# keep refusing for longer than they say
_PAUSE = 120
_paused: dict[str, float] = {}
_strikes: dict[str, int] = {}
# some sites (Torrent9) send Firefox user agents empty pages
CHROME = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"}


def _host(url: str) -> str:
    return urllib.parse.urlsplit(url).netloc


def _resting(url: str) -> bool:
    return _paused.get(_host(url), 0) > time.monotonic()


def _limited(url: str, r) -> bool:
    host = _host(url)
    if r.status_code == 429 or (r.status_code == 200 and not r.content.strip()):
        try:
            asked = float(r.headers.get("retry-after") or 0)
        except ValueError:
            asked = 0
        strikes = _strikes[host] = _strikes.get(host, 0) + 1
        wait = min(max(asked, _PAUSE) * 2 ** (strikes - 1), 3600)
        _paused[host] = time.monotonic() + wait
        return True
    if r.status_code == 200:
        _strikes.pop(host, None)
    return False


class Gate:
    """A per-site pace: `burst` requests at once, then one every `every`
    seconds. A request that can't go within `patience` seconds is skipped
    rather than sent, so a site's limit is never reached."""

    def __init__(self, burst: int, every: float, patience: float = 3.0):
        self.burst, self.every, self.patience = burst, every, patience
        self.tokens, self.at = float(burst), time.monotonic()
        self.lock = asyncio.Lock()

    async def take(self) -> bool:
        async with self.lock:
            now = time.monotonic()
            self.tokens = min(self.burst, self.tokens + (now - self.at) / self.every)
            self.at = now
            wait = (1 - self.tokens) * self.every if self.tokens < 1 else 0.0
            if wait > self.patience:
                return False
            self.tokens -= 1
        if wait:
            await asyncio.sleep(wait)
        return True


_SOLVING: dict[str, asyncio.Task] = {}


async def cf_page(url: str) -> str | None:
    """A Cloudflare-checked page, through cloudscrape (FlareSolverr when the
    check shows). The first solve can take 20 seconds, longer than a search
    waits; it runs on in the background with its own client, so the one
    after finds the clearance ready (cloudscrape keeps it an hour)."""
    from . import cloudscrape
    task = _SOLVING.get(url)
    if task is None:
        async def run():
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(70, connect=10)) as c:
                    return await cloudscrape.fetch(c, url)
            except (httpx.HTTPError, ValueError):
                return None
            finally:
                _SOLVING.pop(url, None)
        task = _SOLVING[url] = asyncio.ensure_future(run())
    return await asyncio.shield(task)


async def _page(client, url, gate: Gate | None = None, **kw) -> str | None:
    if _resting(url) or (gate and not await gate.take()):
        return None
    try:
        r = await bounded_get(client, url, **kw)
    except (httpx.HTTPError, ValueError):
        return None
    if _limited(url, r):
        return None
    return r.text if r.status_code == 200 else None


class TorrentsCsvScraper(Scraper):
    """torrents-csv.com: an open database of torrents with a JSON search."""
    name = "torrentcsv"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        url = f"{self.base_url}/service/search"
        if _resting(url):
            return []
        try:
            r = await bounded_get(client, url, params={"q": query, "size": 100})
            items = None if _limited(url, r) or r.status_code != 200 \
                else r.json().get("torrents")
        except (httpx.HTTPError, ValueError, AttributeError):
            return []
        out = []
        for t in items or []:
            h = str(t.get("infohash") or "").lower()
            if not re.fullmatch(r"[0-9a-f]{40}", h):
                continue
            out.append(Torrent(
                info_hash=h, title=t.get("name") or "",
                size=parse_size(t.get("size_bytes")), seeders=t.get("seeders"),
                tracker="torrentcsv", posted=t.get("created_unix")))
        return out


class SkTorrentScraper(Scraper):
    """sktorrent.eu: Czech and Slovak releases. Each result links details.php
    with id=<info hash>; names read "Czech title / Original title (year)...".
    Only film, series and cartoon sections: the site also has adult, games
    and music."""
    name = "sktorrent"
    gate = Gate(burst=3, every=3.0)
    _VIDEO = re.compile(r"film|seri|rozpr|dokument|anim|tv", re.I)
    _LANG = {"cz": "Czech", "sk": "Slovak"}

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        page = await _page(client, f"{self.base_url}/torrent/torrents_v2.php",
                           gate=self.gate, params={
                               # names drop a leading article: "Intouchables (2011)"
                               "search": re.sub(r"^(the|a|an)\s+", "", query.strip(), flags=re.I),
                               "active": 0})
        if not page:
            return []
        out, seen = [], set()
        for cell in re.split(r'<TD align="center" class=lista', page)[1:]:
            cat = re.search(r"category=\d+ title='[^']*'><font size=3><b>([^<]+)</b>", cell)
            if not cat or not self._VIDEO.search(cat.group(1)):
                continue
            m = re.search(r'details\.php\?name=[^"]*&id=([0-9a-fA-F]{40})"', cell)
            name = re.search(r"<br>([^<>]{3,400})</A>", cell)
            if not m or not name or m.group(1).lower() in seen:
                continue
            h = m.group(1).lower()
            seen.add(h)
            title = re.sub(r"\s*=\s*CSFD.*$", "", _html.unescape(name.group(1)).strip())
            if " / " in title:  # keep the original title, which names the release
                title = title.split(" / ", 1)[1]
            size = re.search(r"Velkost ([\d.,]+ ?[KMGT]B)", cell)
            seeds = re.search(r"Odosielaju : (\d+)", cell)
            flag = re.search(r"/flag/([a-z]{2})\.png", cell)
            out.append(Torrent(
                info_hash=h, title=title.strip(),
                size=parse_size(size.group(1)) if size else None,
                seeders=int(seeds.group(1)) if seeds else None, tracker="sktorrent",
                languages=[self._LANG[flag.group(1)]] if flag and flag.group(1) in self._LANG else []))
        return out


class TamilMVScraper(Scraper):
    """1TamilMV: a forum; its topic search finds the releases, and each topic
    page lists one magnet per version, named in the magnet's dn."""
    name = "tamilmv"
    gate = Gate(burst=3, every=3.0)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    # one search page / topic page serves both of a film's queries ("Name
    # Year" and "Name") for a minute: no extra load on the forum
    _shared: dict = {}

    async def _once(self, key, make):
        hit = self._shared.get(key)
        if hit and hit[0] > time.monotonic():
            return await asyncio.shield(hit[1])
        if len(self._shared) > 256:
            now = time.monotonic()
            for k in [k for k, v in self._shared.items() if v[0] <= now]:
                self._shared.pop(k, None)
        task = asyncio.ensure_future(make())
        self._shared[key] = (time.monotonic() + 60, task)
        return await asyncio.shield(task)

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if _EPISODE.search(query):
            return []
        # The forum's search finds nothing once a year is in the words, so
        # search the name and use the year to pick topics: by name alone,
        # "Sardar" gave only Sardar 2 (2026) and "Kantara" its music albums
        # (audit 2026-12-27)
        ym = _YEAR.search(query)
        year = int(ym.group(0)) if ym else None
        name = _YEAR.sub("", query).strip()
        if not name:
            return []
        # its search needs every word to be 3+ letters: "Sardar 2" finds
        # nothing, "Sardar" finds Sardar 2; the short words are checked below
        term = " ".join(w for w in name.split() if len(re.sub(r"\W", "", w)) >= 3) or name
        q = urllib.parse.quote_plus(term)
        page = await self._once(("s", term.lower()), lambda: _page(
            client, f"{self.base_url}/index.php?/search/&q={q}"
                    "&quick=1&type=forums_topic", gate=self.gate))
        if not page:
            return []
        words = [w for w in re.findall(r"[a-z0-9]+", name.lower())
                 if len(w) > 1 or w.isdigit()][:4]
        topics = []
        for m in re.finditer(r"index\.php\?/forums/topic/(\d+)-([a-z0-9-]+)", page):
            if m.group(1) in {t[0] for t in topics}:
                continue
            slug = m.group(2)
            parts = slug.split("-")
            if not all(w in parts for w in words[:2]):
                continue
            if {"music", "songs", "song", "album", "trailer"} & set(parts):
                continue
            if year is not None:
                years = [int(x) for x in parts if _YEAR.fullmatch(x)]
                if not any(abs(y - year) <= 1 for y in years):
                    continue
            topics.append((m.group(1), slug))
        res = await asyncio.gather(*(
            self._once(("t", tid), lambda tid=tid, slug=slug: self._topic(client, tid, slug))
            for tid, slug in topics[:_MAX_DETAIL]))
        out, seen = [], set()
        for got in res:
            for t in got:
                if t.info_hash not in seen:
                    seen.add(t.info_hash)
                    out.append(t)
        return out

    async def _topic(self, client, tid, slug) -> list[Torrent]:
        page = await _page(client, f"{self.base_url}/index.php?/forums/topic/{tid}-{slug}/")
        if not page:
            return []
        out = []
        for m in re.finditer(r'href="(magnet:\?xt=urn:btih:[^"]+)"', page):
            magnet = _html.unescape(m.group(1))
            h = hash_from_magnet(magnet)
            if not h:
                continue
            dn = urllib.parse.parse_qs(urllib.parse.urlsplit(magnet).query).get("dn", [""])[0]
            title = re.sub(r"^www\.1TamilMV\.[a-z]+\s*-\s*", "", dn, flags=re.I)
            title = re.sub(r"\.torrent$", "", title, flags=re.I)
            size = re.search(r"-\s*([\d.]+\s*[KMGT]B)\s*-", title, re.I)
            out.append(Torrent(info_hash=h, title=title or slug.replace("-", " "),
                               size=parse_size(size.group(1)) if size else None,
                               seeders=None, tracker="tamilmv", magnet=magnet))
        return out


class Torrent9Scraper(Scraper):
    """Torrent9 (torrent9.to): French releases. Results carry name, size
    ("17.8Go") and seeders; the magnet is on each result's own page.
    Measured 2026-12-24: searches allow a burst of 4, then about one every 3
    seconds, answering 429 beyond that; result pages aren't limited. Firefox
    user agents get empty pages. So searches go at most 3 at once, then one
    every 4 seconds, as Chrome."""
    name = "torrent9"
    gate = Gate(burst=3, every=4.0)
    _ROW = re.compile(
        r'<a title="([^"]+)" href="(/torrent/\d+/[^"]+)".*?<td[^>]*>[^<]*</td>\s*'
        r'<td[^>]*>([\d.,]+\s*[KMGT]o)</td>.*?class="seed_ok">\s*(\d+)', re.S)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if _EPISODE.search(query) or _YEAR.search(query):
            return []
        q = urllib.parse.quote_plus(query.lower())
        page = await _page(client, f"{self.base_url}/search_torrent/{q}.html",
                           gate=self.gate, headers=CHROME)
        if not page:
            return []
        words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 1][:2]
        rows, seen = [], set()
        for m in self._ROW.finditer(page):
            title, path = _html.unescape(m.group(1)), m.group(2)
            # the page also lists popular torrents that aren't results
            if path in seen or not all(w in path.lower() for w in words):
                continue
            seen.add(path)
            size = m.group(3).replace("o", "B")
            rows.append((title, path, parse_size(size), int(m.group(4))))
        rows.sort(key=lambda r: -r[3])

        async def one(title, path, size, seeders):
            detail = await _page(client, f"{self.base_url}{path}", headers=CHROME)
            mm = re.search(r'href="(magnet:\?xt=urn:btih:[^"]+)"', detail or "")
            h = hash_from_magnet(mm.group(1)) if mm else None
            return Torrent(info_hash=h, title=title, size=size, seeders=seeders,
                           tracker="torrent9", magnet=mm.group(1)) if h else None
        got = await asyncio.gather(*(one(*r) for r in rows[:4]))
        return [t for t in got if t]


class ExtremlymScraper(Scraper):
    """ExtremlymTorrents (extremlymtorrents.ws): general releases, many with
    Romanian subtitles. Search and .torrent files need an account
    (INFINITERRA_EXTREMLYM_USER/_PASS, a throwaway made 2026-12-28); its
    login leaves two lasting cookies (uid, pass), redone when a page sends us
    back to the login. Rows give name (cut short past ~70 letters), size and
    seeders; magnets are for paying members only, so the hash and full name
    come from each result's .torrent (download.php), and are kept. Many rows
    (old copies of RARBG's) have no .torrent ("File not found", an HTML page):
    those are remembered for a day and skipped."""
    name = "extremlym"
    gate = Gate(burst=8, every=1.0, patience=5.0)
    _cookie: str | None = None
    _failed_at = 0.0
    _lock: asyncio.Lock | None = None
    # id -> (until, hash, name); an empty hash: the site has no file for it
    _hashes: dict[str, tuple[float, str, str]] = {}
    _ROW = re.compile(
        r'torrents\.php\?cat=(\d+)">.*?alt="([^"]*)".*?file\.php\?id=(\d+).*?<b>([^<]+)</b>'
        r'.*?<td class=ttable_col2 align=center>([\d.,]+\s*[KMGT]B)</td>\s*'
        r'<td class=ttable_col1 align=center><b><font color=green><b>(\d+)</b>', re.S)
    _NOT_VIDEO = re.compile(r"porn|xxx|\+18|music|muzic|game|jocuri|app|soft|ebook|carti", re.I)

    def __init__(self, base_url: str, user: str | None, password: str | None):
        self.base_url = base_url.rstrip("/")
        self.user, self.password = user, password

    async def _login(self, client, stale: str | None) -> str | None:
        cls = type(self)
        if cls._lock is None:
            cls._lock = asyncio.Lock()
        async with cls._lock:
            if cls._cookie is not stale:
                return cls._cookie
            if time.monotonic() - cls._failed_at < 600:
                return None
            cls._cookie = None
            try:
                r = await client.post(f"{self.base_url}/account-loginy.php", timeout=30,
                                      follow_redirects=False, headers=CHROME, data={
                                          "username": self.user, "password": self.password})
                jar = {k: v for k, v in r.cookies.items()}
            except httpx.HTTPError:
                jar = {}
            if not (jar.get("uid") and jar.get("pass")):
                cls._failed_at = time.monotonic()
                return None
            cls._cookie = "; ".join(f"{k}={v}" for k, v in jar.items())
            return cls._cookie

    async def _get(self, client, path: str, max_bytes: int = 5_000_000):
        if _resting(self.base_url) or not await self.gate.take():
            return None
        cookie = type(self)._cookie or await self._login(client, None)
        for attempt in (0, 1):
            if not cookie:
                return None
            try:
                async with client.stream("GET", f"{self.base_url}/{path}", follow_redirects=False,
                                         headers={**CHROME, "Cookie": cookie}) as r:
                    loc = r.headers.get("location") or ""
                    body = b""
                    if r.status_code == 200:
                        async for chunk in r.aiter_bytes(64 * 1024):
                            body += chunk
                            if len(body) > max_bytes:
                                return None
            except httpx.HTTPError:
                return None
            if r.status_code == 429:
                _limited(self.base_url, r)
                return None
            if r.status_code == 200:
                return body
            if "login" not in loc or attempt:
                return None
            cookie = await self._login(client, cookie)
        return None

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if not (self.user and self.password):
            return []
        q = urllib.parse.quote_plus(query.strip())
        raw = await self._get(client, f"torrents-search.php?search={q}")
        if not raw:
            return []
        page = raw.decode("utf-8", "replace")
        rows, seen = [], set()
        for row in page.split("<tr>")[1:]:
            m = self._ROW.search(row)
            if not m:
                continue
            tid = m.group(3)
            if tid in seen or self._NOT_VIDEO.search(m.group(2)):
                continue
            seen.add(tid)
            rows.append((tid, _html.unescape(m.group(4)).strip(), parse_size(m.group(5)),
                         int(m.group(6))))
        rows.sort(key=lambda r: -r[3])
        now = time.monotonic()
        rows = [r for r in rows if not ((hit := self._hashes.get(r[0]))
                                       and hit[0] > now and not hit[1])]

        async def one(tid, title, size, seeders):
            hit = self._hashes.get(tid)
            if not hit or hit[0] <= time.monotonic():
                data = await self._get(client, f"download.php?id={tid}")
                if data is None:            # not asked (paced) or failed: try again later
                    return None
                h = hash_from_torrent(data) or ""
                nm = re.search(rb"4:name(\d+):", data) if h else None
                name = data[nm.end():nm.end() + int(nm.group(1))].decode("utf-8", "replace") \
                    if nm else ""
                if len(self._hashes) > 20000:
                    self._hashes.clear()
                hit = self._hashes[tid] = (time.monotonic() + (30 * 86400 if h else 86400), h, name)
            if not hit[1]:
                return None
            full = hit[2] if hit[2] and title.endswith("...") else title
            return Torrent(info_hash=hit[1], title=full or title, size=size, seeders=seeders,
                           tracker="extremlym")
        got = await asyncio.gather(*(one(*r) for r in rows[:8]))
        return [t for t in got if t]
