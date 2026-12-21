import xml.etree.ElementTree as ET

import httpx

from ..usenet import UsenetItem
from ..urlvalidate import revalidated_get, url_allowed, safe_xml


class NewznabScraper:
    name = "newznab"

    def __init__(self, name: str, base_url: str, api_key: str):
        self.name = name or "newznab"
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    async def search(self, client, query, media_type, imdb_id) -> list[UsenetItem]:
        if not await url_allowed(self.base_url):
            return []
        try:
            r = await revalidated_get(client, f"{self.base_url}/api", params={
                "t": "search", "o": "json",
                "apikey": self.api_key, "q": query,
            })
            return _parse_json(r.json(), self.name)
        except (httpx.HTTPError, ValueError):
            pass
        try:
            r = await revalidated_get(client, f"{self.base_url}/api", params={
                "t": "search", "apikey": self.api_key, "q": query,
            })
            return _parse_xml(r.text, self.name)
        except (httpx.HTTPError, ValueError, ET.ParseError):
            return []


def _parse_json(res: dict, source: str) -> list[UsenetItem]:
    items = (res.get("channel", {}) or {}).get("item") or res.get("item") or []
    out = []
    for item in items:
        if not isinstance(item, dict):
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
