import httpx
import pytest

from app.scrapers.atlantic import AtlanticScraper
from app.scrapers.streamhub import _stand_in

MASTER = ("#EXTM3U\n#EXT-X-STREAM-INF:RESOLUTION=640x266\na.m3u8\n"
          "#EXT-X-STREAM-INF:RESOLUTION=1920x800\nb.m3u8\n")


@pytest.mark.asyncio
async def test_one_playlist_per_title_with_the_players_headers():
    def answer(r):
        assert r.headers["referer"] == "https://atlantic.bz/"
        return httpx.Response(200, text=MASTER) if "tt1/" in r.url.path else httpx.Response(404)
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as c:
        s = AtlanticScraper()
        [ep] = await s.search(c, "Cops", "series", "tt1", 23, 5)
        assert ep.magnet == "https://vedge.cursed.st/tv/tt1/23/5/master.m3u8"
        assert ep.title == "Cops S23E05 1080p Atlantic"
        [film] = await s.search(c, "Film", "movie", "tt1")
        assert film.magnet.endswith("/movie/tt1/master.m3u8")
        assert await s.search(c, "None", "movie", "tt2") == []


def test_the_filler_file_is_not_a_result():
    assert _stand_in("https://atlantic.st/edge-x/official/abc.mp4")
    assert not _stand_in("https://atlantic.st/real/abc.mp4")
    assert not _stand_in("https://other.example/official/abc.mp4")
