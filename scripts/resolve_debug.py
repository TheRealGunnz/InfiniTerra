import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import httpx

from app.debrid import build_service


async def log_resp(r: httpx.Response):
    body = (await r.aread())[:500]
    url = str(r.request.url)
    key = os.environ.get("INFINITERRA_KEY", "")
    if key:
        url = url.replace(key, "***")
    print(f">>> {r.request.method} {url} -> {r.status_code}")
    print(f"    {body.decode(errors='replace')}\n")


async def main():
    service, info_hash = sys.argv[1], sys.argv[2]
    season = int(sys.argv[3]) if len(sys.argv) > 3 else None
    episode = int(sys.argv[4]) if len(sys.argv) > 4 else None
    svc = build_service(service, os.environ["INFINITERRA_KEY"])
    hooks = {"response": [log_resp]}
    async with httpx.AsyncClient(timeout=30, event_hooks=hooks, follow_redirects=True) as c:
        url = await svc.resolve(c, info_hash, None, season, episode)
    print("RESOLVED:", url)


asyncio.run(main())
