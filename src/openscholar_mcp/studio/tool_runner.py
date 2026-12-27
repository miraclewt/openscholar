"""In-process MCP tool definitions and executor for OpenScholar Studio."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from openscholar_mcp import server as mcp_server
from openscholar_mcp.studio.llm_client import ToolDefinition


def _default_exports_dir() -> Path:
    if getattr(sys, "frozen", False):
        return (Path.home() / "Documents" / "OpenScholarStudio" / "outputs").resolve()
    return Path("demo_output").resolve()


EXPORTS_DIR = _default_exports_dir()


def get_studio_tools() -> list[ToolDefinition]:
    """Return JSON Schema tool definitions for the OpenScholar MCP capabilities."""
    return [
        ToolDefinition(
            name="search_papers",
            description=(
                "Across-disciplinary academic paper search across OpenAlex, Crossref (including MDPI), "
                "arXiv, and Europe PMC with deduplication and journal quality tags."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search topic or keywords."},
                    "limit": {"type": "integer", "description": "Max results (1-25). Default 8."},
                    "year_from": {"type": "integer", "description": "Filter publication year >= year_from."},
                    "year_to": {"type": "integer", "description": "Filter publication year <= year_to."},
                    "mdpi_only": {"type": "boolean", "description": "Restrict Crossref to MDPI (10.3390)."},
                    "open_access_only": {"type": "boolean", "description": "Keep only open-access papers."},
                    "sources": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional source list: openalex, crossref, arxiv, europe_pmc.",
                    },
                },
                "required": ["query"],
            },
        ),
        ToolDefinition(
            name="get_paper_detail",
            description="Fetch verified metadata and abstract by DOI, arXiv ID, or OpenAlex ID.",
            parameters={
                "type": "object",
                "properties": {
                    "identifier": {"type": "string", "description": "DOI, arXiv ID, or OpenAlex ID."}
                },
                "required": ["identifier"],
            },
        ),
        ToolDefinition(
            name="explore_citations",
            description="Explore references and citing papers for snowball literature review.",
            parameters={
                "type": "object",
                "properties": {
                    "identifier": {"type": "string", "description": "DOI or OpenAlex ID."},
                    "direction": {
                        "type": "string",
                        "enum": ["both", "references", "citations"],
                        "description": "Citation graph direction.",
                    },
                    "limit": {"type": "integer", "description": "Max items per direction (1-20)."},
                },
                "required": ["identifier"],
            },
        ),
        ToolDefinition(
            name="export_citations",
            description="Export verified citations for identifiers in bibtex, ris, gbt7714, or apa format.",
            parameters={
                "type": "object",
                "properties": {
                    "identifiers": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of DOIs or arXiv IDs.",
                    },
                    "format": {
                        "type": "string",
                        "enum": ["gbt7714", "bibtex", "ris", "apa"],
                        "description": "Citation output format.",
                    },
                },
                "required": ["identifiers"],
            },
        ),
        ToolDefinition(
            name="get_open_access_fulltext",
            description="Download and extract plain text from an open-access PDF (e.g. arXiv, MDPI, Europe PMC).",
            parameters={
                "type": "object",
                "properties": {
                    "identifier": {"type": "string", "description": "DOI, arXiv ID, or direct PDF URL."}
                },
                "required": ["identifier"],
            },
        ),
        ToolDefinition(
            name="lookup_journal",
            description="Look up journal metrics, ISSN, publisher, and OA status by journal title or ISSN.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Journal name or ISSN."}
                },
                "required": ["query"],
            },
        ),
        ToolDefinition(
            name="generate_meeting_pptx",
            description=(
                "Compile a single clean 16:9 academic .pptx file with Tsinghua-style layout, "
                "Beamer progress bar, native three-line table (三线表), and speaker notes."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "output_path": {
                        "type": "string",
                        "description": "Filename or path ending in .pptx (e.g. demo_output/report.pptx).",
                    },
                    "slides": {
                        "type": "array",
                        "description": "Ordered list of SlideSpec dicts (cover, toc, pillars, two_column, comparison_table, references, closing).",
                        "items": {
                            "type": "object",
                            "properties": {
                                "layout": {
                                    "type": "string",
                                    "enum": [
                                        "cover",
                                        "toc",
                                        "section",
                                        "pillars",
                                        "bullets",
                                        "two_column",
                                        "comparison_table",
                                        "roadmap",
                                        "references",
                                        "closing",
                                    ],
                                },
                                "title": {"type": "string"},
                                "subtitle": {"type": "string"},
                                "author": {"type": "string"},
                                "date": {"type": "string"},
                                "contact_info": {"type": "string"},
                                "toc_items": {"type": "array", "items": {"type": "object"}},
                                "cards": {"type": "array", "items": {"type": "object"}},
                                "bullets": {"type": "array", "items": {"type": "string"}},
                                "left_title": {"type": "string"},
                                "left_bullets": {"type": "array", "items": {"type": "string"}},
                                "right_title": {"type": "string"},
                                "right_bullets": {"type": "array", "items": {"type": "string"}},
                                "right_emphasis": {"type": "boolean"},
                                "table_headers": {"type": "array", "items": {"type": "string"}},
                                "table_rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
                                "column_widths": {"type": "array", "items": {"type": "number"}},
                                "notes": {"type": "string"},
                            },
                            "required": ["layout", "title"],
                        },
                    },
                    "institution": {
                        "type": "object",
                        "description": "Optional university branding overrides (university, primary_color, motto, presenter, advisor, contact).",
                    },
                },
                "required": ["output_path", "slides"],
            },
        ),
    ]


def _resolve_safe_pptx_path(raw_path: str | None) -> Path:
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    name = Path(raw_path or "academic_report.pptx").name
    if not name.lower().endswith(".pptx"):
        name += ".pptx"
    return (EXPORTS_DIR / name).resolve()


async def execute_studio_tool(
    name: str,
    arguments: dict[str, Any],
    institution_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute one OpenScholar MCP tool in-process and return JSON-serializable dict."""
    try:
        if name == "search_papers":
            return await mcp_server.search_papers(**arguments)
        if name == "get_paper_detail":
            return await mcp_server.get_paper_detail(**arguments)
        if name == "explore_citations":
            return await mcp_server.explore_citations(**arguments)
        if name == "export_citations":
            return await mcp_server.export_citations(**arguments)
        if name == "get_open_access_fulltext":
            return await mcp_server.get_open_access_fulltext(**arguments)
        if name == "lookup_journal":
            return await mcp_server.lookup_journal(**arguments)
        if name == "generate_meeting_pptx":
            args = dict(arguments)
            args["output_path"] = str(_resolve_safe_pptx_path(args.get("output_path")))
            if institution_override:
                merged_inst = {
                    **{k: v for k, v in institution_override.items() if v is not None},
                    **(args.get("institution") or {}),
                }
                if merged_inst.get("logo_path") == "bundled:tsinghua":
                    merged_inst.pop("logo_path", None)
                args["institution"] = merged_inst
            result = await mcp_server.generate_meeting_pptx(**args)
            pptx_name = Path(result["pptx_path"]).name
            result["download_url"] = f"/api/download/{pptx_name}"
            return result
        return {"error": f"Unknown tool: {name}"}
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc), "tool": name}
