import asyncio
import base64
import hashlib
import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import NamedTuple

import httpx

from .cache import TTLCache
from .debrid.base import is_video
from .metadata import get_meta
from .parsing import parse_title
from .parsing.matching import episode_matches, movie_matches
from .settings import get_settings

log = logging.getLogger(__name__)

API = "https://api.febbox.com/oauth"
_UA = {"User-Agent": "Mozilla/5.0 (compatible; InfiniTerra)"}
_TOKENS = TTLCache(ttl=12 * 3600, maxsize=2000)
_FILES = TTLCache(ttl=2 * 60, maxsize=500)
_MAX_LISTINGS = 40
_MAX_RESULTS = 10


class FebBoxError(Exception):
    pass


class Login(NamedTuple):
    client_id: str = ""
    secret: str = ""
    cookie: str = ""

    @property
    def who(self) -> str:
        return hashlib.sha256("\0".join(self).encode()).hexdigest()


def login_of(config) -> Login | None:
    if config.febboxClientId and config.febboxClientSecret:
        return Login(config.febboxClientId.strip(), config.febboxClientSecret.strip())
    cookie = cookie_value(config.febboxCookie)
    return Login(cookie=cookie) if cookie else None


def cookie_value(pasted: str | None) -> str:
    text = (pasted or "").strip()
    if m := re.search(r"(?:^|[;\s])ui=([^;\s]+)", text):
        text = m.group(1)
    return text if re.fullmatch(r"[A-Za-z0-9._~+/=%-]{16,4000}", text) else ""


async def _post(client: httpx.AsyncClient, url: str, data: dict, headers: dict) -> dict:
    try:
        r = await client.post(url, data=data, headers={**_UA, **headers})
        body = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise FebBoxError("FebBox didn't answer") from e
    if not isinstance(body, dict):
        raise FebBoxError("FebBox didn't answer")
    return body


def cookie_expiry(cookie: str) -> float | None:
    try:
        part = cookie.split(".")[1]
        exp = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["exp"]
        datetime.fromtimestamp(exp, timezone.utc)
        return float(exp)
    except (IndexError, KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


def _date(when: float) -> str:
    d = datetime.fromtimestamp(when, timezone.utc)
    return f"{d:%B} {d.day}, {d.year}"


async def token(client: httpx.AsyncClient, login: Login) -> str:
    if login.cookie:
        return login.cookie
    who = login.who
    if hit := _TOKENS.get(who):
        return hit
    body = await _post(client, f"{API}/token", {
        "client_id": login.client_id, "client_secret": login.secret,
        "grant_type": "client_credentials"}, {})
    got = (body.get("data") or {}).get("access_token") if body.get("code") == 1 else None
    if not got:
        raise FebBoxError("FebBox doesn't accept this client ID and secret")
    _TOKENS.put(who, got)
    return got


async def call(client: httpx.AsyncClient, login: Login, module: str, **data):
    bearer = {"Authorization": f"Bearer {await token(client, login)}"}
    body = await _post(client, API, {"module": module, **data}, bearer)
    if body.get("code") != 1:
        _TOKENS.pop(login.who, None)
        if login.cookie:
            raise FebBoxError("FebBox refused the ui cookie: copy it again "
                              "(logging out of FebBox cancels it)")
        raise FebBoxError(f"FebBox: {str(body.get('msg') or 'request refused')[:120]}")
    return body.get("data")


async def own_videos(client: httpx.AsyncClient, login: Login) -> list[dict]:
    who = login.who
    if (hit := _FILES.get(who)) is not None:
        return hit
    videos, folders, asked = [], [(0, ())], 0
    while folders and asked < _MAX_LISTINGS:
        parent, path = folders.pop(0)
        asked += 1
        data = await call(client, login, "file_list", parent_id=parent,
                          page=1, pagelimit=500, order="update_desc")
        for f in (data or {}).get("file_list") or []:
            name = str(f.get("file_name") or "")
            if f.get("is_share") or not f.get("fid"):
                continue
            if f.get("is_dir"):
                folders.append((f["fid"], (*path, name)))
            elif is_video(name):
                videos.append({"fid": int(f["fid"]), "name": name, "folders": path,
                               "size": f.get("file_size")})
    _FILES.put(who, videos)
    return videos


def _matches(video: dict, media_type: str, names: list[str], year: int | None,
             season: int | None, episode: int | None) -> bool:
    candidates = [video["name"]]
    if video["folders"]:
        candidates.append(f"{video['folders'][0]} {video['name']}")
    for text in candidates:
        p = parse_title(text)
        for name in names:
            if media_type == "movie":
                if movie_matches(p, name, year):
                    return True
            elif p.episodes and episode_matches(p, name, season, episode):
                return True
    return False


def _size(size) -> str:
    if not isinstance(size, int) or size <= 0:
        return ""
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{size / 1e6:.0f} MB"


def _notice(text: str) -> dict:
    return {"name": "InfiniTerra\nFebBox", "title": f"⚠ {text}",
            "externalUrl": get_settings().base_url.rstrip("/") + "/configure"}


async def streams(config, media_type: str, video_id: str, secret: str) -> list[dict]:
    login = login_of(config)
    if not login:
        return [_notice("Add your FebBox client ID and secret, or your ui cookie")]
    parts = video_id.split(":")
    if not parts[0].startswith("tt") or media_type not in ("movie", "series"):
        return []
    season = episode = None
    if media_type == "series":
        if len(parts) < 3 or not (parts[1].isdigit() and parts[2].isdigit()):
            return []
        season, episode = int(parts[1]), int(parts[2])
    async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
        try:
            videos, meta = await asyncio.gather(
                own_videos(client, login), get_meta(client, media_type, parts[0]))
        except FebBoxError as e:
            return [] if config.hideErrors else [_notice(str(e))]
    if not meta:
        return []
    names = [meta.name, *meta.aliases[:3]]
    found = [v for v in videos
             if _matches(v, media_type, names, meta.year, season, episode)]
    found.sort(key=lambda v: v["size"] or 0, reverse=True)
    base = get_settings().base_url.rstrip("/")
    out = []
    for v in found[:_MAX_RESULTS]:
        res = parse_title(v["name"]).resolution
        res = "" if res in (None, "unknown") else f" {res}"
        hints = {"filename": v["name"], "notWebReady": not v["name"].lower().endswith(".mp4")}
        if v["size"]:
            hints["videoSize"] = v["size"]
        out.append({"name": f"InfiniTerra\n[☁ FebBox]{res}",
                    "title": f"{v['name']}\n💾 {_size(v['size'])} · your FebBox".replace("💾  · ", ""),
                    "url": f"{base}/{secret}/playback/febbox/{v['fid']}",
                    "behaviorHints": hints})
    return out


async def play_url(login: Login, fid: int) -> str:
    async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
        data = await call(client, login, "file_get_play_url_user", fid=fid)
    url = ((data or {}).get("original") or {}).get("download_url")
    if not url or not url.startswith("https://"):
        raise FebBoxError("FebBox gave no link for this file")
    return url


async def check(client: httpx.AsyncClient, client_id: str, secret: str,
                cookie: str) -> str:
    login = Login(client_id, secret, cookie)
    exp = cookie_expiry(cookie) if cookie else None
    if exp and exp <= time.time():
        raise FebBoxError(f"Your ui cookie expired on {_date(exp)}: copy a new one from FebBox")
    _FILES.pop(login.who, None)
    n = len(await own_videos(client, login))
    found = f"{n} video{'' if n == 1 else 's'} on your FebBox"
    if not cookie:
        return f"Your client ID and secret work: {found}. FebBox gives them no expiry date"
    when = f"expires {_date(exp)} (sooner if you log out)" if exp else "shows no expiry date"
    return f"Your ui cookie works: {found}. It {when}"
