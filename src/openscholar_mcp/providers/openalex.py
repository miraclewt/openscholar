"""OpenAlex provider (cross-disciplinary index, citation graph, journal lookup)."""

from __future__ import annotations

import re
from typing import Any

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

OPENALEX_BASE_URL = "https://api.openalex.org"
_OPENALEX_WORK_ID_RE = re.compile(r"^(?:https?://openalex\.org/)?(W\d+)$", re.IGNORECASE)
_PMID_RE = re.compile(r"^(?:pmid:\s*)?(\d{5,9})$", re.IGNORECASE)


def reconstruct_abstract(inverted_index: dict[str, list[int]] | None) -> str | None:
    """Reconstruct plain-text abstract from OpenAlex abstract_inverted_index."""
    if not inverted_index:
        return None
    position_words: list[tuple[int, str]] = []
    for word, positions in inverted_index.items():
        if not isinstance(positions, list):
            continue
        for pos in positions:
            if isinstance(pos, int):
                position_words.append((pos, word))
    if not position_words:
        return None
    position_words.sort(key=lambda pair: pair[0])
    return " ".join(word for _, word in position_words)


def _short_openalex_id(raw_id: str | None) -> str | None:
    if not raw_id:
        return None
    return raw_id.rstrip("/").rsplit("/", 1)[-1]


def _format_pages(biblio: dict[str, Any] | None) -> str | None:
    if not biblio:
        return None
    first = biblio.get("first_page")
    last = biblio.get("last_page")
    if first and last:
        return f"{first}-{last}" if str(first) != str(last) else str(first)
    return str(first) if first else (str(last) if last else None)


def _parse_work(work: dict[str, Any]) -> Paper:
    doi = normalize_doi(work.get("doi"))
    openalex_id = _short_openalex_id(work.get("id"))
    ids = work.get("ids") or {}
    source_ids: dict[str, str] = {}
    if openalex_id:
        source_ids["openalex"] = openalex_id
    pmid_raw = ids.get("pmid")
    if isinstance(pmid_raw, str) and pmid_raw:
        source_ids["pmid"] = pmid_raw.rstrip("/").rsplit("/", 1)[-1]
    pmcid_raw = ids.get("pmcid")
    if isinstance(pmcid_raw, str) and pmcid_raw:
        source_ids["pmcid"] = pmcid_raw.rstrip("/").rsplit("/", 1)[-1]

    authors: list[Author] = []
    for authorship in work.get("authorships") or []:
        author_obj = authorship.get("author") or {}
        name = author_obj.get("display_name")
        if not name:
            continue
        institutions = authorship.get("institutions") or []
        affiliation = institutions[0].get("display_name") if institutions else None
        orcid = author_obj.get("orcid")
        authors.append(Author(name=name, affiliation=affiliation, orcid=orcid))

    primary_location = work.get("primary_location") or {}
    source = primary_location.get("source") or {}
    venue = source.get("display_name")
    publisher = source.get("host_organization_name")
    issn_list: list[str] = []
    for raw_issn in source.get("issn") or []:
        norm = normalize_issn(raw_issn)
        if norm and norm not in issn_list:
            issn_list.append(norm)
    issn_l = normalize_issn(source.get("issn_l"))
    if issn_l and issn_l not in issn_list:
        issn_list.insert(0, issn_l)

    oa = work.get("open_access") or {}
    is_oa = bool(oa.get("is_oa"))
    oa_url = oa.get("oa_url")
    best_oa = work.get("best_oa_location") or {}
    pdf_url = best_oa.get("pdf_url") or primary_location.get("pdf_url")
    landing_url = primary_location.get("landing_page_url") or (
        f"https://doi.org/{doi}" if doi else work.get("id")
    )

    oa_locations: list[dict[str, str | None]] = []
    for loc in work.get("locations") or []:
        if not loc.get("is_oa"):
            continue
        loc_src = loc.get("source") or {}
        oa_locations.append(
            {
                "source": "openalex",
                "host": loc_src.get("display_name"),
                "url": loc.get("landing_page_url"),
                "pdf_url": loc.get("pdf_url"),
                "version": loc.get("version"),
                "license": loc.get("license"),
            }
        )

    biblio = work.get("biblio") or {}
    title = (work.get("display_name") or work.get("title") or "").strip() or "Untitled"
    return Paper(
        doi=doi,
        title=title,
        authors=authors,
        year=work.get("publication_year"),
        venue=venue,
        publisher=publisher,
        issn=issn_list,
        abstract=reconstruct_abstract(work.get("abstract_inverted_index")),
        citation_count=work.get("cited_by_count"),
        reference_count=len(work.get("referenced_works") or []) or None,
        is_open_access=is_oa,
        oa_url=oa_url,
        pdf_url=pdf_url,
        url=landing_url,
        volume=biblio.get("volume"),
        issue=biblio.get("issue"),
        pages=_format_pages(biblio),
        source_ids=source_ids,
        sources_hit=["openalex"],
        oa_locations=oa_locations,
    )


def _parse_source(source: dict[str, Any]) -> JournalInfo:
    stats = source.get("summary_stats") or {}
    issn_list: list[str] = []
    for raw in source.get("issn") or []:
        norm = normalize_issn(raw)
        if norm and norm not in issn_list:
            issn_list.append(norm)
    issn_l = normalize_issn(source.get("issn_l"))
    if issn_l and issn_l not in issn_list:
        issn_list.insert(0, issn_l)
    return JournalInfo(
        name=source.get("display_name") or "Unknown",
        issn=issn_list,
        publisher=source.get("host_organization_name"),
        is_oa=bool(source.get("is_oa")),
        works_count=source.get("works_count"),
        cited_by_count=source.get("cited_by_count"),
        two_yr_mean_citedness=stats.get("2yr_mean_citedness"),
        h_index=stats.get("h_index"),
        homepage_url=source.get("homepage_url"),
        openalex_id=_short_openalex_id(source.get("id")),
    )


class OpenAlexProvider(BaseProvider):
    """Provider backed by the official OpenAlex REST API."""

    name = "openalex"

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
        params: dict[str, str] = {}
        if self._settings.email:
            params["mailto"] = self._settings.email
        if self._settings.openalex_api_key:
            params["api_key"] = self._settings.openalex_api_key
        return params

    async def _get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        merged = self._base_params()
        if params:
            for k, v in params.items():
                if v is not None:
                    merged[k] = str(v)
        await self._limiter.acquire()
        resp = await fetch_with_retry(
            self._client,
            "GET",
            f"{OPENALEX_BASE_URL}{path}",
            params=merged,
        )
        if resp.status_code == 404:
            return {}
        resp.raise_for_status()
        return resp.json()

    async def search(self, search_filter: SearchFilter) -> list[Paper]:
        filters: list[str] = []
        if search_filter.year_from is not None and search_filter.year_to is not None:
            filters.append(f"publication_year:{search_filter.year_from}-{search_filter.year_to}")
        elif search_filter.year_from is not None:
            filters.append(f"publication_year:>{search_filter.year_from - 1}")
        elif search_filter.year_to is not None:
            filters.append(f"publication_year:<{search_filter.year_to + 1}")

        if search_filter.open_access_only:
            filters.append("is_oa:true")
        if search_filter.min_citations is not None and search_filter.min_citations > 0:
            filters.append(f"cited_by_count:>{search_filter.min_citations - 1}")

        pub_meta = resolve_publisher(search_filter.publisher)
        if pub_meta:
            filters.append(
                f"primary_location.source.host_organization_lineage:{pub_meta['openalex_org_id']}"
            )
        elif search_filter.publisher:
            # Soft fallback: filter by publisher name keyword inside search query
            pass

        if search_filter.journal and is_issn(search_filter.journal):
            norm_issn = normalize_issn(search_filter.journal)
            if norm_issn:
                filters.append(f"primary_location.source.issn:{norm_issn}")

        query_text = search_filter.query
        if search_filter.journal and not is_issn(search_filter.journal):
            # Best effort when caller provides a journal name rather than ISSN
            query_text = f"{query_text} {search_filter.journal}".strip()

        params: dict[str, Any] = {
            "search": query_text,
            "per-page": min(max(search_filter.limit, 1), 25),
        }
        if filters:
            params["filter"] = ",".join(filters)
        if search_filter.sort_by == "citations":
            params["sort"] = "cited_by_count:desc"
        elif search_filter.sort_by == "date":
            params["sort"] = "publication_date:desc"

        data = await self._get_json("/works", params=params)
        results = data.get("results") or []
        return [_parse_work(w) for w in results if isinstance(w, dict)]

    async def _fetch_raw_work(self, identifier: str) -> dict[str, Any] | None:
        raw = identifier.strip()
        if not raw:
            return None
        work_match = _OPENALEX_WORK_ID_RE.match(raw)
        if work_match:
            data = await self._get_json(f"/works/{work_match.group(1).upper()}")
            return data or None
        pmid_match = _PMID_RE.match(raw)
        if pmid_match:
            data = await self._get_json(f"/works/pmid:{pmid_match.group(1)}")
            return data or None
        doi = normalize_doi(raw)
        if doi and doi.startswith("10."):
            data = await self._get_json(f"/works/https://doi.org/{doi}")
            return data or None
        return None

    async def get_paper(self, identifier: str) -> Paper | None:
        raw_work = await self._fetch_raw_work(identifier)
        if not raw_work or not raw_work.get("id"):
            return None
        return _parse_work(raw_work)

    async def explore_citations(
        self,
        identifier: str,
        direction: str = "citations",
        limit: int = 10,
    ) -> list[Paper]:
        """Explore citing papers, referenced papers, or related papers."""
        raw_work = await self._fetch_raw_work(identifier)
        if not raw_work or not raw_work.get("id"):
            return []
        work_id = _short_openalex_id(raw_work.get("id"))
        if not work_id:
            return []
        per_page = min(max(limit, 1), 25)

        if direction == "citations":
            data = await self._get_json(
                "/works",
                params={
                    "filter": f"cites:{work_id}",
                    "sort": "cited_by_count:desc",
                    "per-page": per_page,
                },
            )
            return [_parse_work(w) for w in data.get("results") or []]

        if direction == "references":
            ref_ids = [
                short_id
                for ref in (raw_work.get("referenced_works") or [])[:per_page]
                if (short_id := _short_openalex_id(ref))
            ]
            if not ref_ids:
                return []
            data = await self._get_json(
                "/works",
                params={"filter": f"openalex:{'|'.join(ref_ids)}", "per-page": per_page},
            )
            return [_parse_work(w) for w in data.get("results") or []]

        if direction == "related":
            rel_ids = [
                short_id
                for rel in (raw_work.get("related_works") or [])[:per_page]
                if (short_id := _short_openalex_id(rel))
            ]
            if not rel_ids:
                return []
            data = await self._get_json(
                "/works",
                params={"filter": f"openalex:{'|'.join(rel_ids)}", "per-page": per_page},
            )
            return [_parse_work(w) for w in data.get("results") or []]

        raise ValueError(f"Unsupported citation exploration direction: {direction}")

    async def lookup_journal(self, query: str) -> list[JournalInfo]:
        """Look up journal metadata and open metrics by ISSN or name."""
        raw = query.strip()
        if not raw:
            return []
        if is_issn(raw):
            norm_issn = normalize_issn(raw)
            if not norm_issn:
                return []
            data = await self._get_json(f"/sources/issn:{norm_issn}")
            if not data or not data.get("id"):
                return []
            return [_parse_source(data)]
        data = await self._get_json("/sources", params={"search": raw, "per-page": 5})
        return [_parse_source(s) for s in data.get("results") or [] if isinstance(s, dict)]
