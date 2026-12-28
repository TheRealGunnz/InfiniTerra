"""Sources that sign in with the server's own throwaway account (2026-12-28):
Pepetorrent (API key), Rutracker (login behind Cloudflare) and
ExtremlymTorrents (login, .torrent files). Parsed from trimmed real pages."""

import asyncio
import hashlib
import json

import httpx
import pytest

from app.scrapers import regional, russian
from app.scrapers.french import PepetorrentScraper
from app.scrapers.regional import ExtremlymScraper
from app.scrapers.russian import RutrackerScraper

H1 = "a" * 40


async def _plain(client, url, **kw):
    kw.pop("max_bytes", None)
    return await client.get(url, **kw)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    for mod in (regional, russian):
        monkeypatch.setattr(mod, "bounded_get", _plain)
    monkeypatch.setattr(regional, "_paused", {})
    monkeypatch.setattr(regional, "_strikes", {})
    for cls in (RutrackerScraper, ExtremlymScraper):
        monkeypatch.setattr(cls, "gate", regional.Gate(100, 0.01))
        monkeypatch.setattr(cls, "_hashes", {})
        monkeypatch.setattr(cls, "_failed_at", 0.0)
        monkeypatch.setattr(cls, "_lock", None)
    monkeypatch.setattr(RutrackerScraper, "_session", None)
    monkeypatch.setattr(ExtremlymScraper, "_cookie", None)


def go(scraper, handler, query, media_type="movie"):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await scraper.search(c, query, media_type)
    return asyncio.run(run())


def test_pepetorrent_asks_with_the_key_and_drops_lost():
    asked = []

    def handler(req):
        asked.append(req)
        return httpx.Response(200, json={"torrents": [
            {"info_hash": H1, "name": "Film.2020.MULTi.1080p", "size": 2000, "seeders": 9,
             "state": "shared", "added_at": 1700000000},
            {"info_hash": "b" * 40, "name": "Film.2020.VFF", "size": 1, "seeders": 0, "state": "lost"},
            {"info_hash": "bad", "name": "x", "state": "shared"}]})
    got = go(PepetorrentScraper("https://pp", "pt_k"), handler, "Show S02E03", "series")
    assert [(t.info_hash, t.title, t.size, t.seeders) for t in got] == [
        (H1, "Film.2020.MULTi.1080p", 2000, 9)]
    assert asked[0].headers["authorization"] == "Bearer pt_k"
    assert asked[0].url.params["q"] == "Show S02"       # the API can't take episode codes
    assert go(PepetorrentScraper("https://pp", None), handler, "Film", "movie") == []


RT_ROW = ('<tr id="trs-tr-{t}" class="tCenter hl-tr"><td><a class="gen f ts-text" '
          'href="tracker.php?f=1">{cat}</a></td><td><a data-topic_id="{t}" class="med tLink" '
          'href="viewtopic.php?t={t}">{name}</a></td>'
          '<td class="row4 small nowrap tor-size" data-ts_text="{size}"></td>'
          '<td class="row4 nowrap" data-ts_text="{s}"> <b class="seedmed">{s}</b> </td></tr>')


def test_rutracker_logs_in_through_the_solver_and_reads_topics():
    calls = []

    def handler(req):
        url = str(req.url)
        calls.append((req.method, url.split("?")[0]))
        if url.startswith("http://solver"):
            return httpx.Response(200, json={"solution": {
                "userAgent": "UA", "cookies": [{"name": "cf_clearance", "value": "cf"}]}})
        if "login.php" in url:
            assert req.headers["user-agent"] == "UA" and "cf_clearance=cf" in req.headers["cookie"]
            return httpx.Response(302, headers={"set-cookie": "bb_session=s1; path=/"})
        assert "bb_session=s1" in req.headers.get("cookie", "")
        if "tracker.php" in url:
            body = "logout" + "".join(RT_ROW.format(**r) for r in [
                dict(t=1, cat="Фильмы 2011-2015", name="Неприкасаемые / Intouchables [2011, BDRip 1080p]",
                     size=3000, s=50),
                dict(t=2, cat="Саундтреки к зарубежным фильмам (lossy)", name="OST", size=1, s=99),
                dict(t=3, cat="Видео для смартфонов и КПК", name="Intouchables [VIDEO]", size=1, s=99)])
            return httpx.Response(200, content=body.encode("cp1251"))
        if "viewtopic.php" in url:
            return httpx.Response(200, content=f'logout <a href="magnet:?xt=urn:btih:{H1}&tr=x">'.encode())
        return httpx.Response(404)
    got = go(RutrackerScraper("https://rt", "u", "p", "http://solver/v1"), handler, "Intouchables")
    assert [(t.info_hash, t.title, t.size, t.seeders) for t in got] == [
        (H1, "Intouchables [2011, BDRip 1080p]", 3000, 50)]
    assert ("POST", "http://solver/v1") in calls and ("POST", "https://rt/forum/login.php") in calls


def test_rutracker_without_a_login_does_nothing():
    def handler(req):
        raise AssertionError("asked")
    assert go(RutrackerScraper("https://rt", None, None, "http://solver/v1"), handler, "Film") == []


def _torrent(name: bytes) -> bytes:
    return b"d8:announce3:x:y4:infod6:lengthi1e4:name" + str(len(name)).encode() + b":" + name + b"ee"


EX_ROW = ('<tr><td><a href="torrents.php?cat={cat}"><div class=extremlymtv><img border="0"src="x.png" '
          'alt="{alt}" /></div></a></td><td class=ttable_col2 nowrap><a href="file.php?id={id}&amp;hit=1/x" '
          "onmouseover=\" return overlib('<img src=/a.jpg width=220 border=0>', CENTER);\"><b>{name}</b></a>"
          '<td class=ttable_col2 align=center>XTR</td><td class=ttable_col1 align=center><i>English<i></td> '
          '<td class=ttable_col2 align=center>{size}</td> <td class=ttable_col1 align=center><b><font '
          'color=green><b>{s}</b></font></td></tr>')


def test_extremlym_logs_in_reads_torrents_and_remembers_missing_files():
    full = b"Film.2020.1080p.BluRay.x264-GROUPNAME.WITH.A.VERY.LONG.NAME"
    downloads = []

    def handler(req):
        url = str(req.url)
        if "account-loginy.php" in url:
            return httpx.Response(302, headers=[("set-cookie", "uid=1; path=/"),
                                                ("set-cookie", "pass=p; path=/")])
        assert "uid=1" in req.headers.get("cookie", "")
        if "torrents-search.php" in url:
            return httpx.Response(200, text="".join(EX_ROW.format(**r) for r in [
                dict(cat=35, alt="BRRip | BDRip", id=10, name="Film.2020.1080p.BluRay.x264-GROUPNA...",
                     size="2.5 GB", s=40),
                dict(cat=35, alt="BRRip | BDRip", id=11, name="Film.2020.720p", size="1 GB", s=30),
                dict(cat=11, alt="Porn HD -[+18] -xXx-", id=12, name="Film xxx", size="1 GB", s=99)]))
        if "download.php" in url:
            downloads.append(url)
            if "id=10" in url:
                return httpx.Response(200, content=_torrent(full))
            return httpx.Response(200, text="<meta charset> File not found! Please use Magnet")
        return httpx.Response(404)
    sc = ExtremlymScraper("https://ex", "u", "p")
    got = go(sc, handler, "Film 2020")
    info = b"d6:lengthi1e4:name" + str(len(full)).encode() + b":" + full + b"e"
    assert [(t.info_hash, t.title, t.size, t.seeders) for t in got] == [
        (hashlib.sha1(info).hexdigest(), full.decode(), 2_500_000_000, 40)]
    assert len(downloads) == 2
    go(sc, handler, "Film 2020")            # both kept: no download again
    assert len(downloads) == 2


def test_mediafusion_configures_once_and_falls_back(monkeypatch):
    from app.scrapers import addon
    from app.scrapers.addon import MediaFusionScraper
    monkeypatch.setattr(MediaFusionScraper, "_made", {})
    monkeypatch.setattr(MediaFusionScraper, "_tried", {})
    monkeypatch.setattr(MediaFusionScraper, "_lock", None)

    async def allowed(url, **kw):
        return True

    async def get(client, url, **kw):
        return await client.get(url)
    import app.urlvalidate as uv
    monkeypatch.setattr(uv, "url_allowed", allowed)
    monkeypatch.setattr(uv, "revalidated_get", get)
    posts, asked, works = [], [], {"encrypt": True}

    def handler(req):
        url = str(req.url)
        if url.endswith("/encrypt-user-data"):
            posts.append(req.content)
            if not works["encrypt"]:
                return httpx.Response(500)
            return httpx.Response(200, json={"encrypted_str": "SECRET", "status": "success"})
        asked.append(url)
        return httpx.Response(200, json={"streams": []})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            for _ in range(2):   # a new scraper each request, as the pipeline makes them
                await MediaFusionScraper("mediafusion", "https://mf").fetch_streams(
                    c, "movie", "tt1", None, None)
    asyncio.run(run())
    assert len(posts) == 1 and json.loads(posts[0]) == MediaFusionScraper.CONFIG
    assert asked == ["https://mf/SECRET/stream/movie/tt1.json"] * 2

    monkeypatch.setattr(MediaFusionScraper, "_made", {})
    monkeypatch.setattr(MediaFusionScraper, "_tried", {})
    works["encrypt"], asked[:] = False, []
    asyncio.run(run())
    assert asked == ["https://mf/stream/movie/tt1.json"] * 2    # plain address, tried once
    assert len(posts) == 2


def test_torrentio_is_one_source_with_its_mirrors_behind_it():
    from app import source_status
    from app.config_model import UserConfig
    from app.pipeline import _build_scrapers
    from app.settings import get_settings
    s = get_settings()
    assert "torrentio" in source_status.SOURCES
    assert not {"torrentio_np", "torrentio_ru"} & set(source_status.SOURCES)
    for picked in (["torrentio"], ["torrentio_np"], ["torrentio_ru", "torrentio"]):
        built = _build_scrapers(UserConfig(providers=picked))
        assert [b.name for b in built] == ["torrentio"], picked
        assert built[0].bases[0].startswith(s.torrentio_url.rstrip("/"))
    assert _build_scrapers(UserConfig(providers=["eztv"]))[0].name == "eztv"


def test_addon_seeders_read_with_either_people_emoji():
    from app.scrapers.addon import _SEEDERS
    assert _SEEDERS.search("💾 5 GB 👤 12").group(1) == "12"
    assert _SEEDERS.search("🔗 IlCorsaroNero 👥 82").group(1) == "82"
