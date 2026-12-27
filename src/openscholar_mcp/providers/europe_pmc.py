"""Europe PMC REST API provider (biomedicine & life sciences, PubMed + PMC OA)."""

from __future__ import annotations

import re
from typing import Any

import httpx

from openscholar_mcp.core.http_client import fetch_with_retry
from openscholar_mcp.core.models import Author, Paper, SearchFilter, normalize_doi, normalize_issn
from openscholar_mcp.core.rate_limit import AsyncRateLimiter
from openscholar_mcp.providers.base import BaseProvider

EUROPE_PMC_SEARCH_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
_PMID_RE = re.compile(r"^(?:pmid:\s*)?(\d{5,9})$", re.IGNORECASE)
_PMCID_RE = re.compile(r"^(PMC\d+)$", re.IGNORECASE)


def _parse_record(rec: dict[str, Any]) -> Paper:
    doi = normalize_doi(rec.get("doi"))
    pmid = rec.get("pmid")
    pmcid = rec.get("pmcid")
    source_ids: dict[str, str] = {}
    if pmid:
        source_ids["pmid"] = str(pmid)
    if pmcid:
        source_ids["pmcid"] = str(pmcid)
    if doi:
        source_ids["doi"] = doi

    authors: list[Author] = []
    author_list = (rec.get("authorList") or {}).get("author") or []
    for raw_author in author_list:
        full_name = (raw_author.get("fullName") or "").strip()
        if not full_name:
            continue
        aff = raw_author.get("affiliation")
        authors.append(Author(name=full_name, affiliation=aff))

    raw_year = rec.get("pubYear")
    year = int(raw_year) if isinstance(raw_year, str) and raw_year.isdigit() else None

    journal_info = rec.get("journalInfo") or {}
    journal_obj = journal_info.get("journal") or {}
    issn_list: list[str] = []
    for key in ("issn", "essn"):
        norm = normalize_issn(journal_obj.get(key))
        if norm and norm not in issn_list:
            issn_list.append(norm)

    is_oa = str(rec.get("isOpenAccess") or "").upper() == "Y"
    oa_url: str | None = None
    pdf_url: str | None = None
    oa_locations: list[dict[str, str | None]] = []

    url_entries = (rec.get("fullTextUrlList") or {}).get("fullTextUrl") or []
    for entry in url_entries:
        site_url = entry.get("url")
        avail = str(entry.get("availability") or "")
        doc_style = str(entry.get("documentStyle") or "").lower()
        is_free = "open" in avail.lower() or "free" in avail.lower()
        if site_url and is_free:
            if not oa_url:
                oa_url = site_url
            if doc_style == "pdf" and not pdf_url:
                pdf_url = site_url
            oa_locations.append(
                {
                    "source": "europe_pmc",
                    "host": entry.get("site"),
                    "url": site_url if doc_style != "pdf" else None,
                    "pdf_url": site_url if doc_style == "pdf" else None,
                    "version": None,
                    "license": None,
                }
            )

    if pmcid and not oa_url and is_oa:
        oa_url = f"https://europepmc.org/article/PMC/{pmcid}"

    landing_url = (
        f"https://doi.org/{doi}"
        if doi
        else (
            f"https://europepmc.org/article/PMC/{pmcid}"
            if pmcid
            else (f"https://europepmc.org/article/MED/{pmid}" if pmid else None)
        )
    )

    return Paper(
        doi=doi,
        title=(rec.get("title") or "").strip().rstrip(".") or "Untitled",
        authors=authors,
        year=year,
        venue=rec.get("journalTitle") or journal_obj.get("title"),
        issn=issn_list,
        abstract=rec.get("abstractText"),
        citation_count=rec.get("citedByCount"),
        is_open_access=is_oa or bool(oa_url),
        oa_url=oa_url,
        pdf_url=pdf_url,
        url=landing_url,
        volume=journal_info.get("volume"),
        issue=journal_info.get("issue"),
        pages=rec.get("pageInfo"),
        source_ids=source_ids,
        sources_hit=["europe_pmc"],
        oa_locations=oa_locations,
    )


class EuropePMCProvider(BaseProvider):
    """Provider backed by the free Europe PMC REST API."""

    name = "europe_pmc"

    def __init__(self, client: httpx.AsyncClient, rate_limiter: AsyncRateLimiter) -> None:
        super().__init__()
        self._client = client
        self._limiter = rate_limiter

    async def _search_raw(
        self,
        query: str,
        page_size: int = 10,
        sort: str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "query": query,
            "resultType": "core",
            "format": "json",
            "pageSize": str(min(max(page_size, 1), 25)),
        }
        if sort:
            params["sort"] = sort
        await self._limiter.acquire()
        resp = await fetch_with_retry(self._client, "GET", EUROPE_PMC_SEARCH_URL, params=params)
        resp.raise_for_status()
        result_list = (resp.json().get("resultList") or {}).get("result") or []
        return [r for r in result_list if isinstance(r, dict)]

    async def search(self, search_filter: SearchFilter) -> list[Paper]:
        clauses = [search_filter.query]
        if search_filter.year_from is not None or search_filter.year_to is not None:
            start = search_filter.year_from or 1900
            end = search_filter.year_to or 2100
            clauses.append(f"PUB_YEAR:[{start} TO {end}]")
        if search_filter.open_access_only:
            clauses.append("OPEN_ACCESS:Y")
        if search_filter.journal:
            clauses.append(f'JOURNAL:"{search_filter.journal}"')

        sort_param: str | None = None
        if search_filter.sort_by == "citations":
            sort_param = "CITED desc"
        elif search_filter.sort_by == "date":
            sort_param = "P_PDATE_D desc"

        records = await self._search_raw(
            " AND ".join(clauses),
            page_size=search_filter.limit,
            sort=sort_param,
        )
        return [_parse_record(r) for r in records]

    async def get_paper(self, identifier: str) -> Paper | None:
        raw = identifier.strip()
        if not raw:
            return None
        pmid_match = _PMID_RE.match(raw)
        if pmid_match:
            query = f"EXT_ID:{pmid_match.group(1)} AND SRC:MED"
        elif _PMCID_RE.match(raw):
            query = f"PMCID:{raw.upper()}"
        else:
            doi = normalize_doi(raw)
            if not doi or not doi.startswith("10."):
                return None
            query = f'DOI:"{doi}"'

        records = await self._search_raw(query, page_size=1)
        if not records:
            return None
        return _parse_record(records[0])
