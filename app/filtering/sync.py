"""Lists of patterns or expressions kept elsewhere, fetched by address."""

import asyncio
import logging

import httpx
import regex

from ..cache import TTLCache
from ..urlvalidate import bounded_get, url_allowed
from .config import FilterConfig
from .sel import names_in

log = logging.getLogger("infiniterra.filters")
_good = TTLCache(ttl=24 * 3600, maxsize=500)        # the last answer that worked
_fresh = TTLCache(ttl=3600, maxsize=500)
_MARK = regex.compile(r"^<SYNCED:\s*(.+?)>$")
MAX_ITEMS = 2000


async def fetch(client, url: str) -> tuple[list[dict], str | None]:
    """(items, what went wrong). An old copy is used when the site is down."""
    if _fresh.get(url):
        return _good.get(url) or [], None
    try:
        # public addresses only, whatever this server may reach itself
        if not await url_allowed(url, allow_private=False):
            return [], "not a public web address"
        r = await bounded_get(client, url, max_bytes=2_000_000, allow_private=False, timeout=5)
        r.raise_for_status()
        data = r.json()
    except httpx.HTTPStatusError as e:
        return _good.get(url) or [], f"the site answered {e.response.status_code}"
    except httpx.HTTPError as e:
        return _good.get(url) or [], f"could not be reached ({type(e).__name__})"
    except ValueError:
        return _good.get(url) or [], "is not JSON"
    if isinstance(data, dict):
        data = data.get("values")
    if not isinstance(data, list):
        return _good.get(url) or [], "holds no list"
    out = []
    for x in data[:MAX_ITEMS]:
        if isinstance(x, str):
            x = {"pattern": x, "expression": x}
        if isinstance(x, dict) and any(isinstance(x.get(k), str) for k in
                                       ("pattern", "expression")):
            out.append(x)
    _good[url], _fresh[url] = out, True
    return out, None


def _override(item: dict, overrides, field: str):
    names = names_in(item[field]) if field == "expression" else None
    for o in overrides:
        if getattr(o, field) == item[field] \
                or field == "pattern" and item.get("name") and o.originalName == item["name"] \
                or names and o.exprNames and o.exprNames == names:
            return o
    return None


def _apply(items: list[dict], overrides, field: str) -> list[dict]:
    out = []
    for item in items:
        if not isinstance(item.get(field), str) or not item[field].strip():
            continue
        new = {k: item[k] for k in ("name", "score", "enabled", field)
               if item.get(k) is not None}
        o = _override(item, overrides, field)
        if o:
            if o.disabled:
                continue
            if o.name is not None and field == "pattern":
                new["name"] = o.name
            if o.score is not None:
                new["score"] = o.score
            if o.disabled is False:
                new["enabled"] = True
        out.append(new)
    return out


def _text(item, field) -> str:
    return item if isinstance(item, str) else item.get(field) or ""


async def resolve(client, cfg: FilterConfig) -> FilterConfig:
    """The settings with every synced list put in its place: where its
    <SYNCED: address> mark is, or else at the end."""
    jobs = [(lst, what, field) for lst in ("Preferred", "Excluded", "Included", "Required",
                                           "Ranked")
            for what, field in (("Regex", "pattern"), ("StreamExpression", "expression"))]
    urls = {u for lst, what, _ in jobs for u in getattr(cfg, f"synced{lst}{what}Urls")}
    got = dict(zip(urls, await asyncio.gather(*(fetch(client, u) for u in urls)), strict=True))
    for u, (_items, error) in got.items():
        if error:
            log.info("a synced list %s: %s", error, httpx.URL(u).host)
    data = cfg.dump()
    for lst, what, field in jobs:
        name = lst.lower() + ("RegexPatterns" if what == "Regex" else "StreamExpressions")
        wanted = data.get(f"synced{lst}{what}Urls") or []
        marks = [_MARK.match(_text(x, field)) for x in data[name]]
        if not wanted and not any(marks):
            continue
        overrides = cfg.regexOverrides if what == "Regex" else cfg.selOverrides
        plain = what == "Regex" and lst in ("Excluded", "Included", "Required")

        def items(url, overrides=overrides, field=field, plain=plain):
            found = _apply(got[url][0], overrides, field)
            return [x[field] for x in found] if plain else found
        out, placed = [], set()
        for x, mark in zip(data[name], marks, strict=True):
            if not mark:
                out.append(x)
            elif mark[1] in wanted:
                placed.add(mark[1])
                out += items(mark[1])
        for u in wanted:
            if u not in placed:
                out += items(u)
        data[name] = out[:MAX_ITEMS]
    return FilterConfig.model_validate(data) if urls else cfg
