"""Easynews usenet source — global search + basic-auth direct download links.
Unlike debrid (hash→link), this is a search source that emits ready-to-play
URLs. Credentials go into the URL because Easynews auth IS HTTP basic —
same model the official EasyNews addon uses."""

import re
from dataclasses import dataclass
from urllib.parse import quote

import httpx

_SEARCH = "https://members.easynews.com/2.0/search/solr-search/advanced"
_FEX = "m4v,3gp,mov,divx,xvid,wmv,avi,mpg,mpeg,mp4,mkv,avc,flv,webm"


class UsenetRefused(Exception):
    """A usenet source turned the search down (wrong key, limit reached),
    which must reach the user instead of looking like no results."""

    def __init__(self, source: str, message: str):
        super().__init__(message)
        self.source, self.message = source, message


def usenet_query(query: str) -> str:
    """The query as usenet searches understand it: Easynews and newznab
    indexers find nothing for "Love After Lockup: Relationship Rehab", and
    release names carry no punctuation anyway ("Greys", "Spider Man")."""
    q = query.replace("&", " and ")
    q = re.sub(r"['\u2019`\u00b4]", "", q)
    q = re.sub(r"[^\w\s]", " ", q)
    return " ".join(q.split())


def newznab_key(value: str | None) -> str:
    """The API key, also when the user pasted the indexer's API or RSS link
    (`...?apikey=KEY` or `.../rss?t=...&i=ID&r=KEY`) into the key field."""
    v = (value or "").strip()
    if "://" not in v and "?" not in v:
        return v
    from urllib.parse import parse_qs, urlsplit
    q = {k.lower(): x for k, x in parse_qs(urlsplit(v).query).items()}
    for name in ("apikey", "api_key", "r"):
        if q.get(name) and q[name][0].strip():
            return q[name][0].strip()
    return v


@dataclass
class UsenetItem:
    title: str
    size: int | None
    url: str
    source: str = "easynews"
    posted: object = None


class EasynewsSource:
    name = "easynews"
    short = "EN"

    def __init__(self, username: str, password: str):
        self.username, self.password = username, password

    def _auth(self):
        return httpx.BasicAuth(self.username, self.password)

    async def validate_creds(self, client) -> bool:
        try:
            r = await client.get(_SEARCH, params=_params("test", 1),
                                 auth=self._auth())
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def search(self, client, query) -> list[UsenetItem]:
        try:
            r = await client.get(_SEARCH, params=_params(usenet_query(query), 30),
                                 auth=self._auth())
            if r.status_code in (401, 403):
                raise UsenetRefused("Easynews", "didn't accept the username or password. "
                                    "Check them on the Services tab.")
            res = r.json()
        except (httpx.HTTPError, ValueError):
            return []
        if not isinstance(res, dict) or not isinstance(res.get("data"), list):
            return []

        down_url = (res.get("downURL") or "").rstrip("/")
        dl_farm, dl_port = res.get("dlFarm"), res.get("dlPort")
        base = (f"https://{quote(self.username, safe='')}:"
                f"{quote(self.password, safe='')}@members.easynews.com")

        out = []
        for item in res["data"]:
            if not isinstance(item, dict):
                continue
            ext = item.get("11") or ""
            title = item.get("10") or item.get("fn") or item.get("2") or ""
            if ext and title and not title.lower().endswith(ext.lower()):
                fname = f"{title}.{ext.lstrip('.')}"
            else:
                fname = title
            if not fname:
                continue
            fid = item.get("0") or item.get("hash")
            if not fid:
                continue
            url = _dl_url(base, down_url, dl_farm, dl_port, fid,
                          title or fname, ext, item.get("sig"))
            out.append(UsenetItem(
                title=fname,
                size=_size(item.get("rawSize") or item.get("4")),
                url=url,
                posted=item.get("ts") or item.get("timestamp") or item.get("5"),
            ))
        return out


def _dl_url(base, down_url, dl_farm, dl_port, fid, title, ext, sig):
    ext = f".{ext.lstrip('.')}" if ext and not ext.startswith(".") else ext
    if down_url and dl_farm and dl_port:
        path = quote(f"{fid}{ext}/{title}{ext}", safe="/")
        auth_url = re.sub(r"^(https?://)", rf"\1{quote_for_url(base)}", down_url)
        return f"{auth_url}/{dl_farm}/{dl_port}/{path}"
    url = f"{base}/dl/{fid}/{quote(title + ext)}"
    return f"{url}?sig={sig}" if sig else url


def quote_for_url(base: str) -> str:
    m = re.match(r"https://(.+?@)", base)
    return m.group(1) if m else ""


def _params(query, pby):
    return {
        "st": "adv", "sb": "1", "fex": _FEX, "spamf": "1", "u": "1",
        "gx": "1", "pno": "1", "sS": "3", "s1": "relevance", "s1d": "-",
        "s2": "dsize", "s2d": "-", "s3": "dtime", "s3d": "-",
        "pby": str(pby), "safeO": "0", "gps": query, "fty[]": "VIDEO",
    }


def _size(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None
