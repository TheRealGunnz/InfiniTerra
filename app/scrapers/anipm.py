"""ani.pm — open JSON api keyed by anilist id, settlar HLS playback.
Chain: search -> playback-bootstrap -> settlar session -> embed session
-> media.settlar.io m3u8. No js challenge; embed/media hosts need only
Referer/Origin headers, applied via stremio proxyHeaders."""

import hashlib
import json
import re
from urllib.parse import urlparse, parse_qs

from .base import Scraper, Torrent
from ..urlvalidate import bounded_get

_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140"}
_API = "https://anipm.pk/api"


async def _json(client, url, **kw):
    try:
        r = await bounded_get(client, url, headers={**_UA, **kw.pop("headers", {})}, **kw)
        if r.status_code == 200:
            return json.loads(r.text)
    except Exception:
        pass
    return None


def parse_play_url(url: str):
    """anipm play pseudo-url: https://anipm.pk/play/{anilistId}/{episode}"""
    m = re.match(r"https?://anipm\.pk/play/(\d+)/(\d+)", url)
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


async def resolve_anipm(client, play_url: str) -> str | None:
    """play pseudo-url -> media.settlar.io m3u8 (fresh tokens each time)."""
    anilist_id, episode = parse_play_url(play_url)
    if not anilist_id:
        return None
    for channel in ("sub", "dub"):
        boot = await _json(
            client,
            f"{_API}/anime/playback-bootstrap/anilist/{anilist_id}"
            f"?ep={episode}&lang={channel}")
        sel = (boot or {}).get("settlarSelection")
        if not sel:
            continue
        from urllib.parse import urlencode
        qs = urlencode({"selection": sel, "provider": "anipm",
                        "ep": episode, "channel": channel, "telemetry": "0"})
        sess = await _json(client, f"{_API}/anime/settlar/session?{qs}")
        embed_url = (sess or {}).get("embedUrl")
        if not embed_url:
            continue
        token = parse_qs(urlparse(embed_url).query).get("t", [""])[0]
        if not token:
            continue
        esess = await _json(
            client,
            f"https://embed.settlar.io/api/embed/session?t={token}",
            headers={"Referer": embed_url})
        src = (esess or {}).get("source")
        if src and ".m3u8" in src or (src and src.startswith("https://media.settlar.io/")):
            return src
    return None


class AniPMScraper(Scraper):
    name = "anipm"
    supports = {"series", "anime", "movie"}

    def __init__(self, base_url: str = "https://anipm.pk"):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None,
                     season=None, episode=None):
        q = re.sub(r"\s+s\d+(e\d+)?\b", "", query.lower()).strip()
        if not q or len(q) < 3:
            return []
        from urllib.parse import quote_plus
        d = await _json(client, f"{_API}/anime/search?q={quote_plus(q)}")
        items = (d or {}).get("items") or []
        if not items:
            return []
        out = []
        want_tv = media_type in ("series", "anime")
        items.sort(key=lambda it: 0 if (it.get("type") == "TV") == want_tv else 1)
        for hit in items[:2]:
            anilist_id = hit.get("anilistId")
            title = hit.get("title") or "?"
            if not anilist_id:
                continue
            ep_num = episode or 1
            play = f"https://anipm.pk/play/{anilist_id}/{ep_num}"
            out.append(Torrent(
                info_hash=hashlib.sha1(play.encode()).hexdigest(),
                title=f"{title} Episode {ep_num}", size=None, seeders=None,
                tracker=self.name, magnet=play, trusted=True))
        return out
