"""TsukiHime — anime torrent index with a JSON API, looked up by AniList ID
when the request has one and by title otherwise."""

import httpx

from .base import Scraper, Torrent
from ..urlvalidate import bounded_get

_PAGE = 100


class TsukiHimeScraper(Scraper):
    name = "tsukihime"

    def __init__(self, base_url: str = "https://api.tsukihime.org"):
        self.base_url = base_url.rstrip("/")

    async def _json(self, client, path: str, params: dict | None = None):
        try:
            r = await bounded_get(client, f"{self.base_url}{path}", params=params)
            if r.status_code != 200:
                return None
            return r.json()
        except (httpx.HTTPError, ValueError):
            return None

    async def _anime_id(self, client, imdb_id: str | None) -> int | None:
        if not imdb_id:
            return None
        kind, _, rest = imdb_id.partition(":")
        if kind not in ("anilist", "kitsu") or not rest:
            return None
        anilist = rest.split(":")[0]
        if kind == "kitsu":
            from ..metadata.anime_map import ensure_loaded, kitsu_to_anilist
            await ensure_loaded(client)
            anilist = kitsu_to_anilist(int(anilist))
            if not anilist:
                return None
        data = await self._json(client, f"/v1/animes/anilist/{anilist}")
        return data.get("id") if isinstance(data, dict) else None

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        import asyncio
        anime_id = await self._anime_id(client, imdb_id)
        params = {"limit": _PAGE, "offset": 0}
        text = f"{query} {episode:02d}" if episode is not None else query
        lookups = [self._json(client, "/v1/search/torrents", {"q": text, **params})]
        if anime_id:
            lookups.append(self._json(client, f"/v1/animes/{anime_id}", params))
        results = []
        for data in await asyncio.gather(*lookups):
            if isinstance(data, dict) and isinstance(data.get("results"), list):
                results += data["results"]
        out = []
        seen = set()
        for r in results:
            h = str(r.get("btih") or "").lower()
            if len(h) != 40 or not r.get("name") or h in seen:
                continue
            seen.add(h)
            out.append(Torrent(
                info_hash=h,
                title=r["name"],
                size=r.get("totalsize"),
                seeders=None,
                tracker="tsukihime",
                posted=r.get("source_date"),
                magnet=f"magnet:?xt=urn:btih:{h}",
            ))
        return out
