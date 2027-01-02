import asyncio
import html as _html
import re
import time
import urllib.parse

import httpx

from .base import Scraper, Torrent, hash_from_magnet, parse_size
from .regional import CHROME, Gate, _limited, _page, _resting, cf_page
from ..urlvalidate import bounded_get

_MAX_DETAIL = 6
_MAGNET = re.compile(r'(magnet:\?xt=urn:btih:[^"\'<>\s]+)')
_CYRILLIC = re.compile(r"[\u0400-\u04FF]")
_LATIN = re.compile(r"[A-Za-z]{2,}")
_SEASON_AFTER = re.compile(r"сезон[ыа]?\s*:?\s*(\d{1,2})(?:\s*-\s*(\d{1,2}))?", re.I)
_SEASON_BEFORE = re.compile(r"(\d{1,2})(?:\s*-\s*(\d{1,2}))?\s*сезон", re.I)
_EPISODES = re.compile(r"сери[ияй]\s*:?\s*(\d{1,4})(?:\s*-\s*(\d{1,4}))?(?:\s*из\s*(\d{1,4}))?"
                       r"|\((\d{1,4})(?:\s*-\s*(\d{1,4}))?\s*из\s*(\d{1,4})\)", re.I)
_SEASON_PART = re.compile(r"[\(\[][^\)\]]*сезон[^\)\]]*[\)\]]"
                          r"|/?\s*Сезон\s*:?[^/\[(]*(?:/\s*Серии\s*:?[^/\[(]*)?"
                          r"|\d{1,2}(?:\s*-\s*\d{1,2})?\s*сезон[ыа]?\s*(?:\([^)]*\))?", re.I)


def ru_codes(raw: str) -> str:
    m = _SEASON_AFTER.search(raw) or _SEASON_BEFORE.search(raw)
    if not m:
        return ""
    a = int(m.group(1))
    b = int(m.group(2) or a)
    if b != a:
        return f"S{a:02d}-S{b:02d}"
    e = _EPISODES.search(raw[max(0, m.start() - 40):m.end() + 40])
    if not e:
        return f"S{a:02d}"
    g = e.groups()
    first, last, total = (g[0], g[1], g[2]) if g[0] else (g[3], g[4], g[5])
    x, y = int(first), int(last or first)
    if x == 1 and total and y == int(total):
        return f"S{a:02d}"
    if x == y:
        return f"S{a:02d}E{x:02d}"
    return f"S{a:02d}E{x:02d}-S{a:02d}E{y:02d}"


def ru_title(raw: str) -> str:
    raw = re.sub(r"\s+", " ", _html.unescape(raw)).strip()
    codes = ru_codes(raw)
    text = _SEASON_PART.sub(" ", raw) if codes else raw
    parts = [p.strip() for p in text.split(" / ")]
    for i, p in enumerate(parts):
        if _LATIN.search(p) and not _CYRILLIC.match(p):
            text = " / ".join(parts[i:])
            break
    text = re.sub(r"\s+", " ", text).strip(" /")
    if codes:
        cut = re.search(r"\s[\(\[]", text)
        text = f"{text[:cut.start()]} {codes}{text[cut.start():]}" if cut \
            else f"{text} {codes}"
    return text


def _site_query(query: str) -> str:
    return re.sub(r"^(the|a|an)\s+", "", query.strip(), flags=re.I)


_NOT_VIDEO = re.compile(r"музык|music|mp3|flac|аудио|audio|книг|book|программ|soft|"
                        r"игр|game|xxx|эрот|картин|обои|журнал", re.I)


class NnmClubScraper(Scraper):
    name = "nnmclub"
    gate = Gate(burst=4, every=2.0)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        q = urllib.parse.quote_plus(_site_query(query), encoding="cp1251", errors="ignore")
        page = await _page(client, f"{self.base_url}/forum/tracker.php?nm={q}",
                           gate=self.gate, headers=CHROME)
        if not page:
            return []
        rows = []
        for row in re.split(r'<tr class="prow[12]">', page)[1:]:
            cat = re.search(r'class="gen" href="tracker\.php\?f=\d+[^"]*">([^<]+)', row)
            topic = re.search(r'topictitle" href="viewtopic\.php\?t=(\d+)"><b>([^<]+)</b>', row)
            if not topic or (cat and _NOT_VIDEO.search(cat.group(1))):
                continue
            size = re.search(r"<u>(\d{4,})</u>", row)
            seeds = re.search(r'class="seedmed"><b>(\d+)</b>', row)
            rows.append((topic.group(1), ru_title(topic.group(2)),
                         int(size.group(1)) if size else None,
                         int(seeds.group(1)) if seeds else None))
        rows.sort(key=lambda r: -(r[3] or 0))

        async def one(tid, title, size, seeders):
            detail = await _page(client, f"{self.base_url}/forum/viewtopic.php?t={tid}",
                                 headers=CHROME)
            m = _MAGNET.search(detail or "")
            h = hash_from_magnet(m.group(1)) if m else None
            return Torrent(info_hash=h, title=title, size=size, seeders=seeders,
                           tracker="nnmclub", languages=["Russian"]) if h else None
        got = await asyncio.gather(*(one(*r) for r in rows[:_MAX_DETAIL]))
        return [t for t in got if t]


class MegaPeerScraper(Scraper):
    name = "megapeer"
    gate = Gate(burst=4, every=2.0)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        q = urllib.parse.quote_plus(_site_query(query), encoding="cp1251", errors="ignore")
        page = await _page(client, f"{self.base_url}/browse.php?search={q}",
                           gate=self.gate, headers=CHROME)
        if not page:
            return []
        rows, seen = [], set()
        for row in re.split(r'<tr class="table_fon">', page)[1:]:
            link = re.search(r'href="(/torrent/(\d+)/[^"]*)" class="url">([^<]+)</a>', row)
            if not link or link.group(2) in seen:
                continue
            seen.add(link.group(2))
            size = re.search(r'<td align="right">([\d.,]+\s*[KMGT]B)</td>', row)
            seeds = re.search(r'alt="S"\s*/?>\s*<font[^>]*>(\d+)</font>', row)
            rows.append((link.group(1), ru_title(link.group(3)),
                         parse_size(size.group(1)) if size else None,
                         int(seeds.group(1)) if seeds else None))
        rows.sort(key=lambda r: -(r[3] or 0))

        async def one(path, title, size, seeders):
            detail = await _page(client, f"{self.base_url}{path}", headers=CHROME)
            m = _MAGNET.search(detail or "")
            h = hash_from_magnet(m.group(1)) if m else None
            return Torrent(info_hash=h, title=title, size=size, seeders=seeders,
                           tracker="megapeer", languages=["Russian"]) if h else None
        got = await asyncio.gather(*(one(*r) for r in rows[:_MAX_DETAIL]))
        return [t for t in got if t]


class BitruScraper(Scraper):
    name = "bitru"
    gate = Gate(burst=3, every=3.0, patience=1.0)
    at_once = asyncio.Semaphore(2)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if not await self.gate.take():
            return []
        kind = "serial" if media_type in ("series", "anime") else "movie"
        q = urllib.parse.quote_plus(_site_query(query))
        page = await cf_page(f"{self.base_url}/browse.php?tmp={kind}&s={q}")
        rows, seen = [], set()
        for m in re.finditer(r'href="details\.php\?id=(\d+)" class="main it"\s*>([^<]+)</a>',
                             page or ""):
            if m.group(1) not in seen:
                seen.add(m.group(1))
                rows.append((m.group(1), ru_title(m.group(2))))

        async def one(tid, title):
            async with self.at_once:
                detail = await cf_page(f"{self.base_url}/details.php?id={tid}")
            m = re.search(r"\b([0-9A-Fa-f]{40})\b", detail or "")
            size = re.search(r"([\d.,]+)\s*(GB|MB|ГБ|МБ)", detail or "")
            if not m:
                return None
            sz = None
            if size:
                unit = {"ГБ": "GB", "МБ": "MB"}.get(size.group(2), size.group(2))
                sz = parse_size(f"{size.group(1).replace(',', '.')} {unit}")
            return Torrent(info_hash=m.group(1).lower(), title=title, size=sz, seeders=None,
                           tracker="bitru", languages=["Russian"])
        got = await asyncio.gather(*(one(*r) for r in rows[:_MAX_DETAIL]))
        return [t for t in got if t]


class AniLibertyScraper(Scraper):
    name = "aniliberty"
    gate = Gate(burst=4, every=1.0)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def _json(self, client, url, **kw):
        if not await self.gate.take():
            return None
        try:
            r = await client.get(url, headers=CHROME, **kw)
            return r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if media_type == "movie" and not re.search(r"[a-z]", query, re.I):
            return []
        found = await self._json(client, f"{self.base_url}/api/v1/app/search/releases",
                                 params={"query": re.sub(r"\bS\d{1,2}(E\d{1,4})?\b", "", query).strip()})
        if not isinstance(found, list):
            return []
        out, seen = [], set()
        for rel in found[:3]:
            names = rel.get("name") or {}
            english = names.get("english") or names.get("main") or ""
            if not english or not rel.get("id"):
                continue
            torrents = await self._json(
                client, f"{self.base_url}/api/v1/anime/torrents/release/{int(rel['id'])}")
            for t in torrents if isinstance(torrents, list) else []:
                h = str(t.get("hash") or "").lower()
                if not re.fullmatch(r"[0-9a-f]{40}", h) or h in seen:
                    continue
                seen.add(h)
                label = str(t.get("label") or "")
                tail = label[label.find("["):] if "[" in label else ""
                year = rel.get("year")
                title = f"{english}{f' ({year})' if year else ''} - AniLiberty {tail}".strip()
                out.append(Torrent(info_hash=h, title=title, size=parse_size(t.get("size")),
                                   seeders=t.get("seeders"), tracker="aniliberty",
                                   magnet=t.get("magnet"), languages=["Russian"],
                                   posted=t.get("created_at") or t.get("updated_at")))
        return out


_RT_NOT_VIDEO = re.compile(r"смартфон|кпк|3gp|psp|трейлер|дорожк|саундтрек|soundtrack|"
                           r"lossless|lossy", re.I)
_RT_ROW = re.compile(r'<tr id="trs-tr-(\d+)".*?</tr>', re.S)


class RutrackerScraper(Scraper):
    name = "rutracker"
    gate = Gate(burst=8, every=1.0, patience=5.0)
    _session: tuple[str, str] | None = None
    _failed_at = 0.0
    _lock: asyncio.Lock | None = None
    _hashes: dict[str, tuple[float, str]] = {}

    def __init__(self, base_url: str, user: str | None, password: str | None,
                 solver_url: str | None):
        self.base_url = base_url.rstrip("/")
        self.user, self.password = user, password
        self.solver_url = (solver_url or "").rstrip("/")

    async def _login(self, client, stale: tuple | None) -> tuple[str, str] | None:
        cls = type(self)
        if cls._lock is None:
            cls._lock = asyncio.Lock()
        async with cls._lock:
            if cls._session is not stale:
                return cls._session
            if time.monotonic() - cls._failed_at < 600:
                return None
            cls._session = None
            try:
                r = await client.post(self.solver_url, timeout=100, json={
                    "cmd": "request.get", "url": f"{self.base_url}/forum/login.php",
                    "maxTimeout": 90000})
                sol = r.json().get("solution") or {}
                ua = sol.get("userAgent") or ""
                jar = {c["name"]: c["value"] for c in sol.get("cookies") or []
                       if c.get("name") and c.get("value") is not None}
                form = urllib.parse.urlencode({
                    "login_username": self.user, "login_password": self.password,
                    "login": "вход"}, encoding="cp1251")
                r = await client.post(
                    f"{self.base_url}/forum/login.php", content=form, timeout=30,
                    follow_redirects=False, headers={
                        "User-Agent": ua, "Cookie": "; ".join(f"{k}={v}" for k, v in jar.items()),
                        "Content-Type": "application/x-www-form-urlencoded",
                        "Referer": f"{self.base_url}/forum/login.php"})
                for k, v in r.cookies.items():
                    jar[k] = v
            except (httpx.HTTPError, ValueError, AttributeError, KeyError, TypeError):
                jar, ua = {}, ""
            if not jar.get("bb_session"):
                cls._failed_at = time.monotonic()
                return None
            cls._session = (ua, "; ".join(f"{k}={v}" for k, v in jar.items()))
            return cls._session

    async def _get(self, client, path: str) -> str | None:
        if _resting(self.base_url) or not await self.gate.take():
            return None
        session = type(self)._session or await self._login(client, None)
        for attempt in (0, 1):
            if not session:
                return None
            try:
                r = await bounded_get(client, f"{self.base_url}/forum/{path}", headers={
                    "User-Agent": session[0], "Cookie": session[1]})
            except (httpx.HTTPError, ValueError, RuntimeError):
                return None
            if r.status_code == 429:
                _limited(self.base_url, r)
                return None
            text = r.content.decode("cp1251", "replace") if r.status_code == 200 else ""
            if text and "logout" in text.lower():
                return text
            if attempt == 0:
                session = await self._login(client, session)
        return None

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if not (self.user and self.password and self.solver_url):
            return []
        q = urllib.parse.quote_plus(_site_query(query), encoding="cp1251", errors="ignore")
        page = await self._get(client, f"tracker.php?nm={q}")
        if not page:
            return []
        rows = []
        for m in _RT_ROW.finditer(page):
            row = m.group(0)
            cat = re.search(r'tracker\.php\?f=\d+">([^<]+)', row)
            topic = re.search(r'viewtopic\.php\?t=(\d+)">([^<]+)</a>', row)
            if not topic or not cat:
                continue
            section = _html.unescape(cat.group(1))
            if _NOT_VIDEO.search(section) or _RT_NOT_VIDEO.search(section):
                continue
            size = re.search(r'tor-size" data-ts_text="(\d+)"', row)
            seeds = re.search(r'<b class="seedmed">(\d+)</b>', row)
            rows.append((topic.group(1), ru_title(topic.group(2)),
                         int(size.group(1)) if size else None,
                         int(seeds.group(1)) if seeds else None))
        rows.sort(key=lambda r: -(r[3] or 0))

        async def one(tid, title, size, seeders):
            hit = self._hashes.get(tid)
            h = hit[1] if hit and hit[0] > time.monotonic() else None
            if not h:
                detail = await self._get(client, f"viewtopic.php?t={tid}")
                mm = _MAGNET.search(detail or "")
                h = hash_from_magnet(mm.group(1)) if mm else None
                if h:
                    if len(self._hashes) > 20000:
                        self._hashes.clear()
                    self._hashes[tid] = (time.monotonic() + 86400, h)
            return Torrent(info_hash=h, title=title, size=size, seeders=seeders,
                           tracker="rutracker", languages=["Russian"]) if h else None
        got = await asyncio.gather(*(one(*r) for r in rows[:_MAX_DETAIL]))
        return [t for t in got if t]
