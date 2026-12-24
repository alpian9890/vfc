"""Wall-clock deadlines for the Linux CLI main thread, including blocking I/O."""

from contextlib import contextmanager
import signal
import threading
import time


class OperationTimeout(TimeoutError):
    """A wall-clock timer expired; adapters must not retry this exception."""


@contextmanager
def deadline(seconds: float):
    if threading.current_thread() is not threading.main_thread():
        # Adapters also pass socket/SDK timeouts; signal timers are main-thread only.
        yield
        return
    started = time.monotonic()
    old_handler = signal.getsignal(signal.SIGALRM)
    old_timer = signal.getitimer(signal.ITIMER_REAL)

    def expired(signum, frame):
        raise OperationTimeout("operation deadline")

    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, min(seconds, old_timer[0]) if old_timer[0] else seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old_handler)
        if old_timer[0]:
            signal.setitimer(signal.ITIMER_REAL, max(0.000001, old_timer[0] - (time.monotonic() - started)), old_timer[1])
