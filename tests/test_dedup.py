"""Unit tests for DOI normalization, deduplication, merging, and ranking."""

from openscholar_mcp.core.dedup import deduplicate_and_rank, merge_papers, normalize_title
from openscholar_mcp.core.models import Author, Paper, normalize_doi, normalize_issn


def test_normalize_doi_variants() -> None:
    assert normalize_doi("https://doi.org/10.3390/EN123456") == "10.3390/en123456"
    assert normalize_doi("http://dx.doi.org/10.1038/s41586-020-2649-2.") == "10.1038/s41586-020-2649-2"
    assert normalize_doi("DOI: 10.1109/TPAMI.2024.1") == "10.1109/tpami.2024.1"
    assert normalize_doi("   ") is None
    assert normalize_doi(None) is None


def test_normalize_issn() -> None:
    assert normalize_issn("19961073") == "1996-1073"
    assert normalize_issn("0028-083x") == "0028-083X"
    assert normalize_issn("invalid") is None


def test_normalize_title() -> None:
    assert (
        normalize_title("Lithium-Ion Battery: A Review!")
        == "lithium ion battery a review"
    )


def test_merge_papers_prefers_richest_fields() -> None:
    p1 = Paper(
        doi="10.3390/en17010001",
        title="Short Title",
        authors=[Author(name="Alice Smith")],
        year=2024,
        abstract="Brief.",
        citation_count=5,
        source_ids={"crossref": "10.3390/en17010001"},
        sources_hit=["crossref"],
    )
    p2 = Paper(
        doi="10.3390/en17010001",
        title="Short Title: Extended Subtitle",
        authors=[Author(name="Alice Smith"), Author(name="Bob Jones")],
        year=2024,
        venue="Energies",
        publisher="MDPI",
        abstract="A much longer and more informative abstract for testing merges.",
        citation_count=12,
        is_open_access=True,
        oa_url="https://www.mdpi.com/1996-1073/17/1/1",
        pdf_url="https://www.mdpi.com/1996-1073/17/1/1/pdf",
        source_ids={"openalex": "W123456"},
        sources_hit=["openalex"],
    )
    merged = merge_papers(p1, p2)
    assert merged.title == "Short Title: Extended Subtitle"
    assert len(merged.authors) == 2
    assert merged.citation_count == 12
    assert merged.abstract == p2.abstract
    assert merged.is_open_access is True
    assert merged.pdf_url == p2.pdf_url
    assert set(merged.sources_hit) == {"crossref", "openalex"}
    assert merged.source_ids["openalex"] == "W123456"
    assert merged.source_ids["crossref"] == "10.3390/en17010001"


def test_deduplicate_by_doi_and_title_with_filters() -> None:
    p_a = Paper(
        doi="https://doi.org/10.3390/en1",
        title="Battery Thermal Management",
        year=2023,
        citation_count=10,
        is_open_access=True,
        sources_hit=["openalex"],
    )
    p_b = Paper(
        doi="10.3390/en1",
        title="Battery Thermal Management",
        year=2023,
        citation_count=14,
        is_open_access=False,
        sources_hit=["crossref"],
    )
    p_c = Paper(
        doi=None,
        title="Battery thermal management!",
        year=2024,
        citation_count=2,
        is_open_access=True,
        sources_hit=["arxiv"],
    )
    p_d = Paper(
        doi="10.1000/other",
        title="Closed Access Survey",
        year=2025,
        citation_count=50,
        is_open_access=False,
        sources_hit=["openalex"],
    )

    deduped = deduplicate_and_rank([p_a, p_b, p_c, p_d], sort_by="citations", limit=10)
    assert len(deduped) == 2
    assert deduped[0].doi == "10.1000/other"
    assert deduped[1].doi == "10.3390/en1"
    assert deduped[1].citation_count == 14
    assert set(deduped[1].sources_hit) == {"openalex", "crossref", "arxiv"}

    oa_only = deduplicate_and_rank(
        [p_a, p_b, p_c, p_d],
        open_access_only=True,
        min_citations=5,
        limit=10,
    )
    assert len(oa_only) == 1
    assert oa_only[0].doi == "10.3390/en1"
