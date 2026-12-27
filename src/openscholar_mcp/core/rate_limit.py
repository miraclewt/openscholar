"""Per-provider asynchronous rate limiters."""

from __future__ import annotations

import asyncio
import time

DEFAULT_PROVIDER_INTERVALS: dict[str, float] = {
    "openalex": 0.15,
    "crossref": 0.10,
    "arxiv": 1.00,
    "europe_pmc": 0.15,
    "unpaywall": 0.10,
}


class AsyncRateLimiter:
    """Enforces a minimum spacing interval between outbound calls."""

    def __init__(self, min_interval_seconds: float) -> None:
        self._min_interval = max(0.0, min_interval_seconds)
        self._lock = asyncio.Lock()
        self._last_call = 0.0

    async def acquire(self) -> None:
        if self._min_interval == 0.0:
            return
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_call
            wait_for = self._min_interval - elapsed
            if wait_for > 0:
                await asyncio.sleep(wait_for)
            self._last_call = time.monotonic()


class RateLimiterRegistry:
    """Holds an independent AsyncRateLimiter per upstream provider."""

    def __init__(self, intervals: dict[str, float] | None = None) -> None:
        self._intervals = dict(DEFAULT_PROVIDER_INTERVALS)
        if intervals:
            self._intervals.update(intervals)
        self._limiters: dict[str, AsyncRateLimiter] = {}

    def get(self, provider_name: str) -> AsyncRateLimiter:
        if provider_name not in self._limiters:
            interval = self._intervals.get(provider_name, 0.15)
            self._limiters[provider_name] = AsyncRateLimiter(interval)
        return self._limiters[provider_name]
