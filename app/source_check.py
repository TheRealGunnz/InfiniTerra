import asyncio
import hashlib
import json
import time

import httpx

from . import source_status
from .cache import TTLCache
from .scrapers.addon import AddonScraper, orion_url
from .settings import get_settings
from .source_status import PATIENCE, SLOW
from .urlvalidate import bounded_get, revalidated_get, safe_xml, url_allowed

STALE = 20 * 60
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
    r = await _get(client, f"{url.rstrip('/')}/api", params={
        "t": "search", "apikey": key, "q": TITLE, "limit": 1})
    root = safe_xml(r.text)
    if root.tag == "error":
        raise Problem(root.get("description") or "The indexer refused the key")
    if next(root.iter("item"), None) is None:
        raise Problem("Connected, but the test search found nothing", "warn")
    return "Your key works"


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


async def _shared(names: list[str]) -> dict[str, dict]:
    def old(name):
        row = source_status.row(name)
        return not row or time.time() - row["checkedAt"] / 1000 > STALE
    running = source_status.start([n for n in names if old(n)])
    if running:
        await asyncio.wait(running, timeout=PATIENCE + 10)
    out = {}
    for n in names:
        row = source_status.row(n)
        if not row:
            out[n] = {"state": "unknown", "detail": "Not checked yet"}
            continue
        if row["ok"]:
            state, detail = ("slow", "Works, but slowly") if row["slow"] \
                else ("up", "Works")
        else:
            state, detail = "down", row["detail"] or "Not working"
        out[n] = {"state": state, "detail": detail, "ms": row["took"],
                  "age": max(0, round(time.time() - row["checkedAt"] / 1000))}
    return out


async def _local(name: str) -> dict:
    ok, detail = await source_status.local(name)
    return {"state": "up" if ok else "down", "detail": detail}


async def check(config) -> dict:
    s = get_settings()
    out: dict[str, dict] = {}
    jobs: list[tuple] = []
    shared: list[str] = []
    for name in dict.fromkeys(config.providers):
        if name in source_status.NEEDS_KEY:
            key = config.orionApiKey if name == "orion" else (
                config.torrentclawApiKey or s.torrentclaw_api_key)
            if key:
                jobs.append((name, name, _run(
                    _orion if name == "orion" else _torrentclaw, [key])))
            else:
                out[name] = {"state": "setup", "detail": "Add your key first"}
        elif name == "zilean" and config.zileanUrl:
            jobs.append((name, name, _run(_zilean, [config.zileanUrl])))
        elif name in ("cometnet", "dmm"):
            jobs.append((name, name, _local(name)))
        elif name in source_status.SOURCES:
            shared.append(name)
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
    found, *done = await asyncio.gather(_shared(shared), *(j[2] for j in jobs))
    out.update(found)
    extras = []
    for (name, label, _), result in zip(jobs, done):
        if name:
            out[name] = result
        else:
            extras.append({**result, "name": label})
    return {"results": out, "extras": extras}
