import asyncio
import time

import httpx
import pytest

from app import source_check as sc
from app import source_status as ss
from app.config_model import UserConfig


@pytest.fixture
def net(monkeypatch):
    """Answers by host; keeps every request made."""
    seen, hosts = [], {}

    def h(req):
        seen.append(req)
        return hosts[req.url.host](req)
    monkeypatch.setattr(sc, "_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(h)))

    async def allowed(url, **k):
        return "10.0.0" not in url
    monkeypatch.setattr(sc, "url_allowed", allowed)
    monkeypatch.setattr("app.urlvalidate.url_allowed", allowed)
    real = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda s: real(0))
    monkeypatch.setattr(sc, "_direct", asyncio.Semaphore(8))
    sc._recent.clear()
    return seen, hosts


def run(**cfg):
    return asyncio.run(sc.check(UserConfig(**cfg)))


def status(ok, age=60, took=900, slow=False, detail=""):
    return {"ok": ok, "checkedAt": (time.time() - age) * 1000, "took": took,
            "slow": slow, "detail": detail}


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(ss, "_FILE", tmp_path / "s.json")
    monkeypatch.setattr(ss, "_rows", {})
    monkeypatch.setattr(ss, "_limit", asyncio.Semaphore(6))
    made = []
    answers = {}


    async def ping(name):
        made.append(name)
        return True, ""
    monkeypatch.setattr(ss, "ping", ping)
    return ss._rows, made, answers


def test_the_button_leaves_standard_sources_alone(net, store):
    """Their dots come from the status board on the page; the button
    searches nothing for them however often it is pressed."""
    rows, made, _ = store
    rows.update(tpb=status(True), x1337x=status(False))
    got = run(providers=["tpb", "x1337x", "eztv", "zilean", "dmm", "cometnet", "orion"])
    assert not made and not net[0]
    assert got == {"results": {"orion": {"state": "setup", "detail": "Add your key first"}}, "extras": []}


def test_rest_between_checks_whoever_asks(store):
    rows, made, _ = store
    # a pass rests 2 hours: one that passed a 30-minute retry is checked again
    # by the next 3-hourly round, 2.5 hours on (eztv)
    rows.update(yts=status(True, age=90 * 60), tpb=status(False, age=20 * 60),
                bt4g=status(False, age=30 * 60), nyaa=status(True, age=3 * 3600),
                eztv=status(True, age=150 * 60))

    async def go():
        tasks = ss.start(["yts", "tpb", "bt4g", "nyaa", "orion", "nope", "nyaa", "eztv"])
        assert ss.start(["bt4g"]) == [tasks[0]], "a running check is shared"
        await asyncio.gather(*tasks)
    asyncio.run(go())
    assert sorted(made) == ["bt4g", "eztv", "nyaa"]
    assert ss.json.loads(ss._FILE.read_text())["bt4g"]["ok"] is True


def test_a_check_only_asks_whether_the_site_answers(monkeypatch):
    asked = []
    codes = {"yts": 429, "eztv": 502}

    async def handle(self, request):
        asked.append(str(request.url))
        return httpx.Response(codes["eztv" if "eztv" in str(request.url) else "yts"])
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    ss._pinged.__init__(60, 8)
    # a rate limit is still an answer; a server error isn't
    assert asyncio.run(ss.ping("yts")) == (True, "")
    assert asyncio.run(ss.ping("eztv")) == (False, "HTTP 502")
    assert all(u.count("/") == 3 and u.endswith("/") for u in asked), "no searches"


def test_every_source_has_an_address():
    assert [n for n in ss.SOURCES if n not in ("dmm", "cometnet") and not ss.sites(n)] == []


def test_board_endpoints_and_member_key(store, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import create_app
    s = sc.get_settings()
    monkeypatch.setattr(s, "admin_token", "admin")
    monkeypatch.setattr(s, "member_key", "member")
    c = TestClient(create_app())
    listed = {x["id"]: x for x in c.get("/api/sources").json()["sources"]}
    assert listed["tpb"]["label"] == "The Pirate Bay" and listed["orion"]["needsKey"]
    # only the status board, with its token, starts checks
    ask = lambda **h: c.post("/api/sources/check", json={"sources": ["orion"]}, headers=h)
    assert ask().status_code == 403
    monkeypatch.setattr(s, "status_token", "board")
    assert ask().status_code == 403 and ask(**{"X-Status-Token": "nope"}).status_code == 403
    assert ask(**{"X-Status-Token": "board"}).json() == {"started": 0}

    def codes(key):
        h = {"Authorization": f"Bearer {key}"}
        return (c.post("/api/validate-key", json={}, headers=h).status_code != 401,
                c.get("/cometnet/store-sample", headers=h).status_code)
    assert codes("member") == (True, 401)
    assert codes("admin") == (True, 200)
    assert codes("wrong") == (False, 401)
    # the formatter preview is open, like the sort example
    assert c.post("/api/format-preview", json={}).status_code == 200


@pytest.mark.parametrize("page", ["configure.html", "test/configure.html"])
def test_the_pages_list_the_sources_as_the_status_board_does(page):
    # every source, in the board's groups and order, under the board's labels
    import json
    import re
    from pathlib import Path
    text = (Path(sc.__file__).parent / "webapp" / page).read_text()
    groups = text[text.index("const PROVIDER_GROUPS = ["):text.index("const PROVIDER_LABELS")]
    listed = [(g, re.findall(r'"([^"]+)"', ids))
              for g, ids in re.findall(r'\["([^"]+)", \[(.*?)\]\]', groups, re.S)]
    labels = json.loads(re.search(r"const PROVIDER_LABELS = (\{.*?\});", text).group(1))
    # every source, whatever logins this server has (statuses() leaves out
    # the ones it can't use), in the board's order
    board = sorted(({"id": n, "label": label, "group": group}
                    for n, (label, group) in ss.SOURCES.items()), key=ss._board_order)
    heads = {"Torrents": "Torrent sites"}
    want: dict[str, list[str]] = {}
    for r in board:
        want.setdefault(heads.get(r["group"], r["group"]), []).append(r["id"])
    assert listed == list(want.items())
    assert labels == {r["id"]: r["label"] for r in board}


def test_own_zilean_is_tested_instead_of_the_standard_one(net):
    seen, hosts = net
    hosts["my.zilean"] = lambda r: httpx.Response(200, json=[{"info_hash": "a" * 40}])
    got = run(providers=["zilean"], zileanUrl="https://my.zilean/")["results"]["zilean"]
    assert (got["state"], got["own"]) == ("up", True)
    assert [str(r.url) for r in seen] == ["https://my.zilean/dmm/search"]
    run(providers=["zilean"], zileanUrl="https://my.zilean/")
    assert len(seen) == 1, "a second click must not test again"
    hosts["my.zilean"] = lambda r: httpx.Response(200, text="<html>")
    sc._recent.clear()
    assert run(providers=["zilean"], zileanUrl="https://my.zilean/")[
        "results"]["zilean"]["state"] == "down"
    got = run(providers=["zilean"], zileanUrl="http://10.0.0.5:8181")["results"]["zilean"]
    assert got["state"] == "down" and "Private" in got["detail"]


@pytest.mark.parametrize("title,state,words", [
    ("Film 1080p", "up", "works"),
    ("⚠️ ERROR! \nInvalid User API Key\nThe key is invalid.", "down", "Invalid User API Key"),
    ("ERROR! \nDaily limit reached", "up", "limit")])
def test_orion(net, title, state, words):
    net[1]["5a0d1888fa64-orion.baby-beamup.club"] = lambda r: httpx.Response(
        200, json={"streams": [{"title": title}]})
    got = run(providers=["orion"], orionApiKey="K")["results"]["orion"]
    assert got["state"] == state and words in got["detail"]
    assert len(net[0]) == 1


def test_torrentclaw_needs_hashes_not_just_results(net):
    t = {"rawTitle": "x"}
    net[1]["torrentclaw.to"] = lambda r: httpx.Response(
        200, json={"results": [{"torrents": [t]}]})
    cfg = {"providers": ["torrentclaw"], "torrentclawApiKey": "K"}
    assert run(**cfg)["results"]["torrentclaw"]["state"] == "down"
    t["infoHash"] = "a" * 40
    assert run(**cfg)["results"]["torrentclaw"]["state"] == "up"


def test_missing_keys_ask_for_one_without_a_request(net):
    got = run(providers=["orion", "torrentclaw"])["results"]
    assert {v["state"] for v in got.values()} == {"setup"} and not net[0]


def test_extras(net):
    seen, hosts = net
    hosts["addon.x"] = lambda r: httpx.Response(200, json={"streams": [{"infoHash": "a"}]})
    hosts["prowlarr.x"] = lambda r: httpx.Response(
        200 if r.headers["x-api-key"] == "P" else 401, json=[{"enable": True}, {"enable": False}])
    hosts["jackett.x"] = lambda r: httpx.Response(
        200, text='<error code="100" description="Invalid API Key"/>')
    hosts["nzb.x"] = lambda r: httpx.Response(200, text="<rss><channel><item/></channel></rss>")
    cfg = {"providers": [], "addonSources": [
        {"name": "mine", "url": "https://addon.x/cfg/manifest.json"}],
        "newznabIndexers": [{"name": "geek", "url": "https://nzb.x", "apiKey": "k"}]}
    got = run(**cfg, indexerManager={"type": "prowlarr", "url": "https://prowlarr.x", "apiKey": "P"})
    assert [(v["name"], v["state"]) for v in got["extras"]] == [
        ("Prowlarr", "up"), ("mine", "up"), ("geek", "up")]
    assert "/cfg/stream/movie/tt0111161.json" in {r.url.path for r in seen}
    got = run(providers=[], indexerManager={"type": "prowlarr", "url": "https://prowlarr.x", "apiKey": "bad"})
    assert "check the key" in got["extras"][0]["detail"]
    got = run(providers=[], indexerManager={"type": "jackett", "url": "https://jackett.x", "apiKey": "bad"})
    assert got["extras"][0]["detail"] == "Invalid API Key"


def test_endpoint_is_public_and_limited(net, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.routes import api
    monkeypatch.setattr(sc.get_settings(), "admin_token", "t", raising=False)
    api._TEST_BUCKET.clear()
    c = TestClient(create_app())
    codes = [c.post("/api/indexer-test", json={"providers": []}).status_code for _ in range(11)]
    assert codes == [200] * 10 + [429]
    assert c.get("/api/server-info").status_code == 200


def test_usenet_validate(net, monkeypatch):
    from app.nntp import pool

    class W:
        def write(self, b): pass
        def close(self): pass

    async def connect(self):
        return pool._Conn(None, W()) if self.password == "right" else None
    monkeypatch.setattr(pool.NNTPPool, "_connect", connect)
    _, hosts = net
    hosts["nz.x"] = lambda req: httpx.Response(200, text=(
        "<rss><channel><item><title>x</title></item></channel></rss>"
        if req.url.params["apikey"] == "good" else '<error code="100" description="Bad key"/>'))
    got = asyncio.run(sc.usenet(UserConfig(
        nntpProviders=[{"name": "a", "host": "news.a", "port": 563, "username": "u", "password": "right"},
                       {"name": "b", "host": "news.b", "port": 563, "username": "u", "password": "wrong"}],
        newznabIndexers=[{"name": "g", "url": "https://nz.x", "apiKey": "good"},
                         {"name": "h", "url": "https://nz.x", "apiKey": "bad"}])))
    assert [(r["kind"], r["name"], r["state"]) for r in got] == [
        ("nntp", "a", "up"), ("nntp", "b", "down"), ("newznab", "g", "up"), ("newznab", "h", "down")]
    assert got[3]["detail"] == "Bad key"
