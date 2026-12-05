"""Phase 6: a small in-memory limit on how often one client may ask (ARCHITECTURE 5.6).

A sliding window per client host: at most ``limit`` requests in any ``window_s`` seconds
(``RATE_LIMIT_PER_MIN``, 20 by default). It protects the Groq key, not the data. A request that is
turned away is not counted, so waiting out the window is enough. Nothing is written to a log and
nothing leaves this process; the client key is held in memory only until its window has passed.

Behind a reverse proxy every request seems to come from the proxy. Run uvicorn with
``--proxy-headers`` and ``--forwarded-allow-ips`` set to the proxy's address, so that the address
it reports is the visitor's; this module never reads ``X-Forwarded-For`` itself, where anyone could
forge it.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

MAX_CLIENTS = 10_000  # how many clients are remembered at once; see ``_sweep``


@dataclass(frozen=True)
class Decision:
    allowed: bool
    retry_after_s: int = 0  # when not allowed: whole seconds until a request would be accepted


class SlidingWindowLimiter:
    def __init__(
        self,
        limit: int,
        window_s: float = 60.0,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_clients: int = MAX_CLIENTS,
    ) -> None:
        if limit < 1 or window_s <= 0 or max_clients < 1:
            raise ValueError("limit, window_s and max_clients must be positive")
        self.limit = limit
        self.window_s = window_s
        self._clock = clock
        self._max_clients = max_clients
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, client: str) -> Decision:
        """Count a request from ``client`` if it is allowed, and say whether it is."""
        with self._lock:
            now = self._clock()
            window_start = now - self.window_s
            hits = self._hits.get(client)
            if hits is None:
                if len(self._hits) >= self._max_clients:
                    self._sweep(window_start)
                hits = self._hits[client] = deque()
            while hits and hits[0] <= window_start:
                hits.popleft()
            if len(hits) >= self.limit:
                wait = hits[0] + self.window_s - now
                return Decision(False, max(1, math.ceil(wait)))
            hits.append(now)
            return Decision(True)

    def _sweep(self, window_start: float) -> None:
        """Forget clients whose window has passed. If that is not enough (a flood from more than
        ``max_clients`` hosts inside one window), forget the longest-quiet ones too: memory stays
        bounded and the cost is that some of them get a fresh allowance early."""
        quiet = [
            client for client, hits in self._hits.items() if not hits or hits[-1] <= window_start
        ]
        for client in quiet:
            del self._hits[client]
        overflow = len(self._hits) - self._max_clients + 1
        if overflow > 0:
            oldest = sorted(self._hits, key=lambda client: self._hits[client][-1])[:overflow]
            for client in oldest:
                del self._hits[client]

    def tracked(self) -> int:
        """How many clients are remembered right now (for tests and diagnostics)."""
        with self._lock:
            return len(self._hits)
