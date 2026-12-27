"""The Mode tab's playback extras, after AIOStreams: auto-play groups,
"Are you still there?", external download links, error and statistic
results, and the background preloading of chosen results."""
from __future__ import annotations

import asyncio
import logging
import math
import time

from .cache import TTLCache
from .crypto import cache_key

log = logging.getLogger("infiniterra.mode")

ADDON_ID = "infiniterra"


# ---------------------------------------------------------------- auto-play

def _size_bucket(size) -> str | None:
    """transformers/utils.ts generateBingeGroup's size groups."""
    if not size or not isinstance(size, (int, float)) or math.isnan(size):
        return None
    kb = 1024
    mb, gb = kb * kb, kb * kb * kb
    if size < 5 * gb:
        if size < 100 * mb:
            return "0-100MB"
        for lo, hi, label in ((100 * mb, 300 * mb, "100-300MB"), (300 * mb, 500 * mb, "300-500MB"),
                              (500 * mb, gb, "500MB-1GB"), (gb, 2 * gb, "1-2GB"),
                              (2 * gb, 3 * gb, "2-3GB"), (3 * gb, 4 * gb, "3-4GB"),
                              (4 * gb, 5 * gb, "4-5GB")):
            if lo < size < hi:
                return label
        return "5GB+"
    g = size / gb
    step = math.floor(math.log(g) / math.log(1.5))
    lower, upper = math.floor(1.5 ** step), math.floor(1.5 ** (step + 1))
    return f"{upper}GB+" if lower == upper else f"{lower}-{upper}GB"


def _attribute(s, name):
    f = s.file
    if name == "service":
        return s.service or "no service"
    if name == "cached":
        return ("cached" if s.cached else "uncached") if s.service else None
    if name == "type":
        return s.type
    if name == "proxied":
        return False
    if name == "addon":
        return s.addon or s.addon_id or None
    if name == "infoHash":
        return s.info_hash
    if name == "size":
        return _size_bucket(s.size)
    return {"resolution": f.resolution, "quality": f.quality, "encode": f.encode,
            "audioTags": list(f.audio), "visualTags": list(f.visual),
            "languages": list(f.languages), "releaseGroup": f.group}.get(name)


def _text(v) -> str:
    if v is True or v is False:
        return "true" if v else "false"
    return str(v)


def binge_group(s, index: int, auto) -> str | None:
    """The group Stremio auto-plays the next episode from: AIOStreams'
    generateBingeGroup."""
    if not auto.enabled:
        return None
    parts = []
    for name in auto.attributes:
        v = _attribute(s, name)
        for x in (v if isinstance(v, list) else [v]):
            if x is None or x == []:
                continue
            parts.append(_text(x))
    group = ADDON_ID
    if auto.method == "matchingFile":
        group += "|" + "|".join(parts)
    elif auto.method == "matchingIndex":
        group += f"|{index}"
    return group


_STILL = TTLCache(ttl=24 * 3600, maxsize=20000)


def still_there(secret: str, video_id: str, cfg) -> bool:
    """Count episodes asked for in a row; True when this one should stop
    auto-play and wait for a click. AIOStreams' shouldStopAutoPlay."""
    if not cfg.enabled:
        return False
    series = video_id.split(":")[0] if video_id.startswith("tt") else ":".join(video_id.split(":")[:2])
    key = f"{cache_key(secret or 'default')[:16]}:{series}"
    now = time.time()
    cooldown = cfg.cooldownMinutes * 60
    count, last = _STILL.get(key, (0, 0.0))
    count = count + 1 if now - last <= cooldown else 1
    if count >= cfg.episodesBeforeCheck:
        _STILL.put(key, (0, now), cooldown)
        return True
    _STILL.put(key, (count, now), cooldown)
    return False


def without_autoplay(streams: list[dict]) -> list[dict]:
    out = []
    for st in streams:
        hints = st.get("behaviorHints")
        if hints and "bingeGroup" in hints:
            st = {**st, "behaviorHints": {k: v for k, v in hints.items() if k != "bingeGroup"}}
        out.append(st)
    return out


# ---------------------------------------------------------------- extra results

def download_stream(st: dict) -> dict | None:
    """A link the browser downloads, after each playable one (AIOStreams'
    createDownloadableStream). Links that need extra headers can't be opened
    in a browser, so they get none."""
    url = st.get("url")
    if not url or (st.get("behaviorHints") or {}).get("proxyHeaders"):
        return None
    return {"name": st.get("name", ""), "title": "⬇️ Download the result above in your browser",
            "externalUrl": url}


def info_stream(title: str, text: str, url: str) -> dict:
    return {"name": title, "title": text, "externalUrl": url}


def error_stream(title: str, text: str, url: str) -> dict:
    return {"name": f"[❌] {title}", "title": text, "externalUrl": url}


def _ms(seconds: float) -> str:
    ms = seconds * 1000
    return f"{ms:.0f}ms" if ms < 1000 else f"{seconds:.2f}s"


def statistics(cfg, *, kept: int, removed: dict, sources: dict, timing: dict,
               unmatched: int) -> tuple[list[tuple[str, str]], bool]:
    """The statistic results to show, and whether they are forced (shown
    because nothing was found, even with statistics off)."""
    want = set(cfg.statsToShow) if cfg.enabled else set()
    forced = False
    out: list[tuple[str, str]] = []
    if "addon" in want and sources:
        lines = []
        for name, v in sorted(sources.items(), key=lambda kv: (-kv[1].get("shown", 0),
                                                               -kv[1].get("found", 0), kv[0])):
            bits = [f"{v.get('found', 0)} found", f"{v.get('shown', 0)} shown"]
            if v.get("seconds") is not None:
                bits.append(_ms(v["seconds"]))
            mark = "⏱️" if v.get("late") else "❌" if v.get("failed") else "✅" if v.get("found") else "➖"
            lines.append(f"{mark} {name}: {' · '.join(bits)}")
        out.append(("🧩 Sources", "\n".join(lines)))
    reasons = [(k, n) for k, n in removed.items() if n]
    if unmatched:
        reasons.insert(0, ("not this title or episode", unmatched))
    if reasons and ("filter" in want or (cfg.showFilterStatsOnNoStreams and kept == 0)):
        forced = "filter" not in want
        text = "\n".join(f"📌 {k}: {n}" for k, n in sorted(reasons, key=lambda kv: -kv[1]))
        if kept == 0:
            text = "Nothing was left to show. What removed the results:\n" + text
        out.append(("🔍 Removal Reasons", text))
    if "timing" in want and timing:
        lines = [f"{k}: {_ms(v)}" for k, v in timing.items() if k != "Total"]
        lines += ["─" * 20, f"⏱️ Total: ~{_ms(timing.get('Total', 0))}"]
        out.append(("⏱️ Timing", "\n".join(lines)))
    return out, forced


# ---------------------------------------------------------------- service checks

_KEY_OK = TTLCache(ttl=3600, maxsize=4096)


async def key_problems(client, config, build_service) -> list[tuple[str, str]]:
    """(service, problem) for each debrid key the service turns down. Answers
    are kept for an hour (ten minutes when bad), so this costs almost nothing."""
    async def one(e):
        k = f"{e.service}:{cache_key(e.apiKey or '')[:16]}"
        ok = _KEY_OK.get(k)
        if ok is None:
            try:
                svc = build_service(e.service, e.apiKey, e)
                ok = bool(svc) and await asyncio.wait_for(svc.validate_key(client), 6)
            except Exception:
                ok = False
            _KEY_OK.put(k, ok, None if ok else 600)
        return None if ok else (e.service, "didn't accept the API key, or couldn't be reached. "
                                "Check it on the Services tab.")
    got = await asyncio.gather(*(one(e) for e in config.debridServices if e.apiKey))
    return [x for x in got if x]


# ---------------------------------------------------------------- preloading

async def preload(config, secret: str, items: list[tuple]) -> None:
    """Resolve chosen debrid results in the background, the way a play would:
    a cached one has its link ready, an uncached one starts downloading."""
    from .routes.playback import resolve_link
    for service, info_hash, idx, season, episode in items:
        try:
            await resolve_link(config, service, info_hash, idx, season, episode)
        except Exception as e:      # a warm-up never fails a request
            log.debug("preload %s %s: %s", service, info_hash, e)
