"""Tests verifying FastMCP tool/prompt registration and end-to-end tool calls."""

from pathlib import Path

import httpx
import respx

from openscholar_mcp.config import Settings
from openscholar_mcp.core.aggregator import PaperAggregator
from openscholar_mcp.core.cache import SQLiteCache
from openscholar_mcp.core.rate_limit import RateLimiterRegistry
from openscholar_mcp.server import (
    export_citations,
    get_open_access_fulltext,
    get_paper_detail,
    group_meeting_ppt,
    literature_review,
    lookup_journal,
    mcp,
    search_papers,
    set_aggregator,
    verify_bibliography,
)


async def test_mcp_tools_and_prompts_registered() -> None:
    tools = await mcp.list_tools()
    tool_names = {t.name for t in tools}
    assert tool_names == {
        "search_papers",
        "get_paper_detail",
        "explore_citations",
        "export_citations",
        "get_open_access_fulltext",
        "lookup_journal",
        "prepare_meeting_dossier",
        "generate_meeting_pptx",
        "compile_meeting_pptx",
    }

    prompts = await mcp.list_prompts()
    prompt_names = {p.name for p in prompts}
    assert prompt_names == {"literature_review", "verify_bibliography", "group_meeting_ppt"}

    assert "literature review" in literature_review("solid state batteries").lower()
    assert "verify" in verify_bibliography("[1] Fake Paper 2025").lower()
    assert "prepare_meeting_dossier" in group_meeting_ppt("battery safety")


@respx.mock
async def test_server_end_to_end_tools(tmp_path: Path) -> None:
    respx.get("https://api.openalex.org/works").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    respx.get("https://api.openalex.org/works/https://doi.org/10.3390/en17010001").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "https://openalex.org/W42",
                "doi": "https://doi.org/10.3390/en17010001",
                "display_name": "Battery Modeling Study",
                "publication_year": 2024,
                "cited_by_count": 11,
                "authorships": [{"author": {"display_name": "Alice Smith"}}],
                "primary_location": {
                    "landing_page_url": "https://www.mdpi.com/1996-1073/17/1/1",
                    "source": {"display_name": "Energies", "host_organization_name": "MDPI"},
                },
                "open_access": {"is_oa": True, "oa_url": "https://www.mdpi.com/1996-1073/17/1/1"},
                "best_oa_location": {"pdf_url": "https://www.mdpi.com/1996-1073/17/1/1/pdf"},
            },
        )
    )
    respx.get("https://api.crossref.org/works/10.3390%2Fen17010001").mock(
        return_value=httpx.Response(404)
    )
    respx.get("https://www.ebi.ac.uk/europepmc/webservices/rest/search").mock(
        return_value=httpx.Response(200, json={"resultList": {"result": []}})
    )
    respx.get("https://api.crossref.org/prefixes/10.3390/works").mock(
        return_value=httpx.Response(
            200,
            json={
                "message": {
                    "items": [
                        {
                            "DOI": "10.3390/en17010001",
                            "title": ["Battery Modeling Study"],
                            "author": [{"given": "Alice", "family": "Smith"}],
                            "published-online": {"date-parts": [[2024, 1, 1]]},
                            "container-title": ["Energies"],
                            "publisher": "MDPI AG",
                        }
                    ]
                }
            },
        )
    )
    respx.get("https://api.openalex.org/sources").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "https://openalex.org/S1",
                        "display_name": "Energies",
                        "issn": ["1996-1073"],
                        "is_oa": True,
                    }
                ]
            },
        )
    )

    settings = Settings(cache_dir=tmp_path / "cache")
    limiters = RateLimiterRegistry(
        {"openalex": 0.0, "crossref": 0.0, "arxiv": 0.0, "europe_pmc": 0.0, "unpaywall": 0.0}
    )
    async with httpx.AsyncClient() as client:
        agg = PaperAggregator(
            settings,
            client=client,
            cache=SQLiteCache(settings.cache_db_path),
            rate_limiters=limiters,
        )
        set_aggregator(agg)
        try:
            search_res = await search_papers(query="battery", publisher="MDPI", limit=5)
            assert search_res["total_returned"] == 1

            detail_res = await get_paper_detail("10.3390/en17010001")
            assert detail_res["found"] is True
            assert detail_res["paper"]["title"] == "Battery Modeling Study"

            export_res = await export_citations(["10.3390/en17010001"], fmt="bibtex")
            assert export_res["count"] == 1
            assert "@article{" in export_res["citations"]

            oa_res = await get_open_access_fulltext("10.3390/en17010001")
            assert oa_res["is_open_access"] is True
            assert any("OPENSCHOLAR_EMAIL" in w for w in oa_res["warnings"])

            journal_res = await lookup_journal("Energies")
            assert journal_res["count"] == 1
            assert journal_res["journals"][0]["name"] == "Energies"
        finally:
            set_aggregator(None)
