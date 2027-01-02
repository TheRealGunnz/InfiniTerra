import asyncio

from app import stremy
from app.cfgstore import _TOP_SECRETS

LINK = "https://stremy.eu/u/abc_DEF-1/manifest.json"


def test_only_a_stremy_link_is_asked():
    assert stremy.base_of(LINK) == "https://stremy.eu/u/abc_DEF-1"
    assert stremy.base_of("stremio://stremy.eu/u/abc/manifest.json")
    for bad in ("http://stremy.eu/u/abc", "https://evil.com/u/abc",
                "https://stremy.eu.evil.com/u/abc", "https://x@stremy.eu/u/abc",
                "https://stremy.eu:8443/u/abc", "https://stremy.eu/other", "", None):
        assert stremy.base_of(bad) is None, bad


def test_a_result_is_read():
    t = stremy._torrent({"name": "Stremy · 1080p", "url": "https://v2.stremy.eu/s/x",
                         "title": "⚡ Library · Film (2008)\nBluRay H.265\n💾 6.83 GB\n🔊 DE · EN · S01E01",
                         "behaviorHints": {"filename": "Film.2008.BluRay.x265.mkv"}})
    assert t.languages == ["German", "English"] and t.size > 6 * 10**9
    assert t.title == "Film.2008.BluRay.x265.mkv 1080p"


def test_the_link_is_kept_secret():
    assert "stremyUrl" in _TOP_SECRETS


def test_nothing_is_asked_without_a_good_link():
    assert asyncio.run(stremy._found("https://evil.com/u/x", "movie", "tt1")) == []


def test_a_full_list_never_asks_stremy(monkeypatch):
    from app import pipeline
    from app.config_model import UserConfig

    asked = []

    async def theirs(config, media_type, video_id, room):
        asked.append(room)
        return []

    async def found(n):
        async def inner(*a, **k):
            return [{"url": f"https://x/{i}"} for i in range(n)]
        monkeypatch.setattr(pipeline, "_get_streams", inner)
        config = UserConfig(providers=[], stremyUrl=LINK,
                            filtering={"resultLimits": {"global": 9}})
        await pipeline.get_streams(config, "movie", "tt0468569")

    monkeypatch.setattr(stremy, "streams", theirs)
    asyncio.run(found(9))
    assert asked == []
    asyncio.run(found(7))
    assert asked == [2]
