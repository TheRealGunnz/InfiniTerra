import base64
import hashlib
import json
import re
from urllib.parse import urljoin

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .base import Scraper, Torrent
from ..urlvalidate import bounded_get

_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140"}
_XHR = {**_UA, "X-Requested-With": "XMLHttpRequest"}

_EP_LINK = re.compile(r'href="(https?://[^"]*kimcartoon[^"]*?-episode-(\d+)/)"')
_ITEM_LINK = re.compile(
    r'href="(https://kimcartoon\.com\.co/(?:anime|movie|cartoon)/([^"]+)/)"')
_GOGO = re.compile(r'iframe[^>]+src="(/gogo-player\.php\?ep=\d+&[^"]*)"')
_MP_IFRAME = re.compile(r'iframe[^>]+src="(https://megaplay[^"]+)"')
_DATAID = re.compile(r'data-mediaid="(\d+)"')

# megaplay.buzz source-encryption — recovered from their e1-player bundle.
# Constant client-side: AES-CBC, zero-padded key/IV, base64url ciphertext.
_MP_KEY = b"i?LMTAx0Q6,:}50U".ljust(32, b"\x00")
_MP_IV = b"W0;27ToaUpl_P%'c".ljust(16, b"\x00")


def _decrypt_sources(enc: str) -> dict | None:
    try:
        ct = base64.urlsafe_b64decode(enc + "=" * (-len(enc) % 4))
        dec = Cipher(algorithms.AES(_MP_KEY), modes.CBC(_MP_IV)).decryptor()
        pt = dec.update(ct) + dec.finalize()
        pt = pt[:-pt[-1]]
        return json.loads(pt)
    except Exception:
        return None


async def resolve_direct(client, page_url: str) -> str | None:
    """Episode-page URL → m3u8. gogo-player → megaplay iframe →
    getSourcesNew → AES-CBC decrypt."""
    try:
        r = await bounded_get(client, page_url, headers=_UA)
        m = _GOGO.search(r.text)
        if not m:
            import logging
            logging.getLogger("infiniterra.kc").warning("kc: no gogo link, len %d", len(r.text))
            return None
        gogo = urljoin(page_url, m.group(1).replace("&amp;", "&"))
        r = await bounded_get(client, gogo, headers=_UA)
        m = _MP_IFRAME.search(r.text)
        if not m:
            import logging
            logging.getLogger("infiniterra.kc").warning("kc: no megaplay iframe, len %d", len(r.text))
            return None
        mp_url = m.group(1).replace("&amp;", "&")
        r = await bounded_get(client, mp_url,
                              headers={**_UA, "Referer": page_url})
        m = _DATAID.search(r.text)
        if not m:
            import logging
            logging.getLogger("infiniterra.kc").warning("kc: no data-id, len %d status %d", len(r.text), r.status_code)
            return None
        host = mp_url.split("/stream/")[0]
        r = await bounded_get(
            client, f"{host}/stream/getSourcesNew?id={m.group(1)}",
            headers={**_XHR, "Referer": mp_url})
        d = r.json()
        if d.get("sources"):
            src = d["sources"]
            if isinstance(src, list) and src:
                return (src[0] if isinstance(src[0], str)
                        else src[0].get("file"))
            return src.get("file") if isinstance(src, dict) else None
        if d.get("enc"):
            out = _decrypt_sources(d["enc"])
            return (out or {}).get("file")
    except Exception as exc:
        import logging
        logging.getLogger("infiniterra.kc").warning(
            "kc resolve exc: %s %s", type(exc).__name__, str(exc)[:150])
        return None
    return None


class KimCartoonScraper(Scraper):
    name = "kimcartoon"
    supports = {"movie", "series", "anime"}

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def search(self, client, query, media_type, imdb_id=None,
                     season=None, episode=None):
        try:
            r = await bounded_get(
                client, f"{self.base_url}/",
                params={"s": query}, headers=_UA)
            html = r.text
        except Exception:
            return []

        items = {}
        for url, slug in _ITEM_LINK.findall(html):
            items.setdefault(url, slug.replace("-", " ").title())

        for title in re.findall(
                r'class="[^"]*title[^"]*"[^>]*>([^<]+)</[^>]*>\s*'
                r'<a[^>]*href="(https://kimcartoon\.com\.co/anime/[^"]+)"',
                html, re.I):
            items[title[1]] = title[0].strip() or items.get(title[1], title[1])

        # the results page mixes real hits with sidebar/latest items —
        # keep only entries whose title shares enough words with the query
        qw = set(re.findall(r"[a-z0-9]+", query.lower()))
        scored = []
        for url, title in items.items():
            tw = set(re.findall(r"[a-z0-9]+", title.lower()))
            overlap = len(qw & tw)
            if overlap >= max(1, min(2, len(qw))):
                scored.append((overlap, url, title))
        scored.sort(key=lambda x: -x[0])
        items = {u: t for _, u, t in scored[:4]}

        out = []
        for url, title in items.items():
            if episode is not None:
                try:
                    r = await bounded_get(client, url, headers=_UA)
                    eps2 = {u: int(n) for u, n in _EP_LINK.findall(r.text)}
                    slug = url.rstrip("/").rsplit("/", 1)[-1]
                    eps2 = {u: n for u, n in eps2.items()
                            if u.split("/")[-2].startswith(slug)}
                    # exact episode only: falling back to "the first one listed"
                    # served a different episode than the one asked for
                    pick = next((u for u, n in eps2.items() if n == episode), None)
                except Exception:
                    continue
                if not pick:
                    continue
                ep_n = eps2[pick]
                t = f"{title} Episode {ep_n}"
                u = pick
            else:
                t, u = title, url
            out.append(Torrent(info_hash=hashlib.sha1(u.encode()).hexdigest(),
                               title=t, size=None, seeders=None,
                               tracker=self.name, magnet=u, trusted=True))
        if out or not episode:
            return out

        # fallback: stray episode posts on the results page — only trust
        # ones whose slug plausibly matches the query
        qw = set(re.findall(r"[a-z0-9]+", query.lower()))
        eps = {u: int(n) for u, n in _EP_LINK.findall(html)}
        for u, n in list(eps.items())[:8]:
            slug = re.findall(r"[a-z0-9]+", u.lower())
            if qw and len(qw & set(slug)) >= min(2, len(qw)):
                if episode is not None and n != episode:
                    continue
                t = f"{query} Episode {n}"
                return [Torrent(info_hash=hashlib.sha1(u.encode()).hexdigest(),
                                title=t, size=None, seeders=None,
                                tracker=self.name, magnet=u, trusted=True)]
        return []
