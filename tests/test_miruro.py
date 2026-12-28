"""Miruro: shows picked by AniList id from its search, streams read from the
episode page, the headers its servers need carried in the result's link."""
import asyncio

import pytest

from app.metadata import anime_map
from app.scrapers import miruro
from app.scrapers.miruro import MiruroScraper, headers_of, resolve_miruro, streams

SEARCH = """
<a href="/info/AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/sousou-no-frieren-no-mahou"><img src="https://s4.anilist.co/file/anilistcdn/media/anime/cover/large/bx170068-Xy.jpg"></a>
<img src="https://s4.anilist.co/file/anilistcdn/media/anime/cover/large/bx182255-Ab.jpg">
<a href="/info/BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB/sousou-no-frieren-2nd-season">Frieren 2</a>
"""
UC = '{Origin:"https://ultracloud.cc",Referer:"https://ultracloud.cc/"}'
EPISODE = ('return [{episodeNumber:1,tracks:[{track:"ssub",providers:[{provider:"sun",servers:[{server:"a",'
           f'headers:{UC},embed:null,streams:[{{url:"https://cdn/ssub.m3u8",format:"hls"}}]}}]}}]}},'
           '{track:"sub",providers:[{provider:"bun",servers:[{server:"x",headers:null,embed:"https://e"}]},'
           f'{{provider:"sun",servers:[{{server:"b",headers:{UC},embed:null,streams:['
           '{url:"https://cdn/dead.m3u8",format:"hls"}]},'
           f'{{server:"c",headers:{UC},embed:null,streams:[{{url:"https://cdn/sub.m3u8",format:"hls"}}]}}]}}]}},'
           '{track:"dub",providers:[{provider:"bee",servers:[{server:"d",headers:{Referer:"https://megaplay.buzz/"},'
           'embed:null,streams:[{url:"https://cdn/dub.m3u8",format:"hls"}]}]}]}]')


class R:
    def __init__(self, code, text):
        self.status_code, self.text = code, text


@pytest.fixture
def site(monkeypatch):
    asked = []

    async def get(client, url, headers=None, params=None, **kw):
        asked.append((url, params, headers))
        if url.endswith("/search"):
            return R(200, SEARCH)
        if "/watch/" in url:
            return R(200, EPISODE)
        if url.endswith("sub.m3u8") or url.endswith("dub.m3u8"):
            ok = headers.get("Referer") in ("https://ultracloud.cc/", "https://megaplay.buzz/")
            return R(200 if ok else 403, "#EXTM3U\n" if ok else "no")
        return R(404, "")
    monkeypatch.setattr(miruro, "bounded_get", get)
    monkeypatch.setattr(miruro, "_ids", {})

    async def loaded(client):
        return None
    monkeypatch.setattr(anime_map, "ensure_loaded", loaded)
    monkeypatch.setattr(anime_map, "_imdb_to_anilist",
                        {"tt22248376": {1: [(0, 154587)], 2: [(0, 182255)]}})
    return asked


def test_episode_page_streams_by_track_and_provider():
    got = streams(EPISODE)
    assert set(got) == {"ssub", "sub", "dub"}
    assert [u for _, u in got["sub"]["sun"]] == ["https://cdn/dead.m3u8", "https://cdn/sub.m3u8"]
    assert "bun" not in got["sub"]                       # web players only
    assert got["dub"]["bee"][0][0] == {"Referer": "https://megaplay.buzz/"}


def test_the_show_is_picked_by_anilist_id_and_results_carry_headers(site):
    got = asyncio.run(MiruroScraper().search(None, "Frieren: Beyond Journey's End S02E01",
                                             "series", imdb_id="tt22248376", season=2, episode=1))
    assert [t.title for t in got] == ["Frieren: Beyond Journey's End S02E01 [Subbed]",
                                      "Frieren: Beyond Journey's End S02E01 [Dubbed]"]
    assert "/watch/BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB/sousou-no-frieren-2nd-season?ep=1" in got[0].magnet
    assert headers_of(got[0].magnet) == {"Origin": "https://ultracloud.cc",
                                         "Referer": "https://ultracloud.cc/"}
    assert headers_of(got[1].magnet) == {"Referer": "https://megaplay.buzz/"}
    assert all(t.trusted for t in got)


def test_not_anime_asks_nothing(site):
    got = asyncio.run(MiruroScraper().search(None, "Breaking Bad", "series",
                                             imdb_id="tt0903747", season=1, episode=1))
    assert got == [] and site == []


def test_play_resolves_a_fresh_working_stream(site):
    link = asyncio.run(MiruroScraper().search(None, "Frieren", "series", imdb_id="tt22248376",
                                              season=2, episode=1))[0].magnet
    assert asyncio.run(resolve_miruro(None, link)) == "https://cdn/sub.m3u8"   # dead one skipped


def test_later_parts_count_their_episodes_from_one(monkeypatch):
    monkeypatch.setattr(anime_map, "_imdb_to_anilist", {"tt1": {1: [(0, 10), (12, 11)]}})
    assert anime_map.imdb_to_anilist_episode("tt1", 1, 5) == (10, 5)
    assert anime_map.imdb_to_anilist_episode("tt1", 1, 14) == (11, 2)
    assert anime_map.imdb_to_anilist_episode("tt2", 1, 1) is None
