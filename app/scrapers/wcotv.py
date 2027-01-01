import asyncio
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
    r'<iframe[^>]*?\bsrc="([^"]*/inc/embed/index\.php\?[^"]+)"')
# 2026-12: the player iframe is written by script from base64 pieces, each
# decoding to digits that, less a fixed number, give one character
_OBF = re.compile(
    r'\[((?:\s*"[A-Za-z0-9+/=]+"\s*,?)+)\]\s*;\s*\w+\.forEach\(\s*function\s*\w*'
    r'\(\s*\w+\s*\)\s*\{\s*\w+\s*\+=\s*String\.fromCharCode\(\s*parseInt\(\s*atob'
    r'\(\s*\w+\s*\)\.replace\(/\\D/g,\s*\'\'\)\s*\)\s*-\s*(\d+)\s*\)')


def _unhide(html: str) -> str:
    """The page with its script-written parts appended as plain HTML."""
    import base64
    extra = []
    for m in _OBF.finditer(html):
        off = int(m.group(2))
        try:
            extra.append("".join(
                chr(int(re.sub(r"\D", "", base64.b64decode(x).decode())) - off)
                for x in re.findall(r'"([A-Za-z0-9+/=]+)"', m.group(1))))
        except (ValueError, UnicodeDecodeError):
            continue
    return html + "".join(extra)


async def _fetch(client, url):
    return await cloudscrape.fetch(client, url)


async def _premium_only(client, page_url: str) -> bool:
    """A page that only WCO's paying members can watch has no player to
    open, so it isn't listed. When it can't be told, it is."""
    slug = page_url.rstrip("/").rsplit("/", 1)[-1]
    notice = False
    for url in dict.fromkeys((f"https://www.wcostream.tv/{slug}", page_url)):
        try:
            html = await _fetch(client, url) or ""
        except Exception:
            continue
        if _EMBED_IFRAME.search(_unhide(html)):
            return False
        notice = notice or "This Video Is for Premium Users" in html
    return notice


async def resolve_wco(client, page_url: str, player: str | None = None) -> str | None:
    """Episode page → CDN video URL. WCO locks that URL to the User-Agent that
    asked for it (getvidlink), and then needs no Referer: so it is asked in
    the name of the `player` that is going to fetch it. Chain (per browser HAR):
    embed index.php → ad-verify {nonce,clear,pid} → video-js.php?…&n=nonce
    → getvidlink.php?v=<server>/<path> → {"enc": evid} → getvid?evid=… → 302.
    """
    try:
        # wcostream.tv, WCO's own "faster" mirror (2026-12-28), carries the
        # player on the episode page; wco.tv's page often doesn't (it was
        # the fallback before), so it's asked first and wco.tv second
        slug = page_url.rstrip("/").rsplit("/", 1)[-1]
        m = None
        for url in dict.fromkeys((f"https://www.wcostream.tv/{slug}", page_url)):
            html = await _fetch(client, url)
            m = _EMBED_IFRAME.search(_unhide(html or ""))
            if m:
                page_url = url
                break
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
        # the player page now and then answers 503 and works when asked
        # again (1 in 4 tries, 2026-12-28): a second go, with a new nonce
        for attempt in range(2):
            nonce = secrets.token_hex(16)
            await client.post(f"{host}/ad-verify",
                              json={"nonce": nonce, "status": "clear", "id": pid},
                              headers={**_UA, "Referer": emb})
            r = await bounded_get(
                client, f"{host}/inc/embed/video-js.php?{qs}&n={nonce}",
                headers={**_UA, "Referer": emb,
                         "Sec-Fetch-Dest": "iframe", "Sec-Fetch-Mode": "navigate",
                         "Sec-Fetch-Site": "same-origin"})
            if r.status_code != 503:
                break
            await asyncio.sleep(1)
        if r.status_code != 200:
            return None
        m2 = re.search(r'getvidlink\.php\?v=([^"\']+)', r.text)
        if m2:
            # exactly what the player asks for: it names its own folder
            # (putting the mirror's "www/" before it asked for no such file)
            fpath = m2.group(1).replace("&amp;", "&")
        elif fpath:
            fpath = f"{server}/{fpath}"
        if not fpath:
            return None
        r = await bounded_get(
            client, f"{host}/inc/embed/getvidlink.php?v={fpath}",
            headers={**_UA, **({"User-Agent": player} if player else {}),
                     "Referer": f"{host}/inc/embed/video-js.php?{qs}&n={nonce}",
                     "X-Requested-With": "XMLHttpRequest"})
        d = r.json() or {}
        # the best of what's offered: full HD, then HD, then the default
        evid = d.get("fhd") or d.get("hd") or d.get("enc")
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
                # exact matches only, for this show: /{show}-episode-N for
                # season 1, /{show}-season-S-episode-N for the rest. The old
                # "closest" fallbacks handed out the wrong episode (Gravity
                # Falls 1x1 -> 2x1, Avatar 1x1 -> a Book 2 page; audit 2026-12-27)
                slug2 = url.rstrip("/").rsplit("/", 1)[-1]
                want_s = season or 1
                # some shows name season 1 too (Courage the Cowardly Dog:
                # /courage-the-cowardly-dog-season-1-episode-1-...; 2026-12-28)
                sea = rf"{re.escape(slug2)}-season-{want_s}-episode-{episode}"
                pat = (rf"/(?:{re.escape(slug2)}-episode-{episode}|{sea})(?:-[^\"/]*)?/?"
                       if want_s == 1 else rf"/{sea}(?:-[^\"/]*)?/?")
                pick = next((m.group(1) for m in re.finditer(
                    rf'href="((?:https?://[^"/]*)?{pat})"', h)), None)
                if not pick:
                    continue
                u = urljoin(url, pick.rstrip("/"))
                t = f"{title} S{want_s}E{episode}" if season else f"{title} Episode {episode}"
            if await _premium_only(client, u):
                continue
            out.append(mk(u, t))
        return out
