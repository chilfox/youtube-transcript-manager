"""A pipeline stage: work items run on threads, first come first served, never more at once
than the stage's limit."""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable

_log = logging.getLogger(__name__)


class Stage:
    """Runs submitted work in submission order, at most `limit()` items at a time. The limit
    is read whenever an item could start, so a new value applies to work started afterwards
    while running work finishes undisturbed; call `wake()` after it changes."""

    def __init__(self, name: str, limit: Callable[[], int]) -> None:
        self._name = name
        self._limit = limit
        self._lock = threading.Lock()
        self._waiting: deque[Callable[[], None]] = deque()
        self._running = 0
        self._closed = False

    def submit(self, work: Callable[[], None]) -> None:
        """Queue `work`; it runs on a thread of its own once a slot is free. `work` handles
        its own errors: anything it raises is only logged."""
        with self._lock:
            if self._closed:
                return
            self._waiting.append(work)
            self._start_what_fits()

    def wake(self) -> None:
        """Start whatever a raised limit now allows."""
        with self._lock:
            self._start_what_fits()

    def close(self) -> None:
        """Start nothing more. Running work is left to finish (or be abandoned at exit)."""
        with self._lock:
            self._closed = True
            self._waiting.clear()

    def _start_what_fits(self) -> None:
        # Called with the lock held, so the count can never pass the limit.
        while not self._closed and self._waiting and self._running < max(1, self._limit()):
            work = self._waiting.popleft()
            self._running += 1
            threading.Thread(
                target=self._run, args=(work,), name=f"ytm-{self._name}", daemon=True
            ).start()

    def _run(self, work: Callable[[], None]) -> None:
        try:
            work()
        except Exception:
            _log.exception("Unexpected error in the %s stage", self._name)
        finally:
            with self._lock:
                self._running -= 1
                self._start_what_fits()
