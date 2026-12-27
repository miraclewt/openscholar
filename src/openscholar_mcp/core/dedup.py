"""Deduplication, record merging, filtering, and ranking across providers."""

from __future__ import annotations

import math
import re

from openscholar_mcp.core.models import Paper, normalize_doi

_PUNCT_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_SPACE_RE = re.compile(r"\s+")


def normalize_title(title: str) -> str:
    """Normalize a paper title for fuzzy-exact deduplication across sources."""
    lowered = title.lower().strip()
    no_punct = _PUNCT_RE.sub(" ", lowered)
    return _SPACE_RE.sub(" ", no_punct).strip()


def _dedup_key(paper: Paper) -> tuple[str | None, str]:
    return normalize_doi(paper.doi), normalize_title(paper.title)


def _years_compatible(a: int | None, b: int | None) -> bool:
    if a is None or b is None:
        return True
    return abs(a - b) <= 1


def _merge_unique_strs(first: list[str], second: list[str]) -> list[str]:
    seen: set[str] = set()
    merged: list[str] = []
    for item in (*first, *second):
        key = item.strip()
        if key and key not in seen:
            seen.add(key)
            merged.append(key)
    return merged


def _merge_oa_locations(
    first: list[dict[str, str | None]],
    second: list[dict[str, str | None]],
) -> list[dict[str, str | None]]:
    seen: set[tuple[str | None, str | None]] = set()
    merged: list[dict[str, str | None]] = []
    for loc in (*first, *second):
        key = (loc.get("url"), loc.get("pdf_url"))
        if key == (None, None) or key in seen:
            continue
        seen.add(key)
        merged.append(loc)
    return merged


def merge_papers(existing: Paper, incoming: Paper) -> Paper:
    """Merge two records representing the same paper, preferring the richest fields."""
    doi = normalize_doi(existing.doi) or normalize_doi(incoming.doi)
    abstract = existing.abstract
    if incoming.abstract and (not abstract or len(incoming.abstract) > len(abstract)):
        abstract = incoming.abstract

    authors = existing.authors
    if len(incoming.authors) > len(authors):
        authors = incoming.authors

    citation_count: int | None
    if existing.citation_count is None:
        citation_count = incoming.citation_count
    elif incoming.citation_count is None:
        citation_count = existing.citation_count
    else:
        citation_count = max(existing.citation_count, incoming.citation_count)

    reference_count: int | None
    if existing.reference_count is None:
        reference_count = incoming.reference_count
    elif incoming.reference_count is None:
        reference_count = existing.reference_count
    else:
        reference_count = max(existing.reference_count, incoming.reference_count)

    source_ids = dict(existing.source_ids)
    for k, v in incoming.source_ids.items():
        if k not in source_ids and v:
            source_ids[k] = v

    return Paper(
        doi=doi,
        title=existing.title if len(existing.title) >= len(incoming.title) else incoming.title,
        authors=authors,
        year=existing.year or incoming.year,
        venue=existing.venue or incoming.venue,
        publisher=existing.publisher or incoming.publisher,
        issn=_merge_unique_strs(existing.issn, incoming.issn),
        abstract=abstract,
        citation_count=citation_count,
        reference_count=reference_count,
        is_open_access=existing.is_open_access or incoming.is_open_access,
        oa_url=existing.oa_url or incoming.oa_url,
        pdf_url=existing.pdf_url or incoming.pdf_url,
        url=existing.url or incoming.url,
        volume=existing.volume or incoming.volume,
        issue=existing.issue or incoming.issue,
        pages=existing.pages or incoming.pages,
        source_ids=source_ids,
        sources_hit=_merge_unique_strs(existing.sources_hit, incoming.sources_hit),
        journal_tags=_merge_unique_strs(existing.journal_tags, incoming.journal_tags),
        oa_locations=_merge_oa_locations(existing.oa_locations, incoming.oa_locations),
    )


def deduplicate_and_rank(
    papers: list[Paper],
    sort_by: str = "relevance",
    min_citations: int | None = None,
    open_access_only: bool = False,
    limit: int = 10,
) -> list[Paper]:
    """Deduplicate by DOI then normalized title/year, filter, and rank results."""
    merged: list[Paper] = []
    # Track best relevance rank (lower index = more relevant) per merged record
    best_rank: list[int] = []
    doi_index: dict[str, int] = {}
    title_indices: dict[str, list[int]] = {}

    for rank_idx, paper in enumerate(papers):
        paper_doi, paper_title = _dedup_key(paper)
        if paper_doi:
            paper = paper.model_copy(update={"doi": paper_doi})

        match_idx: int | None = None
        if paper_doi and paper_doi in doi_index:
            match_idx = doi_index[paper_doi]
        elif paper_title and paper_title in title_indices:
            for candidate_idx in title_indices[paper_title]:
                if _years_compatible(merged[candidate_idx].year, paper.year):
                    match_idx = candidate_idx
                    break

        if match_idx is not None:
            updated = merge_papers(merged[match_idx], paper)
            merged[match_idx] = updated
            best_rank[match_idx] = min(best_rank[match_idx], rank_idx)
            if updated.doi:
                doi_index[updated.doi] = match_idx
        else:
            idx = len(merged)
            merged.append(paper)
            best_rank.append(rank_idx)
            if paper_doi:
                doi_index[paper_doi] = idx
            if paper_title:
                title_indices.setdefault(paper_title, []).append(idx)

    indexed = list(zip(merged, best_rank, strict=True))

    if min_citations is not None:
        indexed = [
            (p, r) for p, r in indexed if (p.citation_count or 0) >= min_citations
        ]
    if open_access_only:
        indexed = [(p, r) for p, r in indexed if p.is_open_access]

    if sort_by == "citations":
        indexed.sort(
            key=lambda item: (item[0].citation_count or 0, item[0].year or 0, -item[1]),
            reverse=True,
        )
    elif sort_by == "date":
        indexed.sort(
            key=lambda item: (item[0].year or 0, item[0].citation_count or 0, -item[1]),
            reverse=True,
        )
    else:
        # Preserve provider relevance ordering with mild boost for multi-source agreement
        # and log-scaled citation counts.
        def relevance_score(item: tuple[Paper, int]) -> float:
            paper, rank_idx = item
            base = 1.0 / (1.0 + 0.08 * rank_idx)
            agreement_boost = 0.25 * max(0, len(paper.sources_hit) - 1)
            citation_boost = 0.05 * math.log1p(max(0, paper.citation_count or 0))
            return base + agreement_boost + citation_boost

        indexed.sort(key=relevance_score, reverse=True)

    return [p for p, _ in indexed[:limit]]
