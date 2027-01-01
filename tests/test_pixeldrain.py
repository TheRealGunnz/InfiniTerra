import httpx
import pytest

from app import pixeldrain
from app.scrapers import Torrent


@pytest.fixture(autouse=True)
def empty_cache():
    pixeldrain._CACHE._data.clear()


def _result(url, title="MoviesDrive • Pixeldrain 1080p 6.93 GB"):
    t = Torrent(info_hash=url, title=title, size=1, seeders=None, tracker="moviesdrives",
                magnet=url)
    t.proxy_headers = {"Referer": "https://example.org/"}
    return t


def _file(fid, name="Film.2024.1080p.WEB-DL.mkv", mime="video/matroska", **extra):
    return {"id": fid, "name": name, "mime_type": mime, "size": 5000, "availability": "",
            "abuse_type": "", **extra}


async def _check(results, answer):
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as c:
        return await pixeldrain.check(c, results)


def test_file_id():
    assert pixeldrain.file_id("https://pixeldrain.dev/api/file/AbC_1-2?download") == "AbC_1-2"
    assert pixeldrain.file_id("https://pixeldra.in/u/abc123") == "abc123"
    assert pixeldrain.file_id("https://evil.example/pixeldrain.com/api/file/abc") is None
    assert pixeldrain.file_id("https://pixeldrain.com/api/list/abc") is None


@pytest.mark.asyncio
async def test_dead_locked_and_archives_go_the_rest_are_named():
    ids = ["good", "gone", "dmca", "hot", "zip", "limit"]
    files = [_file("good", "[[ moviesdrives.com ]] Film.2024.WEB-DL.mkv"),
             _file("dmca", abuse_type="copyright"),
             _file("hot", availability="file_rate_limited_captcha_required"),
             _file("zip", "Season.1.zip", "application/zip"),
             _file("limit", availability="ip_download_limited_captcha_required")]
    other = _result("https://video.example/a.mkv")
    mine = [_result(f"https://pixeldrain.dev/api/file/{i}?download") for i in ids]
    out = await _check([*mine, other], lambda r: httpx.Response(200, json=files))
    assert [pixeldrain.file_id(t.magnet) for t in out] == ["good", "limit", None]
    assert out[0].title == "Film.2024.WEB-DL.mkv 1080p"
    assert (out[0].size, out[0].proxy_headers) == (5000, None)
    assert out[-1] is other and mine[0].size == 1      # originals untouched


@pytest.mark.asyncio
async def test_unreachable_keeps_everything():
    results = [_result("https://pixeldrain.com/api/file/abc")]

    def down(r):
        raise httpx.ConnectTimeout("no")
    assert await _check(results, down) == results
    assert await _check(results, lambda r: httpx.Response(429, json={"value": "x"})) == results


@pytest.mark.asyncio
async def test_a_single_missing_file_is_dropped():
    answer = lambda r: httpx.Response(404, json={"success": False, "value": "not_found"})
    assert await _check([_result("https://pixeldrain.com/api/file/abc")], answer) == []
