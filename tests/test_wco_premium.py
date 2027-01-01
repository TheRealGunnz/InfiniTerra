import asyncio

from app.scrapers import wcotv


def test_a_premium_only_page_is_told_apart(monkeypatch):
    pages = {}

    async def fetch(client, url):
        return pages.get(url.rsplit("/", 1)[-1])

    monkeypatch.setattr(wcotv, "_fetch", fetch)
    pages["paid"] = "<p>This Video Is for Premium Users</p>"
    assert asyncio.run(wcotv._premium_only(None, "https://www.wco.tv/paid"))
    assert not asyncio.run(wcotv._premium_only(None, "https://www.wco.tv/unknown"))
