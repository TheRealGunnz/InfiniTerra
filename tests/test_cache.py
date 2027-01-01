from app.cache import TTLCache


def test_reading_everything_skips_expired_entries():
    c = TTLCache(ttl=60)
    c.put("old", 1, ttl=-1)
    c.put("new", 2)
    assert list(c) == ["new"]
    assert list(c.values()) == [2]
    assert list(c.items()) == [("new", 2)]
