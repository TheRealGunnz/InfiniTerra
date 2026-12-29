"""A time limit on reading one release name. Names come from strangers, and a
parser stuck on one would otherwise freeze the whole server (2026-12-29)."""

import logging
import signal
import threading
from contextlib import contextmanager

LIMIT = 1.0  # seconds; a normal name takes about a millisecond


class ParseTimeout(BaseException):
    """BaseException, so the parsers' own `except Exception` cannot eat it."""


def _expired(*_):
    raise ParseTimeout


@contextmanager
def time_limit(raw: str):
    """Skips the rest of the block when it runs too long. Signals only reach
    the main thread (where searches run); elsewhere there is no limit."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    old = signal.signal(signal.SIGALRM, _expired)
    signal.setitimer(signal.ITIMER_REAL, LIMIT)
    try:
        yield
    except ParseTimeout:
        logging.getLogger("infiniterra.parsing").warning(
            "gave up reading a release name after %ss: %r", LIMIT, raw[:300])
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)
