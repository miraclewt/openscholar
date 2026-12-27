"""Crossref REST API provider (authoritative DOI metadata and publisher prefix search)."""

from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import quote

import httpx

from openscholar_mcp.config import Settings
from openscholar_mcp.core.http_client import fetch_with_retry
from openscholar_mcp.core.models import (
    Author,
    JournalInfo,
    Paper,
    SearchFilter,
    is_issn,
    normalize_doi,
    normalize_issn,
)
from openscholar_mcp.core.rate_limit import AsyncRateLimiter
from openscholar_mcp.providers.base import BaseProvider, resolve_publisher

CROSSREF_BASE_URL = "https://api.crossref.org"
_XML_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")


def clean_jats_abstract(raw: str | None) -> str | None:
    """Strip JATS/HTML tags and unescape entities in Crossref abstracts."""
    if not raw:
        return None
    stripped = _XML_TAG_RE.sub(" ", raw)
    unescaped = html.unescape(stripped)
    cleaned = _SPACE_RE.sub(" ", unescaped).strip()
    return cleaned or None


def _extract_year(item: dict[str, Any]) -> int | None:
    for field in ("published-print", "published-online", "issued", "created"):
        part = item.get(field) or {}
        date_parts = part.get("date-parts")
        if (
            isinstance(date_parts, list)
            and date_parts
            and isinstance(date_parts[0], list)
            and date_parts[0]
            and isinstance(date_parts[0][0], int)
        ):
            return date_parts[0][0]
    return None


def _parse_item(item: dict[str, Any]) -> Paper:
    doi = normalize_doi(item.get("DOI"))
    title_list = item.get("title") or []
    title = (title_list[0] if title_list else "").strip() or "Untitled"

    authors: list[Author] = []
    for raw_author in item.get("author") or []:
        given = (raw_author.get("given") or "").strip()
        family = (raw_author.get("family") or "").strip()
        name = f"{given} {family}".strip() or (raw_author.get("name") or "").strip()
        if not name:
            continue
        aff_list = raw_author.get("affiliation") or []
        affiliation = aff_list[0].get("name") if aff_list and isinstance(aff_list[0], dict) else None
        orcid = raw_author.get("ORCID")
        authors.append(Author(name=name, affiliation=affiliation, orcid=orcid))

    container = item.get("container-title") or []
    venue = container[0].strip() if container and isinstance(container[0], str) else None
    publisher = item.get("publisher")

    issn_list: list[str] = []
    for raw_issn in item.get("ISSN") or []:
        norm = normalize_issn(raw_issn)
        if norm and norm not in issn_list:
            issn_list.append(norm)

    pdf_url: str | None = None
    oa_locations: list[dict[str, str | None]] = []
    for link in item.get("link") or []:
        link_url = link.get("URL")
        ctype = (link.get("content-type") or "").lower()
        if link_url and "pdf" in ctype:
            if not pdf_url:
                pdf_url = link_url
            oa_locations.append(
                {
                    "source": "crossref",
                    "host": publisher,
                    "url": item.get("URL"),
                    "pdf_url": link_url,
                    "version": link.get("content-version"),
                    "license": None,
                }
            )

    # MDPI (10.3390) and PLOS (10.1371) and Frontiers (10.3389) are fully open access.
    is_known_oa_prefix = bool(doi and doi.startswith(("10.3390/", "10.1371/", "10.3389/")))
    has_cc_license = any(
        "creativecommons.org" in (lic.get("URL") or "").lower()
        for lic in item.get("license") or []
        if isinstance(lic, dict)
    )
    is_oa = is_known_oa_prefix or has_cc_license
    landing_url = item.get("URL") or (f"https://doi.org/{doi}" if doi else None)
    oa_url = landing_url if is_oa else None
    source_ids = {"doi": doi} if doi else {}

    return Paper(
        doi=doi,
        title=title,
        authors=authors,
        year=_extract_year(item),
        venue=venue,
        publisher=publisher,
        issn=issn_list,
        abstract=clean_jats_abstract(item.get("abstract")),
        citation_count=item.get("is-referenced-by-count"),
        reference_count=item.get("references-count"),
        is_open_access=is_oa,
        oa_url=oa_url,
        pdf_url=pdf_url if is_oa else None,
        url=landing_url,
        volume=item.get("volume"),
        issue=item.get("issue"),
        pages=item.get("page"),
        source_ids=source_ids,
        sources_hit=["crossref"],
        oa_locations=oa_locations if is_oa else [],
    )


class CrossrefProvider(BaseProvider):
    """Provider backed by the official Crossref REST API (Polite Pool supported)."""

    name = "crossref"

    def __init__(
        self,
        client: httpx.AsyncClient,
        settings: Settings,
        rate_limiter: AsyncRateLimiter,
    ) -> None:
        super().__init__()
        self._client = client
        self._settings = settings
        self._limiter = rate_limiter

    def _base_params(self) -> dict[str, str]:
        if self._settings.email:
            return {"mailto": self._settings.email}
        return {}

    async def search(self, search_filter: SearchFilter) -> list[Paper]:
        pub_meta = resolve_publisher(search_filter.publisher)
        if pub_meta:
            url = f"{CROSSREF_BASE_URL}/prefixes/{pub_meta['crossref_prefix']}/works"
        else:
            url = f"{CROSSREF_BASE_URL}/works"

        params = self._base_params()
        params["query"] = search_filter.query
        params["rows"] = str(min(max(search_filter.limit, 1), 25))

        filters: list[str] = ["type:journal-article"]
        if search_filter.year_from is not None:
            filters.append(f"from-pub-date:{search_filter.year_from}-01-01")
        if search_filter.year_to is not None:
            filters.append(f"until-pub-date:{search_filter.year_to}-12-31")
        if search_filter.journal and is_issn(search_filter.journal):
            norm_issn = normalize_issn(search_filter.journal)
            if norm_issn:
                filters.append(f"issn:{norm_issn}")
        elif search_filter.journal:
            params["query.container-title"] = search_filter.journal

        params["filter"] = ",".join(filters)
        if search_filter.sort_by == "citations":
            params["sort"] = "is-referenced-by-count"
            params["order"] = "desc"
        elif search_filter.sort_by == "date":
            params["sort"] = "published"
            params["order"] = "desc"
        else:
            params["sort"] = "relevance"
            params["order"] = "desc"

        await self._limiter.acquire()
        resp = await fetch_with_retry(self._client, "GET", url, params=params)
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        message = resp.json().get("message") or {}
        items = message.get("items") or []
        return [_parse_item(item) for item in items if isinstance(item, dict)]

    async def get_paper(self, identifier: str) -> Paper | None:
        doi = normalize_doi(identifier)
        if not doi or not doi.startswith("10."):
            return None
        encoded = quote(doi, safe="")
        await self._limiter.acquire()
        resp = await fetch_with_retry(
            self._client,
            "GET",
            f"{CROSSREF_BASE_URL}/works/{encoded}",
            params=self._base_params(),
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        message = resp.json().get("message")
        if not isinstance(message, dict):
            return None
        return _parse_item(message)

    async def lookup_journal(self, query: str) -> list[JournalInfo]:
        """Look up journal metadata via Crossref /journals (keyless fallback)."""
        raw = query.strip()
        if not raw:
            return []
        await self._limiter.acquire()
        if is_issn(raw):
            norm_issn = normalize_issn(raw)
            if not norm_issn:
                return []
            resp = await fetch_with_retry(
                self._client,
                "GET",
                f"{CROSSREF_BASE_URL}/journals/{norm_issn}",
                params=self._base_params(),
            )
            if resp.status_code == 404:
                return []
            resp.raise_for_status()
            message = resp.json().get("message")
            if not isinstance(message, dict):
                return []
            return [_parse_journal(message)]

        params = self._base_params()
        params["query"] = raw
        params["rows"] = "5"
        resp = await fetch_with_retry(
            self._client,
            "GET",
            f"{CROSSREF_BASE_URL}/journals",
            params=params,
        )
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        message = resp.json().get("message") or {}
        items = message.get("items") or []
        return [_parse_journal(item) for item in items if isinstance(item, dict)]


def _parse_journal(item: dict[str, Any]) -> JournalInfo:
    issn_list: list[str] = []
    for raw_issn in item.get("ISSN") or []:
        norm = normalize_issn(raw_issn)
        if norm and norm not in issn_list:
            issn_list.append(norm)
    counts = item.get("counts") or {}
    return JournalInfo(
        name=(item.get("title") or "").strip() or "Unknown",
        issn=issn_list,
        publisher=item.get("publisher"),
        works_count=counts.get("total-dois"),
    )
