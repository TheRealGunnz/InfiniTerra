"""In-memory TTL cache — right scope for a single-instance self-hosted addon.
Stream responses ~15min, Cinemeta meta ~24h, resolved links ~3h (playback.py)."""

import time
from collections.abc import MutableMapping
from threading import Lock


class TTLCache(MutableMapping):
    def __init__(self, ttl: float, maxsize: int = 8192):
        self.ttl = ttl
        self.maxsize = maxsize
        self._data: dict[str, tuple[object, float]] = {}
        self._lock = Lock()

    def __getitem__(self, key):
        with self._lock:
            val, exp = self._data[key]
        if exp < time.time():
            self._data.pop(key, None)
            raise KeyError(key)
        return val

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def __setitem__(self, key, value):
        self.put(key, value)

    def put(self, key, value, ttl: float | None = None):
        """Store with this entry's own lifetime, or the cache's."""
        with self._lock:
            if len(self._data) >= self.maxsize:
                now = time.time()
                self._data = {k: v for k, v in self._data.items() if v[1] > now}
                if len(self._data) >= self.maxsize:
                    oldest = sorted(self._data, key=lambda k: self._data[k][1])[: len(self._data) // 4]
                    for k in oldest:
                        self._data.pop(k, None)
            self._data[key] = (value, time.time() + (self.ttl if ttl is None else ttl))

    def __delitem__(self, key):
        with self._lock:
            del self._data[key]

    def _live(self) -> list[tuple[str, object]]:
        """The unexpired entries, as one snapshot. Reading keys and then
        looking each one up raises KeyError on an expired one."""
        with self._lock:
            now = time.time()
            return [(k, v) for k, (v, exp) in self._data.items() if exp >= now]

    def __iter__(self):
        return iter([k for k, _ in self._live()])

    def items(self):
        return self._live()

    def values(self):
        return [v for _, v in self._live()]

    def __len__(self):
        return len(self._data)


stream_cache = TTLCache(ttl=15 * 60)
meta_cache = TTLCache(ttl=24 * 3600)
