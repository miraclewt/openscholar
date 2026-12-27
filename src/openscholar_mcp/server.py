"""FastMCP server exposing OpenScholar academic search tools and prompts."""

from __future__ import annotations

import argparse
import re
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import httpx
from mcp.server.mcpserver import MCPServer

from openscholar_mcp import __version__
from openscholar_mcp.config import get_settings
from openscholar_mcp.core.aggregator import PaperAggregator
from openscholar_mcp.core.models import SearchFilter, SortBy
from openscholar_mcp.core.pdf_extract import download_and_extract_oa_pdf
from openscholar_mcp.core.ppt_bridge import (
    InstitutionProfile,
    PPTMasterBridge,
    SlideSpec,
    default_institution_from_settings,
)
from openscholar_mcp.formatters.citations import export_papers

_aggregator: PaperAggregator | None = None


def get_aggregator() -> PaperAggregator:
    """Return the shared PaperAggregator instance (lazily constructed)."""
    global _aggregator
    if _aggregator is None:
        _aggregator = PaperAggregator(get_settings())
    return _aggregator


def set_aggregator(aggregator: PaperAggregator | None) -> None:
    """Override the shared PaperAggregator (useful for tests)."""
    global _aggregator
    _aggregator = aggregator


@asynccontextmanager
async def _lifespan(_server: MCPServer) -> AsyncIterator[None]:
    try:
        yield
    finally:
        global _aggregator
        if _aggregator is not None:
            await _aggregator.aclose()
            _aggregator = None


mcp = MCPServer(
    "OpenScholar MCP",
    version=__version__,
    instructions=(
        "Cross-disciplinary academic paper search, citation snowballing, open-access full-text "
        "lookup, journal metrics, and verified BibTeX/RIS/GB/T 7714/APA citation export. "
        "Always start with search_papers (lightweight summaries) and fetch get_paper_detail "
        "only for shortlisted papers to preserve context."
    ),
    lifespan=_lifespan,
)


@mcp.tool()
async def search_papers(
    query: str,
    sources: list[str] | Literal["auto"] = "auto",
    publisher: str | None = None,
    journal: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    min_citations: int | None = None,
    open_access_only: bool = False,
    sort_by: SortBy = "relevance",
    limit: int = 10,
) -> dict[str, Any]:
    """Search academic papers across OpenAlex, Crossref, arXiv, and Europe PMC.

    Returns compact summaries (no full abstract) deduplicated by DOI and normalized title.

    Args:
        query: Search keywords or topic query.
        sources: "auto" (recommended) or list from ["openalex", "crossref", "arxiv", "europe_pmc"].
        publisher: Optional publisher filter, e.g. "MDPI", "IEEE", "Elsevier", "Springer",
            "Nature", "Wiley", "ACM", "ACS", "PLOS", "Frontiers", "Taylor & Francis".
        journal: Optional journal name or ISSN (e.g. "1996-1073" or "Energies").
        year_from: Earliest publication year (inclusive).
        year_to: Latest publication year (inclusive).
        min_citations: Minimum citation count filter.
        open_access_only: When True, return only open-access papers.
        sort_by: One of "relevance", "citations", or "date".
        limit: Number of results to return (1-25, default 10).
    """
    clamped_limit = max(1, min(limit, 25))
    search_filter = SearchFilter(
        query=query,
        sources=sources,
        publisher=publisher,
        journal=journal,
        year_from=year_from,
        year_to=year_to,
        min_citations=min_citations,
        open_access_only=open_access_only,
        sort_by=sort_by,
        limit=clamped_limit,
    )
    response = await get_aggregator().search_papers(search_filter)
    return response.model_dump()


@mcp.tool()
async def get_paper_detail(identifier: str) -> dict[str, Any]:
    """Fetch full metadata for a single paper by DOI, OpenAlex ID, arXiv ID, PMID, or PMCID.

    Includes complete abstract, all authors & affiliations, volume/issue/pages, OA links,
    and any locally configured custom journal tags.
    """
    paper = await get_aggregator().get_paper_detail(identifier)
    if paper is None:
        return {"found": False, "identifier": identifier, "paper": None}
    return {"found": True, "identifier": identifier, "paper": paper.model_dump()}


@mcp.tool()
async def explore_citations(
    identifier: str,
    direction: Literal["citations", "references", "related"] = "citations",
    limit: int = 10,
) -> dict[str, Any]:
    """Snowball around a seed paper via OpenAlex citation graph.

    Args:
        identifier: Seed paper DOI, OpenAlex ID (W...), or PMID.
        direction: "citations" (papers citing it), "references" (papers it cites),
            or "related" (algorithmically related works).
        limit: Maximum papers to return (1-25, default 10).
    """
    clamped_limit = max(1, min(limit, 25))
    return await get_aggregator().explore_citations(
        identifier=identifier,
        direction=direction,
        limit=clamped_limit,
    )


@mcp.tool()
async def export_citations(
    identifiers: list[str],
    fmt: Literal["bibtex", "ris", "gbt7714", "apa"] = "bibtex",
) -> dict[str, Any]:
    """Export verified citations for one or more papers using real upstream metadata.

    Args:
        identifiers: List of DOIs, OpenAlex IDs, arXiv IDs, PMIDs, or PMCIDs.
        fmt: Citation style: "bibtex", "ris", "gbt7714", or "apa".
    """
    aggregator = get_aggregator()
    papers = []
    missing: list[str] = []
    for ident in identifiers:
        paper = await aggregator.get_paper_detail(ident)
        if paper is None:
            missing.append(ident)
        else:
            papers.append(paper)
    formatted = export_papers(papers, fmt=fmt) if papers else ""
    return {
        "format": fmt,
        "count": len(papers),
        "citations": formatted,
        "not_found": missing,
    }


@mcp.tool()
async def get_open_access_fulltext(identifier: str) -> dict[str, Any]:
    """Locate legal open-access PDF/HTML links via Unpaywall, arXiv, Europe PMC, and OpenAlex.

    Set OPENSCHOLAR_EMAIL to enable Unpaywall DOI resolution.
    """
    return await get_aggregator().get_open_access_fulltext(identifier)


@mcp.tool()
async def lookup_journal(query: str) -> dict[str, Any]:
    """Look up journal metadata and open metrics (OA status, 2yr mean citedness, h-index).

    Also attaches custom tags if OPENSCHOLAR_JOURNAL_TAGS_PATH is configured.

    Args:
        query: Journal title (e.g. "Energies", "Nature") or ISSN (e.g. "1996-1073").
    """
    return await get_aggregator().lookup_journal(query)


def _safe_filename(raw: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", raw).strip("_")[:60] or "paper"


@mcp.tool()
async def prepare_meeting_dossier(
    identifiers: list[str],
    topic: str,
    mode: Literal["paper_reading", "literature_review"] = "paper_reading",
    output_dir: str | None = None,
    download_oa_pdfs: bool = True,
) -> dict[str, Any]:
    """Prepare structured research context (in-memory by default — zero clutter on disk).

    Fetches verified metadata, optionally downloads legal OA PDFs into a temp dir to extract
    text via MIT/BSD pypdf, builds a comparison table, and appends verified GB/T 7714 & BibTeX.
    Pass output_dir only if you explicitly want to persist source.md and downloaded PDFs.

    Args:
        identifiers: List of DOIs, arXiv IDs, OpenAlex IDs, PMIDs, or PMCIDs.
        topic: Title/topic of the group meeting presentation.
        mode: "paper_reading" (deep dive on 1-2 papers) or "literature_review" (multi-paper).
        output_dir: Optional directory to save files; when omitted, nothing is left on disk.
        download_oa_pdfs: When True, attempts to download legal OA PDFs for text extraction.
    """
    aggregator = get_aggregator()
    settings = get_settings()
    bridge = PPTMasterBridge(settings)

    papers = []
    missing: list[str] = []
    warnings: list[str] = []
    for ident in identifiers:
        paper = await aggregator.get_paper_detail(ident)
        if paper is None:
            missing.append(ident)
        else:
            papers.append(paper)

    if not papers:
        return {
            "success": False,
            "error": "No papers could be resolved from the provided identifiers.",
            "not_found": missing,
        }

    target_dir = Path(output_dir) if output_dir else None
    extracted_pdfs: dict[str, dict[str, Any]] = {}

    async def _fetch_pdfs(pdf_dir: Path) -> None:
        async with httpx.AsyncClient(
            timeout=30.0,
            follow_redirects=True,
            trust_env=True,
            headers={"User-Agent": settings.user_agent},
            proxy=settings.proxy,
        ) as pdf_client:
            for paper in papers:
                ident = (
                    paper.doi
                    or paper.source_ids.get("arxiv")
                    or paper.source_ids.get("openalex")
                    or "paper"
                )
                pdf_url = paper.pdf_url
                if not pdf_url:
                    oa_info = await aggregator.get_open_access_fulltext(ident)
                    pdf_url = oa_info.get("best_pdf_url")
                if not pdf_url:
                    warnings.append(f"{ident}: no direct OA PDF URL available (abstract only)")
                    continue
                dest = pdf_dir / f"{_safe_filename(ident)}.pdf"
                try:
                    extracted = await download_and_extract_oa_pdf(
                        pdf_client,
                        pdf_url=pdf_url,
                        dest_path=dest,
                        max_pages=10,
                        max_chars=12000,
                    )
                    extracted_pdfs[ident] = extracted
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"{ident}: OA PDF skipped ({type(exc).__name__}: {exc})")

    if download_oa_pdfs:
        if target_dir is not None:
            papers_dir = target_dir / "papers"
            papers_dir.mkdir(parents=True, exist_ok=True)
            await _fetch_pdfs(papers_dir)
        else:
            with tempfile.TemporaryDirectory(prefix="openscholar_pdfs_") as tmp_dir:
                await _fetch_pdfs(Path(tmp_dir))

    dossier = bridge.prepare_meeting_dossier(
        papers=papers,
        topic=topic,
        mode=mode,
        output_dir=target_dir,
        extracted_pdfs=extracted_pdfs,
    )
    dossier["not_found"] = missing
    dossier["warnings"] = warnings
    dossier["pdf_summaries"] = [
        {
            "id": k,
            "pages_extracted": v["pages_extracted"],
            "total_pages": v["total_pages"],
            "file_size_bytes": v["file_size_bytes"],
        }
        for k, v in extracted_pdfs.items()
    ]
    return dossier


@mcp.tool()
async def generate_meeting_pptx(
    output_path: str,
    slides: list[dict[str, Any]],
    template: str = "grant_defense",
    include_notes: bool = True,
    institution: dict[str, Any] | None = None,
    keep_intermediate_dir: str | None = None,
) -> dict[str, Any]:
    """Generate ONE clean, native editable academic .pptx with restrained scientific styling.

    Supports universal university branding (logo slot, motto, custom primary color) and full
    academic deck structure: cover, toc, section, pillars, bullets, two_column, comparison_table
    (native PowerPoint table), roadmap, references, and closing.

    All intermediate files run inside an ephemeral temp directory and are automatically removed.

    Args:
        output_path: Final .pptx file path to produce.
        slides: Ordered list of SlideSpec dicts.
        template: Built-in ppt-master deck template name (default: "grant_defense").
        include_notes: Embed presenter speaker notes into the compiled .pptx.
        institution: Optional dict overriding env defaults (university, department, motto,
            logo_path, show_logo_placeholder, primary_color, presenter, advisor, contact).
        keep_intermediate_dir: Optional directory to keep SVGs/reports for debugging.
    """
    specs = [SlideSpec.model_validate(item) for item in slides]
    if not specs:
        raise ValueError("At least one slide is required.")
    settings = get_settings()
    base_inst = default_institution_from_settings(settings)
    if institution:
        merged = {**base_inst.model_dump(), **{k: v for k, v in institution.items() if v is not None}}
        inst_profile = InstitutionProfile.model_validate(merged)
    else:
        inst_profile = base_inst

    bridge = PPTMasterBridge(settings)
    return bridge.build_pptx(
        slides=specs,
        output_path=Path(output_path),
        template=template,
        include_notes=include_notes,
        institution=inst_profile,
        keep_intermediate_dir=Path(keep_intermediate_dir) if keep_intermediate_dir else None,
    )


@mcp.tool()
async def compile_meeting_pptx(
    project_dir: str,
    include_notes: bool = True,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Compile custom SVGs in <project_dir>/svg_output/ into a native editable .pptx.

    Useful when an AI agent authored bespoke SVGs following ppt-master's SKILL.md rules.
    """
    bridge = PPTMasterBridge(get_settings())
    return bridge.compile_pptx(
        Path(project_dir),
        output_path=Path(output_path) if output_path else None,
        include_notes=include_notes,
    )


@mcp.prompt()
def literature_review(topic: str, year_from: int = 2021) -> str:
    """Guide a systematic literature review workflow using verified OpenScholar tools."""
    return (
        f"Conduct a concise, verified literature review on: '{topic}' (prioritizing >= {year_from}).\n"
        "Follow these steps strictly:\n"
        "1. Call search_papers with sort_by='citations' to find foundational/highly-cited works.\n"
        f"2. Call search_papers with year_from={year_from} and sort_by='date' for recent advances.\n"
        "3. Pick 2-3 key seed papers and call explore_citations (both 'references' and 'citations').\n"
        "4. Call get_paper_detail only on the top 5-8 shortlisted papers to read their abstracts.\n"
        "5. Synthesize themes, open challenges, and research gaps citing real DOIs only.\n"
        "6. Call export_citations (fmt='bibtex' or 'gbt7714') for all cited papers at the end."
    )


@mcp.prompt()
def verify_bibliography(references_text: str) -> str:
    """Verify a pasted list of bibliography entries against real upstream records."""
    return (
        "Verify every bibliography entry below against real academic metadata.\n"
        "For each entry:\n"
        "1. If a DOI/arXiv ID/PMID is present, call get_paper_detail directly.\n"
        "2. Otherwise, call search_papers using the title and first author.\n"
        "3. Report whether each reference is VERIFIED, MISMATCHED (list exact discrepancies in "
        "authors/year/venue/DOI), or NOT FOUND (possibly hallucinated).\n"
        "4. Offer corrected citations via export_citations for all verified entries.\n\n"
        f"References to verify:\n{references_text}"
    )


@mcp.prompt()
def group_meeting_ppt(
    topic: str,
    identifiers: str = "",
    slides_count: int = 9,
) -> str:
    """End-to-end prompt guiding paper search -> single clean native editable academic PPTX."""
    id_hint = (
        f"Start with these provided paper IDs: {identifiers}."
        if identifiers.strip()
        else "First call search_papers to select 2-5 high-value, recent papers on the topic."
    )
    return (
        f"Create a crisp {slides_count}-slide minimalist academic group-meeting deck on: '{topic}'.\n"
        f"{id_hint}\n"
        "Color discipline: keep ONE primary university color + white/neutral gray; use subtle "
        "crimson emphasis (right_emphasis=True) ONLY for limitations/research gaps.\n"
        "Follow this exact workflow:\n"
        "1. Call prepare_meeting_dossier with output_dir omitted (in-memory, zero clutter on disk).\n"
        "2. Read the returned source_markdown (abstracts, extracted OA PDF excerpts, verified citations).\n"
        "3. Structure the deck cleanly: cover (university/motto/logo slot + 3 summary cards) -> "
        "toc -> pillars (background & scientific question) -> two_column (two-paper comparison) -> "
        "comparison_table (native PowerPoint table) -> two_column (findings vs limitations with "
        "right_emphasis=True) -> roadmap (4-step action flow) -> references (GB/T 7714) -> "
        "closing (logo slot, university, motto, presenter/advisor/contact).\n"
        "4. Call generate_meeting_pptx with an explicit output_path ending in .pptx and natural "
        "speaker notes on every slide (leaves ONLY the single .pptx file on disk).\n"
        "5. Report the final .pptx path and summary."
    )


def main() -> None:
    """CLI entrypoint for openscholar-mcp."""
    parser = argparse.ArgumentParser(
        prog="openscholar-mcp",
        description="Cross-disciplinary academic paper search MCP server.",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
        help="MCP transport protocol (default: stdio).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind host for streamable-http transport (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Bind port for streamable-http transport (default: 8000).",
    )
    args = parser.parse_args()

    if args.transport == "streamable-http":
        mcp.run(transport="streamable-http", host=args.host, port=args.port)
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
