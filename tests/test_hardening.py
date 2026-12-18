import asyncio
import socket

import httpx
import pytest
from fastapi.testclient import TestClient

from app import cfgstore, netguard
from app.main import MAX_BODY, create_app
from app.settings import get_settings

@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(cfgstore, "_DIR", tmp_path)
    from app.routes import stremio
    stremio._STREAM_BUCKET.clear()
    return TestClient(create_app())

def _create(client):
    r = client.post("/api/config", json={"debridServices": [
        {"service": "realdebrid", "apiKey": "SECRET-KEY-123"}]})
    assert r.status_code == 200
    return r.json()

def test_edit_token_required_to_read_or_change(client):
    made = _create(client)
    cid, token = made["secret"], made["edit_token"]
    assert "#edit" not in made["configure_url"]

    assert client.get(f"/api/config/{cid}").status_code == 403
    assert client.get(f"/api/config/{cid}/reveal").status_code == 403
    assert client.get(f"/api/config/{cid}/reveal",
                      headers={"X-Edit-Token": "wrong"}).status_code == 403
    assert client.post(f"/api/config/{cid}", json={}).status_code == 403

    good = {"X-Edit-Token": token}
    masked = client.get(f"/api/config/{cid}", headers=good).json()
    assert masked["debridServices"][0]["apiKey"] == "__it_keep__"
    assert "_edit" not in masked
    real = client.get(f"/api/config/{cid}/reveal", headers=good).json()
    assert real["debridServices"][0]["apiKey"] == "SECRET-KEY-123"
    assert "_edit" not in real

    masked["enableCows247"] = True
    r = client.post(f"/api/config/{cid}", json=masked, headers=good)
    assert r.status_code == 200 and "edit_token" not in r.json()
    again = client.get(f"/api/config/{cid}/reveal", headers=good).json()
    assert again["enableCows247"] is True
    assert again["debridServices"][0]["apiKey"] == "SECRET-KEY-123"

def test_legacy_config_gets_a_token_on_first_save(client):
    cid = cfgstore.new_id()
    cfgstore.save(cid, {"debridServices": [
        {"service": "realdebrid", "apiKey": "OLD"}]})
    assert client.get(f"/api/config/{cid}").status_code == 200
    assert client.get(f"/api/config/{cid}/reveal").status_code == 403
    r = client.post(f"/api/config/{cid}", json={})
    token = r.json()["edit_token"]
    assert client.post(f"/api/config/{cid}", json={}).status_code == 403
    assert client.get(f"/api/config/{cid}/reveal",
                      headers={"X-Edit-Token": token}).status_code == 200

def test_manifest_still_works_from_the_install_id(client):
    cid = _create(client)["secret"]
    assert client.get(f"/{cid}/manifest.json").status_code == 200

def test_unknown_config_is_404(client):
    assert client.get("/api/config/AAAAAAAAAAAA").status_code == 404

def test_config_creation_is_rate_limited(client):
    codes = [client.post("/api/config", json={}).status_code for _ in range(12)]
    assert codes[:10] == [200] * 10 and 429 in codes[10:]

def test_oversized_body_refused(client):
    big = {"filters": {"x": {"y": ["z" * 1000] * (MAX_BODY // 900)}}}
    assert client.post("/api/config", json=big).status_code == 413

def test_docs_are_off(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404

@pytest.mark.asyncio
async def test_guard_blocks_names_that_resolve_private(monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_private_upstreams", False)
    netguard.install()

    async def fake_getaddrinfo(host, port, **kw):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)
    async with httpx.AsyncClient() as c:
        with pytest.raises(httpx.ConnectError):
            await c.get("http://rebind.example.test:3000/")
        with pytest.raises(httpx.ConnectError):
            await c.get("http://10.1.2.3:3000/")

@pytest.mark.asyncio
async def test_guard_leaves_configured_hosts_alone(monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_private_upstreams", False)
    assert not netguard.guarded("localhost")
    assert not netguard.guarded("api.knaben.org")
    assert netguard.guarded("evil.example.test")
    with pytest.raises(netguard.BlockedAddress):
        await netguard.resolve_public("169.254.169.254", 80)
    assert await netguard.resolve_public("1.1.1.1", 443) == "1.1.1.1"
