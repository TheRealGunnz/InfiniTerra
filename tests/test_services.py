"""Every debrid and usenet adapter against a mock of its API, shaped after the
provider's documentation or a working client. No real account is used."""
import asyncio
import base64
import json
from urllib.parse import parse_qs, unquote, urlparse

import httpx
import pytest

from app.settings import get_settings
from app import cfgstore, nzb_services
from app.config_model import DebridServiceEntry, UsenetServiceEntry
from app.debrid import _REGISTRY, build_service
from app.debrid.base import CachedFile, pick_file
from app.nzb_services import build_nzb_service, torbox_hash

H = "a" * 40
H2 = "b" * 40
E1, E2 = "Show.S01E01.1080p.mkv", "Show.S01E02.1080p.mkv"
NZB = "https://idx.example/api?t=get&id=77&apikey=SECRET"


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    real = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda s: real(0))

    async def allowed(url, **kw):
        return "10." not in url
    monkeypatch.setattr("app.debrid.stremthru.url_allowed", allowed)
    monkeypatch.setattr("app.nzb_services.url_allowed", allowed)


def run(handler, fn):
    async def go():
        async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)) as c:
            return await fn(c)
    return asyncio.run(go())


def form(req):
    return {k: v[0] for k, v in parse_qs(req.content.decode()).items()}


def js(data, status=200):
    return httpx.Response(status, json=data)


def resolve(name, handler, key="K", season=1, episode=2, idx=None, entry=None):
    svc = build_service(name, key, entry)
    return run(handler, lambda c: svc.resolve(c, H, idx, season, episode))


# ------------------------------------------------------------- pick_file

def test_pick_file_prefers_the_episode_over_the_index():
    files = [CachedFile(0, E1, 5), CachedFile(1, E2, 4), CachedFile(2, "x.nfo", 1)]
    assert pick_file(files, 0, 1, 2).name == E2


def test_pick_file_index_is_the_torrent_index_not_the_video_position():
    files = [CachedFile(0, "readme.txt", 1), CachedFile(1, "a.mkv", 2),
             CachedFile(2, "b.mkv", 9)]
    assert pick_file(files, 1, None, None).name == "a.mkv"
    bare = [CachedFile(None, f.name, f.size) for f in files]
    assert pick_file(bare, 1, None, None).name == "a.mkv"
    assert pick_file(bare, 0, None, None).name == "b.mkv"


def test_pick_file_reads_the_episode_from_the_file_not_the_folder():
    files = [CachedFile(None, f"Show.S01E01-E02/{n}", 1) for n in (E1, E2)]
    assert pick_file(files, None, 1, 2).name.endswith(E2)


# ---------------------------------------------------------------- debrid

def test_alldebrid():
    seen = []

    def h(req):
        seen.append(req.url.path)
        assert req.headers["authorization"] == "Bearer K"
        assert "K" not in (req.url.params.get("apikey") or "")
        p = req.url.path
        data = {
            "/v4/user": {"user": {"username": "u"}},
            "/v4/magnet/upload": {"magnets": [{"id": 9, "ready": True}]},
            "/v4.1/magnet/status": {"magnets": {"id": 9, "statusCode": 4}},
            "/v4/magnet/files": {"magnets": [{"id": "9", "files": [
                {"n": "Show", "e": [{"n": E1, "s": 1, "l": "l1"},
                                    {"n": E2, "s": 1, "l": "l2"}]}]}]},
            "/v4/link/unlock": {"delayed": 4},
            "/v4/link/delayed": {"status": 2, "link": "https://cdn/ad"},
        }[p]
        if p == "/v4/link/unlock":
            assert form(req)["link"] == "l2"
        return js({"status": "success", "data": data})
    assert resolve("alldebrid", h) == "https://cdn/ad"
    svc = build_service("alldebrid", "K")
    assert run(h, svc.validate_key)
    seen.clear()
    assert run(h, lambda c: svc.check_cached(c, [H])) == {}
    assert seen == [], "a search must not upload magnets to the account"


def test_alldebrid_not_ready():
    def h(req):
        return js({"status": "success", "data": {"magnets": [
            {"id": 9, "statusCode": 1}]}})
    assert resolve("alldebrid", h) is None


def test_debridlink():
    polls = []

    def h(req):
        if req.url.path.endswith("/account/infos"):
            return js({"success": True, "value": {"username": "u"}})
        if req.url.path.endswith("/seedbox/add"):
            return js({"success": True, "value": {"id": "t", "downloadPercent": 0}})
        polls.append(req.url.params["ids"])
        return js({"success": True, "value": [{
            "id": "t", "downloadPercent": 100, "files": [
                {"name": E1, "size": 1, "downloadUrl": "https://cdn/1"},
                {"name": E2, "size": 1, "downloadUrl": "https://cdn/2"}]}]})
    assert resolve("debridlink", h) == "https://cdn/2"
    assert polls == ["t"]
    assert run(h, build_service("debridlink", "K").validate_key)
    assert not run(lambda r: js({"success": False, "error": "badToken"}, 401),
                   build_service("debridlink", "K").validate_key)


def test_debrider():
    def h(req):
        p = req.url.path
        if p.endswith("/link/dlookup"):
            n = len(json.loads(req.content)["data"])
            return js({"result": [{"cached": True, "hash": H, "files": [
                {"name": f"Show/{E1}", "size": 1},
                {"name": f"Show/{E2}", "size": 1}]}, {"cached": False}][:n]})
        if p.endswith("/tasks"):
            assert json.loads(req.content)["type"] == "magnet"
            return js({"data": {"id": "7", "status": "parsing", "files": []}})
        assert p.endswith("/tasks/7")
        return js({"id": "7", "status": "completed", "files": [
            {"name": f"Show/{E1}", "size": 1, "download_link": "https://cdn/1"},
            {"name": f"Show/{E2}", "size": 1, "download_link": "https://cdn/2"}]})
    assert resolve("debrider", h) == "https://cdn/2"
    got = run(h, lambda c: build_service("debrider", "K").check_cached(c, [H, H2]))
    assert [f.name for f in got[H]] == [E1, E2] and H2 not in got


def test_easydebrid():
    def h(req):
        assert req.headers["accept"] == "application/json"
        if req.url.path.endswith("lookupdetails"):
            return js({"result": [
                {"cached": False},
                {"cached": True, "files": [{"size": 5, "name": E2, "folder": "S"}]}]})
        if req.url.path.endswith("/user/details"):
            return js({"id": "u", "paid_until": 1})
        return js({"files": [
            {"filename": E1, "directory": ["S"], "size": 1, "url": "https://cdn/1"},
            {"filename": E2, "directory": ["S"], "size": 1, "url": "https://cdn/2"}]})
    svc = build_service("easydebrid", "K")
    assert list(run(h, lambda c: svc.check_cached(c, [H, H2]))) == [H2]
    assert resolve("easydebrid", h) == "https://cdn/2"
    assert run(h, svc.validate_key)


def test_offcloud():
    def h(req):
        p = req.url.path
        if p.endswith("/cache/info"):
            assert len(json.loads(req.content)["urls"]) == 2
            return js([{"cached": False}, {"cached": True, "files": [
                {"folder": ["S"], "filename": E1}]}])
        if p.endswith("/api/cloud"):
            return js({"requestId": "r", "status": "created"})
        if p.endswith("/cloud/status"):
            return js({"status": {"status": "downloaded"}})
        if p.endswith("/account/info"):
            return js({"user_id": "u"})
        assert req.url.params["format"] == "detailed"
        return js({"files": [
            {"name": E1, "path": f"S/{E1}", "size": 1, "url": "https://cdn/1"},
            {"name": E2, "path": f"S/{E2}", "size": 1, "url": "https://cdn/2"}]})
    svc = build_service("offcloud", "K")
    assert list(run(h, lambda c: svc.check_cached(c, [H, H2]))) == [H2]
    assert resolve("offcloud", h) == "https://cdn/2"
    assert run(h, svc.validate_key)


def test_premiumize_reads_names_from_path():
    def h(req):
        return js({"status": "success", "content": [
            {"path": f"S/{E1}", "size": 9, "link": "https://cdn/1"},
            {"path": f"S/{E2}", "size": 1, "link": "https://cdn/2"}]})
    assert resolve("premiumize", h) == "https://cdn/2"


def test_realdebrid_waits_then_selects_files():
    states = iter(["magnet_conversion", "waiting_files_selection", "downloaded"])
    calls = []

    def h(req):
        p = req.url.path
        calls.append(p.rsplit("/1.0", 1)[1])
        if p.endswith("/torrents"):
            return js([{"hash": H, "id": "old", "status": "magnet_error"}])
        if p.endswith("/addMagnet"):
            return js({"id": "t"}, 201)
        if "/selectFiles/" in p:
            return httpx.Response(204)
        if p.endswith("/unrestrict/link"):
            return js({"download": "https://cdn/" + form(req)["link"]})
        return js({"status": next(states), "links": ["L1", "L2"], "files": [
            {"id": 1, "path": f"/{E1}", "bytes": 1, "selected": 1},
            {"id": 2, "path": f"/{E2}", "bytes": 1, "selected": 1}]})
    assert resolve("realdebrid", h) == "https://cdn/L2"
    assert calls.count("/torrents/selectFiles/t") == 1


def test_putio_seeding_counts_as_done():
    def h(req):
        p = req.url.path
        if p.endswith("/transfers/add"):
            return js({"error_type": "Alreadyadded"}, 400)
        if p.endswith("/transfers/list"):
            return js({"transfers": [{"id": 3, "source": f"magnet:?xt=urn:btih:{H}",
                                      "status": "SEEDING", "file_id": 10}]})
        if p.endswith("/files/10"):
            return js({"file": {"id": 10, "file_type": "FOLDER"}})
        if p.endswith("/files/list"):
            return js({"files": [{"id": 11, "name": E1, "file_type": "VIDEO"},
                                 {"id": 12, "name": E2, "file_type": "VIDEO"}]})
        return js({"url": "https://cdn/" + p.split("/")[-2]})
    assert resolve("putio", h) == "https://cdn/12"


def deepbrid(add, lists, links=("https://d/1", "https://d/2")):
    lists = iter(lists)

    def h(req):
        if req.method == "HEAD":
            name = {"https://d/1": E1, "https://d/2": E2}[str(req.url)]
            return httpx.Response(200, headers={
                "content-disposition": f'attachment; filename="{name}"'})
        if req.url.path.endswith("/torrents/add"):
            return js(add)
        if "id" in req.url.params:
            return js({"id": req.url.params["id"], "status": "downloaded",
                       "links": list(links)})
        got = next(lists)
        return js({"error": 1, "message": "No data"} if not got else
                  {str(i): {"id": t} for i, t in enumerate(got, 1)}) \
            if got is not None else httpx.Response(500)
    return h


def test_deepbrid():
    assert resolve("deepbrid", deepbrid({"id": "5"}, [["1"]])) == "https://d/2"
    # no id in the answer: only a torrent this call added may be used
    assert resolve("deepbrid", deepbrid({}, [["1"], ["1", "2"]])) == "https://d/2"
    assert resolve("deepbrid", deepbrid({}, [["1"], ["1"]])) is None
    assert resolve("deepbrid", deepbrid({}, [None, ["1"]])) is None


def test_seedr_hands_out_only_the_cdn_redirect():
    adds = []

    def make(redirect):
        def h(req):
            assert base64.b64decode(req.headers["authorization"][6:]) == b"me@x.y:p:w"
            p = req.url.path
            if p.endswith("/transfer/magnet"):
                adds.append(1)
                return js({"result": True, "user_torrent_id": 4, "title": "Show"})
            if p.endswith("/transfer/4"):
                return js({"name": "Show", "progress": 101})
            if p.endswith("/rest/folder"):
                return js({"folders": [{"id": 8, "name": "Show"}], "files": []})
            if p.endswith("/folder/8"):
                return js({"folders": [], "files": [{"id": 1, "name": E1, "size": 1},
                                                    {"id": 2, "name": E2, "size": 1}]})
            assert p.endswith("/file/2")
            return httpx.Response(302, headers={"location": "https://cdn/2"}) \
                if redirect else httpx.Response(200, content=b"video")
        return h
    assert resolve("seedr", make(True), key="me@x.y:p:w") == "https://cdn/2"
    assert resolve("seedr", make(False), key="me@x.y:p:w") is None
    assert len(adds) == 1, "a replay must not add the torrent again"


def stremthru(store, seen):
    def h(req):
        seen.append(str(req.url))
        if store == "torrin":
            assert req.url.host == "api.torrin.app"
            assert req.headers["authorization"] == "Bearer K"
        else:
            assert req.headers["x-stremthru-store-name"] == store
        p = req.url.path
        files = [{"index": 0, "name": E1, "size": 1, "link": "a"},
                 {"index": 1, "name": E2, "size": 1, "link": "b"}]
        if p.endswith("/magnets/check"):
            assert "btih:" not in req.url.params["magnet"]
            return js({"data": {"items": [
                {"hash": H, "status": "cached", "files": files},
                {"hash": H2, "status": "unknown", "files": []}]}})
        if p.endswith("/magnets") and req.method == "GET":
            return js({"data": {"items": [], "total_items": 0}})
        if p.endswith("/magnets"):
            return js({"data": {"id": "m/1", "status": "queued", "files": []}}, 201)
        if "/magnets/" in p:
            assert req.url.raw_path.endswith(b"/magnets/m%2F1")
            return js({"data": {"id": "m/1", "status": "downloaded", "files": files}})
        if p.endswith("/link/generate"):
            return js({"data": {"link": "https://cdn/" + json.loads(req.content)["link"]}})
        return js({"data": {"id": "u"}})
    return h


@pytest.mark.parametrize("name,store", [
    ("stremthru", "realdebrid"), ("pikpak", "pikpak"), ("torrin", "torrin")])
def test_stremthru_family(name, store):
    seen = []
    h = stremthru(store, seen)
    entry = DebridServiceEntry(service=name, apiKey="K", storeName=store,
                               url="https://st.example" if name != "torrin" else None)
    assert resolve(name, h, entry=entry) == "https://cdn/b"
    svc = build_service(name, "K", entry)
    assert list(run(h, lambda c: svc.check_cached(c, [H, H2]))) == [H]
    assert run(h, svc.validate_key)


def test_stremthru_private_user_url_refused_default_allowed():
    def no(req):
        raise AssertionError("must not connect")
    e = DebridServiceEntry(service="stremthru", apiKey="K", url="http://10.0.0.1")
    with pytest.raises(ValueError):
        resolve("stremthru", no, entry=e)
    assert build_service("stremthru", "K",
                         DebridServiceEntry(service="stremthru", apiKey="K"))


@pytest.mark.parametrize("name", sorted(_REGISTRY))
def test_every_adapter_survives_garbage(name):
    for body in (b"", b"<html>", b"[]", b"null", b"{}", b'{"data":[]}',
                 b'{"success":true,"value":null}'):
        svc = build_service(name, "a:b")

        def h(req, body=body):
            return httpx.Response(200, content=body)
        assert not run(h, lambda c: svc.resolve(c, H, None, 1, 2))
        assert not run(h, lambda c: svc.check_cached(c, [H]))


# ---------------------------------------------------------------- usenet

def usvc(**kw):
    return build_nzb_service(UsenetServiceEntry(**kw))


def play(svc, h, title="Show.S01.1080p"):
    return run(h, lambda c: svc.resolve(c, NZB, title, 1, 2))


def test_torbox_hash_ignores_the_indexer_key():
    assert torbox_hash(NZB) == torbox_hash(NZB.replace("SECRET", "OTHER"))
    assert torbox_hash(NZB) != torbox_hash(NZB.replace("77", "78"))
    assert torbox_hash("https://x/a.nzb?r=1") != torbox_hash("https://x/a.nzb?r=2")


def test_torbox_usenet():
    lists = iter([[], {"id": 6, "download_state": "downloading"},
                  {"id": 6, "download_state": "cached", "download_finished": True,
                   "download_present": True, "files": [
                       {"id": 0, "short_name": E1, "size": 1},
                       {"id": 1, "short_name": E2, "size": 1}]}])

    def h(req):
        p = req.url.path
        if p.endswith("/checkcached"):
            return js({"success": True, "data": [{"hash": torbox_hash(NZB)}]})
        if p.endswith("/createusenetdownload"):
            assert form(req)["link"] == NZB
            return js({"success": True, "data": {"usenetdownload_id": 6}})
        if p.endswith("/requestdl"):
            return js({"success": True, "data": "https://cdn/" + req.url.params["file_id"]})
        return js({"success": True, "data": next(lists)})
    svc = usvc(service="torbox", apiKey="K")
    assert run(h, lambda c: svc.cached(c, [NZB, "https://x/y"])) == {NZB}
    assert play(svc, h) == "https://cdn/1"


def dav(rows):
    xml = "".join(
        f"<D:response><D:href>{href}</D:href><D:propstat><D:prop>"
        + ("<D:resourcetype><D:collection/></D:resourcetype>" if size is None else
           f"<D:resourcetype/><D:getcontentlength>{size}</D:getcontentlength>")
        + "</D:prop></D:propstat></D:response>" for href, size in rows)
    return httpx.Response(207, text=f'<?xml version="1.0"?><D:multistatus xmlns:D="DAV:">{xml}</D:multistatus>')


def sab(prefix, dav_prefix, root, added):
    def h(req):
        p = req.url.path
        if req.method == "PROPFIND":
            assert req.headers["authorization"].startswith("Basic ")
            path = unquote(p)
            assert path.startswith(dav_prefix + root)
            job = f"{dav_prefix}{root}/TV/Job%20%231"
            if path.rstrip("/").endswith("/Job #1"):
                return dav([(job + "/", None), (job + "/in/", None)])
            if path.rstrip("/").endswith("/Job #1/in"):
                return dav([(job + "/in/", None), (f"{job}/in/{E1}", 5),
                            (f"{job}/in/{E2}", 5)])
            return dav([]) if path.rstrip("/") == dav_prefix + root \
                else httpx.Response(404)
        if p == "/api/nzb/streams":
            return httpx.Response(404)
        assert p == prefix and req.url.params["apikey"] == "K"
        mode = req.url.params["mode"]
        if mode == "queue":
            return js({"queue": {"slots": []}})
        if mode == "addurl":
            added.append(req.url.params["name"])
            return js({"status": True, "nzo_ids": ["n1"]})
        return js({"history": {"slots": [{
            "nzo_id": "n1", "status": "Completed", "category": "TV",
            "name": "Job #1", "storage": "/mnt/x/TV/Job #1"}]}})
    return h


@pytest.mark.parametrize("name,prefix,dav_prefix,root", [
    ("nzbdav", "/api", "", "/content"),
    ("altmount", "/sabnzbd/api", "/webdav", "/complete")])
def test_sab_webdav_services(name, prefix, dav_prefix, root):
    added = []
    h = sab(prefix, dav_prefix, root, added)
    svc = usvc(service=name, url="http://nas.example:3000/", apiKey="K",
               username="u", password="p@/:", publicUrl="https://play.example")
    assert run(h, svc.validate) == (True, None)
    url = play(svc, h)
    assert url == (f"https://u:p%40%2F%3A@play.example{dav_prefix}{root}"
                   f"/TV/Job%20%231/in/{E2}")
    assert added == [NZB]


def test_altmount_native():
    def h(req):
        assert req.headers["x-api-key"] == "K"
        assert form(req)["episode"] == "2"
        return js({"streams": [{"name": E2, "title": "t",
                                "url": "http://am:8080/api/files/stream?x=1"}]})
    svc = usvc(service="altmount", url="http://am:8080", apiKey="K",
               publicUrl="https://am.example")
    assert play(svc, h) == "https://am.example/api/files/stream?x=1"


def test_stremthru_newz():
    def h(req):
        assert req.headers["x-stremthru-store-name"] == "stremthru"
        p = req.url.path
        if p.endswith("/newz"):
            return js({"data": {"id": "z", "status": "queued"}})
        if p.endswith("/newz/z"):
            return js({"data": {"id": "z", "status": "downloaded", "files": [
                {"index": 0, "name": E1, "size": 1, "link": "a"},
                {"index": 1, "name": E2, "size": 1, "link": "b"}]}})
        return js({"data": {"link": "https://st/" + json.loads(req.content)["link"]}})
    svc = usvc(service="stremthru_newz", url="https://st.example", apiKey="u:p")
    assert play(svc, h) == "https://st/b"


@pytest.mark.parametrize("name", ["nzbdav", "altmount", "stremthru_newz"])
def test_private_usenet_urls_never_contacted(name):
    def no(req):
        raise AssertionError("must not connect")
    svc = usvc(service=name, url="http://10.0.0.5:3000", apiKey="K")
    ok, reason = run(no, svc.validate)
    assert not ok and "ALLOW_PRIVATE" in reason
    with pytest.raises(ValueError):
        play(svc, no)


def test_usenet_entries_need_their_fields():
    for bad in ({"service": "torbox"}, {"service": "nzbdav", "apiKey": "K"},
                {"service": "nzbdav", "apiKey": "K", "url": "ftp://x"},
                {"service": "nzbdav", "apiKey": "K", "url": "http://u:p@x"}):
        with pytest.raises(ValueError):
            usvc(**bad)
    assert usvc(service="easynews") is None


# ------------------------------------------------- stored configurations

def test_masked_keys_follow_their_service():
    stored = {"debridServices": [{"service": "torbox", "apiKey": "TB"},
                                 {"service": "realdebrid", "apiKey": "RD"}],
              "usenetServices": [{"service": "easynews", "username": "U", "password": "P"},
                                 {"service": "torbox", "apiKey": "TBU"}],
              "nntpProviders": [{"name": "a", "host": "h", "username": "n", "password": "q"}]}
    m = cfgstore.masked(stored)
    assert "TBU" not in json.dumps(m)
    m["debridServices"].reverse()
    del m["usenetServices"][0]
    m["nntpProviders"][0]["host"] = "h2"
    out = cfgstore.unmask(m, stored)
    assert [d["apiKey"] for d in out["debridServices"]] == ["RD", "TB"]
    assert out["usenetServices"][0]["apiKey"] == "TBU"
    assert out["nntpProviders"][0]["password"] == "q"
    m = cfgstore.masked(stored)
    m["debridServices"][0]["service"] = "premiumize"
    assert cfgstore.unmask(m, stored)["debridServices"][0]["apiKey"] == ""


# ------------------------------------------------- search to playback

def test_newznab_result_plays_through_a_usenet_service(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import pipeline
    from app.main import create_app
    from app.metadata import MetaInfo
    from app.usenet import UsenetItem
    monkeypatch.setattr(cfgstore, "_DIR", tmp_path)

    async def meta(*a, **k):
        return MetaInfo("tt0000001", "Some Film", 2020, "movie")
    monkeypatch.setattr(pipeline, "get_meta", meta)

    async def search(self, *a, **k):
        return [UsenetItem("Some.Film.2020.1080p.WEB-DL.x264-GRP", 10**9, NZB, "idx")]
    monkeypatch.setattr(pipeline.NewznabScraper, "search", search)

    async def none(self, client, urls):
        return set()
    monkeypatch.setattr(nzb_services.TorboxUsenet, "cached", none)
    asked = []

    async def res(self, client, url, title, s, e):
        asked.append((url, title))
        return "https://cdn/film"
    monkeypatch.setattr(nzb_services.NzbDav, "resolve", res)
    monkeypatch.setattr(get_settings(), "member_key", "it-test")
    c = TestClient(create_app(), headers={"Authorization": "Bearer it-test"})
    cfg = {"providers": [], "newznabIndexers": [
               {"name": "idx", "url": "https://idx.example", "apiKey": "SECRET"}],
           "usenetServices": [
               {"service": "torbox", "apiKey": "K"},
               {"service": "nzbdav", "url": "https://nd.example", "apiKey": "K"}]}

    def streams(**extra):
        pipeline.stream_cache._data.clear()
        cid = c.post("/api/config", json={**cfg, **extra}).json()["secret"]
        r = c.get(f"/{cid}/stream/movie/tt0000001.json")
        return r.json()["streams"]
    got = streams()
    assert len(got) == 1, "uncached TorBox results are hidden by default"
    assert "⚡ND" in got[0]["name"] and "SECRET" not in json.dumps(got)
    path = urlparse(got[0]["url"]).path
    r = c.get(path, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (302, "https://cdn/film")
    c.get(path, follow_redirects=False)
    assert asked == [(NZB, "Some.Film.2020.1080p.WEB-DL.x264-GRP")]
    tok = path.rsplit("/", 1)[1]
    raw = json.loads(base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4)))
    raw["t"] = "other"
    forged = base64.urlsafe_b64encode(json.dumps(raw).encode()).decode().rstrip("=")
    assert c.get(path.replace(tok, forged), follow_redirects=False).status_code == 403
    assert sorted(s["name"].split("[")[1][:3] for s in
                  streams(disableUncached=False)) == ["⏳TB", "⚡ND"]
