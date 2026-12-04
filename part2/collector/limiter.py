"""Global token-bucket limiter shared by every worker (ARCHITECTURE section 3, D-17).

The QuickShelf bucket is global, so a 429 pauses *this whole limiter* for
Retry-After seconds, not just the thread that saw it.
"""
from __future__ import annotations

import threading
import time


class RateLimiter:
    def __init__(self, rate: float = 10.0, burst: float = 1.0, clock=time.monotonic, sleep=time.sleep):
        if rate <= 0:
            raise ValueError("rate must be > 0")
        self.rate = float(rate)
        self.burst = max(1.0, float(burst))
        self._tokens = self.burst
        self._clock = clock
        self._sleep = sleep
        self._t = clock()
        self._paused_until = 0.0
        self._lock = threading.Lock()
        self.pauses = 0

    def pause(self, seconds: float) -> None:
        """Stop every caller of acquire() for `seconds` (a 429's Retry-After)."""
        with self._lock:
            now = self._clock()
            self._paused_until = max(self._paused_until, now + max(0.0, seconds))
            self._tokens = 0.0          # don't burst straight back into the server's empty bucket
            self._t = self._paused_until   # tokens start refilling only once the pause is over
            self.pauses += 1

    def acquire(self, stop: threading.Event | None = None) -> bool:
        """Block until a token is available. Returns False if `stop` was set while waiting."""
        while True:
            if stop is not None and stop.is_set():
                return False
            with self._lock:
                now = self._clock()
                if now < self._paused_until:
                    wait = self._paused_until - now
                else:
                    self._tokens = min(self.burst, self._tokens + (now - self._t) * self.rate)
                    self._t = now
                    if self._tokens >= 1.0 - 1e-9:   # float rounding must not stall a waiter
                        self._tokens = max(0.0, self._tokens - 1.0)
                        return True
                    wait = (1.0 - self._tokens) / self.rate
            self._sleep(min(wait, 0.25))   # short slices so a stop request is noticed quickly
