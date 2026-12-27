"""Unified Pydantic data models for papers, journals, and search contracts."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

_DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)
_ISSN_RE = re.compile(r"^(\d{4})-?(\d{3}[\dXx])$")


def normalize_doi(raw: str | None) -> str | None:
    """Normalize a DOI string to lowercase bare form (e.g. '10.3390/en123456')."""
    if not raw:
        return None
    cleaned = _DOI_PREFIX_RE.sub("", raw.strip()).strip().rstrip(".")
    if not cleaned:
        return None
    return cleaned.lower()


def normalize_issn(raw: str | None) -> str | None:
    """Normalize an ISSN to hyphenated uppercase format (e.g. '1996-1073')."""
    if not raw:
        return None
    match = _ISSN_RE.match(raw.strip())
    if not match:
        return None
    return f"{match.group(1)}-{match.group(2).upper()}"


def is_issn(value: str | None) -> bool:
    """Return True if the string matches an 8-character ISSN."""
    return normalize_issn(value) is not None


class Author(BaseModel):
    """Academic author metadata."""

    name: str
    affiliation: str | None = None
    orcid: str | None = None


class Paper(BaseModel):
    """Canonical unified paper representation across all providers."""

    doi: str | None = None
    title: str
    authors: list[Author] = Field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    publisher: str | None = None
    issn: list[str] = Field(default_factory=list)
    abstract: str | None = None
    citation_count: int | None = None
    reference_count: int | None = None
    is_open_access: bool = False
    oa_url: str | None = None
    pdf_url: str | None = None
    url: str | None = None
    volume: str | None = None
    issue: str | None = None
    pages: str | None = None
    source_ids: dict[str, str] = Field(default_factory=dict)
    sources_hit: list[str] = Field(default_factory=list)
    journal_tags: list[str] = Field(default_factory=list)
    oa_locations: list[dict[str, str | None]] = Field(default_factory=list)

    def to_summary(self) -> PaperSummary:
        """Project to a token-efficient summary suitable for search listings."""
        return PaperSummary(
            doi=self.doi,
            title=self.title,
            authors=[a.name for a in self.authors[:3]],
            author_count=len(self.authors),
            year=self.year,
            venue=self.venue,
            publisher=self.publisher,
            citation_count=self.citation_count,
            is_open_access=self.is_open_access,
            oa_url=self.oa_url,
            pdf_url=self.pdf_url,
            url=self.url,
            sources_hit=list(self.sources_hit),
            journal_tags=list(self.journal_tags),
            source_ids=dict(self.source_ids),
        )


class PaperSummary(BaseModel):
    """Compact paper summary without full abstract to conserve LLM context."""

    doi: str | None = None
    title: str
    authors: list[str] = Field(default_factory=list)
    author_count: int = 0
    year: int | None = None
    venue: str | None = None
    publisher: str | None = None
    citation_count: int | None = None
    is_open_access: bool = False
    oa_url: str | None = None
    pdf_url: str | None = None
    url: str | None = None
    sources_hit: list[str] = Field(default_factory=list)
    journal_tags: list[str] = Field(default_factory=list)
    source_ids: dict[str, str] = Field(default_factory=dict)


SortBy = Literal["relevance", "citations", "date"]


class SearchFilter(BaseModel):
    """Normalized query and filter specification passed to providers."""

    query: str
    sources: list[str] | Literal["auto"] = "auto"
    publisher: str | None = None
    journal: str | None = None
    year_from: int | None = None
    year_to: int | None = None
    min_citations: int | None = None
    open_access_only: bool = False
    sort_by: SortBy = "relevance"
    limit: int = Field(default=10, ge=1, le=25)


class SearchResponse(BaseModel):
    """Response payload returned by multi-source paper search."""

    query: str
    total_returned: int
    papers: list[PaperSummary]
    sources_used: list[str]
    warnings: list[str] = Field(default_factory=list)


class JournalInfo(BaseModel):
    """Metadata and open bibliometric metrics for a journal/source."""

    name: str
    issn: list[str] = Field(default_factory=list)
    publisher: str | None = None
    is_oa: bool = False
    works_count: int | None = None
    cited_by_count: int | None = None
    two_yr_mean_citedness: float | None = None
    h_index: int | None = None
    homepage_url: str | None = None
    openalex_id: str | None = None
    custom_tags: list[str] = Field(default_factory=list)
