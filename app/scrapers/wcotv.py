import hashlib
import re
import secrets
from urllib.parse import urljoin

from .base import Scraper, Torrent
from . import cloudscrape
from ..urlvalidate import bounded_get

_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140"}

_EP_LINK = re.compile(r'href="((?:https?://[^"/]*)?/[^"]*?-episode-(\d+)[^"]*)/?"')
_SEASON_LINK = re.compile(
    r'href="((?:https?://[^"/]*)?/[^"]*?season-(\d+)-episode-(\d+)[^"]*)/?"')
_SHOW_LINK = re.compile(r'href="(https://www\.wco\.tv/anime/([^"]+))"')
_EMBED_IFRAME = re.compile(
    r'iframe\s+id="frameNewcizgifilmuploads0"\s+src="([^"]+)"')


async def _fetch(client, url):
    return await cloudscrape.fetch(client, url)


async def resolve_wco(client, page_url: str) -> str | None:
    try:
        html = await _fetch(client, page_url)
        if not html:
            return None
        m = _EMBED_IFRAME.search(html)
        if not m:
            slug = page_url.rstrip("/").rsplit("/", 1)[-1]
            html = await _fetch(
                client, f"https://www.wcostream.tv/{slug}")
            m = _EMBED_IFRAME.search(html or "")
        if not m:
            return None
        emb = m.group(1).replace("&amp;", "&")
        host = emb.split("/inc/")[0]
        qs = emb.split("?", 1)[1]
        pid = re.search(r'(?:^|&)pid=(\d+)', qs)
        pid = pid.group(1) if pid else ""
        file_p = re.search(r'(?:^|&)file=([^&]+)', qs)
        embed_p = re.search(r'(?:^|&)embed=([^&]+)', qs)
        from urllib.parse import unquote
        fpath = unquote(file_p.group(1)) if file_p else ""
        server = unquote(embed_p.group(1)) if embed_p else "neptun"

        await bounded_get(client, emb, headers={
            **_UA, "Referer": page_url})
        nonce = secrets.token_hex(16)
        await client.post(f"{host}/ad-verify",
                          json={"nonce": nonce, "status": "clear", "id": pid},
                          headers={**_UA, "Referer": emb})
        r = await bounded_get(
            client, f"{host}/inc/embed/video-js.php?{qs}&n={nonce}",
            headers={**_UA, "Referer": emb,
                     "Sec-Fetch-Dest": "iframe", "Sec-Fetch-Mode": "navigate",
                     "Sec-Fetch-Site": "same-origin"})
        if r.status_code != 200:
            return None
        m2 = re.search(r'getvidlink\.php\?v=([^"\']+)', r.text)
        if m2:
            fpath = m2.group(1).replace("&amp;", "&")
            fpath = fpath if fpath.startswith(server) else f"{server}/{fpath}"
        elif fpath:
            fpath = f"{server}/{fpath}"
        if not fpath:
            return None
        r = await bounded_get(
            client, f"{host}/inc/embed/getvidlink.php?v={fpath}",
            headers={**_UA, "Referer": f"{host}/inc/embed/video-js.php?{qs}&n={nonce}",
                     "X-Requested-With": "XMLHttpRequest"})
        d = r.json() or {}
        evid = d.get("enc")
        srv = d.get("server") or d.get("cdn") or f"https://{server}.wcostream.com"
        if not evid:
            return None
        return f"{srv}/getvid?evid={evid}"
    except Exception:
        return None
    return None


class WCOTvScraper(Scraper):
    name = "wcotv"
    supports = {"movie", "series", "anime"}

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None,
                     season=None, episode=None):
        slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")
        cands = [slug, f"the-{slug}",
                 re.sub(r"^the-", "", slug)]
        seen = set()
        shows = []
        for cand in cands:
            if cand in seen or not cand:
                continue
            seen.add(cand)
            for prefix in ("anime", "movie"):
                url = f"{self.base_url}/{prefix}/{cand}"
                try:
                    h = await _fetch(client, url)
                except Exception:
                    continue
                if h:
                    shows.append((url, cand.replace("-", " ").title(), h))
                    break
            if len(shows) >= 2:
                break

        def mk(url, title):
            return Torrent(info_hash=hashlib.sha1(url.encode()).hexdigest(),
                           title=title, size=None, seeders=None,
                           tracker=self.name, magnet=url, trusted=True)

        out = []
        for url, title, h in shows:
            u, t = url, title
            if episode is not None:
                slug2 = url.rstrip("/").rsplit("/", 1)[-1]
                seps = {x[0]: (int(x[1]), int(x[2]))
                        for x in _SEASON_LINK.findall(h)}
                seps = {k: v for k, v in seps.items() if slug2 in k}
                if seps:
                    want_s = season or 1
                    pick = next((k for k, (s, e) in seps.items()
                                 if s == want_s and e == episode),
                                next((k for k, (s, e) in seps.items()
                                      if e == episode), None))
                    if pick is None and season is None:
                        pick = next(iter(seps), None)
                    if not pick:
                        continue
                    s_n, ep_n = seps[pick]
                    u, t = urljoin(url, pick), f"{title} S{s_n}E{ep_n}"
                else:
                    eps = {x[0]: int(x[1]) for x in _EP_LINK.findall(h)
                           if slug2 in x[0]}
                    pick = next((k for k, n in eps.items()
                                 if n == episode), next(iter(eps), None))
                    if not pick:
                        continue
                    u, t = urljoin(url, pick), f"{title} Episode {eps[pick]}"
            out.append(mk(u, t))
        return out
