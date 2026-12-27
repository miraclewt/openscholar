"""Shared async HTTP client builder and retry helper."""

from __future__ import annotations

from typing import Any

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from openscholar_mcp.config import Settings

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


def _is_retryable_error(exc: BaseException) -> bool:
    if isinstance(exc, (httpx.TimeoutException, httpx.NetworkError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in RETRYABLE_STATUS_CODES
    return False


def build_async_client(settings: Settings) -> httpx.AsyncClient:
    """Create an AsyncClient honoring proxy env vars and polite User-Agent."""
    kwargs: dict[str, Any] = {
        "timeout": httpx.Timeout(settings.request_timeout_seconds),
        "follow_redirects": True,
        "trust_env": True,
        "headers": {"User-Agent": settings.user_agent},
    }
    if settings.proxy:
        kwargs["proxy"] = settings.proxy
    return httpx.AsyncClient(**kwargs)


@retry(
    retry=retry_if_exception(_is_retryable_error),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.4, min=0.4, max=3.0),
    reraise=True,
)
async def fetch_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    **kwargs: Any,
) -> httpx.Response:
    """Execute an HTTP request with bounded exponential backoff on transient failures."""
    response = await client.request(method, url, **kwargs)
    if response.status_code in RETRYABLE_STATUS_CODES:
        response.raise_for_status()
    return response
