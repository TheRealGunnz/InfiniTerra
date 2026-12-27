"""AllDebrid — https://docs.alldebrid.com (Bearer apikey).
/magnet/instant was removed, so there is no cache check: streams show as
uncached and a cached magnet is ready the moment it is uploaded.
Resolve: POST /v4/magnet/upload -> POST /v4.1/magnet/status (statusCode 4 =
Ready) -> POST /v4/magnet/files ({n,s,l,e} tree) -> POST /v4/link/unlock."""

import asyncio

from .base import CachedFile, DebridService, api_json, magnet_of, pick_file

_BASE = "https://api.alldebrid.com"
_AGENT = "infiniterra"
_READY = 4


class AllDebridService(DebridService):
    name = "alldebrid"
    short = "AD"
    supports_cache_check = False

    async def _api(self, client, method, path, form=None) -> dict:
        """The `data` object, or {} on any failure."""
        _, d = await api_json(
            client, method, f"{_BASE}{path}", params={"agent": _AGENT},
            data=form, headers={"Authorization": f"Bearer {self.api_key}"})
        if not isinstance(d, dict) or d.get("status") != "success":
            return {}
        data = d.get("data")
        return data if isinstance(data, dict) else {}

    async def validate_key(self, client) -> bool:
        return bool((await self._api(client, "GET", "/v4/user")).get("user"))

    async def check_cached(self, client, hashes):
        return {}

    async def resolve(self, client, info_hash, file_idx, season, episode):
        up = _first((await self._api(client, "POST", "/v4/magnet/upload",
                                     {"magnets[]": magnet_of(info_hash)}))
                    .get("magnets"))
        mid = up.get("id")
        if not mid or up.get("error"):
            return None
        status = _first((await self._api(client, "POST", "/v4.1/magnet/status",
                                         {"id": str(mid)})).get("magnets"))
        if status.get("statusCode") != _READY:
            return None
        tree = status.get("files")
        if not tree:
            tree = _first((await self._api(client, "POST", "/v4/magnet/files",
                                           {"id[]": str(mid)}))
                          .get("magnets")).get("files")
        files = [CachedFile(None, f.get("n"), f.get("s"), f.get("l"))
                 for f in _flatten(tree)]
        target = pick_file(files, file_idx, season, episode)
        if not target or not target.link:
            return None
        data = await self._api(client, "POST", "/v4/link/unlock",
                               {"link": target.link})
        if data.get("link"):
            return data["link"]
        for _ in range(5 if data.get("delayed") else 0):
            await asyncio.sleep(2)
            late = await self._api(client, "POST", "/v4/link/delayed",
                                   {"id": str(data["delayed"])})
            if late.get("link"):
                return late["link"]
            if late.get("status") == 3:
                break
        return None


def _first(magnets) -> dict:
    """`magnets` is a list, or the object itself when one id was asked for."""
    if isinstance(magnets, list):
        magnets = magnets[0] if magnets else None
    return magnets if isinstance(magnets, dict) else {}


def _flatten(nodes):
    """AD file tree: [{n,s,l, e:[children]}] -> flat leaf file list."""
    out = []
    for n in nodes or []:
        if n.get("e"):
            out += _flatten(n["e"])
        else:
            out.append(n)
    return out
