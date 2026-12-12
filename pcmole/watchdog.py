"""A watchdog for the service's main loop.

Every step of a tick is isolated against exceptions, but not against *not
returning*: enumerating sessions, an account change or a send to an agent run on
the loop's own thread, and a call into Windows that hangs stops counting and
enforcing for everybody - while the API keeps answering with the last state.

The watchdog is a small thread that looks at the tick in progress.  When one has
been running longer than the limit it writes where every thread stands to the
log and ends the process; the service manager starts the service again a few
seconds later.  (The agent protects its own loop the same way.)
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
import traceback
from typing import Callable, Optional

log = logging.getLogger(__name__)

EXIT_CODE = 70          # the process ended itself because its main loop hung
MAX_PERIOD = 15.0       # the watchdog looks at least this often


def thread_stacks() -> str:
    """Where every thread of the process stands, as text for the log."""
    names = {t.ident: t.name for t in threading.enumerate()}
    parts = []
    for ident, frame in sys._current_frames().items():   # noqa: SLF001 - the documented way to get them
        parts.append(f"--- thread {names.get(ident, '?')} ({ident}) ---\n" + "".join(traceback.format_stack(frame)))
    return "\n".join(parts)


class LoopWatchdog:
    """Ends the process when the tick that ``in_progress`` reports does not finish.

    ``in_progress()`` returns a value that identifies the tick being run (its start
    time), or None between ticks.  Only time the watchdog saw pass in small steps
    counts: a PC that slept in the middle of a tick is not a hung loop, so a hole
    between two looks starts the count afresh.
    """

    def __init__(self, in_progress: Callable[[], Optional[float]], limit: float, *,
                 on_stall: Optional[Callable[[float], None]] = None,
                 mono: Callable[[], float] = time.monotonic, period: Optional[float] = None):
        self.in_progress = in_progress
        self.limit = float(limit)
        self.period = float(period) if period is not None else max(0.5, min(MAX_PERIOD, self.limit / 4))
        self.on_stall = on_stall or self._end_process
        self._mono = mono
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._tick: Optional[float] = None      # the tick last seen in progress
        self._stalled = 0.0                     # how long it has been seen in progress
        self._looked: Optional[float] = None

    def start(self) -> None:
        if self.limit <= 0 or self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="loop-watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(2)

    def _run(self) -> None:
        while not self._stop.wait(self.period):
            stalled = self.look()
            if stalled is not None:
                self.on_stall(stalled)
                return

    def look(self) -> Optional[float]:
        """One look at the loop.  Returns for how long the tick in progress has been seen
        running once that exceeds the limit, else None."""
        now = self._mono()
        last, self._looked = self._looked, now
        tick = self.in_progress()
        if tick is None or tick != self._tick or last is None or now - last > 3 * self.period + 5.0:
            # between ticks, a new tick, the first look - or a hole (the PC slept): count afresh
            self._tick, self._stalled = tick, 0.0
            return None
        self._stalled += max(0.0, now - last)
        return self._stalled if self._stalled >= self.limit else None

    @staticmethod
    def _end_process(stalled: float) -> None:
        log.critical("the main loop has not finished a tick for %d s (a call that does not return); "
                     "ending the process so that the service is started again. Threads:\n%s",
                     int(stalled), thread_stacks())
        logging.shutdown()
        os._exit(EXIT_CODE)   # noqa: SLF001 - the hanging thread cannot be stopped any other way
