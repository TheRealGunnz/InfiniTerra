"""How often each source may be searched (2026-12-24), on top of the shared
answers in searchcache: only searches the cache can't answer come here.

Each source has a budget: `burst` searches at once, then one every `every`
seconds. A user's search waits for the budget at most PATIENCE seconds, and
is otherwise not sent (the cache or the other sources answer). Background
refreshes of stale answers never wait and leave RESERVE searches for users,
so they only use what users don't. The limits sit under what the sites allow;
some sites also pace their own pages (scrapers/regional.py Gate)."""

import asyncio
import time

PATIENCE = 1.5
RESERVE = 2

# (burst, every): the default is gentle; where a site's limit was measured or
# a source is known to refuse bursts, its own line
DEFAULT = (6, 1.0)
LIMITS = {
    # Stremio addons: one lookup a title. Torrentio refused 36 at once.
    "torrentio": (8, 0.5), "torrentio_np": (8, 0.5), "torrentio_ru": (8, 0.5),
    "comet": (8, 0.5), "meteor": (8, 0.5), "mediafusion": (8, 0.5),
    "stremthru_torz": (8, 0.5), "cauldron": (8, 0.5), "peerflix": (4, 1.0),
    "orion": (4, 2.0),
    # measured: a burst of 4 searches, then one every 3 seconds
    "torrent9": (3, 4.0),
    # 429s past their Retry-After when pushed
    "sktorrent": (3, 3.0), "tamilmv": (3, 3.0),
    # a search costs up to 11 requests (topics, .torrent files); its own Gate
    # paces them, this paces the searches
    "onelou": (3, 3.0),
    # its key allows 6000 requests per 10 minutes
    "pepetorrent": (8, 0.5),
    # behind Cloudflare: bursts bring the check (and a 15-second solve) back
    "bitru": (3, 3.0), "mejortorrent": (3, 3.0), "bt4g": (3, 3.0),
    "nnmclub": (4, 2.0), "megapeer": (4, 2.0),
    # logged in, behind Cloudflare: a search and up to 6 topic pages
    "rutracker": (3, 3.0),
    # logged in: a search and up to 8 .torrent files
    "extremlym": (3, 3.0),
}
# answered on this host: no budget and nothing to save
LOCAL = {"dmm", "cometnet"}

# after a "too many requests" a source rests: its Retry-After, at least this
# (TorrentsDB had an hour here; it was dropped 2026-12-28, once every source it
# read that still worked was native)
REST_AFTER_429: dict[str, float] = {}
REST_DEFAULT = 600.0
_resting: dict[str, float] = {}


def rest(source: str, asked: float = 0.0) -> None:
    """The source said 429: send it nothing for a while."""
    wait = max(asked, REST_AFTER_429.get(source, REST_DEFAULT))
    _resting[source] = max(_resting.get(source, 0.0), time.monotonic() + min(wait, 6 * 3600))


def resting(source: str) -> bool:
    return _resting.get(source, 0.0) > time.monotonic()


class Budget:
    __slots__ = ("burst", "every", "tokens", "at")

    def __init__(self, burst: int, every: float):
        self.burst, self.every = burst, every
        self.tokens, self.at = float(burst), time.monotonic()

    def _fill(self) -> None:
        now = time.monotonic()
        self.tokens = min(self.burst, self.tokens + (now - self.at) / self.every)
        self.at = now

    def take_now(self, keep: float = 0) -> bool:
        self._fill()
        if self.tokens >= 1 + keep:
            self.tokens -= 1
            return True
        return False

    def wait_for_one(self) -> float:
        self._fill()
        return 0.0 if self.tokens >= 1 else (1 - self.tokens) * self.every


_budgets: dict[str, Budget] = {}


def budget(source: str) -> Budget:
    b = _budgets.get(source)
    if b is None:
        b = _budgets[source] = Budget(*LIMITS.get(source, DEFAULT))
    return b


async def take(source: str) -> bool:
    """For a user's search: True when it may go, waiting briefly if need be."""
    if source in LOCAL:
        return True
    if resting(source):
        return False
    b = budget(source)
    if b.take_now():
        return True
    wait = b.wait_for_one()
    if wait > PATIENCE:
        return False
    await asyncio.sleep(wait)
    return b.take_now()


def spare(source: str) -> bool:
    """For a background refresh: only out of what users leave unused."""
    if source in LOCAL:
        return True
    if resting(source):
        return False
    b = budget(source)
    return b.take_now(keep=min(RESERVE, b.burst - 1))
