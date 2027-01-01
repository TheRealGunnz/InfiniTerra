"""Newznab indexer — standard /api?t=search JSON/XML used by NZBGeek,
DrunkenSlug, NZBHydra2 and every newznab-compatible indexer.
Yields NZB URLs for the usenet emission path (not infoHash torrents)."""

import xml.etree.ElementTree as ET

import httpx

from ..parsing.adult import adult_category, newznab_adult
from ..usenet import UsenetItem, UsenetRefused, newznab_key, usenet_query
from ..urlvalidate import revalidated_get, url_allowed, safe_xml


class NewznabScraper:
    name = "newznab"

    def __init__(self, name: str, base_url: str, api_key: str):
        self.name = name or "newznab"
        self.base_url = base_url.rstrip("/")
        self.api_key = newznab_key(api_key)

    async def search(self, client, query, media_type, imdb_id) -> list[UsenetItem]:
        if not await url_allowed(self.base_url):
            return []
        query = usenet_query(query)
        try:
            r = await revalidated_get(client, f"{self.base_url}/api", params={
                "t": "search", "o": "json",
                "apikey": self.api_key, "q": query,
            })
            res = r.json()
            self._check_json(res)
            return _parse_json(res, self.name)
        except (httpx.HTTPError, ValueError, AttributeError):
            pass
        try:
            r = await revalidated_get(client, f"{self.base_url}/api", params={
                "t": "search", "apikey": self.api_key, "q": query,
            })
            root = safe_xml(r.text)
        except (httpx.HTTPError, ValueError, ET.ParseError):
            return []
        if root.tag == "error":
            self._refused(root.get("code"), root.get("description"))
        return _parse_xml(r.text, self.name)

    def _check_json(self, res):
        """Newznab errors come as {"error": {"@attributes": {code, description}}}
        or as {"code": ..., "description": ...}."""
        if not isinstance(res, dict):
            return
        err = res.get("error")
        if isinstance(err, dict):
            a = err.get("@attributes") or err
            self._refused(a.get("code"), a.get("description"))
        if "code" in res and "description" in res and "channel" not in res:
            self._refused(res.get("code"), res.get("description"))

    def _refused(self, code, description):
        code = str(code or "")
        text = (description or "").strip() or "it gave no reason"
        if code in ("100", "101", "102") or "credential" in text.lower() \
                or "api key" in text.lower():
            raise UsenetRefused(self.name, f"refused the search: {text}. Put the indexer's "
                                "API key (not a link) in its key field on the Services tab.")
        raise UsenetRefused(self.name, f"refused the search: {text}")


def _parse_json(res: dict, source: str) -> list[UsenetItem]:
    items = (res.get("channel", {}) or {}).get("item") or res.get("item") or []
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        cats = [a.get("@attributes", a).get("value") for a in item.get("newznab:attr") or []
                + (item.get("attr") or [])
                if a.get("@attributes", a).get("name") == "category"]
        if newznab_adult(*cats) or adult_category(item.get("category")):
            continue
        enc = item.get("enclosure") or {}
        url = (enc.get("@attributes", {}) or {}).get("url") or enc.get("_url") \
            or enc.get("url") or item.get("link")
        size = (enc.get("@attributes", {}) or {}).get("length") \
            or enc.get("_length") or enc.get("length") or item.get("size") \
            or _attr(item, "size")
        out.append(_item(title=item.get("title") or "",
                         nzb_url=url, size=size, source=source,
                         posted=_attr(item, "usenetdate") or item.get("pubDate")))
    return [x for x in out if x and x.url]


def _attr(item: dict, name: str):
    for a in item.get("newznab:attr") or []:
        if isinstance(a, dict) and a.get("_name") == name:
            return a.get("_value")
    return None


def _parse_xml(text: str, source: str) -> list[UsenetItem]:
    out = []
    for item in safe_xml(text).iter("item"):
        title = item.findtext("title") or ""
        enc = item.find("enclosure")
        url = enc.get("url") if enc is not None else None
        size = enc.get("length") if enc is not None else None
        when = next((a.get("value") for a in item.iter()
                     if a.tag.endswith("attr") and a.get("name") == "usenetdate"), None)
        out.append(_item(title=title, nzb_url=url, size=size, source=source,
                         posted=when or item.findtext("pubDate")))
    return [x for x in out if x and x.url]


def _item(title, nzb_url, size, source, posted=None) -> UsenetItem | None:
    if not title or not nzb_url:
        return None
    try:
        size = int(size) if size else None
    except (TypeError, ValueError):
        size = None
    return UsenetItem(title=title, size=size, url=nzb_url, source=source, posted=posted)
