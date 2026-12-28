import asyncio

import pytest

from app.scrapers import wcotv
from app.scrapers.wcotv import WCOTvScraper

PLAIN = """<a href="/the-wingfeather-saga-episode-1-leeli">1</a>
<a href="/the-wingfeather-saga-episode-10-x">10</a>
<a href="/the-wingfeather-saga-season-2-episode-1-y">2x1</a>"""
NAMED = """<a href="/courage-the-cowardly-dog-season-1-episode-10-the-snowman-cometh">10</a>
<a href="/courage-the-cowardly-dog-season-1-episode-1-a-night-at-the-katz-motel">1</a>
<a href="/courage-the-cowardly-dog-season-2-episode-1-z">2x1</a>"""


def run(pages, query, season, episode):
    async def fetch(client, url):
        return next((v for k, v in pages.items() if url.endswith(k)), None)
    wcotv._fetch = fetch
    return asyncio.run(WCOTvScraper("https://www.wco.tv").search(
        None, query, "series", season=season, episode=episode))


@pytest.fixture(autouse=True)
def _restore():
    keep = wcotv._fetch
    yield
    wcotv._fetch = keep


@pytest.mark.parametrize("query,pages,season,episode,want", [
    ("The Wingfeather Saga", {"/anime/the-wingfeather-saga": PLAIN}, 1, 1, "-episode-1-leeli"),
    ("The Wingfeather Saga", {"/anime/the-wingfeather-saga": PLAIN}, 2, 1, "-season-2-episode-1-y"),
    # season 1 named as such (2026-12-28)
    ("Courage the Cowardly Dog", {"/anime/courage-the-cowardly-dog": NAMED}, 1, 1,
     "-season-1-episode-1-a-night-at-the-katz-motel"),
    ("Courage the Cowardly Dog", {"/anime/courage-the-cowardly-dog": NAMED}, 2, 1,
     "-season-2-episode-1-z"),
])
def test_episode_links(query, pages, season, episode, want):
    got = run(pages, query, season, episode)
    assert len(got) == 1 and got[0].magnet.endswith(want)


def test_no_neighbouring_episode():
    assert run({"/anime/courage-the-cowardly-dog": NAMED}, "Courage the Cowardly Dog", 1, 5) == []
