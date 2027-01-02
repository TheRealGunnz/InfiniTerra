import hashlib
import re

from .base import Scraper, Torrent
from . import cloudscrape
from .kwik import resolve_kwik

_API = "https://animepahe.pw/api"
_KWIK = re.compile(r'(?:data-src|href|src)="(https?://kwik\.[a-z]+/[ef]/[^"]+)"')


async def _api(client, params: str):
    url = f"{_API}?{params}"
    html = await cloudscrape.fetch(client, url)
    if not html:
        return None
    import html as htmllib
    import json
    text = html.strip()
    if not text.startswith("{"):
        m = re.search(r"<pre[^>]*>(.*?)</pre>", text, re.S)
        if not m:
            return None
        text = htmllib.unescape(m.group(1)).strip()
    try:
        return json.loads(text)
    except ValueError:
        return None


async def resolve_animepahe(client, play_url: str) -> str | None:
    html = await cloudscrape.fetch(client, play_url)
    if not html:
        return None
    links = _KWIK.findall(html)
    for link in links:
        out = await resolve_kwik(client, link, referer=play_url)
        if out:
            return out
    return None


class AnimePaheScraper(Scraper):
    name = "animepahe"
    supports = {"series", "anime", "movie"}

    def __init__(self, base_url: str = "https://animepahe.pw"):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None,
                     season=None, episode=None):
        q = re.sub(r"\s+s\d+(e\d+)?\b", "", query.lower()).strip()
        if not q or len(q) < 3:
            return []
        d = await _api(client, f"m=search&q={q.replace(' ', '+')}")
        if not d or not d.get("data"):
            return []
        out = []
        for hit in d["data"][:2]:
            session = hit.get("session")
            title = hit.get("title") or "?"
            if not session:
                continue
            ep_num = episode or 1
            ep_session = await self._episode_session(client, session, ep_num)
            if not ep_session:
                continue
            play = f"{self.base_url}/play/{session}/{ep_session}"
            t = f"{title} Episode {ep_num}"
            out.append(Torrent(
                info_hash=hashlib.sha1(play.encode()).hexdigest(),
                title=t, size=None, seeders=None,
                tracker=self.name, magnet=play, trusted=True))
        return out

    async def _episode_session(self, client, session: str, episode: int) -> str | None:
        per_page = 30
        page = max(1, (episode + per_page - 1) // per_page)
        for pg in sorted({1, page}):
            d = await _api(
                client, f"m=release&id={session}&sort=episode_desc&page={pg}")
            if not d or not d.get("data"):
                continue
            for ep in d["data"]:
                if ep.get("episode") == episode or ep.get("episode") == float(episode):
                    return ep.get("session")
        return None
