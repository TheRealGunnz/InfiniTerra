"""Torznab passthrough — Jackett or Prowlarr, from the per-user
indexerManager config. Unlocks 500+ indexers incl. private trackers."""

import xml.etree.ElementTree as ET

import httpx

from ..urlvalidate import revalidated_get, url_allowed, safe_xml
from ..parsing.adult import newznab_adult
from .base import Scraper, Torrent, hash_from_magnet, parse_size

_TZ_NS = "http://torznab.com/schemas/2015/feed"


class TorznabScraper(Scraper):
    name = "torznab"

    def __init__(self, kind: str, base_url: str, api_key: str):
        self.kind = kind
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    async def search(self, client, query, media_type, imdb_id=None, season=None, episode=None):
        if not await url_allowed(self.base_url):
            return []
        if self.kind == "prowlarr":
            return await self._prowlarr(client, query)
        return await self._jackett(client, query, media_type, imdb_id, season, episode)

    async def _jackett(self, client, query, media_type, imdb_id, season, episode):
        params = {"apikey": self.api_key, "q": query}
        if media_type == "series" and imdb_id:
            params.update({"t": "tvsearch", "imdbid": imdb_id})
            if season is not None:
                params["season"] = season
            if episode is not None:
                params["ep"] = episode
        elif media_type == "movie" and imdb_id:
            params.update({"t": "movie", "imdbid": imdb_id})
        else:
            params["t"] = "search"
        try:
            r = await revalidated_get(client, 
                f"{self.base_url}/api/v2.0/indexers/all/results/torznab/api",
                params=params,
            )
            r.raise_for_status()
            root = safe_xml(r.text)
        except (httpx.HTTPError, ET.ParseError):
            return []

        out = []
        for item in root.iter("item"):
            attrs = {}
            cats = [c.text for c in item.findall("category")]
            for a in item.findall(f"{{{_TZ_NS}}}attr"):
                if a.get("name") == "category":
                    cats.append(a.get("value"))
                attrs[a.get("name")] = a.get("value")
            h = (attrs.get("infohash") or "").lower()
            magnet = attrs.get("magneturl") or item.findtext("link")
            if not h:
                h = hash_from_magnet(magnet) or ""
            if not h:
                continue
            try:
                seeders = int(attrs.get("seeders") or 0)
            except ValueError:
                seeders = None
            out.append(Torrent(
                info_hash=h,
                title=item.findtext("title") or "",
                size=parse_size(item.findtext("size")),
                seeders=seeders,
                tracker=attrs.get("jackettindexer") or attrs.get("indexer") or "jackett",
                adult=newznab_adult(*cats),
                magnet=magnet,
                posted=item.findtext("pubDate"),
            ))
        return out

    async def _prowlarr(self, client, query):
        try:
            r = await revalidated_get(client, 
                f"{self.base_url}/api/v1/search",
                params={"query": query, "type": "search", "limit": 100},
                headers={"X-Api-Key": self.api_key},
            )
            r.raise_for_status()
            data = r.json()
        except (httpx.HTTPError, ValueError):
            return []
        if not isinstance(data, list):
            return []

        out = []
        for it in data:
            magnet = it.get("magnetUrl") or it.get("downloadUrl")
            h = (it.get("infoHash") or hash_from_magnet(magnet) or "").lower()
            if not h:
                continue
            out.append(Torrent(
                info_hash=h,
                title=it.get("title") or "",
                size=parse_size(it.get("size")),
                adult=any(newznab_adult(c.get("id")) for c in it.get("categories") or []
                          if isinstance(c, dict)),
                seeders=it.get("seeders"),
                tracker=it.get("indexer") or "prowlarr",
                magnet=magnet,
                posted=it.get("publishDate"),
            ))
        return out
