"""Tests for CAS partition matching, quality scoring, Research Agent Engine, and Studio APIs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from starlette.testclient import TestClient

from openscholar_mcp.core.journal_tags import JournalTagMatcher, parse_cas_tier
from openscholar_mcp.core.models import PaperSummary, SearchResponse
from openscholar_mcp.studio.app import app, set_run_store
from openscholar_mcp.studio.llm_client import LLMConfig
from openscholar_mcp.studio.research_engine import (
    ResearchRunStore,
    execute_research_map,
    plan_research_run,
    score_paper_quality,
)


def test_cas_starter_and_custom_csv_overlay(tmp_path: Path) -> None:
    matcher = JournalTagMatcher(load_default_cas=True)
    assert matcher.count() >= 100
    assert "中科院1区 Top" in matcher.match(["2058-7546"], "Nature Energy")
    score_top, label_top = parse_cas_tier(["中科院1区 Top"])
    assert score_top == 100 and label_top == "中科院1区 Top"
    score_3, label_3 = parse_cas_tier(["中科院3区"])
    assert score_3 == 56 and label_3 == "中科院3区"

    csv_file = tmp_path / "cas_custom.csv"
    csv_file.write_text(
        "期刊名称,ISSN,大类分区,Top\nCustom Test Journal,1234-5678,2区,否\n",
        encoding="utf-8",
    )
    overlay = JournalTagMatcher(csv_file, load_default_cas=True)
    assert "中科院2区" in overlay.match(["1234-5678"], "Custom Test Journal")
    assert "中科院1区 Top" in overlay.match(["0028-0836"], "Nature")


def test_score_paper_quality_ranks_high_cas_and_recent_first() -> None:
    p_high = PaperSummary(
        doi="10.1000/high",
        title="High Impact Recent Paper",
        year=2025,
        venue="Nature Energy",
        citation_count=80,
        is_open_access=True,
        journal_tags=["中科院1区 Top"],
    )
    p_low = PaperSummary(
        doi="10.1000/low",
        title="Older Unranked Paper",
        year=2019,
        venue="Unknown Workshop",
        citation_count=1,
        is_open_access=False,
        journal_tags=[],
    )
    s_high, t_high = score_paper_quality(p_high, 2024, 2026, rank_pos=0, total_in_branch=10)
    s_low, t_low = score_paper_quality(p_low, 2024, 2026, rank_pos=8, total_in_branch=10)
    assert s_high > s_low + 35
    assert t_high == "中科院1区 Top"
    assert t_low is None


@pytest.mark.asyncio
async def test_plan_research_run_llm_and_keyless_fallback(tmp_path: Path) -> None:
    store = ResearchRunStore(tmp_path / "runs.db")

    # Keyless fallback
    run_fb = await plan_research_run("固态电池热失控", "fast", 2024, 2026, None, store)
    assert run_fb.stage == "checkpoint_queries"
    assert len(run_fb.queries) == 4
    loaded = await store.get(run_fb.run_id)
    assert loaded is not None and loaded.topic == "固态电池热失控"

    # Mocked OpenAI-compatible LLM JSON response
    def handler(_request: httpx.Request) -> httpx.Response:
        content = json.dumps(
            {
                "queries": [
                    {"name": "失效机理", "query": "solid state battery thermal runaway mechanism"},
                    {"name": "预警模型", "query": "battery thermal runaway prediction model"},
                ]
            },
            ensure_ascii=False,
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": f"```json\n{content}\n```"}}]})

    cfg = LLMConfig(provider="openai_compatible", base_url="https://api.example.com/v1", api_key="sk-test", model="m")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        run_llm = await plan_research_run("固态电池热失控", "fast", 2024, 2026, cfg, store, http_client=client)
    assert len(run_llm.queries) == 2
    assert run_llm.queries[0].name == "失效机理"


class _FakeAggregator:
    async def search_papers(self, search_filter: Any) -> SearchResponse:
        if "mechanism" in search_filter.query:
            papers = [
                PaperSummary(
                    doi="10.1000/mech1",
                    title="Thermal Runaway Mechanism in Sulfide Solid Electrolytes",
                    authors=["Zhang A"],
                    year=2025,
                    venue="Nature Energy",
                    citation_count=45,
                    is_open_access=True,
                    journal_tags=["中科院1区 Top"],
                    source_ids={"openalex": "W1"},
                ),
            ]
        else:
            papers = [
                PaperSummary(
                    doi="10.1000/pred1",
                    title="Physics-Informed Prediction of Battery Thermal Runaway",
                    authors=["Li B"],
                    year=2025,
                    venue="Applied Energy",
                    citation_count=30,
                    is_open_access=True,
                    journal_tags=["中科院1区 Top"],
                    source_ids={"openalex": "W2"},
                ),
            ]
        return SearchResponse(
            query=search_filter.query,
            total_returned=len(papers),
            papers=papers,
            sources_used=["openalex"],
        )

    async def explore_citations(self, identifier: str, direction: str = "citations", limit: int = 10) -> dict[str, Any]:
        if identifier in ("W1", "10.1000/mech1") and direction == "citations":
            return {
                "papers": [
                    {
                        "doi": "10.1000/pred1",
                        "title": "Physics-Informed Prediction of Battery Thermal Runaway",
                        "source_ids": {"openalex": "W2"},
                    }
                ],
                "warnings": [],
            }
        return {"papers": [], "warnings": []}

    async def get_paper_detail(self, identifier: str) -> None:
        return None


@pytest.mark.asyncio
async def test_execute_research_map_builds_branches_and_cross_links(tmp_path: Path) -> None:
    store = ResearchRunStore(tmp_path / "runs.db")
    run = await plan_research_run("solid state battery", "fast", 2024, 2026, None, store)
    # Trim to two deterministic sub-queries
    run.queries = run.queries[:2]
    fake_agg = _FakeAggregator()

    events = [ev async for ev in execute_research_map(run, fake_agg, store)]  # type: ignore[arg-type]
    map_ev = next(e for e in events if e["type"] == "map_ready")
    lm = map_ev["data"]["run"]["landscape_map"]
    assert len(lm["branches"]) == 2
    assert sum(len(b["papers"]) for b in lm["branches"]) == 2
    assert len(lm["links"]) == 1
    assert lm["links"][0]["source_paper_id"] == "doi:10.1000/pred1"
    assert lm["links"][0]["target_paper_id"] == "doi:10.1000/mech1"


def test_research_api_endpoints_and_cas_upload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    set_run_store(ResearchRunStore(tmp_path / "api_runs.db"))
    from openscholar_mcp import server as mcp_server

    monkeypatch.setattr(mcp_server, "get_aggregator", lambda: _FakeAggregator())
    # Patch _tag_matcher for health and upload test
    matcher_holder = {"matcher": JournalTagMatcher(load_default_cas=True)}
    fake_agg = _FakeAggregator()
    fake_agg._tag_matcher = matcher_holder["matcher"]  # type: ignore[attr-defined]
    monkeypatch.setattr(mcp_server, "get_aggregator", lambda: fake_agg)

    client = TestClient(app)

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["journal_tags_count"] >= 100

    r_plan = client.post("/api/research/plan", json={"topic": "battery safety", "mode": "fast", "year_from": 2024, "year_to": 2026})
    assert r_plan.status_code == 200
    run_id = r_plan.json()["run"]["run_id"]
    queries = r_plan.json()["run"]["queries"][:2]

    r_map = client.post(f"/api/research/{run_id}/build-map", json={"queries": queries})
    assert r_map.status_code == 200
    assert "event: map_ready" in r_map.text

    r_rev = client.post(f"/api/research/{run_id}/deliver", json={"action": "review"})
    assert r_rev.status_code == 200
    assert "文献横向对比表" in r_rev.json()["markdown"]

    r_cit = client.post(f"/api/research/{run_id}/deliver", json={"action": "citations", "format": "gbt7714"})
    assert r_cit.status_code == 200
    assert "formatted_text" in r_cit.json()

    r_up = client.post(
        "/api/upload-journal-tags",
        files={"file": ("cas.csv", b"issn,journal,tags\n9999-8888,Demo Journal,1\xe5\x8c\xba\n", "text/csv")},
    )
    assert r_up.status_code == 200
    assert r_up.json()["count"] >= 100

    set_run_store(None)
