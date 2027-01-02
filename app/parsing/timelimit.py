import logging
import signal
import threading
from contextlib import contextmanager

LIMIT = 1.0


class ParseTimeout(BaseException):
    pass


def _expired(*_):
    raise ParseTimeout


@contextmanager
def time_limit(raw: str):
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
