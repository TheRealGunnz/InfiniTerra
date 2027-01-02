import asyncio
import time

PATIENCE = 1.5
RESERVE = 2

DEFAULT = (6, 1.0)
LIMITS = {
    "torrentio": (8, 0.5),
    "comet": (8, 0.5), "meteor": (8, 0.5), "mediafusion": (8, 0.5),
    "stremthru_torz": (8, 0.5), "cauldron": (8, 0.5), "peerflix": (4, 1.0), "ilcorsaroviola": (4, 1.0),
    "orion": (4, 2.0),
    "miruro": (4, 1.0),
    "sktorrent": (3, 3.0), "tamilmv": (3, 3.0),
    "onelou": (3, 3.0),
    "pepetorrent": (8, 0.5),
    "bitru": (3, 3.0), "mejortorrent": (3, 3.0), "bt4g": (3, 3.0),
    "nnmclub": (4, 2.0), "megapeer": (4, 2.0),
    "rutracker": (3, 3.0),
    "extremlym": (3, 3.0),
}
LOCAL = {"dmm", "cometnet"}

REST_AFTER_429: dict[str, float] = {}
REST_DEFAULT = 600.0
_resting: dict[str, float] = {}


def rest(source: str, asked: float = 0.0) -> None:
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
    if source in LOCAL:
        return True
    if resting(source):
        return False
    b = budget(source)
    return b.take_now(keep=min(RESERVE, b.burst - 1))
