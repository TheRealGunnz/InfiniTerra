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
    name = "tgx"
    _SL = re.compile(
        r'Seeders/Leechers">\s*\[<font color="green"><b>([\d,]+)</b></font>/'
        r'<font color="#ff0000"><b>([\d,]+)</b>', re.S)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        url = f"{self.base_url}/?search={urllib.parse.quote_plus(query)}&lang=en"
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
        for m in re.finditer(r'href="(magnet:\?xt=urn:btih:([0-9a-fA-F]{40})[^"]*)"',
                             page):
            h = m.group(2).lower()
            if h in seen:
                continue
            seen.add(h)
            dn = re.search(r"dn=([^&]+)", m.group(1))
            title = urllib.parse.unquote_plus(dn.group(1)) if dn else ""
            title = re.sub(r"^\[bitsearch[^]]*\]\s*", "", title)
            block = page[m.start():m.start() + 1500]
            sd = re.search(r"(\d+)\s*seed", block, re.I)
            sm = re.search(r"([\d.,]+\s*[KMGT]i?B)", block, re.I)
            out.append(Torrent(
                info_hash=h, title=title,
                size=parse_size(sm.group(1)) if sm else None,
                seeders=int(sd.group(1)) if sd else None,
                tracker="bitsearch", magnet=m.group(1)))
        return out


class LimeTorrentsScraper(Scraper):
    name = "limetorrents"
    _LINK = re.compile(
        r'href="(https?://itorrents\.net/torrent/([0-9a-fA-F]{40})[^"]*)"', re.I)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        try:
            r = await bounded_get(client, f"{self.base_url}/search/all/{urllib.parse.quote(query, safe='')}/")
            if r.status_code != 200:
                return []
        except httpx.HTTPError:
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
            t = (re.search(r'sr-torrent-link"[^>]*title="([^"]{4,300})"', chunk) or
                 re.search(r'sr-torrent-link"[^>]*>([^<]{4,300})</a>', chunk) or
                 re.search(r'details\.php[^"]*"[^>]*>([^<]{4,300})</a>', chunk))
            sd = (re.search(r'sr-seed">(\d+)</span>', chunk) or
                  re.search(r'<span class="g">(\d+)</span>', chunk))
            sm = (re.search(r'sr-col-size">([^<]+)', chunk) or
                  re.search(r'white-space:nowrap[^>]*>\s*([^<]+)', chunk))
            t = re.sub(r"<[^>]+>", "", t.group(1)) if t else ""
            out.append(Torrent(
                info_hash=h, title=t.strip(),
                size=parse_size(sm.group(1).strip()) if sm else None,
                seeders=int(sd.group(1)) if sd else None,
                tracker="uindex", magnet=m.group(1)))
        return out


class BT4GScraper(Scraper):
    name = "bt4g"
    _ROW = re.compile(
        r'href="(/magnet/[A-Za-z0-9]+)"[^>]*>(.*?)</a>'
        r'.*?notion-file-size">([^<]+)'
        r'.*?id="seeders">([\d,]+)', re.S)
    _BTIH = re.compile(r'btih:([0-9a-fA-F]{40})')

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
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
    name = "kickass"
    _ROW = re.compile(
        r'href="(/[^"]+-t\d+\.html)"[^>]*class="cellMainLink">(.*?)</a>'
        r'.*?nobr center">\s*([^<]+?)\s*</td>'
        r'.*?green center">\s*([\d,]+)\s*</td>',
        re.S)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        try:
            r = await bounded_get(client, 
                f"{self.base_url}/usearch/{urllib.parse.quote_plus(query)}/")
            if r.status_code != 200:
                return []
        except httpx.HTTPError:
            return []
        rows = self._ROW.findall(r.text)
        if not rows:
            return []

        async def one(path, title, size, seeds):
            try:
                d = await bounded_get(client, self.base_url + path)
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
    name = "rutor"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        try:
            r = await bounded_get(client, f"{self.base_url}/search/{urllib.parse.quote(query, safe='')}")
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
