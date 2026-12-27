"""Spanish-language sites that Torrentio, Peerflix and TorrentClaw read, each
checked to work without an account (2026-12-24): PelisPanda (a JSON API),
Cinecalidad (Latin American Spanish) and MejorTorrent (behind Cloudflare, so
through FlareSolverr). DonTorrent and WolfTorrent share MejorTorrent's
catalogue but hand files out only after a proof-of-work, a captcha and a
per-address download limit, so MejorTorrent stands for all three. Films only:
these sites name series in Spanish, by season, in ways the matcher can't read.
Never raise: [] on failure."""

import asyncio
import html as _html
import re
import urllib.parse

import httpx

from . import cloudscrape
from .base import Scraper, Torrent, hash_from_magnet, hash_from_torrent, parse_size
from .regional import CHROME, Gate, _page, cf_page
from ..urlvalidate import bounded_get

_EPISODE = re.compile(r"\bS\d{1,2}(E\d{1,3})?\b", re.I)


def _language(text: str) -> list[str]:
    return ["Latino"] if re.search(r"latin|\blat\b", text or "", re.I) else ["Spanish"]


class PelisPandaScraper(Scraper):
    """PelisPanda (pelispanda.org): its site runs on a JSON API; a search
    names each film's slug, and the film's entry lists its downloads, each a
    magnet with quality and size."""
    name = "pelispanda"
    gate = Gate(burst=4, every=1.0)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def _json(self, client, url, **kw):
        if not await self.gate.take():
            return None
        try:
            r = await bounded_get(client, url, headers=CHROME, **kw)
            return r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if media_type != "movie":
            return []
        q = re.sub(r"\s+\b(19|20)\d{2}\b$", "", query).strip()
        found = await self._json(client, f"{self.base_url}/wp-json/wpreact/v1/search",
                                 params={"query": q})
        films = [r for r in (found or {}).get("results") or []
                 if isinstance(r, dict) and r.get("type") == "pelicula" and r.get("slug")]
        out, seen = [], set()
        for film in films[:3]:
            slug = urllib.parse.quote(str(film["slug"]), safe="-")
            entry = await self._json(client, f"{self.base_url}/wp-json/wpreact/v1/movie/{slug}")
            name = (entry or {}).get("original_title") or film.get("original_title") \
                or film.get("title") or ""
            year = (entry or {}).get("year") or film.get("year") or ""
            lang = _language(str((entry or {}).get("language") or film.get("language") or ""))
            for d in (entry or {}).get("downloads") or []:
                magnet = str(d.get("download_link") or "")
                h = hash_from_magnet(magnet) if magnet.startswith("magnet:") else None
                if not h or h in seen:
                    continue
                seen.add(h)
                out.append(Torrent(
                    info_hash=h, title=f"{name} ({year}) {d.get('quality') or ''}".strip(),
                    size=parse_size(d.get("size")), seeders=None, tracker="pelispanda",
                    magnet=magnet, languages=lang))
        return out


class CinecalidadScraper(Scraper):
    """Cinecalidad (cinecalidad.am): Latin American Spanish films. The search
    finds the film's page; each "?download=" link on it opens a page whose
    button holds a magnet, named in its dn."""
    name = "cinecalidad"
    gate = Gate(burst=4, every=1.5)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if media_type != "movie" or _EPISODE.search(query):
            return []
        q = re.sub(r"\s+\b(19|20)\d{2}\b$", "", query).strip()
        page = await _page(client, f"{self.base_url}/", gate=self.gate, headers=CHROME,
                           params={"s": q})
        if not page:
            return []
        base = re.escape(self.base_url)
        films = list(dict.fromkeys(re.findall(base + r"/ver-pelicula/[a-z0-9-]+/", page)))
        # the page also lists unrelated films (sidebar, "related"): keep the
        # ones whose address shares a title word, or "Dune Part Two" opened
        # Enola Holmes 2 (audit 2026-12-27)
        words = {w for w in re.findall(r"[a-z0-9]+", q.lower()) if len(w) > 2} or \
            set(re.findall(r"[a-z0-9]+", q.lower()))
        # most of the title's words: "parte" alone matched "Misión Imposible
        # ... parte uno" for "Duna: Parte dos"
        need = max(1, -(-len(words) // 2))
        films = [f for f in films
                 if len(words & set(f.rstrip("/").rsplit("/", 1)[-1].split("-"))) >= need]
        downloads = []
        for film in films[:2]:
            detail = await _page(client, film, gate=self.gate, headers=CHROME)
            for link in re.findall(re.escape(film) + r"\?download=[A-Za-z0-9=%]+", detail or ""):
                if link not in downloads:
                    downloads.append(_html.unescape(link))

        async def one(url):
            got = await _page(client, url, headers={**CHROME, "Referer": url.split("?")[0]})
            m = re.search(r'data-href="(magnet:\?xt=urn:btih:[^"]+)"', got or "")
            if not m:
                return None
            magnet = _html.unescape(m.group(1))
            h = hash_from_magnet(magnet)
            dn = urllib.parse.parse_qs(urllib.parse.urlsplit(magnet).query).get("dn", [""])[0]
            return Torrent(info_hash=h, title=dn.replace(".", " ").strip(), size=None,
                           seeders=None, tracker="cinecalidad", magnet=magnet,
                           languages=_language(dn)) if h and dn else None
        got = await asyncio.gather(*(one(u) for u in downloads[:6]))
        seen, out = set(), []
        for t in got:
            if t and t.info_hash not in seen:
                seen.add(t.info_hash)
                out.append(t)
        return out


class MejorTorrentScraper(Scraper):
    """MejorTorrent (mejortorrent.eu, numbered www hosts): behind a Cloudflare
    check, so pages come through FlareSolverr (one solve serves an hour). A
    search lists film pages; each links one .torrent, whose info hash is read
    from the file. The file is named "214840-Oppenheimer--2023---BluRay-720p"."""
    name = "mejortorrent"
    gate = Gate(burst=3, every=3.0, patience=1.0)
    # Cloudflare asks again when many pages come at once: two at a time
    at_once = asyncio.Semaphore(2)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if media_type != "movie" or not await self.gate.take():
            return []
        q = urllib.parse.quote_plus(re.sub(r"\s+\b(19|20)\d{2}\b$", "", query).strip())
        page = await cf_page(f"{self.base_url}/busqueda?q={q}")
        # the page also links other films (popular, latest): keep the ones named
        words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 1
                 and w not in ("the", "an", "of", "and")
                 and not re.fullmatch(r"(19|20)\d{2}", w)][:3]
        films = [p for p in dict.fromkeys(re.findall(
            r'href="(?:https?://[^/"]+)?(/pelicula/\d+/[a-z0-9-]+)"', page or ""))
            if all(w in p.rsplit("/", 1)[-1].split("-") for w in words)]

        async def one(path):
            async with self.at_once:
                detail = await cf_page(f"{self.base_url}{path}")
            m = re.search(r'href="((?:https?://[^/"]+)?/torrents/[^"]+\.torrent)"', detail or "")
            if not m:
                return None
            url = urllib.parse.urljoin(self.base_url + "/", m.group(1))
            async with self.at_once:
                h = hash_from_torrent(await self._file(client, url))
            if not h:
                return None
            name = urllib.parse.unquote(url.rsplit("/", 1)[-1])[:-len(".torrent")]
            name = re.sub(r"^\d+-", "", name)
            name = re.sub(r"\s+", " ", name.replace("-", " ")).strip()
            # the page gives no size
            return Torrent(info_hash=h, title=name, size=None, seeders=None,
                           tracker="mejortorrent", languages=["Spanish"])
        got = await asyncio.gather(*(one(p) for p in films[:4]))
        return [t for t in got if t]

    async def _file(self, client, url) -> bytes | None:
        entry = cloudscrape._solved_entry(cloudscrape._host(url)) or cloudscrape._cookie_entry(url)
        headers = {"User-Agent": entry[0], "Cookie": entry[1]} if entry else CHROME
        try:
            r = await bounded_get(client, url, headers=headers, max_bytes=5_000_000)
        except (httpx.HTTPError, ValueError, RuntimeError):
            return None
        return r.content if r.status_code == 200 else None


_LM_LANG = {"latino": "Latino", "ingles": "English", "inglés": "English", "english": "English",
            "portugues": "Portuguese", "portugués": "Portuguese", "castellano": "Spanish",
            "español": "Spanish", "espanol": "Spanish", "japones": "Japanese", "japonés": "Japanese"}


def _lm_languages(label: str) -> list[str]:
    """'Latino - Ingles - Portugues' or 'Latino/Inglés' -> our language names."""
    out = [_LM_LANG.get(w.strip().lower()) for w in re.split(r"[-/,|]", label or "")]
    return list(dict.fromkeys(x for x in out if x)) or ["Latino"]


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


_ES_TITLES: dict[str, list[str]] = {}


async def _spanish_titles(client, imdb_id: str, media_type: str) -> list[str]:
    """A film's or show's Latin American and Spain titles, from TMDB; needs
    the host's TMDB key (INFINITERRA_TMDB_API_KEY), else none."""
    from ..settings import get_settings
    key = get_settings().tmdb_api_key
    if not key or not re.fullmatch(r"tt\d+", imdb_id or ""):
        return []
    if imdb_id in _ES_TITLES:
        return _ES_TITLES[imdb_id]
    out = []
    for lang in ("es-MX", "es-ES"):
        try:
            r = await client.get(f"https://api.themoviedb.org/3/find/{imdb_id}", timeout=10,
                                 params={"api_key": key, "external_source": "imdb_id",
                                         "language": lang})
            d = r.json() if r.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            continue
        hit = (d.get("movie_results" if media_type == "movie" else "tv_results") or [{}])[0]
        t = hit.get("title") or hit.get("name")
        if t and t not in out:
            out.append(t)
    if len(_ES_TITLES) > 20000:
        _ES_TITLES.clear()
    _ES_TITLES[imdb_id] = out
    return out


class LaMovieScraper(Scraper):
    """LaMovie (lamovie.org, Latin American Spanish): its site runs on a JSON
    API. A search finds the film or show; each film or episode lists magnets,
    most of them dual or multi audio (Latino with English, often Portuguese)."""
    name = "lamovie"
    gate = Gate(burst=4, every=1.0)

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def _api(self, client, path, **params):
        if not await self.gate.take():
            return None
        try:
            r = await bounded_get(client, f"{self.base_url}/wp-api/v1/{path}",
                                  params=params, headers=CHROME)
            d = r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None
        return d.get("data") if isinstance(d, dict) and not d.get("error") else None

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if media_type == "series" and (season is None or episode is None):
            return []
        m = re.search(r"\s+\b((?:19|20)\d{2})$", query)
        year, title = (m.group(1), query[:m.start()].strip()) if m else (None, query.strip())
        if len(title) < 3:
            return []
        kinds = ("movies",) if media_type == "movie" else ("tvshows", "animes")
        want = _norm(title)

        def matches(found):
            return [p for p in (found or {}).get("posts") or [] if isinstance(p, dict)
                    and p.get("type") in kinds and p.get("_id")
                    and want in (_norm(p.get("original_title")),
                                 _norm(re.sub(r"\s*\(\d{4}\)$", "", str(p.get("title") or ""))))
                    and (not year or media_type != "movie"
                         or str(p.get("release_date") or "")[:4]
                         in (year, str(int(year) - 1), str(int(year) + 1)))]
        # its search knows only the Spanish titles: the original one matches
        # when both are the same, else ask TMDB for the Spanish ones
        posts = matches(await self._api(client, "search", postType="any", q=title, postsPerPage=30))
        if not posts and imdb_id:
            for es in await _spanish_titles(client, imdb_id, media_type):
                posts = matches(await self._api(client, "search", postType="any", q=es,
                                                postsPerPage=30))
                if posts:
                    break
        out, seen = [], set()
        for post in posts[:2]:
            name = post.get("original_title") or title
            target, tag = post["_id"], ""
            if media_type == "series":
                eps = await self._api(client, "single/episodes/list", _id=post["_id"],
                                      season=season, page=1, postsPerPage=100)
                ep = next((e for e in (eps or {}).get("posts") or []
                           if str(e.get("episode_number")) == str(episode)
                           and str(e.get("season_number")) == str(season)), None)
                if not ep:
                    continue
                target, tag = ep["_id"], f"S{int(season):02d}E{int(episode):02d}"
            player = await self._api(client, "player", postId=target, demo=0)
            for d in (player or {}).get("downloads") or []:
                magnet = str(d.get("url") or "")
                h = hash_from_magnet(magnet) if magnet.startswith("magnet:") else None
                if not h or h.lower() in seen:
                    continue
                seen.add(h.lower())
                dn = urllib.parse.parse_qs(urllib.parse.urlsplit(magnet).query).get("dn", [""])[0]
                when = tag or str(post.get("release_date") or "")[:4]
                label = f"{name} {when} {d.get('quality') or ''}"
                rel = label
                if dn and (not tag or re.search(tag, dn, re.I)):
                    # the release name, under the original title when it uses
                    # the Spanish one ("Proyecto.Fin.Del.Mundo.2026.1080P.Dual-Lat")
                    rel = dn
                    if _norm(name) not in _norm(dn):
                        cut = re.search(re.escape(when) if when else r"$", dn, re.I)
                        rest = dn[cut.end():] if cut and when else ""
                        rel = f"{name} {when} {rest.strip(' .-_')}" if rest.strip(" .-_") else label
                out.append(Torrent(
                    info_hash=h.lower(), title=" ".join(rel.split()), size=parse_size(d.get("size")),
                    seeders=None, tracker="lamovie", magnet=magnet,
                    languages=_lm_languages(str(d.get("language") or d.get("lang") or ""))))
        return out
