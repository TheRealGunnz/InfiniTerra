import asyncio
import hashlib
import re
import time
from urllib.parse import (parse_qsl, quote, unquote, urlencode, urljoin,
                          urlparse, urlsplit, urlunsplit)

import httpx

from .debrid.base import CachedFile, api_json, base_name, pick_file
from .debrid.stremthru import StremThruService
from .debrid.torbox import TorboxService
from .urlvalidate import safe_xml, url_allowed

MAX_WAIT = 75.0
_BLOCKED = ("address not allowed: private addresses need "
            "INFINITERRA_ALLOW_PRIVATE_UPSTREAMS=true on the server")


def _clean_url(url: str | None) -> str:
    url = (url or "").strip().rstrip("/")
    try:
        u = urlparse(url)
        ok = u.scheme in ("http", "https") and u.hostname \
            and not u.username and not u.password
    except ValueError:
        ok = False
    return url if ok else ""


class NzbService:
    name = "base"
    short = "??"
    instant = True

    async def cached(self, client, urls: list[str]) -> set[str]:
        return set(urls)

    async def validate(self, client) -> tuple[bool, str | None]:
        raise NotImplementedError

    async def resolve(self, client, nzb_url: str, title: str,
                      season: int | None, episode: int | None) -> str | None:
        raise NotImplementedError



def torbox_hash(url: str) -> str:
    try:
        u = urlsplit(url)
        q = dict(parse_qsl(u.query))
    except ValueError:
        return hashlib.md5(url.encode()).hexdigest()
    path = u.path.rstrip("/")
    keep = ()
    if path.endswith("/api") and q.get("t") in ("get", "g") and q.get("id"):
        keep = ("t", "id")
    elif path.endswith("/download") and q.get("link"):
        keep = ("link",)
    elif path.endswith("/getnzb") and q.get("id"):
        keep = ("id",)
    if keep:
        query = urlencode([(k, v) for k, v in parse_qsl(u.query) if k in keep])
        url = urlunsplit((u.scheme, u.netloc, u.path, query, u.fragment))
    return hashlib.md5(url.encode()).hexdigest()


class TorboxUsenet(NzbService):
    name = "torbox"
    short = "TB"
    instant = False
    API = TorboxService.API

    def __init__(self, entry):
        if not entry.apiKey:
            raise ValueError("TorBox needs an API key")
        self.api_key = entry.apiKey

    async def _api(self, client, method, path, **kw):
        status, d = await api_json(
            client, method, f"{self.API}{path}",
            headers={"Authorization": f"Bearer {self.api_key}"}, **kw)
        ok = 200 <= status < 300 and isinstance(d, dict) and d.get("success")
        return d.get("data") if ok else None

    async def validate(self, client):
        return bool(await self._api(client, "GET", "/user/me")), None

    async def cached(self, client, urls):
        by_hash = {}
        for u in urls:
            by_hash.setdefault(torbox_hash(u), []).append(u)
        hashes, out = list(by_hash), set()
        for i in range(0, len(hashes), 100):
            data = await self._api(
                client, "POST", "/usenet/checkcached",
                params={"format": "list", "list_files": "false"},
                json={"hashes": hashes[i:i + 100]})
            for item in data if isinstance(data, list) else []:
                out.update(by_hash.get(str(item.get("hash") or "").lower(), ()))
        return out

    async def downloads(self, client) -> list[tuple[int, str, int | None]]:
        mine = await self._api(client, "GET", "/usenet/mylist")
        return [(j["id"], str(j.get("name") or ""), j.get("size"))
                for j in mine if isinstance(j, dict) and isinstance(j.get("id"), int)
                and j.get("download_finished") and j.get("download_present")] \
            if isinstance(mine, list) else []

    async def download_link(self, client, uid: int, season, episode) -> str | None:
        job = await self._api(client, "GET", "/usenet/mylist", params={"id": uid})
        job = job[0] if isinstance(job, list) and job else job
        if not isinstance(job, dict):
            return None
        files = [CachedFile(f.get("id"), f.get("short_name") or f.get("name"),
                            f.get("size")) for f in job.get("files") or []]
        target = pick_file(files, None, season, episode)
        if not target or target.file_id is None:
            return None
        link = await self._api(client, "GET", "/usenet/requestdl", params={
            "token": self.api_key, "usenet_id": uid,
            "file_id": target.file_id, "zip_link": "false"})
        return link if isinstance(link, str) else None

    async def resolve(self, client, nzb_url, title, season, episode):
        digest = torbox_hash(nzb_url)
        mine = await self._api(client, "GET", "/usenet/mylist",
                               params={"bypass_cache": "true"})
        job = next((j for j in mine if j.get("hash") == digest), None) \
            if isinstance(mine, list) else None
        if job is None or _torbox_failed(job):
            made = await self._api(client, "POST", "/usenet/createusenetdownload",
                                   data={"link": nzb_url, "name": title})
            jid = made.get("usenetdownload_id") if isinstance(made, dict) else None
            if not jid:
                return None
            job = {"id": jid}
        deadline = time.monotonic() + MAX_WAIT
        while not (job.get("download_finished") and job.get("download_present")
                   and job.get("files")):
            if _torbox_failed(job) or time.monotonic() > deadline:
                return None
            if "download_state" in job:
                await asyncio.sleep(2)
            got = await self._api(client, "GET", "/usenet/mylist",
                                  params={"bypass_cache": "true", "id": job["id"]})
            got = got[0] if isinstance(got, list) and got else got
            job = {"download_state": "", **(got if isinstance(got, dict) else {}),
                   "id": job["id"]}
        files = [CachedFile(f.get("id"), f.get("short_name") or f.get("name"),
                            f.get("size")) for f in job["files"]]
        target = pick_file(files, None, season, episode)
        if not target or target.file_id is None:
            return None
        link = await self._api(client, "GET", "/usenet/requestdl", params={
            "token": self.api_key, "usenet_id": job["id"],
            "file_id": target.file_id, "zip_link": "false"})
        return link if isinstance(link, str) else None


def _torbox_failed(job) -> bool:
    state = str(job.get("download_state") or "").lower()
    return any(w in state for w in ("fail", "error", "invalid", "missing"))



class _SabWebdav(NzbService):
    sab_path = ""
    dav_path = ""
    content = ""

    def __init__(self, entry):
        self.url = _clean_url(entry.url)
        if not self.url or not entry.apiKey:
            raise ValueError(f"{self.name} needs a URL and an API key")
        if entry.publicUrl and not _clean_url(entry.publicUrl):
            raise ValueError("bad public URL")
        self.public = _clean_url(entry.publicUrl) or self.url
        self.api_key = entry.apiKey
        self.user, self.password = entry.username, entry.password

    def _auth(self):
        return httpx.BasicAuth(self.user, self.password) if self.user else None

    async def _sab(self, client, mode, timeout=30, **params) -> dict:
        status, d = await api_json(
            client, "GET", f"{self.url}{self.sab_path}", timeout=timeout,
            params={"mode": mode, "apikey": self.api_key, "output": "json",
                    **params},
            headers={"X-Api-Key": self.api_key})
        return d if 200 <= status < 300 and isinstance(d, dict) else {}

    async def validate(self, client):
        if not await url_allowed(self.url):
            return False, _BLOCKED
        if "queue" not in await self._sab(client, "queue"):
            return False, "URL or API key not accepted"
        if (self.user or self.name == "nzbdav") and \
                await self._propfind(client, self.content) is None:
            return False, "WebDAV login not accepted"
        return True, None

    async def _propfind(self, client, path) -> list[tuple] | None:
        base = f"{self.url}{self.dav_path}"
        target = f"{base}{quote(path)}/"
        body = b""
        try:
            async with client.stream(
                    "PROPFIND", target, headers={"Depth": "1"},
                    auth=self._auth(), follow_redirects=False) as r:
                if r.status_code != 207:
                    return None
                async for chunk in r.aiter_bytes(64 * 1024):
                    body += chunk
                    if len(body) > 10_000_000:
                        return None
            root = safe_xml(body.decode("utf-8-sig", "replace"))
        except (httpx.HTTPError, ValueError, SyntaxError):
            return None
        prefix = unquote(urlparse(base).path).rstrip("/")
        out = []
        for resp in root.iter("{DAV:}response"):
            href = resp.findtext("{DAV:}href") or ""
            p = unquote(urlparse(urljoin(target, href)).path)
            if not p.startswith(prefix + "/"):
                continue
            p = p[len(prefix):].rstrip("/")
            if p == path.rstrip("/") or not p.startswith(path.rstrip("/") + "/"):
                continue
            size = next((e.text for e in resp.iter("{DAV:}getcontentlength")), None)
            out.append((p, any(True for _ in resp.iter("{DAV:}collection")),
                        int(size) if (size or "").isdigit() else None))
        return out

    async def _files(self, client, path, depth=0) -> list[CachedFile]:
        rows = await self._propfind(client, path) or []
        out = [CachedFile(p, base_name(p), size)
               for p, is_dir, size in rows if not is_dir]
        if depth < 3:
            for p, is_dir, _ in rows[:100]:
                if is_dir:
                    out += await self._files(client, p, depth + 1)
        return out

    async def resolve(self, client, nzb_url, title, season, episode):
        if not await url_allowed(self.url):
            raise ValueError(_BLOCKED)
        category = "TV" if episode is not None else "Movies"
        job = _job_name(title)
        files = await self._files(client, f"{self.content}/{category}/{job}")
        if not files:
            added = await self._sab(client, "addurl", timeout=60, name=nzb_url,
                                    cat=category, nzbname=job)
            nzo = (added.get("nzo_ids") or [None])[0]
            if added.get("status") is False or not nzo:
                return None
            slot = await self._wait(client, nzo)
            if not slot:
                return None
            folder = base_name(slot.get("storage")) or slot.get("name") or job
            files = await self._files(
                client,
                f"{self.content}/{slot.get('category') or category}/{folder}")
        target = pick_file(files, None, season, episode)
        if not target:
            return None
        u = urlsplit(self.public)
        login = (f"{quote(self.user, safe='')}:{quote(self.password, safe='')}@"
                 if self.user else "")
        return (f"{u.scheme}://{login}{u.netloc}{u.path}{self.dav_path}"
                f"{quote(target.file_id)}")

    async def _wait(self, client, nzo) -> dict | None:
        deadline = time.monotonic() + MAX_WAIT
        while time.monotonic() < deadline:
            d = await self._sab(client, "history", nzo_ids=nzo)
            for slot in (d.get("history") or {}).get("slots") or []:
                if slot.get("nzo_id") != nzo:
                    continue
                status = str(slot.get("status") or "").lower()
                if status == "completed":
                    return slot
                if status == "failed":
                    return None
            await asyncio.sleep(1.5)
        return None


def _job_name(title: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title)
    return re.sub(r"\s+", " ", name).strip(" .")[:180] or "nzb"


class NzbDav(_SabWebdav):
    name = "nzbdav"
    short = "ND"
    sab_path = "/api"
    content = "/content"


class AltMount(_SabWebdav):
    name = "altmount"
    short = "AM"
    sab_path = "/sabnzbd/api"
    dav_path = "/webdav"
    content = "/complete"

    async def resolve(self, client, nzb_url, title, season, episode):
        if not await url_allowed(self.url):
            raise ValueError(_BLOCKED)
        form = {"nzb_url": nzb_url, "timeout": str(int(MAX_WAIT))}
        if season is not None and episode is not None:
            form.update(season=str(season), episode=str(episode))
        status, d = await api_json(
            client, "POST", f"{self.url}/api/nzb/streams", data=form,
            headers={"X-Api-Key": self.api_key}, timeout=MAX_WAIT + 10)
        if status in (404, 405):
            return await super().resolve(client, nzb_url, title, season, episode)
        streams = d.get("streams") if isinstance(d, dict) else None
        target = pick_file(
            [CachedFile(None, s.get("name") or s.get("title"), None, s.get("url"))
             for s in streams or [] if isinstance(s, dict) and s.get("url")],
            None, season, episode)
        if not target:
            return None
        link = target.link
        if link.startswith(self.url + "/"):
            link = self.public + link[len(self.url):]
        return link if _is_http(link) else None


def _is_http(link) -> bool:
    return str(link).startswith(("http://", "https://"))



class StremThruNewz(NzbService):
    name = "stremthru_newz"
    short = "STN"

    def __init__(self, entry):
        url = _clean_url(entry.url)
        if not url or not entry.apiKey:
            raise ValueError("StremThru Newz needs a URL and an auth token")
        self.url = url
        self.st = StremThruService(entry.apiKey, store_name="stremthru",
                                   base_url=url)

    async def validate(self, client):
        if not await url_allowed(self.url):
            return False, _BLOCKED
        user = await self.st._api(client, "GET", "/user")
        if not user:
            return False, "URL or auth token not accepted"
        if user.get("has_usenet") is False:
            return False, "usenet is not set up on this StremThru"
        return True, None

    async def resolve(self, client, nzb_url, title, season, episode):
        added = await self.st._api(client, "POST", "/newz", timeout=40,
                                   json={"link": nzb_url})
        nid = added.get("id")
        if not nid:
            return None
        deadline = time.monotonic() + MAX_WAIT
        while True:
            item = await self.st._api(client, "GET",
                                      f"/newz/{quote(str(nid), safe='')}")
            if item.get("status") in ("cached", "downloaded") and item.get("files"):
                break
            if item.get("status") in ("failed", "invalid") \
                    or time.monotonic() > deadline:
                return None
            await asyncio.sleep(2)
        target = pick_file(
            [CachedFile(None, f.get("name"), f.get("size"), f.get("link"))
             for f in item["files"]], None, season, episode)
        if not target or not target.link:
            return None
        gen = await self.st._api(client, "POST", "/newz/link/generate",
                                 json={"link": target.link})
        return gen.get("link")


_REGISTRY = {c.name: c for c in (TorboxUsenet, NzbDav, AltMount, StremThruNewz)}


def build_nzb_service(entry) -> NzbService | None:
    cls = _REGISTRY.get(entry.service)
    return cls(entry) if cls else None
