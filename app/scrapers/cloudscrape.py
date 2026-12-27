"""Cloudflare-challenged fetch — four paths, in order:
1. direct GET
2. replay cf_clearance from the user's live Firefox cookie store
   (INFINITERRA_CF_BROWSER=firefox — stays fresh as long as the user
   visits the site in their browser)
3. replay a user-pasted cf_clearance cookie (INFINITERRA_CF_COOKIES:
   "domain~ua~cookie, domain2~ua2~cookie2" — cookie is IP+UA bound,
   so the UA must be the one that solved the challenge)
4. FlareSolverr (FLARESOLVERR_URL, e.g. http://localhost:8191/v1)"""

import asyncio
import configparser
import re
import sqlite3
import time
import urllib.parse
from pathlib import Path

import httpx

from ..settings import get_settings
from ..urlvalidate import bounded_get


def _cf_cookies() -> dict[str, tuple[str, str]]:
    """{domain: (user_agent, cookie_header)} from settings."""
    out = {}
    raw = get_settings().cf_cookies or ""
    for part in raw.split(","):
        bits = part.strip().split("~")
        if len(bits) == 3 and bits[0] and bits[2]:
            out[bits[0].lower()] = (bits[1], bits[2])
    return out


def _host(url: str) -> str:
    return urllib.parse.urlparse(url).netloc.lower().removeprefix("www.")


def _firefox_entry(domain: str) -> tuple[str, str] | None:
    """cf_clearance for `domain` from the live Firefox cookie store.
    Firefox stores cookie values unencrypted (unlike Chromium), and
    refreshes clearance on every real visit — so this stays current."""
    for ff_dir in (Path.home() / ".config/mozilla/firefox",
                   Path.home() / ".mozilla/firefox",
                   Path.home() / ".var/app/org.mozilla.firefox/.mozilla/firefox"):
        if ff_dir.is_dir():
            break
    else:
        return None
    profiles = ff_dir / "profiles.ini"
    if not profiles.exists():
        return None
    cfg = configparser.RawConfigParser()
    cfg.read(profiles)
    ua = _firefox_ua(ff_dir, cfg)
    if not ua:
        return None
    for sec in cfg.sections():
        if not sec.startswith("Profile") or not cfg.getboolean(sec, "IsRelative", fallback=True):
            continue
        db = ff_dir / cfg.get(sec, "Path", fallback="") / "cookies.sqlite"
        if not db.exists():
            continue
        try:
            con = sqlite3.connect(f"file:{db}?immutable=1", uri=True)
            try:
                row = con.execute(
                    "SELECT value FROM moz_cookies WHERE name='cf_clearance' "
                    "AND (host = ? OR host = ?) LIMIT 1",
                    (domain, "." + domain)).fetchone()
            finally:
                con.close()
        except sqlite3.Error:
            continue
        if row and row[0]:
            return (ua, f"cf_clearance={row[0]}")
    return None


def _firefox_ua(ff_dir: Path, cfg: configparser.RawConfigParser) -> str | None:
    """UA must match the browser that solved the challenge — rebuild the
    Firefox UA from the version recorded in compatibility.ini."""
    for sec in cfg.sections():
        if not sec.startswith("Profile"):
            continue
        comp = ff_dir / cfg.get(sec, "Path", fallback="") / "compatibility.ini"
        if not comp.exists():
            continue
        c = configparser.RawConfigParser()
        c.read(comp)
        ver = c.get("Compatibility", "LastVersion", fallback="")
        m = re.match(r"(\d+)", ver)
        if m:
            return (f"Mozilla/5.0 (X11; Linux x86_64; rv:{m.group(1)}.0) "
                    f"Gecko/20100101 Firefox/{m.group(1)}.0")
    return None


_COOKIE_CACHE: dict[str, tuple[float, tuple[str, str] | None]] = {}
_COOKIE_TTL = 300.0


_SOLVED: dict = {}
_SOLVED_AT: dict[str, float] = {}
_SOLVE_LOCKS: dict = {}


def _solved_entry(domain: str):
    """FlareSolverr-solved cookie+UA, cached per domain — one user's solve
    serves every user of the shared process until CF invalidates it."""
    from ..cache import TTLCache
    global _SOLVED
    if not isinstance(_SOLVED, TTLCache):
        _SOLVED = TTLCache(ttl=3600, maxsize=200)
    return _SOLVED.get(domain)


def _remember_solution(domain: str, sol: dict):
    ua = sol.get("userAgent") or ""
    cookies = "; ".join(f"{c.get('name')}={c.get('value')}"
                        for c in sol.get("cookies") or [])
    if ua and cookies:
        _solved_entry(domain)
        _SOLVED[domain] = (ua, cookies)
        _SOLVED_AT[domain] = time.monotonic()


def _solve_lock(domain: str):
    return _SOLVE_LOCKS.setdefault(domain, asyncio.Lock())


def _cookie_entry(url: str) -> tuple[str, str] | None:
    domain = _host(url)
    now = time.monotonic()
    hit = _COOKIE_CACHE.get(domain)
    if hit and now - hit[0] < _COOKIE_TTL:
        return hit[1]
    entry = None
    if get_settings().cf_browser:
        entry = _firefox_entry(domain)
    if entry is None:
        entry = _cf_cookies().get(domain)
    _COOKIE_CACHE[domain] = (now, entry)
    return entry


_INSECURE_HOSTS: set[str] = set()
_INSECURE_CLIENT: httpx.AsyncClient | None = None


def _insecure_client(ref: httpx.AsyncClient) -> httpx.AsyncClient:
    """Some hosts serve incomplete cert chains (missing intermediates) that
    no fresh client can verify. Scrape-only fallback — verify=False."""
    global _INSECURE_CLIENT
    if _INSECURE_CLIENT is None or _INSECURE_CLIENT.is_closed:
        _INSECURE_CLIENT = httpx.AsyncClient(
            timeout=ref.timeout, follow_redirects=True, verify=False)
    return _INSECURE_CLIENT


def _is_challenge_page(text: str) -> bool:
    """DDoS-Guard / interstitial served with a 200 — not real content."""
    head = text[:3000]
    return ("<title>Redirecting...</title>" in head
            or "ddos-guard" in head.lower()
            or "<title>Just a moment" in head
            # torrentgalaxy's cookie check on /get-posts/ (2026-12)
            or "<title>Searching...</title>" in head)


async def fetch(client: httpx.AsyncClient, url: str,
                flaresolverr_url: str | None = None,
                headers: dict | None = None) -> str | None:
    """GET a page — cf_clearance replay, then FlareSolverr on 403/503.
    Returns HTML text or None."""
    base = "" if getattr(client, "_nosolve", False) else (
        flaresolverr_url or get_settings().flaresolverr_url or "").rstrip("/")
    entry = _solved_entry(_host(url)) or _cookie_entry(url)
    try:
        c = _insecure_client(client) if _host(url) in _INSECURE_HOSTS else client
        try:
            hdrs = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140",
                    **(headers or {})}
            r = await bounded_get(c, url, headers=hdrs)
        except httpx.ConnectError as exc:
            if "certificate verify failed" not in str(exc):
                raise
            _INSECURE_HOSTS.add(_host(url))
            hdrs = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140",
                    **(headers or {})}
            r = await bounded_get(_insecure_client(client), url, headers=hdrs)
        if r.status_code == 200 and not _is_challenge_page(r.text):
            return r.text
        if r.status_code == 200 and _is_challenge_page(r.text) and not base:
            return None
        if entry and (r.status_code in (403, 503) or r.status_code == 200):
            ua, cookie = entry
            r = await bounded_get(client, url, headers={
                "User-Agent": ua, "Cookie": cookie, **(headers or {})})
            if r.status_code == 200 and not _is_challenge_page(r.text):
                return r.text
            _SOLVED.pop(_host(url), None)
        challenged = r.status_code in (403, 503) or \
            (r.status_code == 200 and _is_challenge_page(r.text))
        if not challenged or not base:
            return None
    except httpx.HTTPError:
        if not base:
            return None

    if not base:
        return None
    domain = _host(url)
    lock = _solve_lock(domain)
    if lock.locked():
        await lock.acquire()
        lock.release()
        return await fetch(client, url, flaresolverr_url)
    async with lock:
        try:
            r = await client.post(base, json={
                "cmd": "request.get", "url": url, "maxTimeout": 60000,
            })
            sol = (r.json().get("solution") or {})
            if sol.get("status") == 200:
                _remember_solution(domain, sol)
                # malvertising on these sites hijacks the solver's browser —
                # sol["response"] can be an ad lander. re-fetch directly with
                # the fresh clearance cookies instead: no js, no redirects.
                entry = _solved_entry(domain)
                if entry:
                    ua, cookie = entry
                    try:
                        c = (_insecure_client(client)
                             if domain in _INSECURE_HOSTS else client)
                        rr = await bounded_get(c, url, headers={
                            "User-Agent": ua, "Cookie": cookie,
                            **(headers or {})})
                        if rr.status_code == 200 and not _is_challenge_page(rr.text):
                            return rr.text
                    except httpx.HTTPError:
                        pass
                if sol.get("response"):
                    return sol["response"]
        except (httpx.HTTPError, ValueError):
            return None
    return None


# --------------------------------------------------------------- warming
# A clearance lasts an hour; when it lapses, the next user's search waits
# 20-60 s for a solve (UIndex's first search took 48 s in the 2026-12-27
# audit). This renews them in the background at 40 minutes instead.
RENEW_AFTER = 40 * 60


async def warm(url: str) -> bool:
    """Renew the clearance for url's site if it is getting old. True when the
    page came back (solved, or no check needed)."""
    domain = _host(url)
    if time.monotonic() - _SOLVED_AT.get(domain, -1e9) < RENEW_AFTER:
        return True
    old = _solved_entry(domain)
    _SOLVED.pop(domain, None)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(70, connect=10)) as c:
            page = await fetch(c, url)
    except (httpx.HTTPError, ValueError):
        page = None
    if not page and old and not _solved_entry(domain):
        _SOLVED[domain] = old       # keep the one that may still work
    return bool(page)


def warm_urls() -> list[str]:
    s = get_settings()
    return [f"{s.uindex_url.rstrip('/')}/search.php?search=test&c=0&page=1",
            f"{s.tgx_url.rstrip('/')}/get-posts/keywords:test/",
            f"{s.bitru_url.rstrip('/')}/browse.php?tmp=movie&s=test",
            f"{s.mejortorrent_url.rstrip('/')}/busqueda?q=test"]


async def warm_loop() -> None:
    import logging
    log = logging.getLogger("infiniterra.cloudscrape")
    await asyncio.sleep(60)
    while True:
        for url in warm_urls():
            try:
                await warm(url)
            except Exception as e:     # never let the loop die
                log.warning("warming %s failed: %s", _host(url), e)
        await asyncio.sleep(10 * 60)
