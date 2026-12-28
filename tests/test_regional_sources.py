"""The sources TorrentsDB also reads (2026-12-23): Torrents-CSV, SkTorrent,
1TamilMV and Torrent9, parsed from trimmed copies of their real pages."""

import asyncio

import httpx
import pytest

from app.scrapers import regional
from app.scrapers.regional import (SkTorrentScraper, TamilMVScraper, Torrent9Scraper,
                                   TorrentsCsvScraper)

H1, H2, H3 = "a" * 40, "b" * 40, "c" * 40


@pytest.fixture(autouse=True)
def plain_get(monkeypatch):
    async def get(client, url, **kw):
        return await client.get(url, **kw)
    monkeypatch.setattr(regional, "bounded_get", get)
    monkeypatch.setattr(regional, "_paused", {})
    monkeypatch.setattr(regional, "_strikes", {})
    for cls in (Torrent9Scraper, SkTorrentScraper, TamilMVScraper):
        monkeypatch.setattr(cls, "gate", regional.Gate(100, 0.01))


def run(scraper, query, pages, media_type="movie"):
    asked = []

    def handler(req):
        url = str(req.url)
        asked.append(url)
        for key, body in pages.items():
            if key in url:
                return httpx.Response(200, **({"json": body} if isinstance(body, dict) else {"text": body}))
        return httpx.Response(404)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await scraper.search(c, query, media_type)
    return asyncio.run(go()), asked


def test_torrents_csv():
    got, asked = run(TorrentsCsvScraper("https://csv"), "Film 2020", {"/service/search": {"torrents": [
        {"infohash": H1.upper(), "name": "Film (2020) 1080p BluRay", "size_bytes": 2000,
         "seeders": 50, "created_unix": 1700000000},
        {"infohash": "bad", "name": "broken"}]}})
    assert [(t.info_hash, t.title, t.size, t.seeders) for t in got] == [
        (H1, "Film (2020) 1080p BluRay", 2000, 50)]
    assert "q=Film+2020" in asked[0]


SK = f"""
<TD align="center" class=lista valign="top" width="33%"><div>
<a href=torrents_v2.php?category=1 title='Stiahni si Filmy CZ/SK dabing'><font size=3><b>Filmy CZ/SK dabing</b></a>
</font><br><img src=https://sktorrent.eu/torrent/images/flag/cz.png> <br>
<A HREF="details.php?name=Vykoupeni-x&id={H1}" title="Stiahni si Filmy CZ/SK dabing Vykoupení z věznice Shawshank / The Shawshank Redemption (1994)(CZ)[1080p] = CSFD 95%">
<img alt="x"><br>Vykoupení z věznice Shawshank / The Shawshank Redemption (1994)(CZ)[1080p] = CSFD 95%</A>
<br>Velkost 1.5 GB | Pridany 04/08/2025<br>Odosielaju : 9<br>Stahuju : 2</div></td>
<TD align="center" class=lista valign="top" width="33%"><div>
<a href=torrents_v2.php?category=9 title='Stiahni si xXx'><font size=3><b>xXx</b></a>
</font><br><A HREF="details.php?name=y&id={H2}" title="x"><br>Adult thing</A></div></td>
"""


def test_sktorrent_keeps_video_sections_and_original_title():
    got, _ = run(SkTorrentScraper("https://sk"), "The Shawshank Redemption", {"torrents_v2.php": SK})
    assert len(got) == 1, "the adult section is left out"
    t = got[0]
    assert (t.info_hash, t.title, t.seeders, t.languages) == (
        H1, "The Shawshank Redemption (1994)(CZ)[1080p]", 9, ["Czech"])
    assert t.size == 1_500_000_000


TM_SEARCH = """
<a href='https://www.1tamilmv.de/index.php?/forums/topic/183-0/'>rules</a>
<a href='https://www.1tamilmv.de/index.php?/forums/topic/170364-sardar-2022-tamil-true-web-dl-1080p/&amp;do=findComment'>Sardar</a>
<a href='https://www.1tamilmv.de/index.php?/forums/topic/999-other-film-2022/'>Other</a>
"""
TM_TOPIC = f"""
<a href="magnet:?xt=urn:btih:{H1}&amp;dn=www.1TamilMV.meme%20-%20Sardar%20%282022%29%20Tamil%20TRUE%20WEB-DL%20-%201080p%20-%20AVC%20-%209.8GB%20-%20ESub.mkv.torrent&amp;tr=udp://x">m</a>
<a href="magnet:?xt=urn:btih:{H2}&amp;dn=www.1TamilMV.meme%20-%20Sardar%20%282022%29%20Tamil%20HDRip%20-%20720p%20-%201.4GB%20-%20ESub.mkv">m</a>
"""


def test_tamilmv_reads_matching_topics_only():
    got, asked = run(TamilMVScraper("https://tm"), "Sardar",
                     {"/search/": TM_SEARCH, "topic/170364": TM_TOPIC})
    assert [t.info_hash for t in got] == [H1, H2]
    assert got[0].title == "Sardar (2022) Tamil TRUE WEB-DL - 1080p - AVC - 9.8GB - ESub.mkv"
    assert got[0].size == 9_800_000_000
    assert not any("topic/999" in u or "topic/183" in u for u in asked)


@pytest.mark.parametrize("query", ["Sardar 2022", "Show S01E02", "Show S01"])
def test_tamilmv_and_torrent9_skip_queries_the_sites_cant_take(query):
    for sc in (TamilMVScraper("https://tm"), Torrent9Scraper("https://t9")):
        got, asked = run(sc, query, {})
        assert got == [] and asked == []


T9_SEARCH = """
<tr><td><a title="Oppenheimer FRENCH BluRay 1080p 2023" href="/torrent/109794/oppenheimer-french-bluray-1080p-2023"><h3>x</h3></a></td>
<td style="font-size:12px">16/11/2023</td>
<td style="font-size:12px">17.8Go</td>
<td><span class="seed_ok">354 <img></span></td><td>49</td></tr>
<tr><td><a title="Expendables 4 TRUEFRENCH" href="/torrent/1/expendables-4-truefrench"><h3>x</h3></a></td>
<td style="font-size:12px">01/01/2023</td>
<td style="font-size:12px">1.2Go</td>
<td><span class="seed_ok">999 <img></span></td><td>1</td></tr>
"""
T9_DETAIL = f'<a class="btn download" href="magnet:?xt=urn:btih:{H3}&tr=udp://x">dl</a>'


def test_torrent9_results_with_magnets_from_their_pages():
    got, asked = run(Torrent9Scraper("https://t9"), "Oppenheimer",
                     {"/search_torrent/": T9_SEARCH, "/torrent/109794": T9_DETAIL})
    assert [(t.info_hash, t.title, t.seeders) for t in got] == [
        (H3, "Oppenheimer FRENCH BluRay 1080p 2023", 354)]
    assert got[0].size == 17_800_000_000
    assert not any("/torrent/1/" in u for u in asked), "popular torrents aren't results"


def test_registered_everywhere():
    from app import source_status
    from app.config_model import UserConfig
    from app.pipeline import _build_scrapers
    names = ["torrentcsv", "sktorrent", "tamilmv", "torrent9"]
    assert all(n in source_status.SOURCES for n in names)
    built = _build_scrapers(UserConfig(providers=names))
    assert sorted(s.name for s in built) == sorted(names)


def test_a_site_that_limits_us_is_left_alone(monkeypatch):
    got, asked = run(Torrent9Scraper("https://t9"), "Oppenheimer", {"/search_torrent/": ""})
    assert got == [] and len(asked) == 1
    got, asked = run(Torrent9Scraper("https://t9"), "Dune", {"/search_torrent/": T9_SEARCH})
    assert got == [] and asked == [], "paused after the empty page"
    monkeypatch.setattr(regional, "_paused", {})
    got, _ = run(TorrentsCsvScraper("https://csv"), "Film", {"/service/search": {"torrents": []}})
    assert got == []


def _torrent(name: bytes) -> bytes:
    """A minimal .torrent: its info dict decides the hash."""
    info = b"d4:name" + str(len(name)).encode() + b":" + name + b"6:lengthi1ee"
    return b"d8:announce3:x:y4:info" + info + b"e"


def test_onelou(monkeypatch):
    import hashlib
    from app.scrapers import chinese
    from app.scrapers.chinese import OneLouScraper
    monkeypatch.setattr(chinese, "bounded_get", lambda c, u, **kw: c.get(u, **{
        k: v for k, v in kw.items() if k != "max_bytes"}))
    monkeypatch.setattr(OneLouScraper, "gate", regional.Gate(100, 0.01))
    monkeypatch.setattr(OneLouScraper, "_hashes", {})
    monkeypatch.setattr(OneLouScraper, "_topics", {})
    film, ep2, ep3 = b"Film.2020.1080p-GRP", b"Show.S01E02.720p-GRP", b"Show.S01E03.720p-GRP"

    def h(name):
        info = b"d4:name" + str(len(name)).encode() + b":" + name + b"6:lengthi1ee"
        return hashlib.sha1(info).hexdigest()

    def attach(aid, name):
        return (f'<li aid="{aid}"><a href="attach-download-{aid}.htm" target="_blank">'
                f'<i class="icon filetype torrent"></i>\n {name} </a></li>')
    pages = {
        "search.php": {"ok": True, "data": {"hits": [
            {"tid": 1, "fid": 3, "subject": "电影 Film.2020.1080p-GRP 2.5GB"},
            {"tid": 2, "fid": 3, "subject": "Other.Film.2020"},          # not the name
            {"tid": 3, "fid": 8, "subject": "Film 2020 OST"},            # music forum
            {"tid": 4, "fid": 3, "subject": "Film.1985.720p"},           # another year
            {"tid": 5, "fid": 2, "subject": "[剧集][Show 第一季] Show S01"}]}},
        "thread-1.htm": attach(11, "Film.2020.1080p-GRP[1LOU.ME].torrent"),
        "thread-5.htm": attach(51, "Show.S01E02.720p-GRP.torrent")
                        + attach(52, "Show.S01E03.720p-GRP.mkv.torrent"),
        "attach-download-11.htm": _torrent(film),
        "attach-download-51.htm": _torrent(ep2),
        "attach-download-52.htm": _torrent(ep3),
    }

    def handler(req):
        url = str(req.url)
        for key, body in pages.items():
            if key in url:
                if isinstance(body, dict):
                    return httpx.Response(200, json=body)
                return httpx.Response(200, **({"content": body} if isinstance(body, bytes) else {"text": body}))
        return httpx.Response(404)

    async def go(q, mt, s=None, e=None):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await OneLouScraper("https://lou").search(c, q, mt, None, s, e)
    got = asyncio.run(go("Film 2020", "movie"))
    assert [(t.info_hash, t.title, t.size) for t in got] == [
        (h(film), "Film.2020.1080p-GRP", 2_500_000_000)]
    got = asyncio.run(go("Show S01E03", "series", 1, 3))
    assert [(t.info_hash, t.title) for t in got] == [(h(ep3), "Show.S01E03.720p-GRP")]
