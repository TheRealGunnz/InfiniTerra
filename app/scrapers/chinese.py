"""1lou (BT之家, www.1lou.me): a Chinese Xiuno forum that TorrentsDB reads,
checked to work without an account (2026-12-28). Its search is a JSON API
(search/api/search.php?q=); each topic page carries .torrent attachments
(attach-download-<id>.htm), named after the release: one for a film, one an
episode for a series. No magnets anywhere, so the info hash is read from the
.torrent file itself, and kept, as an attachment never changes.
Never raise: [] on failure."""

import asyncio
import html as _html
import re
import time

import httpx

from .base import Scraper, Torrent, hash_from_torrent, parse_size
from .regional import CHROME, Gate, _limited, _page, _resting
from ..urlvalidate import bounded_get

# the forums with films and series: 1 latest films, 3 HD films, 2 TV series,
# 4 HD series, 10 documentaries and variety, 17 anime (the rest are cloud
# drive links, music, games, books and the site's own)
_FIDS = {"movie": {1, 3, 10, 17}, "series": {2, 4, 10, 17}}
_MAX_TOPICS = 5
_MAX_FILES = 10
_EPISODE = re.compile(r"\bS(\d{1,2})(?:E(\d{1,3}))?(?!\d)", re.I)
_YEAR = re.compile(r"\b(19|20)\d{2}\b")
_ATTACH = re.compile(
    r'attach-download-(\d+)\.htm"[^>]*>\s*<i[^>]*></i>\s*([^<]+?\.torrent)\s*</a>')
_SIZE = re.compile(r"([\d.]+\s*[KMGT]B)\b", re.I)




def _clean(fname: str) -> str:
    """'Film.2023.1080p-GRP[1LOU.ME].torrent' / '...-GRP.mkv.bt.torrent' ->
    'Film.2023.1080p-GRP'. The audio stays for the parser to read: most
    releases here are the original with Chinese subtitles (中文字幕), so no
    language is assumed."""
    t = re.sub(r"\.torrent$", "", fname, flags=re.I)
    t = re.sub(r"\[(?:www\.)?1lou\.[a-z]+\]", "", t, flags=re.I)
    t = re.sub(r"(\.(?:mkv|mp4|avi|ts|bt))+$", "", t, flags=re.I)
    return t.strip(" .-_") or fname


class OneLouScraper(Scraper):
    name = "onelou"
    # one search a title, then a few topic pages and .torrent files
    gate = Gate(burst=6, every=1.0, patience=5.0)
    # attachment id -> info hash (they never change); topic id -> (until, files)
    _hashes: dict[str, str] = {}
    _topics: dict[str, tuple[float, list[tuple[str, str]]]] = {}

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        # the forum's search takes names, not episode codes; the season and
        # episode asked pick the files inside each topic
        name = _EPISODE.sub("", query).strip()
        if not name:
            return []
        url = f"{self.base_url}/search/api/search.php"
        if _resting(url) or not await self.gate.take():
            return []
        try:
            r = await bounded_get(client, url, params={"q": name},
                                  headers={**CHROME, "Accept": "application/json"})
            hits = None if _limited(url, r) or r.status_code != 200 \
                else (r.json().get("data") or {}).get("hits")
        except (httpx.HTTPError, ValueError, AttributeError):
            return []
        words = [w for w in re.findall(r"[a-z0-9]+", _YEAR.sub("", name).lower())
                 if len(w) > 1 or w.isdigit()]
        ym = _YEAR.search(name)
        year = int(ym.group(0)) if ym else None
        series = media_type != "movie"
        fids = _FIDS["series" if series else "movie"]
        topics, seen = [], set()
        for h in hits or []:
            if not isinstance(h, dict):
                continue
            tid, subject = str(h.get("tid") or ""), str(h.get("subject") or "")
            if not tid.isdigit() or tid in seen or h.get("fid") not in fids:
                continue
            low = subject.lower()
            # every word of the name, each as a whole word (a name in Chinese
            # characters only: the name itself)
            if words and not all(re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", low)
                                 for w in words):
                continue
            if not words and _YEAR.sub("", name).strip().lower() not in low:
                continue
            if year is not None:
                years = [int(y.group(0)) for y in _YEAR.finditer(subject)]
                if years and not any(abs(y - year) <= 1 for y in years):
                    continue
            seen.add(tid)
            topics.append((tid, subject))
        topics = topics[:_MAX_TOPICS]
        lists = await asyncio.gather(*(self._files(client, tid) for tid, _ in topics))
        wanted = []
        for (tid, subject), files in zip(topics, lists):
            for aid, fname in files:
                if series and season is not None:
                    m = _EPISODE.search(fname)
                    if m and int(m.group(1)) != season:
                        continue
                    if m and m.group(2) and episode is not None and int(m.group(2)) != episode:
                        continue
                wanted.append((aid, fname, subject, tid, len(files)))
        wanted = wanted[:_MAX_FILES]
        got = await asyncio.gather(*(self._hash(client, aid, tid) for aid, *_ in wanted))
        out, have = [], set()
        for (aid, fname, subject, tid, count), h in zip(wanted, got):
            if not h or h in have:
                continue
            have.add(h)
            title = _clean(fname)
            size = _SIZE.search(subject) if count == 1 else None
            out.append(Torrent(info_hash=h, title=title,
                               size=parse_size(size.group(1)) if size else None,
                               seeders=None, tracker="onelou"))
        return out

    async def _files(self, client, tid) -> list[tuple[str, str]]:
        hit = self._topics.get(tid)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        page = await _page(client, f"{self.base_url}/thread-{tid}.htm",
                           gate=self.gate, headers=CHROME)
        files = [(aid, _html.unescape(n).strip()) for aid, n in _ATTACH.findall(page or "")]
        if page is not None:
            if len(self._topics) > 512:
                now = time.monotonic()
                for k in [k for k, v in self._topics.items() if v[0] <= now]:
                    self._topics.pop(k, None)
            # a series topic gains episodes as they air
            self._topics[tid] = (time.monotonic() + 3600, files)
        return files

    async def _hash(self, client, aid, tid) -> str | None:
        if aid in self._hashes:
            return self._hashes[aid]
        url = f"{self.base_url}/attach-download-{aid}.htm"
        if _resting(url) or not await self.gate.take():
            return None
        try:
            r = await bounded_get(client, url, max_bytes=5_000_000, headers={
                **CHROME, "Referer": f"{self.base_url}/thread-{tid}.htm"})
        except (httpx.HTTPError, ValueError, RuntimeError):
            return None
        if _limited(url, r) or r.status_code != 200:
            return None
        h = hash_from_torrent(r.content)
        if h:
            if len(self._hashes) > 20000:
                self._hashes.clear()
            self._hashes[aid] = h
        return h
