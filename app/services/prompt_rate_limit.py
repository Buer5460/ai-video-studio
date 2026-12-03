from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable


class PromptRateLimiter:
    """Per-tenant sliding-window limiter for low-cost prompt-assist APIs."""

    def __init__(
        self,
        max_requests: int,
        window_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        if max_requests < 1 or window_seconds <= 0:
            raise ValueError("Rate-limit settings must be positive")
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.clock = clock
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def consume(self, tenant_id: str) -> tuple[bool, int]:
        now = self.clock()
        with self._lock:
            events = self._events[tenant_id]
            cutoff = now - self.window_seconds
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= self.max_requests:
                retry_after = max(1, int(self.window_seconds - (now - events[0]) + 0.999))
                return False, retry_after
            events.append(now)
            return True, 0
