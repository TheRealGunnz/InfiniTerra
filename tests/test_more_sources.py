"""The sources behind the aggregators, added 2026-12-24: NNM-Club, MegaPeer,
Bitru, AniLiberty (Russian), PelisPanda, Cinecalidad, MejorTorrent (Spanish);
the Russian season wording; .torrent info hashes; and the per-site pace."""

import asyncio
import hashlib
import time

import httpx
import pytest

from app.parsing.titles import parse_title
from app.scrapers import regional, russian, spanish
from app.scrapers.base import hash_from_torrent
from app.scrapers.regional import CHROME, Gate, Torrent9Scraper
from app.scrapers.russian import (AniLibertyScraper, BitruScraper, MegaPeerScraper,
                                  NnmClubScraper, ru_title)
from app.scrapers.spanish import CinecalidadScraper, MejorTorrentScraper, PelisPandaScraper

H1, H2, H3 = "a" * 40, "b" * 40, "c" * 40
REAL_T9_GATE = Torrent9Scraper.gate   # before the fixture swaps it
GATED = (NnmClubScraper, MegaPeerScraper, BitruScraper, AniLibertyScraper,
         PelisPandaScraper, CinecalidadScraper, MejorTorrentScraper, Torrent9Scraper)


@pytest.fixture(autouse=True)
def plain(monkeypatch):
    async def get(client, url, **kw):
        kw.pop("max_bytes", None)
        return await client.get(url, **kw)
    for mod in (regional, spanish):
        monkeypatch.setattr(mod, "bounded_get", get)
    monkeypatch.setattr(regional, "_paused", {})
    monkeypatch.setattr(regional, "_strikes", {})
    for cls in GATED:
        monkeypatch.setattr(cls, "gate", Gate(100, 0.01))


def run(scraper, query, pages, media_type="movie"):
    asked = []

    def handler(req):
        url = str(req.url)
        asked.append((url, req.headers.get("user-agent")))
        for key, body in pages.items():
            if key in url:
                if isinstance(body, bytes):
                    return httpx.Response(200, content=body)
                if isinstance(body, (dict, list)):
                    return httpx.Response(200, json=body)
                return httpx.Response(200, text=body,
                                      headers={"content-type": "text/html; charset=utf-8"})
        return httpx.Response(404)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await scraper.search(c, query, media_type)
    return asyncio.run(go()), asked


@pytest.mark.parametrize("raw,title,seasons,episodes", [
    ("Во все тяжкие / Breaking Bad (2010) WEB-DL [H.265/2160p] (сезон 3, серии 1-13 из 13) LostFilm",
     "Breaking Bad S03 (2010) WEB-DL [H.265/2160p] LostFilm", [3], []),
    ("Во все тяжкие / Breaking Bad [5 сезон] (2012-2013) BDRip 1080p | D, P",
     "Breaking Bad S05 (2012-2013) BDRip 1080p | D, P", [5], []),
    ("Во все тяжкие / Breaking Bad [1-5 сезоны] (2008-2013) BDRemux 1080p",
     "Breaking Bad S01-S05 (2008-2013) BDRemux 1080p", [1, 5], []),
    ("Во все тяжкие 5 сезон (1-8 из 16) / Breaking Bad (2012) WEB-DL",
     "Breaking Bad S05E01-S05E08 (2012) WEB-DL", [5], [1, 8]),
    ("Во все тяжкие / Breaking Bad / Сезон: 1 / Серии: 1-3 из 7 [2008, США, BDRip]",
     "Breaking Bad S01E01-S01E03 [2008, США, BDRip]", [1], [1, 3]),
    ("1+1 / Intouchables (2011) BDRip 1080p", "Intouchables (2011) BDRip 1080p", [], []),
])
def test_russian_names_become_what_the_matcher_reads(raw, title, seasons, episodes):
    got = ru_title(raw)
    assert got == title
    p = parse_title(got)
    assert (p.seasons, p.episodes) == (seasons, episodes)


def test_a_part_of_a_season_never_passes_for_an_episode_it_lacks():
    from app.parsing.matching import episode_matches
    p = parse_title(ru_title("Во все тяжкие / Breaking Bad / Сезон: 1 / Серии: 1-3 из 7 [2008]"))
    assert episode_matches(p, "Breaking Bad", 1, 3)
    assert not episode_matches(p, "Breaking Bad", 1, 5)
    whole = parse_title(ru_title("Во все тяжкие / Breaking Bad (сезон 1, серии 1-7 из 7)"))
    assert episode_matches(whole, "Breaking Bad", 1, 5)
    assert not episode_matches(whole, "Breaking Bad", 2, 1)


def test_torrent_info_hash():
    info = b"d6:lengthi5e4:name3:abc12:piece lengthi16384e6:pieces20:" + b"x" * 20 + b"e"
    data = b"d8:announce3:url4:info" + info + b"e"
    assert hash_from_torrent(data) == hashlib.sha1(info).hexdigest()
    assert hash_from_torrent(b"<html>") is None
    assert hash_from_torrent(b"d4:infoi1ee") is None
    assert hash_from_torrent(b"d4:info") is None


NNM = f"""<table><tr class="prow1"><td></td>
<td align="center"><a class="gen" href="tracker.php?f=1296&nm=x">Зарубежные Фильмы (UHD)</a></td>
<td class="genmed"><a class="genmed topictitle" href="viewtopic.php?t=11"><b>1+1 / Intouchables (2011) WEBRip [2160p]</b></a></td>
<td class="gensmall"><u>17594500457</u> 16 GB</td><td title="Seeders" class="seedmed"><b>10</b></td></tr>
<tr class="prow2"><td></td>
<td align="center"><a class="gen" href="tracker.php?f=9&nm=x">Музыка из фильмов</a></td>
<td class="genmed"><a class="genmed topictitle" href="viewtopic.php?t=22"><b>Intouchables OST (2011) MP3</b></a></td>
<td class="gensmall"><u>100000000</u> 100 MB</td><td title="Seeders" class="seedmed"><b>99</b></td></tr></table>"""


def test_nnmclub_keeps_film_sections_and_reads_magnets_from_topics():
    got, asked = run(NnmClubScraper("https://nnm"), "Intouchables", {
        "tracker.php": NNM,
        "viewtopic.php?t=11": f'<a href="magnet:?xt=urn:btih:{H1.upper()}&tr=x">m</a>'})
    assert [(t.info_hash, t.title, t.size, t.seeders, t.languages) for t in got] == [
        (H1, "Intouchables (2011) WEBRip [2160p]", 17594500457, 10, ["Russian"])]
    assert not any("t=22" in u for u, _ in asked), "the soundtrack section is skipped"
    assert all(ua == CHROME["User-Agent"] for _, ua in asked)


MP = f"""<tr class="table_fon"><td>x</td><td><a href="/download/1"></a>
<a href="/torrent/1/breaking-bad" class="url">Во все тяжкие / Breaking Bad [2 сезон] (2009) BDRip 1080p</a></td>
<td align="right">91.30 GB</td><td align="center"><img src="/pic/seed.gif" alt="S"> <font color="#008000">25</font></td></tr>"""


def test_russian_searches_drop_a_leading_article():
    _, asked = run(NnmClubScraper("https://nnm"), "The Intouchables 2011", {})
    assert "nm=Intouchables+2011" in asked[0][0]


def test_megapeer():
    got, _ = run(MegaPeerScraper("https://mp"), "Breaking Bad", {
        "browse.php": MP, "/torrent/1/": f"<a href='magnet:?xt=urn:btih:{H2}&dn=x'>"},
        media_type="series")
    assert [(t.info_hash, t.title, t.size, t.seeders) for t in got] == [
        (H2, "Breaking Bad S02 (2009) BDRip 1080p", 91_300_000_000, 25)]


def test_bitru_goes_through_the_cloudflare_fetch(monkeypatch):
    asked = []

    async def page(url):
        asked.append(url)
        if "browse.php" in url:
            return ('<a href="details.php?id=7" class="main it" >1+1 / Intouchables (2011) '
                    'BDRip 1080p</a><a href="details.php?id=7" class="main it" >dup</a>')
        return f"<td>Хеш</td><td>{H3.upper()}</td><td>Размер</td><td>8,66 GB</td>"
    monkeypatch.setattr(russian, "cf_page", page)
    got, _ = run(BitruScraper("https://bitru"), "Intouchables", {})
    assert [(t.info_hash, t.title, t.size) for t in got] == [
        (H3, "Intouchables (2011) BDRip 1080p", 8_660_000_000)]
    assert "tmp=movie" in asked[0] and len(asked) == 2


def test_aniliberty_names_the_release_in_english():
    got, asked = run(AniLibertyScraper("https://al"), "Naruto Shippuden S01E05", {
        "/search/releases": [{"id": 413, "year": 2007,
                              "name": {"main": "Наруто", "english": "Naruto: Shippuuden"}}],
        "/torrents/release/413": [{"hash": H1, "label": "Naruto- Shippuuden - AniLiberty.TOP "
                                   "[HDTVRip 720p][AVC][370-500]", "size": 52787876553,
                                   "seeders": 8, "magnet": f"magnet:?xt=urn:btih:{H1}"}]},
        media_type="series")
    assert [(t.info_hash, t.title, t.seeders) for t in got] == [
        (H1, "Naruto: Shippuuden (2007) - AniLiberty [HDTVRip 720p][AVC][370-500]", 8)]
    assert "query=Naruto+Shippuden" in asked[0][0] and "S01E05" not in asked[0][0]


def test_pelispanda_films_from_its_api():
    got, asked = run(PelisPandaScraper("https://pp"), "Oppenheimer 2023", {
        "/v1/search": {"results": [{"slug": "oppenheimer", "type": "pelicula"},
                                   {"slug": "x", "type": "serie"}]},
        "/v1/movie/oppenheimer": {"original_title": "Oppenheimer", "year": "2023",
                                  "language": "Castellano", "downloads": [
                                      {"quality": "BluRay 1080p", "size": "12.3 GB",
                                       "download_link": f"magnet:?xt=urn:btih:{H2.upper()}"},
                                      {"quality": "x", "download_link": "https://ad"}]}})
    assert [(t.info_hash, t.title, t.size, t.languages) for t in got] == [
        (H2, "Oppenheimer (2023) BluRay 1080p", 12_300_000_000, ["Spanish"])]
    assert "query=Oppenheimer" in asked[0][0] and "2023" not in asked[0][0]
    assert run(PelisPandaScraper("https://pp"), "Breaking Bad", {}, "series") == ([], [])


def test_cinecalidad_reads_magnets_behind_download_links():
    film = "https://cc/ver-pelicula/oppenheimer/"
    got, _ = run(CinecalidadScraper("https://cc"), "Oppenheimer", {
        "?download=A": f'<a data-href="magnet:?xt=urn:btih:{H1}&amp;dn=Oppenheimer.2023.1080P-Dual-Lat">',
        "?download=B": f'<a data-href="magnet:?xt=urn:btih:{H2}&amp;dn=Oppenheimer (2023) [Bluray 1080p][Esp]">',
        "/ver-pelicula/oppenheimer/": f'<a href="{film}?download=A">uTorrent</a>'
                                      f'<a href="{film}?download=B">uTorrent</a>',
        "s=Oppenheimer": f'<a href="{film}">Oppenheimer</a>'})
    assert sorted((t.info_hash, t.title, t.languages) for t in got) == [
        (H1, "Oppenheimer 2023 1080P-Dual-Lat", ["Latino"]),
        (H2, "Oppenheimer (2023) [Bluray 1080p][Esp]", ["Spanish"])]


def test_mejortorrent_keeps_named_films_and_hashes_their_files(monkeypatch):
    info = b"d4:name1:x6:lengthi1ee"
    async def page(url):
        if "busqueda" in url:
            return ('<a href="https://mt/pelicula/26894/oppenheimer">a</a>'
                    '<a href="https://mt/pelicula/1/hindenburg">popular</a>')
        return '<a href="/torrents/peliculas/214840-Oppenheimer--2023---BluRay-720p.torrent">'
    monkeypatch.setattr(spanish, "cf_page", page)
    got, asked = run(MejorTorrentScraper("https://mt"), "Oppenheimer 2023", {
        ".torrent": b"d4:info" + info + b"e"})
    assert [(t.info_hash, t.title) for t in got] == [
        (hashlib.sha1(info).hexdigest(), "Oppenheimer 2023 BluRay 720p")]
    assert len(asked) == 1
    assert run(MejorTorrentScraper("https://mt"), "Breaking Bad", {}, "series") == ([], [])


def test_torrent9_asks_as_chrome_and_keeps_to_its_pace(monkeypatch):
    _, asked = run(Torrent9Scraper("https://t9"), "Oppenheimer", {"/search_torrent/": "<p>none</p>"})
    assert asked and asked[0][1] == CHROME["User-Agent"]
    # the site allows 4 at once, then one every 3 seconds
    assert REAL_T9_GATE.burst <= 3 and REAL_T9_GATE.every >= 3.5


def test_the_pace_lets_a_burst_through_then_skips_what_would_wait():
    async def go():
        g = Gate(burst=3, every=4.0, patience=0.5)
        return [await g.take() for _ in range(5)]
    assert asyncio.run(go()) == [True, True, True, False, False]

    async def refill():
        g = Gate(burst=1, every=0.05, patience=1.0)
        began = time.monotonic()
        ok = [await g.take(), await g.take()]
        return ok, time.monotonic() - began
    ok, took = asyncio.run(refill())
    assert ok == [True, True] and took >= 0.04


def test_a_limit_is_honoured_and_waits_longer_each_time_in_a_row(monkeypatch):
    monkeypatch.setattr(regional, "_strikes", {})
    left = lambda: regional._paused["t9"] - time.monotonic()
    assert regional._limited("https://t9/x", httpx.Response(429, headers={"retry-after": "600"}))
    assert 590 < left() <= 600
    regional._limited("https://t9/x", httpx.Response(429, headers={"retry-after": "60"}))
    assert 230 < left() <= 240, "the second in a row: twice the two-minute least"
    for _ in range(8):
        regional._limited("https://t9/x", httpx.Response(429))
    assert left() <= 3600
    assert not regional._limited("https://t9/x", httpx.Response(200, text="ok"))
    regional._limited("https://t9/x", httpx.Response(429))
    assert left() <= regional._PAUSE, "an answer in between starts over"


def test_registered_everywhere():
    from app import source_status
    from app.config_model import UserConfig
    from app.filtering.builds import _SECTOR
    from app.pipeline import _build_scrapers
    names = ["nnmclub", "megapeer", "bitru", "aniliberty", "pelispanda", "cinecalidad",
             "mejortorrent"]
    assert all(n in source_status.SOURCES and n in _SECTOR for n in names)
    built = _build_scrapers(UserConfig(providers=names))
    assert sorted(s.name for s in built) == sorted(names)
    page = open("app/webapp/configure.html").read()
    assert all(f'"{n}"' in page for n in names)


def test_limetorrents_reads_both_rss_orders_and_skips_other_sections(monkeypatch):
    import asyncio
    import httpx
    from app.scrapers import publicindex
    from app.scrapers.publicindex import LimeTorrentsScraper

    async def get(client, url, **kw):
        kw.pop("max_bytes", None)
        return await client.get(url, **kw)
    monkeypatch.setattr(publicindex, "bounded_get", get)

    def item(h, title, cat, seeds):
        return (f"<item><title>{title}</title><pubDate>02 Dec 2026 10:25:32 +0200</pubDate>"
                f"<category>{cat}</category><size>6758129692</size>"
                f"<description>Seeds: {seeds} , Leechers 5</description>"
                f'<enclosure url="https://itorrents.net/torrent/{h.upper()}.torrent?title=x" '
                'type="application/x-bittorrent" /></item>')

    def feed(*items):
        # Cloudflare's script after the feed must not break it
        return ("<?xml version='1.0' encoding='UTF-8' ?><rss version=\"2.0\"><channel>"
                + "".join(items) + "</channel></rss><script>(function(){x<y})()</script>")
    newest = feed(item("a" * 40, "Film 2020 1080p", "Movies", 2),
                  item("b" * 40, "Film 2020 OST", "Music", 50))
    seeded = feed(item("c" * 40, "Film 2020 720p &amp; more", "TV shows", 900),
                  item("a" * 40, "Film 2020 1080p", "Movies", 2))
    asked = []

    def handler(req):
        asked.append(str(req.url))
        assert "Chrome" in req.headers["user-agent"]
        return httpx.Response(200, text=seeded if "sort=seeds" in str(req.url) else newest)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await LimeTorrentsScraper("https://lime").search(c, "Film 2020", "movie")
    got = asyncio.run(run())
    assert [(t.info_hash, t.title, t.size, t.seeders) for t in got] == [
        ("a" * 40, "Film 2020 1080p", 6758129692, 2),
        ("c" * 40, "Film 2020 720p & more", 6758129692, 900)]
    assert all("/searchrss/Film%202020/" in u for u in asked) and len(asked) == 2
