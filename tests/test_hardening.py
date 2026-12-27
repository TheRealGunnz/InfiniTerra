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
    monkeypatch.setattr(get_settings(), "member_key", "it-test")
    return TestClient(create_app(), headers={"Authorization": "Bearer it-test"})


def _create(client):
    r = client.post("/api/config", json={"debridServices": [
        {"service": "realdebrid", "apiKey": "SECRET-KEY-123"}]})
    assert r.status_code == 200
    return r.json()


def test_edit_token_needed_only_to_see_keys(client):
    made = _create(client)
    cid, token = made["secret"], made["edit_token"]
    assert "#edit" not in made["configure_url"]

    # the install id (Stremio's Configure button) loads it with keys hidden...
    plain = client.get(f"/api/config/{cid}").json()
    assert plain["debridServices"][0]["apiKey"] == "__it_keep__"
    assert plain["_canReveal"] is False and "_edit" not in plain
    # ...but only the edit link shows the keys
    assert client.get(f"/api/config/{cid}/reveal").status_code == 403
    assert client.get(f"/api/config/{cid}/reveal",
                      headers={"X-Edit-Token": "wrong"}).status_code == 403

    good = {"X-Edit-Token": token}
    masked = client.get(f"/api/config/{cid}", headers=good).json()
    assert masked["debridServices"][0]["apiKey"] == "__it_keep__"
    assert masked.pop("_canReveal") is True and "_edit" not in masked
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
    again = client.post(f"/api/config/{cid}", json={})
    assert again.status_code == 200 and "edit_token" not in again.json()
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


def test_new_config_needs_the_access_key(client):
    bare = TestClient(client.app)
    assert bare.post("/api/config", json={}).status_code in (401, 403)
    assert bare.post("/api/config", json={},
                     headers={"Authorization": "Bearer wrong"}).status_code in (401, 403)
    assert client.get("/api/key-check").status_code == 200
    assert bare.get("/api/key-check").status_code in (401, 403)
    # editing an existing config needs only its edit link, not the key
    made = _create(client)
    assert bare.post(f"/api/config/{made['secret']}", json={},
                     headers={"X-Edit-Token": made["edit_token"]}).status_code == 200


def test_bare_install_requires_configuration(client):
    m = client.get("/manifest.json").json()
    assert m["behaviorHints"]["configurationRequired"] is True
    s = client.get("/stream/movie/tt0111161.json").json()["streams"]
    assert len(s) == 1 and s[0]["externalUrl"].endswith("/configure")
    made = _create(client)
    m = client.get(f"/{made['secret']}/manifest.json").json()
    assert m["behaviorHints"]["configurationRequired"] is False


def test_install_link_edits_keep_every_hidden_key(client):
    r = client.post("/api/config", json={
        "debridServices": [{"service": "torbox", "apiKey": "TB-KEY"}],
        "torrentclawApiKey": "tc_SECRET", "orionApiKey": "ORION",
        "indexerManager": {"type": "prowlarr", "url": "http://p", "apiKey": "PROW"},
        "addonSources": [{"name": "tio", "url": "https://t.io/realdebrid=RDKEY"},
                         {"name": "mf", "url": "https://mf.example/ENC"}]})
    made = r.json()
    cid, good = made["secret"], {"X-Edit-Token": made["edit_token"]}
    shown = TestClient(client.app).get(f"/api/config/{cid}").json()
    text = str(shown)
    for secret in ("TB-KEY", "tc_SECRET", "ORION", "PROW", "RDKEY", "ENC"):
        assert secret not in text
    # from Stremio: rows swapped, a setting changed, every key left hidden
    shown.pop("_canReveal")
    shown["addonSources"].reverse()
    shown["enableCows247"] = True
    assert TestClient(client.app).post(f"/api/config/{cid}", json=shown).status_code == 200
    real = client.get(f"/api/config/{cid}/reveal", headers=good).json()
    assert real["enableCows247"] is True
    assert real["debridServices"][0]["apiKey"] == "TB-KEY"
    assert (real["torrentclawApiKey"], real["orionApiKey"]) == ("tc_SECRET", "ORION")
    assert real["indexerManager"]["apiKey"] == "PROW"
    assert {a["name"]: a["url"] for a in real["addonSources"]} == {
        "tio": "https://t.io/realdebrid=RDKEY", "mf": "https://mf.example/ENC"}


def test_key_check_uses_the_hidden_saved_key(client, monkeypatch):
    from app.routes import api
    made = _create(client)
    seen = []

    class Svc:
        async def validate_key(self, c):
            return True
    monkeypatch.setattr(api, "build_service", lambda name, key, body: seen.append(key) or Svc())
    bare = TestClient(client.app)
    # no access key needed from a saved config's editor
    r = bare.post("/api/validate-key", json={"service": "realdebrid", "apiKey": "__it_keep__"},
                  headers={"X-Config-Id": made["secret"]})
    assert r.json() == {"valid": True} and seen == ["SECRET-KEY-123"]
    assert bare.post("/api/validate-key", json={"service": "realdebrid", "apiKey": "x"}
                     ).status_code in (401, 403)


def test_stremio_addons_signature_in_every_manifest(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "stremio_addons_signature", None)
    assert "stremioAddonsConfig" not in client.get("/manifest.json").json()
    monkeypatch.setattr(s, "stremio_addons_issuer", "https://stremio-addons.net")
    monkeypatch.setattr(s, "stremio_addons_signature", "sig")
    want = {"issuer": "https://stremio-addons.net", "signature": "sig"}
    assert client.get("/manifest.json").json()["stremioAddonsConfig"] == want
    made = _create(client)
    assert client.get(f"/{made['secret']}/manifest.json").json()["stremioAddonsConfig"] == want
