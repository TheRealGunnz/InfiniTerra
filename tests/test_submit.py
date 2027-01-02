import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import dmm
from app.main import create_app
from app.metadata.cinemeta import MetaInfo
from app.routes import submit

H = "a" * 40
BODY = {"magnet": f"magnet:?xt=urn:btih:{H}&dn=My.Film.2024.1080p.WEB-DL&xl=2000000000",
        "imdb_id": "tt1234567", "media_type": "movie", "rights": True}


@pytest.fixture
def site(monkeypatch, tmp_path):
    async def meta(*a, **k):
        return MetaInfo(imdb_id="tt1234567", type="movie", name="My Film", year=2024)
    sent = []

    async def comet(entry):
        sent.append(entry)
        return "Sent to CometNet"
    monkeypatch.setattr(submit, "get_meta", meta)
    monkeypatch.setattr(submit, "_cometnet", comet)
    monkeypatch.setattr(submit, "LOG", tmp_path / "log.jsonl")
    monkeypatch.setattr(dmm, "DB_PATH", tmp_path / "dmm.db")
    from app.settings import get_settings
    monkeypatch.setattr(get_settings(), "admin_token", "admin")
    return TestClient(create_app()), sent


def post(c, key="admin", **over):
    return c.post("/api/newsubmit", json={**BODY, **over},
                  headers={"Authorization": f"Bearer {key}"})


def test_only_the_admin_submits(site):
    c, sent = site
    assert c.get("/newsubmit").status_code == 200
    assert post(c, "wrong", publish=True).status_code == 401 and not sent


def test_a_check_publishes_nothing(site):
    c, sent = site
    r = post(c).json()
    assert r["published"] is False and r["entry"]["resolution"] == "1080p"
    assert not sent and dmm.count() == 0


def test_publishing_needs_the_confirmation_and_a_matching_name(site):
    c, sent = site
    assert post(c, publish=True, rights=False).status_code == 422
    assert post(c, publish=True, name="Other Thing 2024").status_code == 422
    assert not sent
    assert post(c, publish=True).json()["dmm"] == "Added to DMM"
    assert len(sent) == 1 and dmm.count() == 1


def test_a_bad_magnet_is_refused():
    with pytest.raises(HTTPException):
        submit.read_magnet("https://example.com/file.torrent")
