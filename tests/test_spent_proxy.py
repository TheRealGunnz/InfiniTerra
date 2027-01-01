import asyncio

import httpx

from app.scrapers import streamhub


def test_a_host_over_its_daily_allowance_is_asked_once_and_skipped():
    asked = []

    def answer(request):
        asked.append(request.url.host)
        if request.url.host == "spent.example":
            return httpx.Response(429, text='<!DOCTYPE html><h1><span>Error</span> <span>1027</span></h1>')
        return httpx.Response(429, text="slow down")

    async def go():
        streamhub._SPENT.__init__(60, 8)
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as c:
            return [await streamhub._spent(c, u, None) for u in (
                "https://spent.example/a", "https://spent.example/b", "https://busy.example/a")]
    assert asyncio.run(go()) == [True, True, False]
    assert asked == ["spent.example", "busy.example"]


def test_both_ways_cloudflare_words_it():
    assert streamhub._LIMIT.search(b"error code: 1027\n")
    assert streamhub._LIMIT.search(b"<title>Error 1027</title>")
    assert not streamhub._LIMIT.search(b"<p>ray id 91027ab</p>")


def test_a_deleted_dood_video_is_recognised_behind_the_relay():
    def answer(request):
        if request.url.host == "dood.yt":
            return httpx.Response(301, headers={"location": "https://playmogo.com" + request.url.path})
        gone = request.url.path.endswith("gone")
        return httpx.Response(200, text="<title>File not found | DoodStream</title>" if gone
                              else "<title>Cops S01E13</title>")

    async def go():
        streamhub._DELETED.__init__(60, 8)
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as c:
            relay = "https://relay.example/huhu/play/index.m3u8?e=https%3A%2F%2F"
            return [await streamhub._deleted(c, relay + u) for u in (
                "dood.yt%2Fw%2Fgone", "dood.yt%2Fw%2Fhere", "voe.sx%2Fgone")]
    assert asyncio.run(go()) == [True, False, False]


def test_a_flat_refusal_counts_and_an_ordinary_403_does_not():
    assert streamhub._refuses(403, b"nope\n")
    assert not streamhub._refuses(403, b"<title>Just a moment...</title>")
    assert not streamhub._refuses(200, b"nope")
