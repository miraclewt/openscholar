"""Offline respx-mocked tests for OpenAlex, Crossref, arXiv, Europe PMC, and Unpaywall."""

import httpx
import respx

from openscholar_mcp.config import Settings
from openscholar_mcp.core.models import SearchFilter
from openscholar_mcp.core.rate_limit import AsyncRateLimiter
from openscholar_mcp.providers.arxiv import ArxivProvider, extract_arxiv_id
from openscholar_mcp.providers.crossref import CrossrefProvider, clean_jats_abstract
from openscholar_mcp.providers.europe_pmc import EuropePMCProvider
from openscholar_mcp.providers.openalex import OpenAlexProvider, reconstruct_abstract
from openscholar_mcp.providers.unpaywall import UnpaywallClient


def test_reconstruct_abstract_and_jats_strip() -> None:
    inverted = {"Lithium": [0], "batteries": [1, 4], "power": [2], "modern": [3]}
    assert reconstruct_abstract(inverted) == "Lithium batteries power modern batteries"
    assert reconstruct_abstract(None) is None
    assert (
        clean_jats_abstract("<jats:p>Hello &amp; <jats:italic>world</jats:italic>.</jats:p>")
        == "Hello & world ."
    )


def test_extract_arxiv_id() -> None:
    assert extract_arxiv_id("https://arxiv.org/abs/2401.12345v2") == "2401.12345v2"
    assert extract_arxiv_id("https://arxiv.org/pdf/2401.12345.pdf") == "2401.12345"
    assert extract_arxiv_id("arXiv:1706.03762") == "1706.03762"
    assert extract_arxiv_id("10.3390/en12345") is None


@respx.mock
async def test_openalex_search_and_journal_lookup() -> None:
    settings = Settings(email="test@example.edu", openalex_api_key="demo-key")
    limiter = AsyncRateLimiter(0.0)
    work_payload = {
        "results": [
            {
                "id": "https://openalex.org/W999",
                "doi": "https://doi.org/10.3390/en17010001",
                "display_name": "Solid State Batteries",
                "publication_year": 2024,
                "cited_by_count": 42,
                "abstract_inverted_index": {"Review": [0], "of": [1], "batteries": [2]},
                "referenced_works": ["https://openalex.org/W1", "https://openalex.org/W2"],
                "authorships": [
                    {
                        "author": {"display_name": "Alice Smith"},
                        "institutions": [{"display_name": "MIT"}],
                    }
                ],
                "primary_location": {
                    "landing_page_url": "https://www.mdpi.com/1996-1073/17/1/1",
                    "source": {
                        "display_name": "Energies",
                        "host_organization_name": "MDPI",
                        "issn_l": "1996-1073",
                        "issn": ["1996-1073"],
                    },
                },
                "open_access": {"is_oa": True, "oa_url": "https://www.mdpi.com/1996-1073/17/1/1"},
                "best_oa_location": {"pdf_url": "https://www.mdpi.com/1996-1073/17/1/1/pdf"},
                "biblio": {"volume": "17", "issue": "1", "first_page": "1", "last_page": "20"},
            }
        ]
    }
    source_payload = {
        "id": "https://openalex.org/S1980",
        "display_name": "Energies",
        "issn_l": "1996-1073",
        "issn": ["1996-1073"],
        "host_organization_name": "MDPI",
        "is_oa": True,
        "works_count": 50000,
        "cited_by_count": 400000,
        "summary_stats": {"2yr_mean_citedness": 3.1, "h_index": 150},
        "homepage_url": "https://www.mdpi.com/journal/energies",
    }
    works_route = respx.get("https://api.openalex.org/works").mock(
        return_value=httpx.Response(200, json=work_payload)
    )
    respx.get("https://api.openalex.org/sources/issn:1996-1073").mock(
        return_value=httpx.Response(200, json=source_payload)
    )

    async with httpx.AsyncClient() as client:
        provider = OpenAlexProvider(client, settings, limiter)
        papers = await provider.search(
            SearchFilter(query="battery", publisher="MDPI", year_from=2023, limit=5)
        )
        assert len(papers) == 1
        assert papers[0].doi == "10.3390/en17010001"
        assert papers[0].abstract == "Review of batteries"
        assert papers[0].source_ids["openalex"] == "W999"
        assert papers[0].pages == "1-20"
        req_url = str(works_route.calls[0].request.url)
        assert "P4310310987" in req_url
        assert "api_key=demo-key" in req_url

        journals = await provider.lookup_journal("19961073")
        assert len(journals) == 1
        assert journals[0].name == "Energies"
        assert journals[0].two_yr_mean_citedness == 3.1


@respx.mock
async def test_crossref_mdpi_prefix_routing() -> None:
    settings = Settings(email="test@example.edu")
    limiter = AsyncRateLimiter(0.0)
    payload = {
        "message": {
            "items": [
                {
                    "DOI": "10.3390/en17020010",
                    "title": ["Battery Recycling Advances"],
                    "author": [{"given": "Jane", "family": "Doe"}],
                    "published-online": {"date-parts": [[2024, 1, 15]]},
                    "container-title": ["Energies"],
                    "publisher": "MDPI AG",
                    "ISSN": ["1996-1073"],
                    "abstract": "<jats:p>Recycled &amp; clean cathodes.</jats:p>",
                    "is-referenced-by-count": 7,
                    "volume": "17",
                    "issue": "2",
                    "page": "10",
                    "URL": "https://www.mdpi.com/1996-1073/17/2/10",
                    "link": [
                        {
                            "URL": "https://www.mdpi.com/1996-1073/17/2/10/pdf",
                            "content-type": "application/pdf",
                        }
                    ],
                }
            ]
        }
    }
    route = respx.get("https://api.crossref.org/prefixes/10.3390/works").mock(
        return_value=httpx.Response(200, json=payload)
    )
    async with httpx.AsyncClient() as client:
        provider = CrossrefProvider(client, settings, limiter)
        papers = await provider.search(SearchFilter(query="battery", publisher="MDPI", limit=5))
    assert route.called
    assert len(papers) == 1
    assert papers[0].doi == "10.3390/en17020010"
    assert papers[0].is_open_access is True
    assert papers[0].abstract == "Recycled & clean cathodes."
    assert papers[0].pdf_url == "https://www.mdpi.com/1996-1073/17/2/10/pdf"


@respx.mock
async def test_arxiv_atom_parsing() -> None:
    xml_feed = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
      <entry>
        <id>http://arxiv.org/abs/2401.00001v1</id>
        <published>2024-01-02T00:00:00Z</published>
        <title>Graph Networks for Materials</title>
        <summary>  Novel GNN architecture for crystal energy prediction. </summary>
        <author><name>Lin Chen</name></author>
        <link href="http://arxiv.org/abs/2401.00001v1" rel="alternate" type="text/html"/>
        <link title="pdf" href="http://arxiv.org/pdf/2401.00001v1" rel="related" type="application/pdf"/>
      </entry>
    </feed>
    """
    respx.get("https://export.arxiv.org/api/query").mock(
        return_value=httpx.Response(200, text=xml_feed)
    )
    async with httpx.AsyncClient() as client:
        provider = ArxivProvider(client, AsyncRateLimiter(0.0))
        papers = await provider.search(SearchFilter(query="graph networks", year_from=2023))
    assert len(papers) == 1
    assert papers[0].source_ids["arxiv"] == "2401.00001v1"
    assert papers[0].is_open_access is True
    assert papers[0].pdf_url == "http://arxiv.org/pdf/2401.00001v1"


@respx.mock
async def test_europe_pmc_search() -> None:
    payload = {
        "resultList": {
            "result": [
                {
                    "pmid": "12345678",
                    "pmcid": "PMC999999",
                    "doi": "10.1038/s41586-024-00001-1",
                    "title": "Protein Folding Revisited.",
                    "pubYear": "2024",
                    "journalTitle": "Nature",
                    "abstractText": "Updated benchmarks.",
                    "citedByCount": 19,
                    "isOpenAccess": "Y",
                    "authorList": {"author": [{"fullName": "Max Mustermann"}]},
                    "journalInfo": {
                        "volume": "625",
                        "issue": "1",
                        "journal": {"issn": "0028-0836"},
                    },
                    "fullTextUrlList": {
                        "fullTextUrl": [
                            {
                                "availability": "Open access",
                                "documentStyle": "pdf",
                                "site": "Europe_PMC",
                                "url": "https://europepmc.org/articles/PMC999999?pdf=render",
                            }
                        ]
                    },
                }
            ]
        }
    }
    respx.get("https://www.ebi.ac.uk/europepmc/webservices/rest/search").mock(
        return_value=httpx.Response(200, json=payload)
    )
    async with httpx.AsyncClient() as client:
        provider = EuropePMCProvider(client, AsyncRateLimiter(0.0))
        papers = await provider.search(SearchFilter(query="protein folding"))
    assert len(papers) == 1
    assert papers[0].source_ids["pmcid"] == "PMC999999"
    assert papers[0].is_open_access is True
    assert papers[0].pdf_url == "https://europepmc.org/articles/PMC999999?pdf=render"


@respx.mock
async def test_unpaywall_with_and_without_email() -> None:
    async with httpx.AsyncClient() as client:
        no_email = UnpaywallClient(client, Settings(email=None), AsyncRateLimiter(0.0))
        assert no_email.is_configured is False
        assert await no_email.resolve_doi("10.1038/test") is None

        route = respx.get("https://api.unpaywall.org/v2/10.3390%2Fen1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "is_oa": True,
                    "oa_status": "gold",
                    "best_oa_location": {
                        "url": "https://www.mdpi.com/1",
                        "url_for_pdf": "https://www.mdpi.com/1/pdf",
                    },
                    "oa_locations": [
                        {
                            "host_type": "publisher",
                            "url_for_landing_page": "https://www.mdpi.com/1",
                            "url_for_pdf": "https://www.mdpi.com/1/pdf",
                            "version": "publishedVersion",
                            "license": "cc-by",
                        }
                    ],
                },
            )
        )
        with_email = UnpaywallClient(
            client, Settings(email="user@uni.edu"), AsyncRateLimiter(0.0)
        )
        res = await with_email.resolve_doi("10.3390/en1")
        assert route.called
        assert res is not None
        assert res["oa_status"] == "gold"
        assert res["best_pdf_url"] == "https://www.mdpi.com/1/pdf"
