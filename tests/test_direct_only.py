from app.config_model import UserConfig
from app.pipeline import _with_origin


def test_origin_is_added_beside_referer():
    assert _with_origin({"Referer": "https://cinejoy.pk/x"})["Origin"] == "https://cinejoy.pk"
    kept = {"referer": "https://a.b/", "origin": "https://c.d"}
    assert _with_origin(kept) == kept
    assert _with_origin({"User-Agent": "x"}) == {"User-Agent": "x"}


def test_direct_only_is_off_unless_chosen():
    assert UserConfig().directOnly is False
    assert UserConfig(directOnly=True).directOnly


def test_wco_is_asked_for_in_the_players_name(monkeypatch):
    import asyncio
    from app.scrapers import wcotv
    sent = {}

    class Page:
        status_code, text = 200, ""

        def json(self):
            return {"enc": "E", "server": "https://cdn.wcostream.com"}

    class Client:
        async def post(self, *a, **k):
            return Page()

    async def fetch(client, url):
        return '<iframe src="https://embed.wcostream.com/inc/embed/index.php?file=a.mp4&embed=anime&pid=1">'

    async def get(client, url, headers=None, **k):
        if "getvidlink" in url:
            sent.update(headers)
        return Page()

    monkeypatch.setattr(wcotv, "_fetch", fetch)
    monkeypatch.setattr(wcotv, "bounded_get", get)
    out = asyncio.run(wcotv.resolve_wco(Client(), "https://www.wco.tv/x", "MyPlayer/1"))
    assert out == "https://cdn.wcostream.com/getvid?evid=E"
    assert sent["User-Agent"] == "MyPlayer/1"


def test_direct_only_never_lists_a_torrent_source():
    from app.source_status import SOURCES, A, T
    cfg = UserConfig(directOnly=True, providersAll=True, providers=["torrentio", "tpb", "orion"])
    assert cfg.providers
    assert all(SOURCES[n][1] not in (T, A) for n in cfg.providers)
    assert "tpb" in UserConfig(providersAll=True).providers


def test_torrents_only_never_lists_a_direct_source():
    from app.source_status import SOURCES, A, T
    for cfg in (UserConfig(torrentsOnly=True, providersAll=True),
                UserConfig(torrentsOnly=True, providers=["tpb", "atlantic", "plex", "hdhub4u"])):
        assert "tpb" in cfg.providers
        assert all(SOURCES[n][1] in (T, A) for n in cfg.providers)
