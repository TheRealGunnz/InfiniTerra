from app.config_model import DebridServiceEntry
from app.debrid import build_service


def _rd(**kw):
    entry = DebridServiceEntry(service="realdebrid", apiKey="k", **kw)
    return build_service("realdebrid", "k", entry)


def test_stremthru_is_asked_only_when_the_setting_is_on():
    assert _rd(cacheViaStremThru=True).supports_cache_check
    assert not _rd(cacheViaStremThru=False).supports_cache_check
    assert not _rd().supports_cache_check          # saved before the option
    assert _rd(cacheViaStremThru=True).short == "RD"
