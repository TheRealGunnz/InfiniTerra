import asyncio

from app.browserplay import DEAD, PLAY, judge, sort_out


def test_what_the_answer_says():
    assert judge(206, {"content-type": "video/x-matroska"}, b"", "u") == PLAY
    assert judge(200, {"content-type": "text/plain"}, b"#EXTM3U", "u") == PLAY
    assert judge(200, {"content-type": "text/html"}, b"<html>", "u") == DEAD
    assert judge(401, {}, b"", "u") == DEAD
    assert judge(503, {}, b"", "u") is None


def test_archives_go_and_everything_else_is_untouched():
    streams = [{"name": "T", "infoHash": "a"},
               {"name": "Z", "url": "https://c/a", "behaviorHints": {"filename": "a.zip"}}]
    assert asyncio.run(sort_out(streams, False)) == streams
    assert asyncio.run(sort_out(streams, True)) == streams[:1]
