"""Login blocks and unblocks, off the main loop.

Blocking an account runs ``net.exe`` (up to 20 seconds) or asks the account
database - with a slow domain controller or a busy SAM that stalled the tick,
and with it the limits of everybody else and every API call.  The tick now only
says what is wanted; a worker thread carries it out and hands the result back
to the main loop, which logs it and announces it.

Without a worker (the orchestrator driven tick by tick, as in the tests) the
same job runs in place: :func:`run_block_job` is the one implementation.
"""
from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)


def run_block_job(blocker: Any, job: dict[str, Any]) -> dict[str, Any]:
    """Carry out one job and return it with the outcome.

    ``job``: ``user``, ``blocked`` (the state wanted) and, for a job that only makes sure
    (``check``), ``applied`` - what was last applied.  A check reads the account first and
    does nothing when it is as wanted.  Added: ``ran`` (something was changed or tried) and
    ``ok`` (the account is in the wanted state) - and for a check ``was``, the state the account
    was read in before (None: it could not be read), so that the log can tell a change from a
    confirmation."""
    user, blocked = job["user"], bool(job["blocked"])
    out = dict(job, ran=True, ok=False)
    if job.get("check"):
        try:
            actual = blocker.is_blocked(user)
        except Exception:  # noqa: BLE001
            actual = None
        out["was"] = actual
        # "actual is None": the account cannot be read (or the method has nothing to read):
        # then what was last applied is all there is to go by
        if not ((actual is not None and actual != blocked) or job.get("applied") != blocked):
            return dict(out, ran=False, ok=True)
    try:
        out["ok"] = bool(blocker.block(user) if blocked else blocker.unblock(user))
    except Exception:  # noqa: BLE001
        log.exception("block change for %s failed", user)
    return out


class BlockWorker:
    """One thread that runs block jobs in the order they were asked for.  A newer job for a
    user replaces one of that user's that has not started yet: only the latest wish counts."""

    def __init__(self, blocker: Any, done: Callable[[dict[str, Any]], None]):
        self.blocker = blocker
        self.done = done
        self._jobs: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
        self._wake = threading.Condition()
        self._stopping = False
        self._running: Optional[str] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is None:
            self._stopping = False
            self._thread = threading.Thread(target=self._run, name="login-blocks", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 25.0) -> bool:
        """Finish the job in progress, drop the rest; False when the job did not finish in time."""
        with self._wake:
            self._stopping = True
            self._jobs.clear()
            self._wake.notify_all()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout)
            return not thread.is_alive()
        return True

    def submit(self, job: dict[str, Any]) -> None:
        with self._wake:
            if self._stopping:
                return
            waiting = self._jobs.get(job["user"])
            if waiting is not None and job.get("check") and not waiting.get("check"):
                return   # a change is waiting already: making sure adds nothing to it
            self._jobs.pop(job["user"], None)
            self._jobs[job["user"]] = job
            self._wake.notify()

    @property
    def idle(self) -> bool:
        with self._wake:
            return not self._jobs and self._running is None

    def busy_with(self, user: str) -> bool:
        with self._wake:
            return user in self._jobs or self._running == user

    def _run(self) -> None:
        while True:
            with self._wake:
                while not self._jobs and not self._stopping:
                    self._wake.wait()
                if self._stopping:
                    return
                user, job = self._jobs.popitem(last=False)
                self._running = user
            try:
                result = run_block_job(self.blocker, job)
            except Exception:  # noqa: BLE001 - the worker must outlive whatever a blocker raises
                log.exception("login block job for %s failed", user)
                result = dict(job, ran=True, ok=False)
            finally:
                with self._wake:
                    self._running = None
            try:
                self.done(result)
            except Exception:  # noqa: BLE001
                log.exception("handing back the result of a login block job failed")
