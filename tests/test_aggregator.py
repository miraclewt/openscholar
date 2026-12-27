"""Offline tests for PaperAggregator concurrency, dedup, caching, and graceful degradation."""

from pathlib import Path

import httpx
import respx

from openscholar_mcp.config import Settings
from openscholar_mcp.core.aggregator import PaperAggregator
from openscholar_mcp.core.cache import SQLiteCache
from openscholar_mcp.core.models import SearchFilter
from openscholar_mcp.core.rate_limit import RateLimiterRegistry


@respx.mock
async def test_aggregator_deduplicates_and_degrades_gracefully(tmp_path: Path) -> None:
    openalex_route = respx.get("https://api.openalex.org/works").mock(
        return_value=httpx.Response(429, json={"error": "rate limit"})
    )
    crossref_route = respx.get("https://api.crossref.org/prefixes/10.3390/works").mock(
        return_value=httpx.Response(
            200,
            json={
                "message": {
                    "items": [
                        {
                            "DOI": "10.3390/en17050005",
                            "title": ["Sodium Ion Batteries Review"],
                            "author": [{"given": "Wei", "family": "Zhang"}],
                            "published-online": {"date-parts": [[2024, 3, 1]]},
                            "container-title": ["Energies"],
                            "publisher": "MDPI AG",
                            "ISSN": ["1996-1073"],
                            "is-referenced-by-count": 8,
                            "URL": "https://www.mdpi.com/1996-1073/17/5/5",
                        }
                    ]
                }
            },
        )
    )
    csv_tags = tmp_path / "journals.csv"
    csv_tags.write_text("issn,journal,tags\n1996-1073,Energies,JCR Q3;OA\n", encoding="utf-8")

    settings = Settings(cache_dir=tmp_path / "cache", journal_tags_path=csv_tags)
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
        res = await agg.search_papers(
            SearchFilter(query="sodium ion battery", publisher="MDPI", limit=5)
        )
        # Second identical call should hit SQLite cache and not re-call Crossref
        res2 = await agg.search_papers(
            SearchFilter(query="sodium ion battery", publisher="MDPI", limit=5)
        )

    assert openalex_route.called
    assert crossref_route.call_count == 1
    assert res.total_returned == 1
    assert res.sources_used == ["crossref"]
    assert any("openalex:" in w for w in res.warnings)
    assert res.papers[0].doi == "10.3390/en17050005"
    assert res.papers[0].journal_tags == ["JCR Q3", "OA"]
    assert res2.total_returned == 1


@respx.mock
async def test_lookup_journal_falls_back_to_crossref_on_openalex_429(tmp_path: Path) -> None:
    respx.get("https://api.openalex.org/sources").mock(
        return_value=httpx.Response(429, json={"error": "Rate limit exceeded"})
    )
    crossref_journals_route = respx.get("https://api.crossref.org/journals").mock(
        return_value=httpx.Response(
            200,
            json={
                "message": {
                    "items": [
                        {
                            "title": "Energies",
                            "publisher": "MDPI AG",
                            "ISSN": ["1996-1073"],
                            "counts": {"total-dois": 64705},
                        }
                    ]
                }
            },
        )
    )
    csv_tags = tmp_path / "journals.csv"
    csv_tags.write_text("issn,journal,tags\n1996-1073,Energies,JCR Q3;MDPI\n", encoding="utf-8")

    settings = Settings(cache_dir=tmp_path / "cache", journal_tags_path=csv_tags)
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
        res = await agg.lookup_journal("Energies")

    assert crossref_journals_route.called
    assert res["source"] == "crossref"
    assert res["count"] == 1
    assert res["journals"][0]["name"] == "Energies"
    assert res["journals"][0]["works_count"] == 64705
    assert res["journals"][0]["custom_tags"] == ["JCR Q3", "MDPI"]
    assert any("OPENSCHOLAR_OPENALEX_API_KEY" in w for w in res["warnings"])


@respx.mock
async def test_explore_citations_degrades_gracefully_on_429(tmp_path: Path) -> None:
    respx.get("https://api.openalex.org/works/https://doi.org/10.3390/en17050005").mock(
        return_value=httpx.Response(429, json={"error": "Rate limit exceeded"})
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
        res = await agg.explore_citations("10.3390/en17050005", direction="citations", limit=5)

    assert res["total_returned"] == 0
    assert res["papers"] == []
    assert any("OPENSCHOLAR_OPENALEX_API_KEY" in w for w in res["warnings"])
