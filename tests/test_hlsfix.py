import pytest
from fastapi import HTTPException

from app import hlsfix

HOST = "https://vedge.cursed.st"


def test_only_this_hosts_results_are_changed():
    hints = {"proxyHeaders": {"request": {}}, "notWebReady": True, "filename": "x"}
    other = {"name": "b", "url": "https://elsewhere.example/master.m3u8", "behaviorHints": hints}
    mine = [{"name": "a", "url": f"{HOST}/movie/tt1/master.m3u8", "behaviorHints": hints},
            {"name": "a", "url": f"{HOST}/tv/tt2/1/3/master.m3u8", "behaviorHints": hints},
            other, {"name": "torrent", "infoHash": "0" * 40}]
    out = hlsfix.apply(mine)
    assert out[0]["url"].endswith("/hlsfix/movie/tt1/master.m3u8")
    assert out[1]["url"].endswith("/hlsfix/tv/tt2/1/3/master.m3u8")
    assert out[0]["name"] == "a" and out[0]["behaviorHints"] == {"filename": "x"}
    assert out[2:] == mine[2:]
    assert mine[0]["url"].startswith(HOST)


def test_playlist_lines_point_here_with_ts_pieces():
    assert hlsfix.rewrite("#EXTM3U\n/tv/tt2/1/3/v/ab.m3u8\n/s/k/h/n-_1.jpg\n") == \
        "#EXTM3U\n/hlsfix/tv/tt2/1/3/v/ab.m3u8\n/hlsfix/s/k/h/n-_1.ts\n"


@pytest.mark.asyncio
async def test_pieces_redirect_and_other_paths_are_refused():
    r = await hlsfix.segment("k", "h", "n")
    assert r.status_code == 302 and r.headers["location"] == f"{HOST}/s/k/h/n.jpg"
    for path in ("movie/tt1/other.m3u8", "../etc/passwd", "movie/tt1/v/a/b.m3u8"):
        with pytest.raises(HTTPException):
            await hlsfix.playlist(path)
