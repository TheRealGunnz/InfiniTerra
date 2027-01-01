import httpx
import pytest

from app import cfgstore, febbox, source_status
from app.config_model import UserConfig


@pytest.fixture(autouse=True)
def empty_caches():
    febbox._TOKENS._data.clear()
    febbox._FILES._data.clear()


def _api(disks):
    """A FebBox where each client ID sees its own files."""
    def answer(request):
        from urllib.parse import parse_qs
        data = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if request.url.path.endswith("/token"):
            if data["client_secret"] != "s":
                return httpx.Response(200, json={"code": -1, "msg": "invalid"})
            return httpx.Response(200, json={"code": 1, "data": {"access_token": data["client_id"]}})
        who = request.headers["Authorization"].split()[1]
        files = disks[who].get(int(data["parent_id"]), [])
        return httpx.Response(200, json={"code": 1, "data": {"file_list": files}})
    return httpx.AsyncClient(transport=httpx.MockTransport(answer))


def _file(fid, name, **extra):
    return {"fid": fid, "file_name": name, "is_dir": 0, "file_size": 5, "is_share": 0, **extra}


@pytest.mark.asyncio
async def test_each_user_sees_only_their_own_files_and_not_shares():
    disks = {"a": {0: [_file(1, "Heat (1995).mp4"), _file(2, "notes.txt"),
                       _file(3, "Movies", is_dir=1, is_share=1),
                       _file(4, "Show", is_dir=1)],
                   4: [_file(5, "Show S01E02.mkv")]},
             "b": {0: [_file(9, "Other (2000).mp4")]}}
    async with _api(disks) as c:
        a = await febbox.own_videos(c, febbox.Login("a", "s"))
        b = await febbox.own_videos(c, febbox.Login("b", "s"))
        with pytest.raises(febbox.FebBoxError):
            await febbox.own_videos(c, febbox.Login("a", "wrong"))   # the ID alone opens nothing
    assert [v["fid"] for v in a] == [1, 5]
    assert [v["fid"] for v in b] == [9]


def test_matching():
    def m(name, media="movie", year=1995, s=None, e=None, folders=(), title="Heat"):
        return febbox._matches({"name": name, "folders": folders}, media, [title], year, s, e)
    assert m("Heat (1995).mp4")
    assert m("Heat.1995.1080p.mkv")
    assert not m("Heat (2013).mp4")
    assert m("Show S01E02.mkv", "series", s=1, e=2, title="Show")
    assert not m("Show S01E03.mkv", "series", s=1, e=2, title="Show")
    assert not m("Show (2010).mp4", "series", s=1, e=2, title="Show")
    assert m("S01E02.mkv", "series", s=1, e=2, folders=("Show",), title="Show")


def test_credentials_are_masked_and_never_in_all_indexers():
    saved = {"febboxClientId": "id", "febboxClientSecret": "sec", "febboxCookie": "jar"}
    hidden = cfgstore.masked(saved)
    assert not set(saved.values()) & set(hidden.values())
    assert cfgstore.unmask(hidden, saved) == saved
    assert "febbox" not in source_status.every_provider()
    assert "febbox" in UserConfig(providers=["febbox"], providersAll=True).providers


@pytest.mark.asyncio
async def test_the_ui_cookie_stands_in_for_the_client_pair():
    jwt = "eyJhbGciOi.eyJ1aWQiOjF9.c2ln-_x"
    for pasted in (jwt, f"ui={jwt}", f"a=1; ui={jwt}; b=2"):
        assert febbox.login_of(UserConfig(febboxCookie=pasted)) == febbox.Login(cookie=jwt)
    for junk in ("", "short", "bad token with spaces here", "é" * 40):
        assert febbox.login_of(UserConfig(febboxCookie=junk)) is None
    both = UserConfig(febboxClientId="a", febboxClientSecret="s", febboxCookie=jwt)
    assert febbox.login_of(both) == febbox.Login("a", "s")
    async with _api({jwt: {0: [_file(1, "Heat (1995).mp4")]}}) as c:     # no token request
        assert len(await febbox.own_videos(c, febbox.Login(cookie=jwt))) == 1


@pytest.mark.asyncio
async def test_validation_states_the_cookie_expiry():
    import base64
    import json

    def jwt(**data):
        return "eyJhbGciOiJ9." + base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=") + ".sig"
    good, old, plain = jwt(exp=1893456000), jwt(exp=1000000000), jwt(uid=1)
    async with _api({good: {}, plain: {}, "a": {}}) as c:
        assert "expires January 1, 2030" in await febbox.check(c, "", "", good)
        assert "no expiry date" in await febbox.check(c, "", "", plain)
        assert "no expiry date" in await febbox.check(c, "a", "s", "")
        with pytest.raises(febbox.FebBoxError, match="expired on September 9, 2001"):
            await febbox.check(c, "", "", old)


@pytest.mark.asyncio
async def test_the_host_key_is_for_the_status_check_only(monkeypatch):
    from app.settings import get_settings
    assert source_status.paused("febbox")
    monkeypatch.setattr(get_settings(), "febbox_secret_client_id", "host")
    monkeypatch.setattr(get_settings(), "febbox_client_secret", "s")
    assert not source_status.paused("febbox")
    assert "febbox" not in source_status.every_provider()
    # a user with no login of their own gets a notice, not the host's files
    got = await febbox.streams(UserConfig(providers=["febbox"]), "movie", "tt0111161", "x")
    assert [s["title"][0] for s in got] == ["⚠"]
