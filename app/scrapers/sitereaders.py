"""GnulaHD, RetroTVE and AniTube read directly: StreamHub returns nothing for
them (2026-12-29). Each finds the page for exactly the title and year (or
season) asked for, and lists the video hosts that open: Vidara, ok.ru,
SaveFiles, Sendvid and Ashdi. A result holds the host's player page, read again when
it's played (resolve_embed), as the video addresses expire.

Vidara and ok.ru tie an address to the IP that asked for it, so those play
only for viewers who share this server's public address."""

import asyncio
import base64
import hashlib
import html
import json
import re
import unicodedata
from urllib.parse import quote_plus, urlparse

import httpx

from ..settings import get_settings
from .base import Scraper, Torrent

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140"}
GNULA = "https://ww3.gnulahd.nu"      # moved? see dominiosgnulahd.com
RETRO = "https://retrotve.com"
ANITUBE = "https://anitube.in.ua"
_OKRU_SIZES = {"ultra": "2160p", "quad": "1440p", "full": "1080p", "hd": "720p", "sd": "480p"}


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", html.unescape(text or "")).casefold()
    return "".join(c for c in text if c.isalnum())


async def _text(client, url, referer=None, **kw) -> str:
    try:
        r = await client.get(url, headers={**UA, **({"Referer": referer} if referer else {})}, **kw)
    except httpx.HTTPError:
        return ""
    return r.text if r.status_code == 200 else ""


# ----------------------------------------------------------------- video hosts

async def _video(client, url: str) -> tuple[str, str] | None:
    """(video address, resolution or "") behind a host's player page."""
    p = urlparse(url)
    host, code = p.netloc.lower(), p.path.rstrip("/").split("/")[-1]
    try:
        if host == "vidara.to":
            r = await client.post("https://vidara.to/api/stream", headers={**UA, "Referer": url},
                                  json={"filecode": code, "device": "web"})
            u = r.json().get("streaming_url") if r.status_code == 200 else None
            return (u, "") if u else None
        if host == "savefiles.com":
            r = await client.post("https://savefiles.com/dl", headers={**UA, "Referer": url},
                                  data={"op": "embed", "file_code": code, "auto": "1",
                                        "referer": GNULA + "/"})
            m = re.search(r'src:\s*"(https://[^"]+\.m3u8[^"]*)"', r.text)
            return (m[1], "") if m else None
        if host == "ok.ru":
            m = re.search(r'data-options="([^"]+)"', await _text(client, url))
            data = json.loads(html.unescape(m[1]))["flashvars"]["metadata"] if m else {}
            data = json.loads(data) if isinstance(data, str) else data
            videos = data.get("videos") or []
            return (videos[-1]["url"], _OKRU_SIZES.get(videos[-1]["name"], "")) if videos else None
        if host == "sendvid.com":
            m = re.search(r'<source[^>]+src="(https://[^"]+\.mp4[^"]*)"', await _text(client, url))
            return (html.unescape(m[1]), "") if m else None
        if host == "ashdi.vip":
            m = re.search(r"file:\s*'(https://[^']+\.m3u8)'", await _text(client, url, ANITUBE + "/"))
            return (m[1], "") if m else None
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return None


HOSTS = ("vidara.to", "savefiles.com", "ok.ru", "ashdi.vip", "sendvid.com")


def is_embed(url: str) -> bool:
    return urlparse(url).netloc.lower() in HOSTS


async def resolve_embed(client, url: str) -> str | None:
    found = await _video(client, url) if is_embed(url) else None
    return found[0] if found else None


async def _opens(client, url: str) -> str | None:
    """The resolution ("" unknown) of a player page whose video answers."""
    found = await _video(client, url)
    if not found:
        return None
    video, size = found
    playlist = ".m3u8" in video
    try:
        r = await client.get(video, headers=UA if playlist else {**UA, "Range": "bytes=0-1023"},
                             follow_redirects=True)
    except httpx.HTTPError:
        return None
    if r.status_code not in (200, 206) or r.headers.get("content-type", "").startswith("text/html"):
        return None
    heights = [int(h) for h in re.findall(r"RESOLUTION=\d+x(\d+)", r.text)] if playlist else []
    if heights and not size:
        top = max(heights)
        size = next((f"{s}p" for s in (2160, 1440, 1080, 720, 480, 360) if top >= s * 0.75), "")
    return size


# ------------------------------------------------------------------- the title

async def _known(client, imdb_id: str, media_type: str, language: str) -> tuple[list[str], int | None]:
    """A title's names in one language (and its original name) and its year,
    from TMDB."""
    key = get_settings().tmdb_api_key
    if not key or not re.fullmatch(r"tt\d+", imdb_id or ""):
        return [], None
    try:
        r = await client.get(f"https://api.themoviedb.org/3/find/{imdb_id}",
                             params={"api_key": key, "external_source": "imdb_id",
                                     "language": language})
        d = r.json() if r.status_code == 200 else {}
    except (httpx.HTTPError, ValueError):
        return [], None
    hit = (d.get("movie_results" if media_type == "movie" else "tv_results") or [{}])[0]
    names = [hit.get(k) for k in ("title", "name", "original_title", "original_name")]
    date = hit.get("release_date") or hit.get("first_air_date") or ""
    return [n for n in dict.fromkeys(names) if n], int(date[:4]) if date[:4].isdigit() else None


def _near(a: int | None, b: int | None) -> bool:
    return a is not None and b is not None and abs(a - b) <= 1


class SiteReader(Scraper):
    by_id = True

    def __init__(self, name: str, label: str):
        self.name, self.label = name, label

    async def _players(self, client, query, media_type, imdb_id, season, episode) -> list[tuple]:
        """[(player page, words for the result's name, languages)]"""
        raise NotImplementedError

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        media_type = "movie" if media_type == "movie" else "series"
        if media_type == "series" and episode is None:
            return []
        try:
            players = await self._players(client, query, media_type, imdb_id, season, episode)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return []
        players = [p for p in players if is_embed(p[0])][:12]
        gate = asyncio.Semaphore(6)

        async def check(url):
            async with gate:
                try:
                    return await asyncio.wait_for(_opens(client, url), 5.0)
                except asyncio.TimeoutError:
                    return None
        sizes = await asyncio.gather(*(check(p[0]) for p in players))
        number = f"S{season or 1:02d}E{episode:02d}" if media_type == "series" else ""
        out = []
        for (url, words, languages), size in zip(players, sizes):
            if size is None:
                continue
            title = " ".join(x for x in (query, number, size, words, self.label) if x)
            out.append(Torrent(info_hash=hashlib.sha1(url.encode()).hexdigest(), title=title,
                               size=None, seeders=None, tracker=self.name, magnet=url,
                               trusted=True, languages=list(languages)))
        return out


class GnulaHDReader(SiteReader):
    async def _players(self, client, query, media_type, imdb_id, season, episode):
        names, year = await _known(client, imdb_id, media_type, "es-MX")
        spain, _ = await _known(client, imdb_id, media_type, "es-ES")
        names = list(dict.fromkeys(names + spain + [query]))
        if not year:
            return []
        wanted, cards = {norm(n) for n in names}, []
        for name in names[:3]:
            page = await _text(client, f"{GNULA}/?s={quote_plus(name)}")
            cards += [u for u, t in re.findall(
                rf'<a[^>]*class="gnrd-card[ "][^>]*href="({GNULA}/ver/[^"]+)"[^>]*title="([^"]*)"', page)
                if norm(t) in wanted and u not in cards]
            if cards:
                break
        for url in cards[:4]:
            page = await _text(client, url)
            found = re.search(r"\((\d{4})\)", page[:page.find("</title>") + 8]) \
                or re.search(r"(?:Pelicula|Serie|Anime)\s*·\s*(\d{4})", re.sub(r"<[^>]+>", " ", page))
            if not found or not _near(int(found[1]), year):
                continue
            if media_type == "series":
                m = re.search(rf'href="({GNULA}/[^"]+-{season or 1}x0?{episode}/)"', page)
                if not m:
                    continue
                url, page = m[1], await _text(client, m[1])
            return await self._servers(client, url, page)
        return []

    async def _servers(self, client, url, page):
        pid = re.search(r"_gnrdPid\s*=\s*(\d+)", page)
        tok = re.search(r'_gnrdTok\s*=\s*"([^"]+)"', page)
        ids = (pid[1], tok[1]) if pid and tok else None
        if not ids:
            m = re.search(r'data-id="(\d+)"[^>]*data-t="([^"]+)"', page)
            ids = m.groups() if m else None
        if not ids:
            return []
        r = await client.get(f"{GNULA}/wp-json/gnrd/v1/player", params={"id": ids[0], "t": ids[1]},
                             headers={**UA, "Referer": url})
        packed = base64.b64decode(r.json()["p"])
        data = json.loads(bytes(b ^ b"gN7d"[i & 3] for i, b in enumerate(packed)))
        languages = {"latino": ["Latino"], "castellano": ["Spanish"]}
        return [(s["src"].split("#")[0], lang.get("label") or "",
                 languages.get(str(lang.get("label")).lower(), []))
                for lang in data.get("langs") or [] for s in lang.get("servers") or []]


class RetroTVEReader(SiteReader):
    async def _players(self, client, query, media_type, imdb_id, season, episode):
        names, year = await _known(client, imdb_id, media_type, "es-MX")
        names = list(dict.fromkeys(names + [query]))
        if not year:
            return []
        kind, wanted = "pelicula" if media_type == "movie" else "serie", {norm(n) for n in names}
        links: list[str] = []
        for name in names[:3]:
            page = await _text(client, f"{RETRO}/?s={quote_plus(name)}")
            links += [u for u in re.findall(rf'href="({RETRO}/{kind}/[^"]+)"', page) if u not in links]
        for url in links[:6]:
            page = await _text(client, url)
            original = re.search(r"Original title:\s*</strong>\s*([^<]+)", page)
            heading = re.search(r"<h1[^>]*>([^<]+)", page)
            dated = re.search(r'class="Date[^"]*">\s*(\d{4})', page)
            if not dated or not _near(int(dated[1]), year) or not wanted & {
                    norm(m[1]) for m in (original, heading) if m}:
                continue
            if media_type == "series":
                s = season or 1
                m = re.search(rf'href="({RETRO}/seriestv/[^"]+(?:temporada{s}-episodio{episode}|-{s}x{episode})/)"',
                              page)
                if not m:
                    continue
                url, page = m[1], await _text(client, m[1])
            page = html.unescape(html.unescape(page))     # one tab is escaped twice
            out = []
            for tab in list(dict.fromkeys(re.findall(
                    rf'{RETRO}/\?trembed=\d+&[^\s"\'<>]+', page)))[:4]:
                frame = re.search(r'<iframe[^>]+src="([^"]+)"', await _text(client, tab, url), re.I)
                if frame:
                    src = html.unescape(frame[1])
                    out.append(("https:" + src if src.startswith("//") else src, "Latino", ["Latino"]))
            return out
        return []


_SEASON = re.compile(r"\s*[(\[]?(?:(\d+)\s*сезон|сезон\s*(\d+))[)\]]?.*$", re.I)
_NAME_SEASON = re.compile(r"\s+(?:(\d+)(?:st|nd|rd|th) season|season (\d+)|([2-9]))$", re.I)


def season_of(title: str) -> tuple[str, int]:
    """("Name", 2) from "Name (2 сезон)"; no marker is the first season."""
    m = _SEASON.search(title)
    return (title[:m.start()].strip(), int(m[1] or m[2])) if m else (title.strip(), 1)


def pick_base(bases: list[str], uk_names: list[str]) -> str | None:
    """Which of the found titles is the one asked for: the one with its
    Ukrainian name, or the one all the others add to ("Наруто: ...")."""
    wanted = {norm(n) for n in uk_names}
    for b in bases:
        if norm(b) in wanted:
            return norm(b)
    short = min((norm(b) for b in bases), key=len, default=None)
    return short if short and all(norm(b).startswith(short) for b in bases) else None


class AniTubeReader(SiteReader):
    async def _players(self, client, query, media_type, imdb_id, season, episode):
        named = _NAME_SEASON.search(query)
        base_query = query[:named.start()] if named else query
        season = season or (int(next(g for g in named.groups() if g)) if named else 1)
        uk, year = await _known(client, imdb_id, media_type, "uk-UA")
        r = await client.post(f"{ANITUBE}/index.php?do=search", headers=UA, data={
            "do": "search", "subaction": "search", "story": base_query})
        urls = list(dict.fromkeys(re.findall(rf'href="({ANITUBE}/\d+-[^"#]+\.html)"', r.text)))
        pages = []

        async def read(url):
            page = await _text(client, url)
            t = re.search(r'property="og:title" content="([^"]*)"', page) \
                or re.search(r"<title>([^<]*)", page)
            y = re.search(r"Рік виходу аніме:(?:\s|<[^>]+>)*(\d{4})", page)
            if t:
                name = re.sub(r"\s*(?:аніме )?українською(?: онлайн)?.*$", "", html.unescape(t[1]))
                pages.append((*season_of(name), int(y[1]) if y else None, url, page))
        await asyncio.gather(*(read(u) for u in urls[:12]))
        target = pick_base([p[0] for p in pages], uk)
        same = [p for p in pages if norm(p[0]) == target]
        first = [p for p in same if p[1] == 1]
        # the same name from another year is another work
        if year and first and not any(_near(p[2], year) for p in first):
            return []
        chosen = [p for p in same if media_type == "movie" or p[1] == season]
        if year and not first:
            chosen = [p for p in chosen if p[2] and p[2] >= year - 1]
        if len(chosen) != 1:
            return []
        url, page = chosen[0][3], chosen[0][4]
        login = re.search(r"dle_login_hash *= *'([0-9a-f]+)'", page)
        news = re.search(r"/(\d+)-", url)
        if not login or not news:
            return []
        r = await client.get(f"{ANITUBE}/engine/ajax/playlists.php", params={
            "news_id": news[1], "xfield": "playlist", "user_hash": login[1]},
            headers={**UA, "Referer": url, "X-Requested-With": "XMLHttpRequest"})
        body = r.json().get("response") or ""
        studios = dict(re.findall(r'<li[^>]*data-id="(0_\d+_\d+)"[^>]*>([^<]*)<', body))
        out = []
        for src, group, label in re.findall(
                r'<li[^>]*data-file="([^"]+)"[^>]*data-id="([^"]*)"[^>]*>([^<]*)<', body):
            number = re.match(r"\s*(\d+)", label)
            if media_type != "movie" and (not number or int(number[1]) != episode):
                continue
            studio = studios.get("_".join(group.split("_")[:3]), "")
            studio = "" if "ПЛЕЄР" in studio else studio
            out.append(("https:" + src if src.startswith("//") else src, studio, ["Ukrainian"]))
        return out


READERS = {"cs-gnulahd": (GnulaHDReader, "GnulaHD"), "cs-retrotve": (RetroTVEReader, "RetroTVE"),
           "anitube": (AniTubeReader, "AniTube")}


def reader(name: str) -> SiteReader:
    cls, label = READERS[name]
    return cls(name, label)
