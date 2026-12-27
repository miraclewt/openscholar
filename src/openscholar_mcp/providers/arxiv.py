"""arXiv Atom XML API provider (physics, CS, math, q-bio, economics preprints)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import httpx

from openscholar_mcp.core.http_client import fetch_with_retry
from openscholar_mcp.core.models import Author, Paper, SearchFilter, normalize_doi
from openscholar_mcp.core.rate_limit import AsyncRateLimiter
from openscholar_mcp.providers.base import BaseProvider

ARXIV_API_URL = "https://export.arxiv.org/api/query"
_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
}
_SPACE_RE = re.compile(r"\s+")
_ARXIV_ID_RE = re.compile(
    r"^(?:https?://arxiv\.org/(?:abs|pdf)/|arxiv:\s*)?(\d{4}\.\d{4,5}(?:v\d+)?|[a-z\-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?)$",
    re.IGNORECASE,
)


def _clean_text(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = _SPACE_RE.sub(" ", raw).strip()
    return cleaned or None


def extract_arxiv_id(raw: str | None) -> str | None:
    """Normalize an arXiv identifier or URL to bare ID form."""
    if not raw:
        return None
    cleaned = raw.strip().removesuffix(".pdf")
    match = _ARXIV_ID_RE.match(cleaned)
    return match.group(1) if match else None


def _parse_entry(entry: ET.Element) -> Paper:
    raw_id = entry.findtext("atom:id", default="", namespaces=_NS)
    arxiv_id = raw_id.rstrip("/").rsplit("/", 1)[-1] if raw_id else ""
    title = _clean_text(entry.findtext("atom:title", default="", namespaces=_NS)) or "Untitled"
    abstract = _clean_text(entry.findtext("atom:summary", default="", namespaces=_NS))

    published = entry.findtext("atom:published", default="", namespaces=_NS)
    year: int | None = None
    if len(published) >= 4 and published[:4].isdigit():
        year = int(published[:4])

    authors: list[Author] = []
    for author_el in entry.findall("atom:author", namespaces=_NS):
        name = _clean_text(author_el.findtext("atom:name", default="", namespaces=_NS))
        if not name:
            continue
        aff = _clean_text(author_el.findtext("arxiv:affiliation", default="", namespaces=_NS))
        authors.append(Author(name=name, affiliation=aff))

    pdf_url: str | None = None
    abs_url: str | None = raw_id or None
    for link_el in entry.findall("atom:link", namespaces=_NS):
        rel = link_el.attrib.get("rel", "")
        href = link_el.attrib.get("href", "")
        link_type = link_el.attrib.get("type", "")
        if link_el.attrib.get("title") == "pdf" or link_type == "application/pdf":
            pdf_url = href
        elif rel == "alternate" and href:
            abs_url = href

    if not pdf_url and arxiv_id:
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"

    doi = normalize_doi(entry.findtext("arxiv:doi", default=None, namespaces=_NS))
    journal_ref = _clean_text(entry.findtext("arxiv:journal_ref", default=None, namespaces=_NS))
    source_ids = {"arxiv": arxiv_id} if arxiv_id else {}

    oa_locations = [
        {
            "source": "arxiv",
            "host": "arXiv",
            "url": abs_url,
            "pdf_url": pdf_url,
            "version": "submittedVersion",
            "license": None,
        }
    ]

    return Paper(
        doi=doi,
        title=title,
        authors=authors,
        year=year,
        venue=journal_ref or "arXiv",
        publisher="arXiv",
        abstract=abstract,
        is_open_access=True,
        oa_url=pdf_url or abs_url,
        pdf_url=pdf_url,
        url=abs_url,
        source_ids=source_ids,
        sources_hit=["arxiv"],
        oa_locations=oa_locations,
    )


def _parse_feed(xml_text: str) -> list[Paper]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    entries = root.findall("atom:entry", namespaces=_NS)
    papers: list[Paper] = []
    for entry in entries:
        # arXiv returns a synthetic error entry with title 'Error' on bad queries
        title = (entry.findtext("atom:title", default="", namespaces=_NS) or "").strip()
        if title.lower() == "error":
            continue
        papers.append(_parse_entry(entry))
    return papers


class ArxivProvider(BaseProvider):
    """Provider backed by the public arXiv Atom API."""

    name = "arxiv"

    def __init__(self, client: httpx.AsyncClient, rate_limiter: AsyncRateLimiter) -> None:
        super().__init__()
        self._client = client
        self._limiter = rate_limiter

    async def search(self, search_filter: SearchFilter) -> list[Paper]:
        params = {
            "search_query": f"all:{search_filter.query}",
            "start": "0",
            "max_results": str(min(max(search_filter.limit, 1), 25)),
            "sortBy": "submittedDate" if search_filter.sort_by == "date" else "relevance",
            "sortOrder": "descending",
        }
        await self._limiter.acquire()
        resp = await fetch_with_retry(self._client, "GET", ARXIV_API_URL, params=params)
        resp.raise_for_status()
        papers = _parse_feed(resp.text)

        # arXiv API lacks simple server-side year filter; apply cleanly client-side
        filtered: list[Paper] = []
        for paper in papers:
            if search_filter.year_from is not None and (
                paper.year is None or paper.year < search_filter.year_from
            ):
                continue
            if search_filter.year_to is not None and (
                paper.year is None or paper.year > search_filter.year_to
            ):
                continue
            filtered.append(paper)
        return filtered

    async def get_paper(self, identifier: str) -> Paper | None:
        arxiv_id = extract_arxiv_id(identifier)
        if not arxiv_id:
            return None
        await self._limiter.acquire()
        resp = await fetch_with_retry(
            self._client,
            "GET",
            ARXIV_API_URL,
            params={"id_list": arxiv_id},
        )
        resp.raise_for_status()
        papers = _parse_feed(resp.text)
        return papers[0] if papers else None
