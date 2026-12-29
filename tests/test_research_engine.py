"""Tests for CAS partition matching, quality scoring, Research Agent Engine, and Studio APIs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from starlette.testclient import TestClient

from openscholar_mcp.config import Settings
from openscholar_mcp.core.journal_tags import JournalTagMatcher, parse_cas_tier
from openscholar_mcp.core.models import PaperSummary, SearchResponse
from openscholar_mcp.studio import research_engine as research_engine_mod
from openscholar_mcp.studio import tool_runner
from openscholar_mcp.studio.app import app, set_run_store
from openscholar_mcp.studio.llm_client import LLMConfig
from openscholar_mcp.studio.research_engine import (
    LandscapeMap,
    MapBranch,
    MapPaperNode,
    PaperAnalysis,
    ResearchRun,
    ResearchRunStore,
    _build_research_pptx_slides,
    _build_review_markdown,
    _format_ppt_reference,
    _paginate_references,
    _visual_width_units,
    deliver_from_run,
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


def _make_long_english_research_run() -> ResearchRun:
    topic = (
        "Multiscale Thermal Runaway Mechanisms, Physics-Informed Early Warning, "
        "and Interfacial Stability in Next-Generation Solid-State Lithium-Ion Batteries"
    )
    branch_defs = [
        (
            "b1",
            "Electrochemical-Thermal-Mechanical Coupled Modeling and Multiphysics Simulation",
            "待解决：跨尺度电化学-热-力耦合建模在极端低温快充及高倍率老化工况下的参数辨识与在线泛化能力仍严重不足",
        ),
        (
            "b2",
            "Physics-Informed Machine Learning and Deep Neural Networks for Thermal Runaway Warning",
            "待解决：物理信息神经网络在跨化学体系迁移、极早期微短路特征提取及实车低算力边缘端实时部署方面缺乏统一公开基准",
        ),
        (
            "b3",
            "Solid-State Electrolyte Interfacial Stability and Dendrite Suppression Mechanisms",
            "待解决：硫化物固态电解质与高镍正极/锂金属负极界面副反应演化机制及长循环体积膨胀应力调控尚缺乏原位定量表征",
        ),
        (
            "b4",
            "Standardized Abuse Testing Benchmarks and Safety Mitigation Engineering Strategies",
            "待解决：模组级热失控蔓延阻隔材料在轻量化约束下的多工况安全验证与全生命周期可靠性评估体系尚未形成行业标准",
        ),
    ]
    branches: list[MapBranch] = []
    idx = 1
    for bid, bname, gnote in branch_defs:
        count = 2 if idx <= 4 else 1
        papers: list[MapPaperNode] = []
        for _ in range(count):
            doi = f"10.1038/s41560-025-{idx:05d}-x"
            papers.append(
                MapPaperNode(
                    id=f"doi:{doi}",
                    doi=doi,
                    title=(
                        "Multiscale Coupled Electrochemical Thermal Mechanical Degradation and Early "
                        "Thermal Runaway Warning in High-Energy-Density Sulfide All-Solid-State "
                        f"Lithium Metal Batteries Under Extreme Operating Conditions Part {idx}"
                    ),
                    short_title=(
                        "Multiscale Electrochemical-Thermal-Mechanical Coupled Degradation and "
                        f"Thermal Runaway Warning Study {idx}"
                    ),
                    authors=[f"Christopher Alexander Richardson-{idx}", "Wei Zhang"],
                    year=2025,
                    venue="Journal of Power Sources and Electrochemical Energy Storage Engineering Reviews",
                    cas_tier="中科院1区 Top",
                    citation_count=128 - idx * 10,
                    is_open_access=True,
                    quality_score=95.0 - idx,
                    branch_id=bid,
                )
            )
            idx += 1
        branches.append(
            MapBranch(
                id=bid,
                name=bname,
                query="solid state battery thermal runaway",
                gap_note=gnote,
                papers=papers,
                total_matched=20,
            )
        )

    return ResearchRun(
        run_id="run_long_pptx_test",
        topic=topic,
        mode="deep",
        year_from=2024,
        year_to=2026,
        stage="checkpoint_map",
        landscape_map=LandscapeMap(
            topic=topic,
            year_from=2024,
            year_to=2026,
            mode="deep",
            total_candidates=80,
            branches=branches,
            links=[],
        ),
    )


def test_deepdive_slides_and_structured_review_from_analyses() -> None:
    run = _make_long_english_research_run()
    pairs = [(br, p) for br in run.landscape_map.branches for p in br.papers]
    assert pairs
    node = pairs[0][1]
    analysis = PaperAnalysis(
        paper_id=node.id,
        problem="How to suppress thermal runaway in solid-state cells?",
        method="A physics-informed hybrid model",
        algorithm_steps=["Preprocess", "Encode physics priors", "Joint train", "Validate"],
        key_results=["Accuracy +12%", "Outperforms SOTA on public benchmark"],
        contribution="First to fuse X and Y",
        limitation="No cross-chemistry validation",
        figures=["Fig.1 architecture"],
        source="fulltext",
    )
    run.paper_analyses = {node.id: analysis}

    slides = _build_research_pptx_slides(run, pairs, analyses=run.paper_analyses)
    layouts = [s["layout"] for s in slides]
    assert "roadmap" in layouts
    assert layouts.index("roadmap") < layouts.index("comparison_table")
    deep = [s for s in slides if s["layout"] == "two_column" and s["title"].startswith("精读")]
    assert deep, "expected per-paper deep-dive two_column slide"
    roadmap = next(s for s in slides if s["layout"] == "roadmap")
    assert roadmap["cards"][0]["heading"].startswith("Preprocess")

    md = _build_review_markdown(run, pairs, run.paper_analyses)
    assert "文献横向对比表" in md
    assert "选题建议" in md
    assert "算法步骤" in md
    assert "关键结果" in md
    assert "Accuracy +12%" in md


@pytest.mark.asyncio
async def test_deliver_from_run_pptx_normalizes_and_paginates_slides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _make_long_english_research_run()
    captured: dict[str, Any] = {}

    async def fake_execute_studio_tool(
        name: str,
        arguments: dict[str, Any],
        institution_override: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        captured["name"] = name
        captured["arguments"] = arguments
        captured["institution_override"] = institution_override
        slides = arguments["slides"]
        return {
            "pptx_path": str(Path("demo_output") / arguments["output_path"]),
            "download_url": f"/api/download/{Path(arguments['output_path']).name}",
            "slide_count": len(slides),
        }

    monkeypatch.setattr(research_engine_mod, "execute_studio_tool", fake_execute_studio_tool)

    res = await deliver_from_run(
        run=run,
        action="pptx",
        selected_paper_ids=[],
        institution={"presenter": "Tester"},
        citation_format="gbt7714",
        llm_config=None,
        aggregator=_FakeAggregator(),  # type: ignore[arg-type]
        filename="research_landscape_report.pptx",
    )

    assert captured["name"] == "generate_meeting_pptx"
    slides: list[dict[str, Any]] = captured["arguments"]["slides"]
    layouts = [s["layout"] for s in slides]
    assert layouts == [
        "cover",
        "toc",
        "pillars",
        "two_column",
        "comparison_table",
        "references",
        "references",
        "closing",
    ]
    assert res["slide_count"] == len(slides) == 8
    assert res["download_url"] == "/api/download/research_landscape_report.pptx"

    # Cover, TOC, pillars, and comparison table text are bounded to prevent SVG overflow.
    cover = slides[0]
    assert _visual_width_units(cover["title"]) <= 19.0
    assert cover["title"].endswith("…")

    toc = slides[1]
    assert all(_visual_width_units(item["title"]) <= 19.0 for item in toc["toc_items"])

    pillars = slides[2]
    assert pillars["section_label"] == "子方向布局"
    assert _visual_width_units(pillars["title"]) <= 27.5
    for card in pillars["cards"]:
        assert _visual_width_units(card["heading"]) <= 14.5
        assert len(card["heading"]) <= 22
        assert _visual_width_units(card["highlight"]) <= 19.0

    table = slides[4]
    assert len(table["table_rows"]) == 6
    for row in table["table_rows"]:
        assert _visual_width_units(row[0]) <= 20.0
        assert _visual_width_units(row[1]) <= 14.0

    # References are formatted concisely and paginated (<=4 items & bounded chars per slide).
    ref_slides = [s for s in slides if s["layout"] == "references"]
    assert len(ref_slides) == 2
    assert [s["title"] for s in ref_slides] == ["参考文献（1/2）", "参考文献（2/2）"]
    all_refs: list[str] = []
    for rs in ref_slides:
        bullets = rs["bullets"]
        assert 1 <= len(bullets) <= 4
        assert sum(len(b) for b in bullets) <= 520
        all_refs.extend(bullets)

    assert len(all_refs) == 6
    for idx, ref in enumerate(all_refs, start=1):
        assert f"DOI:10.1038/s41560-025-{idx:05d}-x" in ref
        assert "2025" in ref
        assert "Christopher" in ref
        assert "Journal of Power" in ref

    # Verify helper edge cases: arXiv ID preservation and char-budget splitting for 4 long refs.
    arxiv_node = MapPaperNode(
        id="arxiv:2501.01234",
        arxiv_id="2501.01234",
        title="Very Long arXiv Preprint Title on Solid State Electrolyte Interfacial Stability and Dendrite Growth",
        short_title="Solid State Interfacial Stability",
        authors=["Alice Researcher"],
        year=2026,
        venue="arXiv preprint",
        branch_id="b1",
    )
    arxiv_ref = _format_ppt_reference(arxiv_node)
    assert "arXiv:2501.01234" in arxiv_ref
    assert "Alice Researcher" in arxiv_ref
    assert len(_paginate_references(["A" * 160] * 4, max_per_slide=4, max_chars_per_slide=520)) == 2
    assert len(_paginate_references(["Short ref."] * 4, max_per_slide=4, max_chars_per_slide=520)) == 1


@pytest.mark.asyncio
async def test_deliver_from_run_pptx_real_engine_generates_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if Settings().resolve_ppt_master_dir() is None:
        pytest.skip("engines/ppt-master not installed")

    monkeypatch.setattr(tool_runner, "EXPORTS_DIR", tmp_path)
    run = _make_long_english_research_run()
    res = await deliver_from_run(
        run=run,
        action="pptx",
        selected_paper_ids=[],
        institution=None,
        citation_format="gbt7714",
        llm_config=None,
        aggregator=_FakeAggregator(),  # type: ignore[arg-type]
        filename="research_landscape_report.pptx",
    )

    assert "error" not in res, res
    assert res["download_url"] == "/api/download/research_landscape_report.pptx"
    assert res["slide_count"] == 8
    assert res["native_table_count"] >= 1
    out_file = tmp_path / "research_landscape_report.pptx"
    assert out_file.is_file()
    assert out_file.stat().st_size > 0
