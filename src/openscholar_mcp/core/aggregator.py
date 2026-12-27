"""Multi-source concurrent aggregator with caching, dedup, and graceful degradation."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from openscholar_mcp.config import Settings
from openscholar_mcp.core.cache import SQLiteCache
from openscholar_mcp.core.dedup import deduplicate_and_rank, merge_papers
from openscholar_mcp.core.http_client import build_async_client
from openscholar_mcp.core.journal_tags import JournalTagMatcher
from openscholar_mcp.core.models import (
    Paper,
    SearchFilter,
    SearchResponse,
    normalize_doi,
)
from openscholar_mcp.core.rate_limit import RateLimiterRegistry
from openscholar_mcp.providers.arxiv import ArxivProvider, extract_arxiv_id
from openscholar_mcp.providers.base import BaseProvider
from openscholar_mcp.providers.crossref import CrossrefProvider
from openscholar_mcp.providers.europe_pmc import EuropePMCProvider
from openscholar_mcp.providers.openalex import OpenAlexProvider
from openscholar_mcp.providers.unpaywall import UnpaywallClient

SUPPORTED_SOURCES = ("openalex", "crossref", "arxiv", "europe_pmc")


def _format_error(exc: BaseException) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    return f"{type(exc).__name__}: {exc}"


def _format_provider_error(provider: str, exc: BaseException) -> str:
    if (
        provider == "openalex"
        and isinstance(exc, httpx.HTTPStatusError)
        and exc.response.status_code == 429
    ):
        return (
            "openalex: HTTP 429 (shared-IP keyless budget exhausted; "
            "set free OPENSCHOLAR_OPENALEX_API_KEY)"
        )
    return f"{provider}: {_format_error(exc)}"


class PaperAggregator:
    """Orchestrates concurrent provider queries, deduplication, enrichment, and caching."""

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
        cache: SQLiteCache | None = None,
        tag_matcher: JournalTagMatcher | None = None,
        rate_limiters: RateLimiterRegistry | None = None,
    ) -> None:
        self._settings = settings
        self._owns_client = client is None
        self._client = client or build_async_client(settings)
        self._cache = cache or SQLiteCache(settings.cache_db_path)
        self._tag_matcher = tag_matcher or JournalTagMatcher(settings.journal_tags_path)
        limiters = rate_limiters or RateLimiterRegistry()

        self.openalex = OpenAlexProvider(self._client, settings, limiters.get("openalex"))
        self.crossref = CrossrefProvider(self._client, settings, limiters.get("crossref"))
        self.arxiv = ArxivProvider(self._client, limiters.get("arxiv"))
        self.europe_pmc = EuropePMCProvider(self._client, limiters.get("europe_pmc"))
        self.unpaywall = UnpaywallClient(self._client, settings, limiters.get("unpaywall"))

        self._providers: dict[str, BaseProvider] = {
            "openalex": self.openalex,
            "crossref": self.crossref,
            "arxiv": self.arxiv,
            "europe_pmc": self.europe_pmc,
        }

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _enrich_tags(self, paper: Paper) -> Paper:
        tags = self._tag_matcher.match(paper.issn, paper.venue)
        if not tags:
            return paper
        merged = list(paper.journal_tags)
        for tag in tags:
            if tag not in merged:
                merged.append(tag)
        return paper.model_copy(update={"journal_tags": merged})

    def _select_sources(self, search_filter: SearchFilter) -> tuple[list[str], list[str]]:
        warnings: list[str] = []
        if search_filter.sources != "auto":
            selected: list[str] = []
            for raw in search_filter.sources:
                key = raw.strip().lower()
                if key in self._providers:
                    if key not in selected:
                        selected.append(key)
                else:
                    warnings.append(f"unknown source ignored: {raw}")
            if not selected:
                selected = ["openalex", "crossref"]
            return selected, warnings

        if search_filter.publisher:
            return ["crossref", "openalex"], warnings
        if search_filter.journal:
            return ["openalex", "crossref", "europe_pmc"], warnings
        return ["openalex", "crossref", "europe_pmc", "arxiv"], warnings

    async def search_papers(self, search_filter: SearchFilter) -> SearchResponse:
        sources, warnings = self._select_sources(search_filter)
        cache_key = SQLiteCache.make_key(
            "search",
            {**search_filter.model_dump(), "resolved_sources": sources},
        )
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return SearchResponse.model_validate(cached)

        tasks = [self._providers[name].search(search_filter) for name in sources]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        collected: list[Paper] = []
        succeeded: list[str] = []
        for name, outcome in zip(sources, results, strict=True):
            if isinstance(outcome, BaseException):
                warnings.append(_format_provider_error(name, outcome))
                continue
            succeeded.append(name)
            collected.extend(outcome)

        ranked = deduplicate_and_rank(
            collected,
            sort_by=search_filter.sort_by,
            min_citations=search_filter.min_citations,
            open_access_only=search_filter.open_access_only,
            limit=search_filter.limit,
        )
        enriched = [self._enrich_tags(p).to_summary() for p in ranked]
        response = SearchResponse(
            query=search_filter.query,
            total_returned=len(enriched),
            papers=enriched,
            sources_used=succeeded,
            warnings=warnings,
        )
        # Only cache responses when at least one source succeeded
        if succeeded:
            await self._cache.set(
                cache_key,
                response.model_dump(),
                self._settings.search_cache_ttl_seconds,
            )
        return response

    async def get_paper_detail(self, identifier: str) -> Paper | None:
        cleaned = identifier.strip()
        if not cleaned:
            return None
        cache_key = SQLiteCache.make_key("detail", {"id": cleaned.lower()})
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return self._enrich_tags(Paper.model_validate(cached))

        candidate_providers: list[BaseProvider]
        if extract_arxiv_id(cleaned):
            candidate_providers = [self.arxiv, self.openalex, self.crossref]
        elif cleaned.upper().startswith("PMC"):
            candidate_providers = [self.europe_pmc, self.openalex]
        elif cleaned.upper().startswith("W") and cleaned[1:].isdigit():
            candidate_providers = [self.openalex]
        elif normalize_doi(cleaned) and (normalize_doi(cleaned) or "").startswith("10."):
            candidate_providers = [self.openalex, self.crossref, self.europe_pmc]
        else:
            candidate_providers = [self.openalex, self.europe_pmc, self.crossref, self.arxiv]

        outcomes = await asyncio.gather(
            *(p.get_paper(cleaned) for p in candidate_providers),
            return_exceptions=True,
        )
        merged: Paper | None = None
        for outcome in outcomes:
            if isinstance(outcome, BaseException) or outcome is None:
                continue
            merged = outcome if merged is None else merge_papers(merged, outcome)

        if merged is None:
            return None

        merged = self._enrich_tags(merged)
        await self._cache.set(
            cache_key,
            merged.model_dump(),
            self._settings.detail_cache_ttl_seconds,
        )
        return merged

    async def explore_citations(
        self,
        identifier: str,
        direction: str = "citations",
        limit: int = 10,
    ) -> dict[str, Any]:
        cache_key = SQLiteCache.make_key(
            "citations",
            {"id": identifier.strip().lower(), "direction": direction, "limit": limit},
        )
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        try:
            papers = await self.openalex.explore_citations(
                identifier=identifier,
                direction=direction,
                limit=limit,
            )
        except Exception as exc:  # noqa: BLE001
            return {
                "identifier": identifier,
                "direction": direction,
                "total_returned": 0,
                "papers": [],
                "warnings": [_format_provider_error("openalex", exc)],
            }
        enriched = [self._enrich_tags(p).to_summary().model_dump() for p in papers]
        payload = {
            "identifier": identifier,
            "direction": direction,
            "total_returned": len(enriched),
            "papers": enriched,
            "warnings": [],
        }
        if enriched:
            await self._cache.set(
                cache_key,
                payload,
                self._settings.search_cache_ttl_seconds,
            )
        return payload

    async def get_open_access_fulltext(self, identifier: str) -> dict[str, Any]:
        paper = await self.get_paper_detail(identifier)
        warnings: list[str] = []
        oa_locations: list[dict[str, str | None]] = list(paper.oa_locations) if paper else []
        best_oa_url = paper.oa_url if paper else None
        best_pdf_url = paper.pdf_url if paper else None
        is_oa = bool(paper.is_open_access) if paper else False
        oa_status: str | None = None

        doi = paper.doi if paper and paper.doi else normalize_doi(identifier)
        if doi and doi.startswith("10."):
            if self.unpaywall.is_configured:
                try:
                    upw = await self.unpaywall.resolve_doi(doi)
                    if upw:
                        is_oa = is_oa or bool(upw.get("is_oa"))
                        oa_status = upw.get("oa_status")
                        best_oa_url = upw.get("best_oa_url") or best_oa_url
                        best_pdf_url = upw.get("best_pdf_url") or best_pdf_url
                        oa_locations.extend(upw.get("oa_locations") or [])
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"unpaywall: {_format_error(exc)}")
            else:
                warnings.append(
                    "unpaywall skipped: set OPENSCHOLAR_EMAIL to enable legal OA PDF lookup"
                )

        # Deduplicate locations
        deduped_locs: list[dict[str, str | None]] = []
        seen: set[tuple[str | None, str | None]] = set()
        for loc in oa_locations:
            key = (loc.get("url"), loc.get("pdf_url"))
            if key == (None, None) or key in seen:
                continue
            seen.add(key)
            deduped_locs.append(loc)

        return {
            "identifier": identifier,
            "doi": doi,
            "title": paper.title if paper else None,
            "is_open_access": is_oa,
            "oa_status": oa_status,
            "best_oa_url": best_oa_url,
            "best_pdf_url": best_pdf_url,
            "locations": deduped_locs,
            "warnings": warnings,
        }

    async def lookup_journal(self, query: str) -> dict[str, Any]:
        cache_key = SQLiteCache.make_key("journal_v2", {"query": query.strip().lower()})
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        warnings: list[str] = []
        source_used: str | None = None
        journals = []

        try:
            journals = await self.openalex.lookup_journal(query)
            source_used = "openalex"
        except Exception as exc:  # noqa: BLE001
            warnings.append(_format_provider_error("openalex", exc))

        if not journals:
            try:
                fallback = await self.crossref.lookup_journal(query)
                if fallback:
                    journals = fallback
                    source_used = "crossref"
            except Exception as exc:  # noqa: BLE001
                warnings.append(_format_provider_error("crossref", exc))

        enriched = [
            j.model_copy(update={"custom_tags": self._tag_matcher.match(j.issn, j.name)})
            for j in journals
        ]
        payload: dict[str, Any] = {
            "query": query,
            "count": len(enriched),
            "journals": [j.model_dump() for j in enriched],
            "source": source_used,
            "warnings": warnings,
        }
        if enriched:
            await self._cache.set(
                cache_key,
                payload,
                self._settings.detail_cache_ttl_seconds,
            )
        return payload
