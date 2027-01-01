import pytest


@pytest.fixture(autouse=True)
def fresh_search_cache(monkeypatch):
    """Every test starts with an empty in-memory answer cache and full
    budgets, never the server's cache file."""
    from app import pacing, pipeline, searchcache
    monkeypatch.setattr(searchcache, "_cache", searchcache.SearchCache(None, 10 ** 9))
    monkeypatch.setattr(pacing, "_budgets", {})
    pipeline._INFLIGHT.clear()
    # never the host's own keys from .env
    from app.settings import get_settings
    monkeypatch.setattr(get_settings(), "orion_api_key", None)
    monkeypatch.setattr(get_settings(), "febbox_secret_client_id", None)
    monkeypatch.setattr(get_settings(), "febbox_client_secret", None)
    monkeypatch.setattr(get_settings(), "tmdb_api_key", None)
    yield
