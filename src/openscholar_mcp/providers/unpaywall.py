"""Unpaywall REST API client for legal open-access full-text resolution."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from openscholar_mcp.config import Settings
from openscholar_mcp.core.http_client import fetch_with_retry
from openscholar_mcp.core.models import normalize_doi
from openscholar_mcp.core.rate_limit import AsyncRateLimiter

UNPAYWALL_BASE_URL = "https://api.unpaywall.org/v2"


class UnpaywallClient:
    """Resolves legal OA PDF/HTML locations by DOI (requires OPENSCHOLAR_EMAIL)."""

    name = "unpaywall"

    def __init__(
        self,
        client: httpx.AsyncClient,
        settings: Settings,
        rate_limiter: AsyncRateLimiter,
    ) -> None:
        self._client = client
        self._settings = settings
        self._limiter = rate_limiter

    @property
    def is_configured(self) -> bool:
        return bool(self._settings.email)

    async def resolve_doi(self, identifier: str) -> dict[str, Any] | None:
        """Return normalized OA metadata for a DOI, or None if unconfigured/not found."""
        if not self._settings.email:
            return None
        doi = normalize_doi(identifier)
        if not doi or not doi.startswith("10."):
            return None
        encoded = quote(doi, safe="")
        await self._limiter.acquire()
        resp = await fetch_with_retry(
            self._client,
            "GET",
            f"{UNPAYWALL_BASE_URL}/{encoded}",
            params={"email": self._settings.email},
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        data = resp.json()

        locations: list[dict[str, str | None]] = []
        for loc in data.get("oa_locations") or []:
            if not isinstance(loc, dict):
                continue
            locations.append(
                {
                    "source": "unpaywall",
                    "host": loc.get("host_type"),
                    "url": loc.get("url_for_landing_page") or loc.get("url"),
                    "pdf_url": loc.get("url_for_pdf"),
                    "version": loc.get("version"),
                    "license": loc.get("license"),
                }
            )
        best = data.get("best_oa_location") or {}
        return {
            "doi": doi,
            "is_oa": bool(data.get("is_oa")),
            "oa_status": data.get("oa_status"),
            "best_oa_url": best.get("url") or best.get("url_for_landing_page"),
            "best_pdf_url": best.get("url_for_pdf"),
            "oa_locations": locations,
        }
