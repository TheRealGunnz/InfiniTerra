"""1337x — official mirrors (per 1337x-status.org PGP-signed list).
Search rows carry title/seeds/size; the magnet only lives on each torrent's
detail page, so we fetch a bounded number concurrently.
NOTE: 1337x sits behind Cloudflare anti-bot — under sustained attack they
challenge/ban aggressively; this scraper is best-effort.

Rows are kept only when their name holds every word of the title, and the
year or episode asked for ranks first, before the detail pages are opened:
1337x.la (a copy of the site, added 2026-12-27) matches ANY word of a search
and doesn't rank by relevance, so it is searched with the title's most
distinctive word alone and its rows are sorted out here."""

import asyncio
import html
import re

import httpx

from .base import Scraper, Torrent, hash_from_magnet, parse_size
from ..urlvalidate import bounded_get
import urllib.parse

_MIRRORS = ("1337x.tube", "1337x.la", "1337x.to", "1337x.st", "x1337x.ws",
            "x1337x.eu", "x1337x.se", "x1337x.cc")
# mirrors whose search matches any one word: searched by one word instead
_ANY_WORD = {"1337x.la"}
_STOP = {"the", "a", "an", "and", "of", "&"}
_YEAR = re.compile(r"(19|20)\d\d")
_EP = re.compile(r"s(\d{1,2})e(\d{1,3})")
_SEASON = re.compile(r"s(\d{1,2})")
_ROW = re.compile(
    r'href="(?:https?://[^/]+)?(/torrent/\d+/[^/"]+/?)"[^>]*>([^<]+)</a>'
    r".*?seeds[^0-9]{0,60}([\d,]+)",
    re.S,
)
_MAX_DETAIL = 8


class X1337xScraper(Scraper):
    name = "1337x"

    def __init__(self, mirrors=_MIRRORS):
        self.mirrors = list(mirrors)
        # one request per page for a whole title search: the queries for a
        # title ("Name 2024", "Name") can come down to the same one-word search
        self._pages: dict[str, asyncio.Future] = {}

    async def _page(self, client, url: str) -> str | None:
        task = self._pages.get(url)
        if task is None:
            async def get():
                try:
                    r = await bounded_get(client, url)
                except httpx.HTTPError:
                    return None
                return r.text if r.status_code == 200 and "/torrent/" in r.text else None
            task = self._pages[url] = asyncio.ensure_future(get())
        return await asyncio.shield(task)

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        want = _Wanted(query)
        for domain in self.mirrors:
            for text in (want.one_words if domain in _ANY_WORD else [query]):
                q = urllib.parse.quote(text, safe="")
                for path in (f"/search/{q}/1/", f"/search/?q={q}"):
                    page = await self._page(client, f"https://{domain}{path}")
                    if page is None:
                        continue
                    rows = want.pick(_parse_rows(page))
                    if rows:
                        return await self._resolve(client, f"https://{domain}", rows)
                    break
        return []

    async def _resolve(self, client, base, rows):
        async def one(path, title, seeds, size):
            try:
                r = await bounded_get(client, base + path)
                m = re.search(r'href="(magnet:\?xt=[^"]+)"', r.text)
                h = hash_from_magnet(m.group(1) if m else None)
                if not h:
                    return None
                return Torrent(
                    info_hash=h,
                    title=title,
                    size=size or parse_size(
                        re.search(r"(?i)total size[^<]*<[^>]*>\s*([^<]+)", r.text)
                        .group(1) if re.search(r"(?i)total size[^<]*<[^>]*>\s*([^<]+)", r.text) else None
                    ),
                    seeders=seeds,
                    tracker="1337x",
                    magnet=m.group(1) if m else None,
                )
            except (httpx.HTTPError, AttributeError):
                return None

        res = await asyncio.gather(
            *(one(*r) for r in rows[:_MAX_DETAIL]), return_exceptions=True
        )
        return [t for t in res if isinstance(t, Torrent)]


def _words(text: str) -> list[str]:
    text = html.unescape(text).lower().replace("'", "").replace("\u2019", "")
    return re.findall(r"[a-z0-9]+", text)


class _Wanted:
    """What a search asks for: the title's words (all needed), and the year,
    episode or season (ranked first; another year or episode is dropped)."""

    def __init__(self, query: str):
        words = _words(query)
        self.year = words.pop() if len(words) > 1 and _YEAR.fullmatch(words[-1]) else None
        self.ep = self.season = None
        if words and (m := _EP.fullmatch(words[-1])):
            words.pop(); self.ep = (int(m[1]), int(m[2])); self.season = int(m[1])
        elif len(words) > 1 and (m := _SEASON.fullmatch(words[-1])):
            words.pop(); self.season = int(m[1])
        self.title = [w for w in words if w not in _STOP] or words
        # for an any-word search: the two longest title words, tried in turn
        # (a long word is usually a rare one), each only if the last found
        # nothing
        long = sorted(dict.fromkeys(w for w in self.title if len(w) >= 4), key=len, reverse=True)
        # then the whole search, which sometimes has it on the first page
        self.one_words = list(dict.fromkeys([*long[:2], query]))

    def score(self, name: str) -> int | None:
        w = _words(name)
        have = set(w)
        # release names start with the title (after a "[group]" tag, if any)
        lead = [x for x in _words(re.sub(r"^\s*[\[(][^\])]*[\])]", "", html.unescape(name)))
                if x not in _STOP]
        if lead[:len(self.title)] != self.title:
            return None
        years = {x for x in w if _YEAR.fullmatch(x)} - set(self.title)
        if self.year and years and self.year not in years:
            return None
        eps = {(int(m[1]), int(m[2])) for x in w if (m := _EP.fullmatch(x))}
        seasons = {int(m[1]) for x in w if (m := _SEASON.fullmatch(x))} | {s for s, _ in eps}
        if self.ep and eps and self.ep not in eps:
            return None
        if self.season is not None and seasons and self.season not in seasons:
            return None
        # an episode search wants an episode or a season pack, not a film or
        # an app that shares the title's words
        if self.season is not None and not seasons and not have & {"season", "complete"}:
            return None
        return (2 if self.ep and self.ep in eps else 0) \
            + (1 if self.season is not None and self.season in seasons else 0) \
            + (1 if self.year and self.year in years else 0)

    def pick(self, rows: list) -> list:
        scored = [(self.score(r[1]), i, r) for i, r in enumerate(rows)]
        kept = [(sc, i, r) for sc, i, r in scored if sc is not None]
        kept.sort(key=lambda x: (-x[0], -(x[2][2] or 0), x[1]))
        return [r for _, _, r in kept]


def _parse_rows(html: str):
    """(detail_path, title, seeds) — 1337x table-list rows."""
    out = []
    for m in _ROW.finditer(html):
        try:
            seeds = int(m.group(3).replace(",", ""))
        except ValueError:
            seeds = None
        sm = re.search(r"([\d.,]+\s*[KMGT]i?B)",
                       html[m.end():m.end() + 500], re.I)
        out.append((m.group(1), m.group(2).strip(), seeds,
                    parse_size(sm.group(1)) if sm else None))
    return out
