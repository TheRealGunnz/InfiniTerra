"""Public torrent indexers — HTML-row scraping, best-effort like x1337x.
Covers the unique mainstream sources from Meteor/MediaFusion's spider lists:
TorrentGalaxy, Bitsearch, LimeTorrents, UIndex, BT4G, Rutor.
These sites rotate domains and sit behind Cloudflare under load — failures
return [] quietly; base URLs are env-overridable (app/settings.py)."""

import asyncio
import html as _html
import re
import urllib.parse

import httpx

from .base import Scraper, Torrent, hash_from_magnet, parse_size
from . import cloudscrape
from ..urlvalidate import bounded_get, safe_xml

_MAGNET = re.compile(r'href="(magnet:\?xt=[^"]+)"')
_MAX_DETAIL = 8


class TorrentGalaxyScraper(Scraper):
    """TorrentGalaxy (TGx) — torrentgalaxy.net div-table rows carry inline
    magnets; cells: title|votes|uploader|size|comments|views|S/L|added."""
    name = "tgx"
    _SL = re.compile(
        r'Seeders/Leechers">\s*\[<font color="green"><b>([\d,]+)</b></font>/'
        r'<font color="#ff0000"><b>([\d,]+)</b>', re.S)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        # the old /?search= address now just shows the front page (2026-12)
        url = f"{self.base_url}/get-posts/keywords:{urllib.parse.quote(query)}/"
        page = await cloudscrape.fetch(client, url)
        if not page or "magnet:" not in page:
            return []
        out = []
        for chunk in re.split(r'tgxtablerow', page):
            m = _MAGNET.search(chunk)
            if not m:
                continue
            h = hash_from_magnet(m.group(1))
            if not h:
                continue
            t = re.search(r"<b>([^<]{4,300})</b>", chunk)
            sm = re.search(r'badge-secondary[^>]*>([\d.,]+\s*[KMGT]i?B)', chunk, re.I)
            sd = self._SL.search(chunk)
            out.append(Torrent(
                info_hash=h, title=t.group(1) if t else "",
                size=parse_size(sm.group(1)) if sm else None,
                seeders=int(sd.group(1).replace(",", "")) if sd else None,
                tracker="tgx", magnet=m.group(1)))
        return out


class BitsearchScraper(Scraper):
    """bitsearch.to/eu — inline magnets, HTML-entity-encoded in hrefs.
    Title is the magnet's dn= param (strip the [bitsearch] prefix)."""
    name = "bitsearch"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        try:
            r = await bounded_get(client, f"{self.base_url}/search", params={"q": query})
            if r.status_code != 200:
                return []
        except httpx.HTTPError:
            return []
        page = _html.unescape(r.text)
        out = []
        seen = set()
        prev = 0
        for m in re.finditer(r'href="(magnet:\?xt=urn:btih:([0-9a-fA-F]{40})[^"]*)"',
                             page):
            h = m.group(2).lower()
            # a row's size and seeders come before its magnet (2026 layout)
            before, prev = page[prev:m.start()], m.end()
            if h in seen:
                continue
            seen.add(h)
            dn = re.search(r"dn=([^&]+)", m.group(1))
            title = urllib.parse.unquote_plus(dn.group(1)) if dn else ""
            title = re.sub(r"^\[bitsearch[^]]*\]\s*", "", title)
            sds = re.findall(r'data-swarm-field="seeders">(\d+)', before)
            sms = re.findall(r"([\d.,]+\s*[KMGT]i?B)\b", before)
            sd = re.search(r"\d+", sds[-1]) if sds else None
            sm = re.search(r".+", sms[-1]) if sms else None
            out.append(Torrent(
                info_hash=h, title=title,
                size=parse_size(sm.group(0)) if sm else None,
                seeders=int(sd.group(0)) if sd else None,
                tracker="bitsearch", magnet=m.group(1)))
        return out


# the RSS refuses httpx's own user agent (403)
_BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"}


class LimeTorrentsScraper(Scraper):
    """limetorrents: its search page takes 30-40 seconds to finish (measured
    2026-12-28: the top comes at once, the results half a minute later), but
    its RSS search (/searchrss/{query}/) answers in under a second with the
    same fields: name, size in bytes, seeds, date, and the info hash in the
    itorrents.net enclosure. It gives 40 a query: newest first, or the most
    seeded with ?sort=seeds; both are asked and merged (up to 80, where the
    page gave 40). The page is the fallback if the RSS fails."""
    name = "limetorrents"
    _LINK = re.compile(
        r'href="(https?://itorrents\.net/torrent/([0-9a-fA-F]{40})[^"]*)"', re.I)
    _HASH = re.compile(r"itorrents\.net/torrent/([0-9a-fA-F]{40})", re.I)
    # its sections: Movies, TV shows, Anime, Music, Games, Applications, Other
    _VIDEO = re.compile(r"movie|tv|anime", re.I)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        q = urllib.parse.quote(query, safe="")
        feeds = await asyncio.gather(*(self._rss(client, f"{self.base_url}/searchrss/{q}/{tail}")
                                       for tail in ("", "?sort=seeds")))
        if all(f is None for f in feeds):
            return await self._page(client, q)
        out, seen = [], set()
        for feed in feeds:
            for t in feed or []:
                if t.info_hash not in seen:
                    seen.add(t.info_hash)
                    out.append(t)
        return out

    async def _rss(self, client, url) -> list[Torrent] | None:
        try:
            r = await bounded_get(client, url, headers=_BROWSER)
            if r.status_code != 200:
                return None
            # Cloudflare appends a script after the feed
            text = r.text
            end = text.rfind("</rss>")
            root = safe_xml(text[:end + 6] if end >= 0 else text)
        except (httpx.HTTPError, ValueError, RuntimeError):
            return None
        except Exception:      # a broken feed: ElementTree.ParseError
            return None
        out = []
        for item in root.iter("item"):
            enc = item.find("enclosure")
            m = self._HASH.search(enc.get("url", "") if enc is not None else "")
            cat = item.findtext("category") or ""
            if not m or (cat and not self._VIDEO.search(cat)):
                continue
            h = m.group(1).lower()
            seeds = re.search(r"Seeds:\s*([\d,]+)", item.findtext("description") or "")
            out.append(Torrent(
                info_hash=h, title=_html.unescape(item.findtext("title") or "").strip(),
                size=parse_size((item.findtext("size") or "").strip() or None),
                seeders=int(seeds.group(1).replace(",", "")) if seeds else None,
                tracker="limetorrents", magnet=f"magnet:?xt=urn:btih:{h}",
                posted=item.findtext("pubDate")))
        return out

    async def _page(self, client, q) -> list[Torrent]:
        try:
            r = await bounded_get(client, f"{self.base_url}/search/all/{q}/", headers=_BROWSER)
            if r.status_code != 200:
                return []
        except (httpx.HTTPError, ValueError, RuntimeError):
            return []
        out = []
        for m in self._LINK.finditer(r.text):
            h = m.group(2).lower()
            block = r.text[m.end():m.end() + 1500]
            t = re.search(r'torrent-\d+\.html">([^<]{4,300})</a>', block)
            sd = re.search(r'tdseed">([\d,]+)<', block)
            sm = re.search(r"([\d.,]+\s*[KMGT]i?B)", block, re.I)
            out.append(Torrent(
                info_hash=h,
                title=_html.unescape(_html.unescape(t.group(1))) if t else "",
                size=parse_size(sm.group(1)) if sm else None,
                seeders=int(sd.group(1).replace(",", "")) if sd else None,
                tracker="limetorrents",
                magnet=f"magnet:?xt=urn:btih:{h}"))
        return out


class UIndexScraper(Scraper):
    """uindex.org — row schema per the qb search plugin:
    <tr> with span.g=seeds, a[href*=details.php]=name, span.b=leechers,
    td[white-space:nowrap]=size, magnet anchors (entity-escaped).
    CF-challenged often → falls back to FlareSolverr."""
    name = "uindex"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        q = re.sub(r"[^a-zA-Z0-9\s]", " ", query)
        q = re.sub(r"\s+", " ", q).strip()
        cat = "1" if media_type == "movie" else "2" if media_type == "series" else "0"
        url = (f"{self.base_url}/search.php?search={urllib.parse.quote_plus(q)}"
               f"&c={cat}&page=1")
        page = await cloudscrape.fetch(client, url)
        if not page:
            return []
        page = _html.unescape(page)
        out = []
        for chunk in re.split(r"<tr\b", page):
            m = _MAGNET.search(chunk)
            if not m:
                continue
            h = hash_from_magnet(m.group(1))
            if not h:
                continue
            # 2026-12 layout first: a.uk-link title=, td.c-size, td.c-seed, <time>
            t = (re.search(r'class="uk-link"[^>]*title="([^"]{4,300})"', chunk) or
                 re.search(r'sr-torrent-link"[^>]*title="([^"]{4,300})"', chunk) or
                 re.search(r'sr-torrent-link"[^>]*>([^<]{4,300})</a>', chunk) or
                 re.search(r'details\.php[^"]*"[^>]*>([^<]{4,300})</a>', chunk))
            sd = (re.search(r'c-seed"><span[^>]*>([\d,]+)</span>', chunk) or
                  re.search(r'sr-seed">(\d+)</span>', chunk) or
                  re.search(r'<span class="g">(\d+)</span>', chunk))
            sm = (re.search(r'c-size">([^<]+)', chunk) or
                  re.search(r'sr-col-size">([^<]+)', chunk) or
                  re.search(r'white-space:nowrap[^>]*>\s*([^<]+)', chunk))
            t = re.sub(r"<[^>]+>", "", t.group(1)) if t else ""
            out.append(Torrent(
                info_hash=h, title=t.strip(),
                size=parse_size(sm.group(1).strip()) if sm else None,
                seeders=int(sd.group(1).replace(",", "")) if sd else None,
                posted=(re.search(r'<time datetime="([^"]+)"', chunk) or [None, None])[1],
                tracker="uindex", magnet=m.group(1)))
        return out


class BT4GScraper(Scraper):
    """bt4g — DHT-crawler index. Rows link /magnet/{enc} pages that embed the
    real magnet URL-encoded. CF'd → needs CF_COOKIES or FlareSolverr."""
    name = "bt4g"
    _ROW = re.compile(
        r'href="(/magnet/[A-Za-z0-9]+)"[^>]*>(.*?)</a>'
        r'.*?notion-file-size">([^<]+)'
        r'.*?id="seeders">([\d,]+)', re.S)
    _BTIH = re.compile(r'btih:([0-9a-fA-F]{40})')

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    _ITEM = re.compile(
        r"<item>.*?<link>(magnet:[^<]+)</link>.*?<pubDate>([^<]*)</pubDate>"
        r".*?CDATA\[(.*?)<br>([^<]*)<br>[^<]*<br>([0-9a-fA-F]{40})", re.S)

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        # The search RSS (no challenge, magnets inline, ~0.5 s). The HTML page
        # needs the solver for the search and again for every detail page,
        # which took 90-140 s and timed out every time (audit 2026-12-27).
        try:
            r = await bounded_get(client, f"{self.base_url}/search", params={
                "q": query, "page": "rss", "category": "movie",
                "orderby": "seeders"})
            if r.status_code == 200 and "<rss" in r.text[:500]:
                return [Torrent(
                    info_hash=h.lower(), title=_html.unescape(t).strip(),
                    size=parse_size(sz) if sz else None, seeders=None,
                    tracker="bt4g", magnet=_html.unescape(mag), posted=when)
                    for mag, when, t, sz, h in self._ITEM.findall(r.text)]
        except httpx.HTTPError:
            pass
        return await self._html(client, query)

    async def _html(self, client, query):
        page = await cloudscrape.fetch(
            client, f"{self.base_url}/search?q={urllib.parse.quote_plus(query)}")
        if not page:
            return []
        rows = self._ROW.findall(page)
        if not rows:
            return []

        async def one(path, title, size, seeds):
            try:
                d = await cloudscrape.fetch(client, self.base_url + path)
                if not d:
                    return None
                h = self._BTIH.search(urllib.parse.unquote(d))
                if not h:
                    return None
                h = h.group(1).lower()
                return Torrent(
                    info_hash=h,
                    title=re.sub(r"<[^>]+>", "", _html.unescape(title)).strip(),
                    size=parse_size(size) if size else None,
                    seeders=int(seeds.replace(",", "")),
                    tracker="bt4g", magnet=f"magnet:?xt=urn:btih:{h}")
            except (ValueError, httpx.HTTPError):
                return None

        res = await asyncio.gather(*(one(*r) for r in rows[:_MAX_DETAIL]),
                                   return_exceptions=True)
        return [t for t in res if isinstance(t, Torrent)]


class TorrentDownloadsScraper(Scraper):
    """torrentdownloads.pro — RSS search exposes info_hash/seeders/size
    inline. No detail fetches."""
    name = "torrentdownloads"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        url = (f"{self.base_url}/rss.xml?type=search&"
               f"search={urllib.parse.quote_plus(query)}")
        page = await cloudscrape.fetch(client, url)
        if not page:
            return []
        out = []
        for item in re.split(r"<item>", page)[1:]:
            h = (re.search(r"<info_hash>([0-9a-fA-F]{40})", item) or
                 re.search(r"btih:([0-9a-fA-F]{40})", item))
            t = re.search(r"<title>(?:<!\[CDATA\[)?([^<]+?)(?:\]\]>)?</title>", item)
            sd = re.search(r"<seeders>(\d+)", item)
            sz = re.search(r"<size>(\d+)", item)
            if not h:
                continue
            out.append(Torrent(
                info_hash=h.group(1).lower(),
                title=(t.group(1).strip() if t else ""),
                size=int(sz.group(1)) if sz else None,
                seeders=int(sd.group(1)) if sd else None,
                tracker="torrentdownloads",
                magnet=f"magnet:?xt=urn:btih:{h.group(1).lower()}"))
        return out


class TorLockScraper(Scraper):
    """torlock.com — official Torznab API (per their docs: no key needed).
    /torznab/api?t=search|tvsearch|movie-search + cat=.
    Items carry magnet + seeders/peers/size/infohash inline."""
    name = "torlock"
    _NS = "http://torznab.com/schemas/2015/feed"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        import xml.etree.ElementTree as ET
        if media_type == "movie":
            params = {"t": "movie-search", "q": query, "cat": "2000"}
        elif media_type == "series":
            params = {"t": "tvsearch", "q": query, "cat": "5000,5070"}
            if season is not None:
                params["season"] = season
            if episode is not None:
                params["ep"] = episode
        else:
            params = {"t": "search", "q": query}
        try:
            r = await bounded_get(client, f"{self.base_url}/torznab/api", params=params)
            if r.status_code != 200:
                return []
            root = safe_xml(r.text)
        except (httpx.HTTPError, ET.ParseError):
            return []
        out = []
        for item in root.iter("item"):
            attrs = {a.get("name"): a.get("value")
                     for a in item.findall(f"{{{self._NS}}}attr")}
            h = (attrs.get("infohash") or "").lower()
            magnet = attrs.get("magneturl") or item.findtext("link")
            if not h:
                h = hash_from_magnet(magnet) or ""
            if not h:
                continue
            try:
                seeders = int(attrs.get("seeders") or 0)
            except (TypeError, ValueError):
                seeders = None
            out.append(Torrent(
                info_hash=h, title=item.findtext("title") or "",
                size=parse_size(attrs.get("size") or item.findtext("size")),
                seeders=seeders, tracker="torlock", magnet=magnet))
        return out


class ExtToScraper(Scraper):
    """extto.org — /browse/?q= result blocks carry search-magnet-btn links;
    seeds/size live in the mobile-info cells right after each magnet."""
    name = "extto"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        page = await cloudscrape.fetch(
            client, f"{self.base_url}/browse/?q={urllib.parse.quote_plus(query)}")
        if not page:
            return []
        out = []
        for m in _MAGNET.finditer(page):
            magnet = _html.unescape(m.group(1))
            h = hash_from_magnet(magnet)
            if not h:
                continue
            dn = re.search(r'[?&]dn=([^&]+)', magnet)
            title = urllib.parse.unquote_plus(dn.group(1)) if dn else ""
            tail = page[m.end():m.end() + 2000]
            sd = re.search(r'file_upload</i>\s*<span class="text-success">([\d,]+)</span>', tail)
            sm = re.search(r'storage</i>\s*<span>([\d.,]+\s*[KMGT]i?B)</span>', tail, re.I)
            out.append(Torrent(
                info_hash=h, title=title,
                size=parse_size(sm.group(1)) if sm else None,
                seeders=int(sd.group(1).replace(",", "")) if sd else None,
                tracker="extto", magnet=magnet))
        return out


class KickassScraper(Scraper):
    """KAT clone; /usearch/{q}/ rows link to detail pages that carry the
    magnet (bounded detail fetch, like 1337x). The configured address first,
    then the other mirrors of the same site when its search fails
    (kickasstorrents.to's search answers HTTP 500 since 2026-12; checked
    2026-12-27: katcr.to, kickass.sx and kickass.tw serve the same rows)."""
    name = "kickass"
    _ROW = re.compile(
        r'href="(/[^"]+-t\d+\.html)"[^>]*class="cellMainLink">(.*?)</a>'
        r'.*?nobr center">\s*([^<]+?)\s*</td>'
        r'.*?green center">\s*([\d,]+)\s*</td>',
        re.S)

    MIRRORS = ("https://katcr.to", "https://kickass.sx", "https://kickass.tw")

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.bases = list(dict.fromkeys([self.base_url, *self.MIRRORS]))

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        rows, base = [], self.base_url
        for base in self.bases:
            try:
                r = await bounded_get(client,
                    f"{base}/usearch/{urllib.parse.quote_plus(query)}/")
            except httpx.HTTPError:
                continue
            if r.status_code == 200:
                rows = self._ROW.findall(r.text)
                # a working search that finds nothing is an answer: stop here
                break
        if not rows:
            return []

        async def one(path, title, size, seeds):
            try:
                d = await bounded_get(client, base + path)
                m = _MAGNET.search(d.text)
                h = hash_from_magnet(m.group(1)) if m else None
                if not h:
                    return None
                return Torrent(
                    info_hash=h,
                    title=re.sub(r"<[^>]+>", "", _html.unescape(title)).strip(),
                    size=parse_size(size),
                    seeders=int(seeds.replace(",", "")),
                    tracker="kickass", magnet=m.group(1) if m else None)
            except (httpx.HTTPError, ValueError):
                return None

        res = await asyncio.gather(*(one(*r) for r in rows[:_MAX_DETAIL]),
                                   return_exceptions=True)
        return [t for t in res if isinstance(t, Torrent)]


class TorrentzScraper(Scraper):
    """torrentz.cc — Torrentz2-style meta-index; rows are hash-links (no
    magnets) + size/seeds inline. No Cloudflare currently."""
    name = "torrentz"
    _ROW = re.compile(
        r'<dt><a href="/([0-9a-fA-F]{40})">(.*?)</a>.*?'
        r'<span class="s">([^<]*)</span>\s*'
        r'<span class="u" title="seeds">([\d,]+)</span>',
        re.S)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        try:
            r = await bounded_get(client, 
                f"{self.base_url}/search", params={"q": query})
            if r.status_code != 200:
                return []
        except httpx.HTTPError:
            return []
        out = []
        for h, title, size, seeds in self._ROW.findall(r.text):
            title = re.sub(r"<[^>]+>", "", _html.unescape(title)).strip()
            magnet = (f"magnet:?xt=urn:btih:{h}"
                      f"&dn={urllib.parse.quote(title)}")
            try:
                seeders = int(seeds.replace(",", ""))
            except ValueError:
                seeders = None
            out.append(Torrent(
                info_hash=h.lower(), title=title,
                size=parse_size(size), seeders=seeders,
                tracker="torrentz", magnet=magnet))
        return out


class TorrentClawScraper(Scraper):
    """torrentclaw.to — JSON API. Rich metadata free, but infoHash/magnet
    require a free API key (api_key param / Bearer header)."""
    name = "torrentclaw"

    def __init__(self, base_url: str, api_key: str | None = None):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or ""

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        params = {"q": query}
        if media_type == "movie":
            params["type"] = "movie"
        elif media_type == "series":
            params["type"] = "show"
        if imdb_id:
            params["imdbid"] = imdb_id
        if self.api_key:
            params["api_key"] = self.api_key
        try:
            r = await bounded_get(client, f"{self.base_url}/api/v1/search", params=params)
            if r.status_code != 200:
                return []
            data = r.json()
        except (httpx.HTTPError, ValueError):
            return []
        out = []
        for res in data.get("results") or []:
            for t in res.get("torrents") or []:
                h = (t.get("infoHash") or t.get("info_hash") or "").lower()
                magnet = t.get("magnet") or t.get("magnetUrl")
                if not h:
                    h = hash_from_magnet(magnet) or ""
                if not h:
                    continue
                try:
                    size = int(t.get("sizeBytes") or 0) or None
                except (TypeError, ValueError):
                    size = None
                out.append(Torrent(
                    info_hash=h,
                    title=t.get("rawTitle") or res.get("title") or "",
                    size=size, seeders=t.get("seeders"),
                    tracker=t.get("source") or "torrentclaw",
                    magnet=magnet))
        return out


class RutorScraper(Scraper):
    """rutor.is/.info — <tr class="gai|tum"> rows: inline magnet, /torrent/
    anchor title, size in GB col, seeds in green span. Path is /search/{q}."""
    name = "rutor"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        try:
            # every word must be in the name, and Russian names drop a leading
            # article ("1+1 / Intouchables" for "The Intouchables")
            q = re.sub(r"^(the|a|an)\s+", "", query.strip(), flags=re.I)
            r = await bounded_get(client, f"{self.base_url}/search/{urllib.parse.quote(q, safe='')}")
            if r.status_code != 200:
                return []
        except httpx.HTTPError:
            return []
        out = []
        for chunk in re.split(r'<tr class="(?:gai|tum)">', r.text):
            m = _MAGNET.search(chunk)
            if not m:
                continue
            h = hash_from_magnet(m.group(1))
            if not h:
                continue
            t = re.search(r'/torrent/\d+/[^"]*">([^<]{4,300})</a>', chunk)
            sm = re.search(r"([\d.,]+)&nbsp;GB", chunk, re.I)
            sd = re.search(r'alt="S"\s*/>\s*&nbsp;(\d+)', chunk)
            out.append(Torrent(
                info_hash=h, title=t.group(1).strip() if t else "",
                size=int(float(sm.group(1)) * 1e9) if sm else None,
                seeders=int(sd.group(1)) if sd else None,
                tracker="rutor", magnet=m.group(1)))
        return out
