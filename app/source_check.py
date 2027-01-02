import asyncio
import hashlib
import json
import time

import httpx

from . import febbox, source_status, stremy
from .cache import TTLCache
from .scrapers.addon import AddonScraper, orion_url
from .settings import get_settings
from .source_status import PATIENCE, SLOW
from .urlvalidate import bounded_get, revalidated_get, safe_xml, url_allowed

TITLE, IMDB = "The Shawshank Redemption", "tt0111161"
_MAX_EXTRAS = 10

_recent = TTLCache(ttl=60, maxsize=1000)
_running: dict[str, asyncio.Future] = {}
_direct = asyncio.Semaphore(8)


class Problem(Exception):

    def __init__(self, message: str, state: str = "down"):
        super().__init__(message)
        self.state = state


async def _get(client, url, method="GET", **kw):
    if not await url_allowed(url):
        try:
            u = httpx.URL(url)
            await asyncio.get_running_loop().getaddrinfo(u.host, u.port or 443)
        except (OSError, UnicodeError, httpx.InvalidURL):
            raise Problem("This address doesn't exist: check the spelling") from None
        raise Problem("This address can't be used. Private addresses need "
                      "INFINITERRA_ALLOW_PRIVATE_UPSTREAMS=true on the server")
    if method == "GET":
        r = await bounded_get(client, url, max_bytes=8_000_000, **kw)
    else:
        r = await revalidated_get(client, url, method=method, **kw)
    if r.status_code in (401, 403):
        raise Problem(f"Access refused (HTTP {r.status_code}): check the key")
    if r.status_code >= 400 or r.is_redirect:
        raise Problem(f"It answered with HTTP {r.status_code}: check the address")
    return r


def _client():
    return httpx.AsyncClient(
        timeout=httpx.Timeout(PATIENCE, connect=10), follow_redirects=False,
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140"})



async def _zilean(client, url):
    r = await _get(client, f"{url.rstrip('/')}/dmm/search", "POST",
                   json={"queryText": TITLE})
    d = r.json()
    n = len(d if isinstance(d, list) else d["results"])
    if not n:
        raise Problem("Connected, but it found nothing. It may still be filling "
                      "its library", "warn")
    return f"Your Zilean works: {n} results"


async def _orion(client, key):
    url = f"{orion_url(get_settings().orion_url, key, 1)}/stream/movie/{IMDB}.json"
    r = await _get(client, url, params={"t": int(time.time())})
    for s in r.json()["streams"]:
        text = str(s.get("title") or "")
        if "ERROR" in text:
            if "limit" in text.lower():
                return "Your key works, but today's link limit is used up"
            lines = [x.strip() for x in text.split("\n") if x.strip()]
            raise Problem(lines[1] if len(lines) > 1 else "Orion reported an error")
    return "Your key works"


async def _torrentclaw(client, key):
    r = await _get(client, f"{get_settings().torrentclaw_url}/api/v1/search",
                   params={"q": TITLE, "limit": 1, "api_key": key})
    results = r.json()["results"]
    if not any(t.get("infoHash") or t.get("magnetUrl")
               for x in results for t in x.get("torrents") or []):
        raise Problem("TorrentClaw doesn't accept this key")
    return "Your key works"


async def _febbox(client, client_id, secret, cookie):
    try:
        return await febbox.check(client, client_id, secret, cookie)
    except febbox.FebBoxError as e:
        raise Problem(str(e))


async def _stremy(client, link):
    try:
        return await stremy.check(client, link)
    except stremy.StremyError as e:
        raise Problem(str(e))


async def _addon(client, url):
    base = AddonScraper("addon", url).base_url
    r = await _get(client, f"{base}/stream/movie/{IMDB}.json")
    streams = r.json()["streams"]
    if any(s.get("infoHash") for s in streams):
        return f"Works: {len(streams)} results"
    raise Problem("It answered, but gave no torrents for the test movie", "warn")


async def _manager(client, kind, url, key):
    url = url.rstrip("/")
    if kind == "prowlarr":
        r = await _get(client, f"{url}/api/v1/indexer", headers={"X-Api-Key": key})
        n = sum(1 for i in r.json() if i.get("enable"))
    else:
        r = await _get(client, f"{url}/api/v2.0/indexers/all/results/torznab/api",
                       params={"t": "indexers", "configured": "true", "apikey": key})
        root = safe_xml(r.text)
        if root.tag == "error":
            raise Problem(root.get("description") or "Jackett refused the key")
        n = len(root.findall("indexer"))
    if not n:
        raise Problem("Connected, but no indexers are set up in it", "warn")
    return f"Connected: {n} indexer{'s' if n != 1 else ''}"


async def _newznab(client, url, key):
    from .usenet import newznab_key
    r = await _get(client, f"{url.rstrip('/')}/api", params={
        "t": "search", "apikey": newznab_key(key), "q": TITLE, "limit": 1})
    root = safe_xml(r.text)
    if root.tag == "error":
        raise Problem(root.get("description") or "The indexer refused the key")
    if next(root.iter("item"), None) is None:
        raise Problem("Connected, but the test search found nothing", "warn")
    return "Your key works"


async def _nntp(client, host, port, ssl, username, password):
    from .nntp.pool import NNTPPool
    pool = NNTPPool(host, port, username, password, ssl, 1)
    conn = await pool._connect()
    if conn is None:
        raise Problem("Can't connect or log in: check the host, port and login")
    try:
        conn.w.write(b"QUIT\r\n")
        conn.w.close()
    except OSError:
        pass
    return "Connected and logged in"


async def _run(fn, args) -> dict:
    key = hashlib.sha256(json.dumps([fn.__name__, *args]).encode()).hexdigest()
    hit = _recent.get(key)
    if hit:
        return hit

    async def go():
        began = time.monotonic()
        try:
            async with _direct:
                began = time.monotonic()
                async with _client() as client:
                    detail = await asyncio.wait_for(fn(client, *args), PATIENCE)
            state = "slow" if time.monotonic() - began >= SLOW else "up"
        except Problem as e:
            state, detail = e.state, str(e)
        except (httpx.TimeoutException, asyncio.TimeoutError):
            state, detail = "down", "It isn't answering in time"
        except httpx.HTTPError:
            state, detail = "down", "Can't connect: check the address"
        except (ValueError, KeyError, TypeError, AttributeError, SyntaxError,
                RuntimeError):
            state, detail = "down", "Unexpected answer: check the address"
        out = {"state": state, "detail": detail[:200], "own": True,
               "ms": int((time.monotonic() - began) * 1000)}
        if state in ("up", "slow"):
            _recent[key] = out
        return out
    if key not in _running:
        _running[key] = asyncio.ensure_future(go())
        _running[key].add_done_callback(lambda _: _running.pop(key, None))
    return await asyncio.shield(_running[key])


async def check(config) -> dict:
    s = get_settings()
    out: dict[str, dict] = {}
    jobs: list[tuple] = []
    for name in dict.fromkeys(config.providers):
        if name == "febbox":
            if login := febbox.login_of(config):
                jobs.append((name, name, _run(_febbox, list(login))))
            else:
                out[name] = {"state": "setup",
                             "detail": "Add your client ID and secret, or ui cookie, first"}
        elif name in source_status.NEEDS_KEY:
            key = config.orionApiKey if name == "orion" else (
                config.torrentclawApiKey or s.torrentclaw_api_key)
            if key:
                jobs.append((name, name, _run(
                    _orion if name == "orion" else _torrentclaw, [key])))
            else:
                out[name] = {"state": "setup", "detail": "Add your key first"}
        elif name == "zilean" and config.zileanUrl:
            jobs.append((name, name, _run(_zilean, [config.zileanUrl])))
    if config.stremyUrl:
        jobs.append((None, "Stremy", _run(_stremy, [config.stremyUrl])))
    im = config.indexerManager
    if im and im.url:
        jobs.append((None, im.type.capitalize(), _run(
            _manager, [im.type, im.url, im.apiKey or ""])))
    for src in config.addonSources[:_MAX_EXTRAS]:
        if src.get("name") and src.get("url"):
            jobs.append((None, str(src["name"]), _run(_addon, [str(src["url"])])))
    for idx in config.newznabIndexers[:_MAX_EXTRAS]:
        if idx.get("name") and idx.get("url"):
            jobs.append((None, str(idx["name"]), _run(
                _newznab, [str(idx["url"]), str(idx.get("apiKey") or "")])))
    done = await asyncio.gather(*(j[2] for j in jobs))
    extras = []
    for (name, label, _), result in zip(jobs, done):
        if name:
            out[name] = result
        else:
            extras.append({**result, "name": label})
    return {"results": out, "extras": extras}


async def usenet(config) -> list[dict]:
    jobs = []
    for p in config.nntpProviders[:_MAX_EXTRAS]:
        if p.get("host"):
            jobs.append(({"kind": "nntp", "name": str(p.get("name") or p["host"])}, _run(
                _nntp, [str(p["host"]), int(p.get("port") or 563), bool(p.get("ssl", True)),
                        str(p.get("username") or ""), str(p.get("password") or "")])))
    for idx in config.newznabIndexers[:_MAX_EXTRAS]:
        if idx.get("name") and idx.get("url"):
            jobs.append(({"kind": "newznab", "name": str(idx["name"])}, _run(
                _newznab, [str(idx["url"]), str(idx.get("apiKey") or "")])))
    done = await asyncio.gather(*(j[1] for j in jobs))
    return [{**label, **result} for (label, _), result in zip(jobs, done)]
