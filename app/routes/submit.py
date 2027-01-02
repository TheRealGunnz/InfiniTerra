import asyncio
import json
import logging
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .. import dmm
from ..auth import require_admin
from ..metadata import get_meta
from ..parsing import parse_title
from ..parsing.matching import episode_matches, movie_matches

log = logging.getLogger("infiniterra.submit")
router = APIRouter()
_PAGE = Path(__file__).parent.parent / "webapp" / "newsubmit.html"
LOG = Path("data/submissions.jsonl")


class Submission(BaseModel):
    magnet: str = Field(max_length=4000)
    imdb_id: str = Field(max_length=20)
    media_type: str = Field(pattern="^(movie|series)$")
    name: str = Field("", max_length=300)
    size_gb: float | None = Field(None, gt=0, le=2000)
    season: int | None = Field(None, ge=0, le=200)
    episode: int | None = Field(None, ge=0, le=5000)
    seeders: int | None = Field(None, ge=0, le=1_000_000)
    rights: bool = False
    publish: bool = False


def read_magnet(magnet: str) -> tuple[str, str, int | None, list[str]]:
    u = urlsplit(magnet.strip())
    q = parse_qs(u.query)
    hashes = [x[9:] for x in q.get("xt", []) if x.lower().startswith("urn:btih:")]
    h = hashes[0] if u.scheme.lower() == "magnet" and hashes else ""
    if re.fullmatch(r"[A-Za-z2-7]{32}", h):
        import base64
        h = base64.b32decode(h.upper()).hex()
    if not re.fullmatch(r"[0-9a-fA-F]{40}", h):
        raise HTTPException(422, "That isn't a magnet link with a BitTorrent info hash")
    size = (q.get("xl") or [""])[0]
    trackers = [t for t in q.get("tr", []) if re.match(r"(udp|https?)://", t)]
    return h.lower(), (q.get("dn") or [""])[0].strip(), \
        int(size) if size.isdigit() and int(size) > 0 else None, trackers[:49]


async def check(s: Submission) -> dict:
    info_hash, dn, xl, trackers = read_magnet(s.magnet)
    name = " ".join((s.name or dn).split())
    if not name:
        raise HTTPException(422, "Give the release name: the magnet has none")
    if not re.fullmatch(r"tt\d{6,9}", s.imdb_id.strip()):
        raise HTTPException(422, "The IMDb ID looks like tt1234567")
    size = int(s.size_gb * 1024**3) if s.size_gb else xl
    if not size:
        raise HTTPException(422, "Give the size: the magnet has none")
    season, episode = (s.season, s.episode) if s.media_type == "series" else (None, None)
    if s.media_type == "series" and season is None:
        raise HTTPException(422, "Give the season (and the episode, unless it's a whole season)")
    async with httpx.AsyncClient(timeout=10) as client:
        meta = await get_meta(client, s.media_type, s.imdb_id.strip())
    if not meta:
        raise HTTPException(422, "No title found for that IMDb ID and type")
    parsed = parse_title(name)
    if s.media_type == "movie":
        ok = movie_matches(parsed, meta.name, meta.year, tol=1)
        example = f"{meta.name} {meta.year or ''} 1080p WEB-DL"
    else:
        ok = episode_matches(parsed, meta.name, season, episode if episode is not None else 1)
        example = f"{meta.name} S{season:02d}" + \
            (f"E{episode:02d}" if episode is not None else "") + " 1080p WEB-DL"
    if not ok:
        raise HTTPException(422, "Searches would skip this: the release name has to match "
                                 f"the title. Use something like \"{' '.join(example.split())}\"")
    return {"info_hash": info_hash, "name": name, "size": size, "imdb_id": meta.imdb_id,
            "title": meta.name, "year": meta.year, "media_type": s.media_type,
            "season": season, "episode": episode, "seeders": s.seeders,
            "resolution": parsed.resolution or "unknown",
            "sources": [f"dht:{info_hash}", *(f"tracker:{t}" for t in trackers)]}


async def _cometnet(e: dict) -> str:
    from ..cometnet import get_node, remote
    item = {k: e[k] for k in ("info_hash", "size", "seeders", "season", "episode", "sources")}
    item |= {"title": e["name"], "tracker": "InfiniTerra"}
    try:
        if remote.remote_url():
            async with httpx.AsyncClient() as client:
                got = await remote._call(client, "/announce",
                                         body={"imdb_id": e["imdb_id"], "torrents": [item]})
            n = got.get("shared", 0)
        else:
            node = get_node()
            if not node:
                return "CometNet is switched off on this server"
            from ..cometnet.messages import TorrentMetadata
            m = TorrentMetadata(**item, imdb_id=e["imdb_id"],
                                contributor_id=node.identity.node_id,
                                contributor_public_key=node.identity.public_key_hex)
            m.contributor_signature = node.identity.sign_hex(m.to_signable_bytes())
            await node.announce([m])
            n = 1
    except Exception as err:
        log.warning("submit: CometNet: %s", type(err).__name__)
        return "CometNet didn't take it: try again later"
    return "Sent to CometNet" if n else "CometNet already had it, so nothing new was sent"


@router.get("/newsubmit", response_class=HTMLResponse)
async def page():
    return HTMLResponse(_PAGE.read_text(), headers={"Cache-Control": "no-store"})


@router.post("/api/newsubmit", dependencies=[Depends(require_admin)])
async def submit(s: Submission, request: Request):
    entry = await check(s)
    if not s.publish:
        return {"published": False, "entry": entry}
    if not s.rights:
        raise HTTPException(422, "Confirm that you have the right to share this")
    added = await asyncio.to_thread(
        dmm.upsert_rows, [(entry["info_hash"], entry["name"], entry["size"])], "manual")
    results = {"dmm": "Added to DMM" if added else "DMM already had it",
               "cometnet": await _cometnet(entry)}
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as f:
        f.write(json.dumps({"at": int(time.time()), **entry, **results}) + "\n")
    return {"published": True, "entry": entry, **results}
