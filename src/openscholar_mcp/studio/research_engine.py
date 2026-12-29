"""Research Agent Orchestrator: topic -> queries -> literature map -> deliverables."""

from __future__ import annotations

import asyncio
import json
import math
import re
import tempfile
import time
import unicodedata
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import aiosqlite
import httpx
from pydantic import BaseModel, Field

from openscholar_mcp import server as mcp_server
from openscholar_mcp.core.aggregator import PaperAggregator
from openscholar_mcp.core.dedup import normalize_title
from openscholar_mcp.core.journal_tags import parse_cas_tier
from openscholar_mcp.core.models import Paper, PaperSummary, SearchFilter, normalize_doi
from openscholar_mcp.core.pdf_extract import download_and_extract_oa_pdf
from openscholar_mcp.studio.llm_client import LLMConfig, complete_json
from openscholar_mcp.studio.tool_runner import execute_studio_tool

ResearchMode = Literal["fast", "deep"]
RunStage = Literal[
    "checkpoint_queries",
    "collecting",
    "snowballing",
    "mapping",
    "checkpoint_map",
    "error",
]


class SubQueryPlan(BaseModel):
    """Editable sub-direction query generated at Checkpoint 1."""

    id: str
    name: str
    query: str
    enabled: bool = True


class MapPaperNode(BaseModel):
    """Single paper leaf rendered on the Direction Literature Map."""

    id: str
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None
    title: str
    short_title: str
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    cas_tier: str | None = None
    citation_count: int | None = None
    is_open_access: bool = False
    pdf_url: str | None = None
    abstract: str | None = None
    quality_score: float = 0.0
    branch_id: str
    journal_tags: list[str] = Field(default_factory=list)


class MapBranch(BaseModel):
    """Level-1 sub-direction branch on the Direction Literature Map."""

    id: str
    name: str
    query: str
    gap_note: str
    suggestion: str = ""
    papers: list[MapPaperNode] = Field(default_factory=list)
    total_matched: int = 0


class PaperAnalysis(BaseModel):
    """Structured deep-reading result extracted from abstract + OA fulltext."""

    paper_id: str
    problem: str = ""
    method: str = ""
    algorithm_steps: list[str] = Field(default_factory=list)
    key_results: list[str] = Field(default_factory=list)
    contribution: str = ""
    limitation: str = ""
    figures: list[str] = Field(default_factory=list)
    source: str = "abstract"


class CrossLink(BaseModel):
    """Citation link connecting two papers across different sub-directions."""

    source_paper_id: str
    target_paper_id: str
    label: str = "引用关联"


class LandscapeMap(BaseModel):
    """Structured mind-map payload for recent high-quality papers."""

    topic: str
    year_from: int
    year_to: int
    mode: ResearchMode
    total_candidates: int = 0
    branches: list[MapBranch] = Field(default_factory=list)
    links: list[CrossLink] = Field(default_factory=list)


class ResearchRun(BaseModel):
    """Persisted state machine record for one research direction exploration."""

    run_id: str
    topic: str
    mode: ResearchMode = "fast"
    year_from: int = 2024
    year_to: int = 2026
    stage: RunStage = "checkpoint_queries"
    queries: list[SubQueryPlan] = Field(default_factory=list)
    landscape_map: LandscapeMap | None = None
    selected_paper_ids: list[str] = Field(default_factory=list)
    paper_analyses: dict[str, PaperAnalysis] = Field(default_factory=dict)
    synthesis_markdown: str | None = None
    warnings: list[str] = Field(default_factory=list)
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


class ResearchRunStore:
    """SQLite persistence for ResearchRun records."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._initialized = False

    async def _ensure_schema(self) -> None:
        if self._initialized:
            return
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS research_runs (
                    run_id TEXT PRIMARY KEY,
                    topic TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            await db.commit()
        self._initialized = True

    async def save(self, run: ResearchRun) -> None:
        await self._ensure_schema()
        run.updated_at = time.time()
        payload = json.dumps(run.model_dump(), ensure_ascii=False)
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT INTO research_runs (run_id, topic, mode, stage, payload, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    topic = excluded.topic,
                    mode = excluded.mode,
                    stage = excluded.stage,
                    payload = excluded.payload,
                    updated_at = excluded.updated_at
                """,
                (run.run_id, run.topic, run.mode, run.stage, payload, run.updated_at),
            )
            await db.commit()

    async def get(self, run_id: str) -> ResearchRun | None:
        await self._ensure_schema()
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT payload FROM research_runs WHERE run_id = ?",
                (run_id,),
            ) as cursor,
        ):
            row = await cursor.fetchone()
        if row is None:
            return None
        return ResearchRun.model_validate(json.loads(row[0]))

    async def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        await self._ensure_schema()
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                """
                SELECT run_id, topic, mode, stage, updated_at
                FROM research_runs
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ) as cursor,
        ):
            rows = await cursor.fetchall()
        return [
            {
                "run_id": r[0],
                "topic": r[1],
                "mode": r[2],
                "stage": r[3],
                "updated_at": r[4],
            }
            for r in rows
        ]


def score_paper_quality(
    paper: PaperSummary | Paper,
    year_from: int,
    year_to: int,
    rank_pos: int,
    total_in_branch: int,
) -> tuple[float, str | None]:
    """Compute a 0-100 quality score across 5 dimensions and return (score, cas_tier_label)."""
    current_year = max(datetime.now().year, year_to)

    # 1. Relevance from provider ranking position (0-30)
    denom = max(1, total_in_branch - 1)
    rel_ratio = 1.0 - (rank_pos / denom) if total_in_branch > 1 else 1.0
    rel_score = 30.0 * max(0.0, min(1.0, rel_ratio))

    # 2. Annualized citations log-scaled (0-25)
    cites = max(0, paper.citation_count or 0)
    pub_year = paper.year or year_from
    age = max(0.5, float(current_year - pub_year + 0.5))
    annual_cites = cites / age
    cite_score = min(25.0, 25.0 * (math.log1p(annual_cites) / math.log1p(40.0)))

    # 3. CAS partition (中科院分区) (0-25)
    cas_raw, cas_label = parse_cas_tier(paper.journal_tags)
    if cas_label is not None:
        cas_score = 25.0 * (cas_raw / 100.0)
        display_tier: str | None = cas_label
    elif (paper.source_ids or {}).get("arxiv"):
        cas_score = 12.0
        display_tier = "预印本"
    else:
        cas_score = 4.0
        display_tier = None

    # 4. Recency (0-12)
    if paper.year is not None and year_from <= paper.year <= year_to:
        recency_score = 12.0
    elif paper.year is not None:
        gap = min(abs(paper.year - year_from), abs(paper.year - year_to))
        recency_score = max(0.0, 12.0 - gap * 3.0)
    else:
        recency_score = 4.0

    # 5. Open Access (0-8)
    oa_score = 8.0 if paper.is_open_access else 0.0

    total = round(rel_score + cite_score + cas_score + recency_score + oa_score, 1)
    return total, display_tier


def _paper_identity(paper: PaperSummary | Paper) -> str:
    doi = normalize_doi(paper.doi)
    if doi:
        return f"doi:{doi}"
    arxiv_id = (paper.source_ids or {}).get("arxiv")
    if arxiv_id:
        return f"arxiv:{arxiv_id.lower()}"
    oa_id = (paper.source_ids or {}).get("openalex")
    if oa_id:
        return f"oa:{oa_id.lower()}"
    return f"title:{normalize_title(paper.title)}"


def _fallback_short_title(title: str, max_len: int = 24) -> str:
    cleaned = " ".join(title.split())
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip() + "…"


def _fallback_sub_queries(topic: str, mode: ResearchMode) -> list[SubQueryPlan]:
    target = topic.strip()
    templates = [
        ("核心机理与基础理论", f"{target} mechanism theory"),
        ("建模与关键方法", f"{target} modeling method"),
        ("数据驱动与智能预测", f"{target} machine learning prediction"),
        ("评估基准与工程应用", f"{target} benchmark evaluation application"),
        ("风险防控与优化设计", f"{target} optimization safety mitigation"),
    ]
    count = 4 if mode == "fast" else 5
    return [
        SubQueryPlan(id=f"q{i + 1}", name=name, query=q, enabled=True)
        for i, (name, q) in enumerate(templates[:count])
    ]


_PAPER_ANALYSIS_CONCURRENCY = 3
_FULLTEXT_MAX_PAGES = 14
_FULLTEXT_MAX_CHARS = 14000


def _split_sentences(text: str) -> list[str]:
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return []
    parts = re.split(r"(?<=[.!?。！？])\s+", cleaned)
    return [p.strip() for p in parts if p.strip()]


def _extract_figure_captions(text: str, max_items: int = 4) -> list[str]:
    """Pull figure/table captions from plain text (fulltext or abstract)."""
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return []
    patterns = [
        r"((?:Fig\.?|Figure)\s*\d+[\.:]?\s*[^.]{10,200}(?:\.|$))",
        r"(图\s*\d+[\.:、]?\s*[^。]{8,120}(?:。|$))",
        r"((?:Table|Tab\.?)\s*\d+[\.:]?\s*[^.]{8,160}(?:\.|$))",
        r"(表\s*\d+[\.:、]?\s*[^。]{6,120}(?:。|$))",
    ]
    captions: list[str] = []
    seen: set[str] = set()
    for pat in patterns:
        for m in re.finditer(pat, cleaned):
            caption = " ".join(m.group(1).split()).strip()
            if len(caption) < 8:
                continue
            key = caption[:60]
            if key in seen:
                continue
            seen.add(key)
            captions.append(caption)
            if len(captions) >= max_items:
                return captions
    return captions


def _deterministic_analysis(
    node: MapPaperNode,
    abstract: str,
    fulltext: str | None,
    figures: list[str] | None = None,
) -> PaperAnalysis:
    """Degraded-but-factual analysis from abstract text only (no LLM)."""
    text = " ".join((abstract or "").split())
    sentences = _split_sentences(text)

    method_keywords = (
        "propose", "proposed", "present", "develop", "introduce", "method", "framework",
        "model", "algorithm", "approach", "using", "based on", "we design", "we build",
        "提出", "采用", "构建", "设计", "方法", "模型", "算法", "框架", "基于",
    )
    result_keywords = (
        "achieve", "outperform", "improve", "reduce", "increase", "accuracy", "result",
        "show", "demonstrate", "state-of-the-art", "%",
        "达到", "提升", "降低", "优于", "结果表明", "实验", "准确率", "%",
    )
    method_sents = [s for s in sentences if any(k in s.lower() for k in method_keywords)]
    result_sents = [
        s for s in sentences
        if any(k in s.lower() for k in result_keywords) and any(ch.isdigit() for ch in s)
    ]

    problem = sentences[0] if sentences else text[:160]
    method = method_sents[0] if method_sents else ""
    key_results = result_sents[:3]
    contribution = sentences[-1] if len(sentences) > 1 else ""

    return PaperAnalysis(
        paper_id=node.id,
        problem=problem,
        method=method,
        algorithm_steps=[],
        key_results=key_results,
        contribution=contribution,
        limitation="",
        figures=list(figures or []),
        source="abstract",
    )


async def analyze_paper(
    node: MapPaperNode,
    aggregator: PaperAggregator,
    llm_config: LLMConfig | None = None,
    http_client: httpx.AsyncClient | None = None,
    try_fulltext: bool = True,
) -> PaperAnalysis:
    """Deep-read one paper: abstract + optional OA fulltext -> structured analysis."""
    ident = node.doi or node.arxiv_id or node.openalex_id
    abstract = node.abstract or ""
    fulltext: str | None = None
    source = "abstract"

    if ident and not abstract:
        try:
            detail = await aggregator.get_paper_detail(ident)
            if detail and detail.abstract:
                abstract = detail.abstract
        except Exception:  # noqa: BLE001
            pass

    if try_fulltext and ident and http_client is not None:
        try:
            oa_info = await aggregator.get_open_access_fulltext(ident)
            pdf_url = oa_info.get("best_pdf_url")
            if pdf_url:
                with tempfile.TemporaryDirectory(prefix="openscholar_analysis_") as tmp:
                    extracted = await download_and_extract_oa_pdf(
                        http_client,
                        pdf_url,
                        Path(tmp) / "paper.pdf",
                        max_pages=_FULLTEXT_MAX_PAGES,
                        max_chars=_FULLTEXT_MAX_CHARS,
                    )
                    fulltext = extracted.get("text") or ""
                    if fulltext:
                        source = "fulltext"
        except Exception:  # noqa: BLE001
            fulltext = None

    figures = _extract_figure_captions(fulltext or "") or _extract_figure_captions(abstract or "")

    if llm_config is not None:
        payload = {
            "title": node.title,
            "abstract": (abstract or "")[:2000],
            "fulltext_excerpt": (fulltext or "")[:9000],
        }
        sys_prompt = (
            "你是学术论文精读助手。请严格基于给定的论文标题、摘要与 OA 全文摘录，"
            "提取结构化信息，绝不编造数值或结论；缺失的字段留空字符串或空数组。"
            "严格只输出 JSON："
            '{"problem": "研究问题/目标(一句话)", "method": "方法/算法概述(一句话)", '
            '"algorithm_steps": ["步骤1", "步骤2"], "key_results": ["关键结果(含数值)"], '
            '"contribution": "创新点", "limitation": "局限/待改进", "figures": ["图表说明"]}'
        )
        llm_out = await complete_json(
            llm_config,
            sys_prompt,
            json.dumps(payload, ensure_ascii=False),
            http_client=http_client,
        )
        if isinstance(llm_out, dict):
            analysis = PaperAnalysis(
                paper_id=node.id,
                problem=str(llm_out.get("problem") or "").strip(),
                method=str(llm_out.get("method") or "").strip(),
                algorithm_steps=[
                    str(s).strip()
                    for s in (llm_out.get("algorithm_steps") or [])
                    if str(s).strip()
                ],
                key_results=[
                    str(s).strip()
                    for s in (llm_out.get("key_results") or [])
                    if str(s).strip()
                ],
                contribution=str(llm_out.get("contribution") or "").strip(),
                limitation=str(llm_out.get("limitation") or "").strip(),
                figures=[
                    str(s).strip()
                    for s in (llm_out.get("figures") or [])
                    if str(s).strip()
                ]
                or figures,
                source=source,
            )
            if analysis.problem or analysis.method or analysis.key_results or analysis.algorithm_steps:
                return analysis

    return _deterministic_analysis(node, abstract, fulltext, figures=figures)


async def _ensure_paper_analyses(
    run: ResearchRun,
    pairs: list[tuple[MapBranch, MapPaperNode]],
    aggregator: PaperAggregator,
    llm_config: LLMConfig | None,
    *,
    max_papers: int = 6,
    fulltext_limit: int = 4,
) -> dict[str, PaperAnalysis]:
    """Run deep analysis on the top papers (by quality score) and persist into the run."""
    ordered = sorted(pairs, key=lambda x: x[1].quality_score, reverse=True)[:max_papers]
    sem = asyncio.Semaphore(_PAPER_ANALYSIS_CONCURRENCY)

    async def _one(node: MapPaperNode, idx: int, client: httpx.AsyncClient) -> PaperAnalysis | None:
        if node.id in run.paper_analyses:
            return run.paper_analyses[node.id]
        async with sem:
            return await analyze_paper(
                node,
                aggregator,
                llm_config=llm_config,
                http_client=client,
                try_fulltext=(idx < fulltext_limit),
            )

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(40.0, connect=15.0),
        follow_redirects=True,
        trust_env=True,
    ) as client:
        results = await asyncio.gather(*(_one(p, i, client) for i, (_, p) in enumerate(ordered)))

    for (_, node), res in zip(ordered, results, strict=True):
        if res is not None:
            run.paper_analyses[node.id] = res
    return run.paper_analyses


async def plan_research_run(
    topic: str,
    mode: ResearchMode,
    year_from: int,
    year_to: int,
    llm_config: LLMConfig | None,
    store: ResearchRunStore,
    http_client: httpx.AsyncClient | None = None,
) -> ResearchRun:
    """Create a ResearchRun at Checkpoint 1 with editable sub-direction English queries."""
    target_count = 4 if mode == "fast" else 6
    sys_prompt = (
        "你是学术检索规划专家。请将用户给出的研究方向拆解为彼此互补的子方向，"
        "并为每个子方向编写适合在 OpenAlex/Crossref/arXiv 检索的精炼英文关键词。"
        "严格只输出 JSON 对象，格式为："
        '{"queries": [{"name": "中文子方向名(4-10字)", "query": "concise English keywords"}]}'
    )
    user_prompt = (
        f"研究方向：{topic}\n"
        f"子方向数量：{target_count}\n"
        f"目标年份：{year_from}-{year_to}\n"
        "注意：query 中不要加布尔括号或引号，用 3-6 个核心英文检索词。"
    )
    llm_res = await complete_json(llm_config, sys_prompt, user_prompt, http_client=http_client)
    queries: list[SubQueryPlan] = []
    if isinstance(llm_res, dict) and isinstance(llm_res.get("queries"), list):
        for i, item in enumerate(llm_res["queries"][:target_count]):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            query = str(item.get("query") or "").strip()
            if name and query:
                queries.append(SubQueryPlan(id=f"q{i + 1}", name=name, query=query, enabled=True))

    if not queries:
        queries = _fallback_sub_queries(topic, mode)

    run = ResearchRun(
        run_id=f"run_{uuid.uuid4().hex[:10]}",
        topic=topic.strip(),
        mode=mode,
        year_from=year_from,
        year_to=year_to,
        stage="checkpoint_queries",
        queries=queries,
    )
    await store.save(run)
    return run


async def execute_research_map(
    run: ResearchRun,
    aggregator: PaperAggregator,
    store: ResearchRunStore,
    llm_config: LLMConfig | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Execute search, scoring (with CAS partition), snowballing, and map generation."""
    enabled_queries = [q for q in run.queries if q.enabled and q.query.strip()]
    if not enabled_queries:
        yield {"type": "error", "data": {"message": "请至少启用 1 个检索子方向。"}}
        yield {"type": "done", "data": {}}
        return

    per_query_limit = 15 if run.mode == "fast" else 25
    seed_limit = 8 if run.mode == "fast" else 12
    papers_per_branch = 8 if run.mode == "fast" else 18
    run.warnings = []

    try:
        # Stage 1: Multi-source collecting & dedup
        run.stage = "collecting"
        await store.save(run)
        yield {
            "type": "stage",
            "data": {"stage": "collecting", "message": f"正在并发检索 {len(enabled_queries)} 个子方向..."},
        }

        seen_global: dict[str, tuple[str, int, PaperSummary, float, str | None]] = {}
        branch_raw: dict[str, list[tuple[str, PaperSummary, float, str | None]]] = {
            q.id: [] for q in enabled_queries
        }
        total_candidates = 0

        for idx, q in enumerate(enabled_queries, start=1):
            yield {
                "type": "progress",
                "data": {"stage": "collecting", "current": idx, "total": len(enabled_queries), "label": q.name},
            }
            resp = await aggregator.search_papers(
                SearchFilter(
                    query=q.query,
                    year_from=run.year_from,
                    year_to=run.year_to,
                    limit=per_query_limit,
                    sort_by="relevance",
                )
            )
            for w in resp.warnings:
                run.warnings.append(f"[{q.name}] {w}")
                yield {"type": "warning", "data": {"message": f"[{q.name}] {w}"}}

            n_res = len(resp.papers)
            total_candidates += n_res
            for rank_pos, p in enumerate(resp.papers):
                pid = _paper_identity(p)
                score, cas_label = score_paper_quality(p, run.year_from, run.year_to, rank_pos, n_res)
                prev = seen_global.get(pid)
                if prev is None:
                    seen_global[pid] = (q.id, rank_pos, p, score, cas_label)
                    branch_raw[q.id].append((pid, p, score, cas_label))
                elif score > prev[3]:
                    old_bid = prev[0]
                    branch_raw[old_bid] = [x for x in branch_raw[old_bid] if x[0] != pid]
                    seen_global[pid] = (q.id, rank_pos, p, score, cas_label)
                    branch_raw[q.id].append((pid, p, score, cas_label))

        # Select displayed papers per branch
        displayed_by_branch: dict[str, list[MapPaperNode]] = {}
        displayed_ids_to_branch: dict[str, str] = {}
        doi_or_oa_to_id: dict[str, str] = {}
        title_to_id: dict[str, str] = {}

        for q in enabled_queries:
            ranked = sorted(branch_raw[q.id], key=lambda x: x[2], reverse=True)
            nodes: list[MapPaperNode] = []
            for pid, p, score, cas_label in ranked[:papers_per_branch]:
                node = MapPaperNode(
                    id=pid,
                    doi=normalize_doi(p.doi),
                    arxiv_id=(p.source_ids or {}).get("arxiv"),
                    openalex_id=(p.source_ids or {}).get("openalex"),
                    title=p.title,
                    short_title=_fallback_short_title(p.title),
                    authors=list(p.authors),
                    year=p.year,
                    venue=p.venue,
                    cas_tier=cas_label,
                    citation_count=p.citation_count,
                    is_open_access=p.is_open_access,
                    pdf_url=p.pdf_url,
                    abstract=None,
                    quality_score=score,
                    branch_id=q.id,
                    journal_tags=list(p.journal_tags),
                )
                nodes.append(node)
                displayed_ids_to_branch[pid] = q.id
                if node.doi:
                    doi_or_oa_to_id[f"doi:{node.doi}"] = pid
                if node.openalex_id:
                    doi_or_oa_to_id[f"oa:{node.openalex_id.lower()}"] = pid
                title_to_id[normalize_title(node.title)] = pid
            displayed_by_branch[q.id] = nodes

        # Stage 2: Snowball citation link discovery across branches
        run.stage = "snowballing"
        await store.save(run)
        yield {
            "type": "stage",
            "data": {"stage": "snowballing", "message": "正在探测跨子方向的引用关联..."},
        }

        all_displayed = [n for q in enabled_queries for n in displayed_by_branch[q.id]]
        seeds = sorted(
            [n for n in all_displayed if n.doi or n.openalex_id],
            key=lambda x: x.quality_score,
            reverse=True,
        )[:seed_limit]

        cross_links: list[CrossLink] = []
        seen_edges: set[tuple[str, str]] = set()
        for s_idx, seed in enumerate(seeds, start=1):
            ident = seed.openalex_id or seed.doi
            if not ident:
                continue
            yield {
                "type": "progress",
                "data": {"stage": "snowballing", "current": s_idx, "total": len(seeds), "label": seed.short_title},
            }
            for direction in ("references", "citations"):
                try:
                    cit_res = await aggregator.explore_citations(ident, direction=direction, limit=10)
                    for w in cit_res.get("warnings") or []:
                        run.warnings.append(str(w))
                    for cp in cit_res.get("papers") or []:
                        cp_doi = normalize_doi(cp.get("doi"))
                        cp_oa = ((cp.get("source_ids") or {}).get("openalex") or "").lower()
                        cp_title = normalize_title(cp.get("title") or "")
                        match_id = (
                            doi_or_oa_to_id.get(f"doi:{cp_doi}")
                            if cp_doi
                            else None
                        ) or (
                            doi_or_oa_to_id.get(f"oa:{cp_oa}")
                            if cp_oa
                            else None
                        ) or title_to_id.get(cp_title)
                        if not match_id or match_id == seed.id:
                            continue
                        if displayed_ids_to_branch.get(match_id) == seed.branch_id:
                            continue
                        src, dst = (seed.id, match_id) if direction == "references" else (match_id, seed.id)
                        edge_key = tuple(sorted((src, dst)))
                        if edge_key in seen_edges:
                            continue
                        seen_edges.add(edge_key)
                        cross_links.append(CrossLink(source_paper_id=src, target_paper_id=dst, label="引用关联"))
                        if len(cross_links) >= 8:
                            break
                except Exception as exc:  # noqa: BLE001
                    run.warnings.append(f"引文探测降级 ({ident}): {exc}")
                if len(cross_links) >= 8:
                    break
            if len(cross_links) >= 8:
                break

        # Stage 3: Batched short Chinese titles & gap notes via LLM (optional, clean fallback)
        run.stage = "mapping"
        await store.save(run)
        yield {
            "type": "stage",
            "data": {"stage": "mapping", "message": "正在生成方向文献地图与待解决问题标注..."},
        }

        short_titles: dict[str, str] = {}
        gap_notes: dict[str, str] = {}
        suggestions: dict[str, str] = {}
        if all_displayed:
            payload_for_llm = {
                "topic": run.topic,
                "branches": [
                    {
                        "id": q.id,
                        "name": q.name,
                        "papers": [{"id": n.id, "title": n.title} for n in displayed_by_branch[q.id]],
                    }
                    for q in enabled_queries
                ],
            }
            sys_prompt = (
                "你是资深科研综述助手。请为每篇论文生成简洁准确的中文短标题（10-18字），"
                "为每个子方向写一条简洁的待解决问题便签（以'待解决：'开头，不超过22字），"
                "并为每个子方向给出一条面向研究生的具体选题建议（以'选题建议：'开头，不超过40字，"
                "需点明可行的切入点、方法或公开基准）。"
                "严格只输出 JSON："
                '{"short_titles": {"paper_id": "中文短标题"}, "gap_notes": {"branch_id": "待解决：..."}, '
                '"suggestions": {"branch_id": "选题建议：..."}}'
            )
            llm_out = await complete_json(
                llm_config,
                sys_prompt,
                json.dumps(payload_for_llm, ensure_ascii=False),
                http_client=http_client,
            )
            if isinstance(llm_out, dict):
                st = llm_out.get("short_titles")
                if isinstance(st, dict):
                    short_titles = {str(k): str(v).strip() for k, v in st.items() if str(v).strip()}
                gn = llm_out.get("gap_notes")
                if isinstance(gn, dict):
                    gap_notes = {str(k): str(v).strip() for k, v in gn.items() if str(v).strip()}
                sg = llm_out.get("suggestions")
                if isinstance(sg, dict):
                    suggestions = {str(k): str(v).strip() for k, v in sg.items() if str(v).strip()}

        branches: list[MapBranch] = []
        for q in enabled_queries:
            nodes = displayed_by_branch[q.id]
            for node in nodes:
                if node.id in short_titles:
                    node.short_title = short_titles[node.id]
            raw_gap = gap_notes.get(q.id) or "待解决：跨工况验证与公开基准仍待完善"
            if not raw_gap.startswith("待解决"):
                raw_gap = f"待解决：{raw_gap}"
            raw_suggestion = suggestions.get(q.id) or ""
            if raw_suggestion and not raw_suggestion.startswith("选题建议"):
                raw_suggestion = f"选题建议：{raw_suggestion}"
            branches.append(
                MapBranch(
                    id=q.id,
                    name=q.name,
                    query=q.query,
                    gap_note=raw_gap,
                    suggestion=raw_suggestion,
                    papers=nodes,
                    total_matched=len(branch_raw[q.id]),
                )
            )

        run.landscape_map = LandscapeMap(
            topic=run.topic,
            year_from=run.year_from,
            year_to=run.year_to,
            mode=run.mode,
            total_candidates=total_candidates,
            branches=branches,
            links=cross_links,
        )
        run.stage = "checkpoint_map"
        await store.save(run)
        yield {"type": "map_ready", "data": {"run": run.model_dump()}}
    except Exception as exc:  # noqa: BLE001
        run.stage = "error"
        run.warnings.append(str(exc))
        await store.save(run)
        yield {"type": "error", "data": {"message": f"生成文献地图失败: {exc}"}}
    finally:
        yield {"type": "done", "data": {}}


_PPT_BOUNDARY_CHARS = frozenset(" \t-/·—–:：,，;；、")
_PPT_STRIP_TRAILING = " \t-/·—–:：,，;；、([（【"
_PPT_MAX_REFS_PER_SLIDE = 4
_PPT_MAX_REF_CHARS_PER_SLIDE = 520


def _visual_width_units(text: str) -> float:
    """Estimate single-line visual width in full-width (CJK) character units."""
    total = 0.0
    for ch in text:
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            total += 1.0
        elif ch.isspace():
            total += 0.36
        elif ch.isupper():
            total += 0.78
        elif ch in ".,:;!'|()[]":
            total += 0.40
        elif ch.isascii():
            total += 0.66
        else:
            total += 0.85
    return total


def _normalize_ppt_text(
    text: str | None,
    max_units: float,
    *,
    max_chars: int | None = None,
    fallback: str = "",
) -> str:
    """Normalize text for PPT slot display while keeping scientific meaning intact."""
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return fallback
    if _visual_width_units(cleaned) <= max_units and (max_chars is None or len(cleaned) <= max_chars):
        return cleaned

    ellipsis = "…"
    target_units = max(1.0, max_units - _visual_width_units(ellipsis))
    target_chars = (max_chars - 1) if max_chars is not None else None

    acc_units = 0.0
    cut = 0
    last_boundary = 0
    for idx, ch in enumerate(cleaned):
        ch_units = _visual_width_units(ch)
        if acc_units + ch_units > target_units or (target_chars is not None and idx >= target_chars):
            break
        acc_units += ch_units
        cut = idx + 1
        if ch in _PPT_BOUNDARY_CHARS:
            last_boundary = idx

    if last_boundary > 0 and _visual_width_units(cleaned[:last_boundary]) >= target_units * 0.60:
        prefix = cleaned[:last_boundary]
    else:
        prefix = cleaned[:cut]

    prefix = prefix.rstrip(_PPT_STRIP_TRAILING)
    if not prefix:
        prefix = cleaned[: max(1, cut)]
    return f"{prefix}{ellipsis}"


def _strip_gap_prefix(gap_note: str | None) -> str:
    cleaned = " ".join((gap_note or "").split())
    for prefix in ("待解决：", "待解决:"):
        if cleaned.startswith(prefix):
            return cleaned[len(prefix) :].strip()
    return cleaned


def _strip_suggestion_prefix(suggestion: str | None) -> str:
    cleaned = " ".join((suggestion or "").split())
    for prefix in ("选题建议：", "选题建议:"):
        if cleaned.startswith(prefix):
            return cleaned[len(prefix) :].strip()
    return cleaned


def _format_ppt_reference(paper: MapPaperNode) -> str:
    """Format one concise reference preserving first author, venue, year, and DOI/arXiv ID."""
    first_author = paper.authors[0] if paper.authors else "Unknown"
    author = _normalize_ppt_text(first_author, 15.0, fallback="Unknown")
    title = _normalize_ppt_text(paper.title, 38.0, fallback="Untitled")
    venue = _normalize_ppt_text(paper.venue, 18.0, fallback="-")
    year = str(paper.year or "-")
    if paper.doi:
        ident = f" DOI:{paper.doi.strip()}"
    elif paper.arxiv_id:
        ident = f" arXiv:{paper.arxiv_id.strip()}"
    else:
        ident = ""
    return f"{author}. {title}[J]. {venue}, {year}.{ident}".strip()


def _paginate_references(
    refs: list[str],
    *,
    max_per_slide: int = _PPT_MAX_REFS_PER_SLIDE,
    max_chars_per_slide: int = _PPT_MAX_REF_CHARS_PER_SLIDE,
) -> list[list[str]]:
    """Split references across slides to prevent dense overflow (<=4 items & bounded chars per slide)."""
    if not refs:
        return []

    pages: list[list[str]] = []
    cur_page: list[str] = []
    cur_chars = 0
    for ref in refs:
        ref_len = len(ref)
        if cur_page and (len(cur_page) >= max_per_slide or cur_chars + ref_len > max_chars_per_slide):
            pages.append(cur_page)
            cur_page = [ref]
            cur_chars = ref_len
        else:
            cur_page.append(ref)
            cur_chars += ref_len
    if cur_page:
        pages.append(cur_page)

    num_pages = len(pages)
    if num_pages > 1:
        base, extra = divmod(len(refs), num_pages)
        balanced: list[list[str]] = []
        pos = 0
        for idx in range(num_pages):
            size = base + (1 if idx < extra else 0)
            balanced.append(refs[pos : pos + size])
            pos += size
        if all(
            len(chunk) <= max_per_slide
            and (len(chunk) == 1 or sum(len(r) for r in chunk) <= max_chars_per_slide)
            for chunk in balanced
        ):
            return balanced
    return pages


def _paper_deepdive_slides(
    pairs: list[tuple[MapBranch, MapPaperNode]],
    analyses: dict[str, PaperAnalysis],
    *,
    max_papers: int = 4,
    roadmap_limit: int = 2,
) -> list[dict[str, Any]]:
    """Build per-paper deep-reading slides (problem/method -> algorithm -> results)."""
    meaningful: list[tuple[MapBranch, MapPaperNode, PaperAnalysis]] = []
    for br, p in pairs:
        a = analyses.get(p.id)
        if a is None:
            continue
        if not (a.problem or a.method or a.key_results or a.algorithm_steps):
            continue
        meaningful.append((br, p, a))
        if len(meaningful) >= max_papers:
            break

    slides: list[dict[str, Any]] = []
    for i, (_, p, a) in enumerate(meaningful):
        short = _normalize_ppt_text(p.short_title or p.title, 26.0, fallback="文献精读")

        if a.algorithm_steps and i < roadmap_limit:
            steps = [
                {
                    "badge": f"STEP {j + 1:02d}",
                    "heading": _normalize_ppt_text(step, 22.0, fallback=f"步骤 {j + 1}"),
                    "body": "",
                    "highlight": "",
                }
                for j, step in enumerate(a.algorithm_steps[:4])
            ]
            if steps:
                slides.append(
                    {
                        "layout": "roadmap",
                        "title": f"方法流程 · {short}",
                        "cards": steps,
                        "notes": f"{p.title}\n\n方法/算法流程：{'；'.join(a.algorithm_steps)}",
                    }
                )

        left_bullets: list[str] = []
        if a.problem:
            left_bullets.append(f"研究问题：{a.problem}")
        if a.method:
            left_bullets.append(f"方法 / 算法：{a.method}")
        right_bullets: list[str] = list(a.key_results[:3])
        if a.contribution:
            right_bullets.append(f"创新点：{a.contribution}")
        if a.limitation:
            right_bullets.append(f"局限：{a.limitation}")
        if a.figures:
            right_bullets.append(f"图表：{'；'.join(a.figures[:2])}")

        slides.append(
            {
                "layout": "two_column",
                "title": f"精读 · {short}",
                "left_title": "研究问题与方法",
                "left_bullets": left_bullets or [a.problem or a.method or "见原文"],
                "right_title": "关键结果与贡献",
                "right_bullets": right_bullets or ["详见原文"],
                "notes": (
                    f"{p.title}\n\n问题：{a.problem}\n方法：{a.method}"
                    f"\n结果：{'；'.join(a.key_results)}\n创新：{a.contribution}\n局限：{a.limitation}"
                ),
            }
        )

    return slides


def _build_research_pptx_slides(
    run: ResearchRun,
    pairs: list[tuple[MapBranch, MapPaperNode]],
    institution: dict[str, Any] | None = None,
    analyses: dict[str, PaperAnalysis] | None = None,
) -> list[dict[str, Any]]:
    """Assemble capacity-safe SlideSpec dicts for the research landscape PPTX."""
    by_branch: dict[str, tuple[MapBranch, list[MapPaperNode]]] = {}
    for br, p in pairs:
        if br.id not in by_branch:
            by_branch[br.id] = (br, [])
        by_branch[br.id][1].append(p)

    branches_list = list(by_branch.values())
    topic_display = _normalize_ppt_text(run.topic, 19.0, fallback="科研方向文献调研")

    toc_items = [
        {
            "num": f"{i + 1:02d}",
            "title": _normalize_ppt_text(br.name, 19.0, fallback=f"子方向 {i + 1}"),
            "subtitle": f"纳入 {len(ps)} 篇高质量文献",
        }
        for i, (br, ps) in enumerate(branches_list[:4])
    ]
    toc_items.append(
        {
            "num": f"{len(toc_items) + 1:02d}",
            "title": "横向对比与研究空白",
            "subtitle": "三线表矩阵与待解决问题",
        }
    )

    pillar_cards = [
        {
            "badge": f"{i + 1:02d}",
            "heading": _normalize_ppt_text(br.name, 14.5, max_chars=22, fallback=f"子方向 {i + 1}"),
            "body": "；".join(
                _normalize_ppt_text(p.short_title or p.title, 20.0, fallback="代表文献")
                for p in ps[:3]
            ),
            "highlight": _normalize_ppt_text(br.gap_note, 19.0, fallback="待解决：跨工况验证待完善"),
        }
        for i, (br, ps) in enumerate(branches_list[:3])
    ]

    gap_left = [
        (
            f"{_normalize_ppt_text(br.name, 14.5, max_chars=22, fallback='子方向')}："
            f"代表作 {_normalize_ppt_text(ps[0].short_title or ps[0].title, 20.0, fallback='代表文献')}"
            f"（{ps[0].year or '-'}）"
        )
        for br, ps in branches_list[:3]
        if ps
    ]
    gap_right = [
        (
            f"{_normalize_ppt_text(br.name, 14.5, max_chars=22, fallback='子方向')}："
            f"{_normalize_ppt_text(_strip_gap_prefix(br.gap_note), 28.0, fallback='跨工况验证与公开基准仍待完善')}"
        )
        for br, _ in branches_list[:4]
    ]

    featured_pairs = pairs[:6]
    table_rows = [
        [
            _normalize_ppt_text(p.short_title or p.title, 20.0, fallback="-"),
            _normalize_ppt_text(p.venue, 14.0, fallback="-"),
            _normalize_ppt_text(p.cas_tier, 10.0, fallback="-"),
            str(p.year or "-"),
            str(p.citation_count if p.citation_count is not None else "-"),
        ]
        for _, p in featured_pairs
    ]

    formatted_refs = [_format_ppt_reference(p) for _, p in featured_pairs]
    ref_pages = _paginate_references(formatted_refs)
    if len(ref_pages) <= 1:
        ref_slides: list[dict[str, Any]] = [
            {"layout": "references", "title": "参考文献", "bullets": ref_pages[0] if ref_pages else []}
        ]
    else:
        total_ref_pages = len(ref_pages)
        ref_slides = [
            {
                "layout": "references",
                "title": f"参考文献（{page_idx}/{total_ref_pages}）",
                "bullets": page_refs,
            }
            for page_idx, page_refs in enumerate(ref_pages, start=1)
        ]

    inst = institution or {}
    deep_dive_slides = _paper_deepdive_slides(pairs, analyses or {})
    return [
        {
            "layout": "cover",
            "title": topic_display,
            "subtitle": f"近 {run.year_from}-{run.year_to} 高质量文献调研汇报",
            "author": inst.get("presenter") or "",
        },
        {"layout": "toc", "title": "汇报目录", "toc_items": toc_items},
        {
            "layout": "pillars",
            "title": f"{topic_display} — 子方向布局",
            "section_label": "子方向布局",
            "cards": pillar_cards,
        },
        *deep_dive_slides,
        {
            "layout": "two_column",
            "title": "子方向代表作与待解决问题",
            "left_title": "近期代表性工作",
            "left_bullets": gap_left,
            "right_title": "研究空白（Research Gap）",
            "right_bullets": gap_right,
            "right_emphasis": True,
        },
        {
            "layout": "comparison_table",
            "title": "多文献横向对比矩阵",
            "table_headers": ["论文", "期刊 / 平台", "中科院分区", "年份", "被引"],
            "table_rows": table_rows,
            "column_widths": [3.0, 1.8, 1.3, 0.8, 0.8],
        },
        *ref_slides,
        {
            "layout": "closing",
            "title": "致谢与交流",
            "subtitle": "感谢聆听 · 敬请批评指正",
            "author": inst.get("presenter") or "",
            "contact_info": inst.get("contact") or "",
        },
    ]


def _resolve_selected_nodes(run: ResearchRun, selected_paper_ids: list[str]) -> list[tuple[MapBranch, MapPaperNode]]:
    if run.landscape_map is None:
        return []
    wanted = set(selected_paper_ids)
    matched: list[tuple[MapBranch, MapPaperNode]] = []
    for br in run.landscape_map.branches:
        for p in br.papers:
            if not wanted or p.id in wanted:
                matched.append((br, p))
    return matched


def _build_review_markdown(
    run: ResearchRun,
    pairs: list[tuple[MapBranch, MapPaperNode]],
    analyses: dict[str, PaperAnalysis],
) -> str:
    """Structured, grad-student-oriented literature review report (deterministic from facts)."""
    by_branch: dict[str, tuple[MapBranch, list[MapPaperNode]]] = {}
    for br, p in pairs:
        by_branch.setdefault(br.id, (br, []) )[1].append(p)

    mode_label = "深度" if run.mode == "deep" else "快速"
    lines: list[str] = [
        f"# {run.topic} · 方向文献精读报告",
        "",
        f"> 检索范围：{run.year_from}–{run.year_to} ｜ 模式：{mode_label} ｜ 纳入文献：{len(pairs)} 篇",
        "",
        "## 一、研究全景与子方向",
        "",
    ]
    for br, ps in by_branch.values():
        lines.append(f"### {br.name}")
        lines.append(f"- 检索词：`{br.query}`")
        lines.append(f"- 代表文献：{'、'.join(p.short_title or p.title for p in ps[:3])}")
        lines.append(f"- 研究空白：{_strip_gap_prefix(br.gap_note) or '待补充'}")
        if br.suggestion:
            lines.append(f"- 选题建议：{_strip_suggestion_prefix(br.suggestion)}")
        lines.append("")

    lines.append("## 二、逐篇精读卡片")
    lines.append("")
    for idx, (_, p) in enumerate(pairs, start=1):
        a = analyses.get(p.id)
        lines.append(f"### [{idx}] {p.short_title or p.title}")
        lines.append("")
        lines.append(
            f"- **来源**：{p.venue or '-'}（{p.year or '-'}）｜ {p.cas_tier or '未分级'}｜ 被引 {p.citation_count if p.citation_count is not None else '-'}"
        )
        lines.append(f"- **标识**：`{p.doi or p.arxiv_id or p.openalex_id or '-'}`")
        if a is None or not (a.problem or a.method or a.key_results or a.algorithm_steps):
            lines.append("- **精读**：暂无结构化分析（可尝试 OA 全文获取）。")
        else:
            if a.problem:
                lines.append(f"- **研究问题**：{a.problem}")
            if a.method:
                lines.append(f"- **方法 / 算法**：{a.method}")
            if a.algorithm_steps:
                lines.append("- **算法步骤**：")
                for s in a.algorithm_steps:
                    lines.append(f"  - {s}")
            if a.key_results:
                lines.append("- **关键结果**：")
                for r in a.key_results:
                    lines.append(f"  - {r}")
            if a.contribution:
                lines.append(f"- **创新点**：{a.contribution}")
            if a.limitation:
                lines.append(f"- **局限 / 待改进**：{a.limitation}")
            if a.figures:
                lines.append(f"- **图表证据**：{'；'.join(a.figures)}")
        lines.append("")

    lines.append("## 三、文献横向对比表")
    lines.append("")
    lines.append("| 论文 | 方法 / 算法 | 关键结果 | 年份 | 被引 |")
    lines.append("| :--- | :--- | :--- | :---: | :---: |")
    for _, p in pairs:
        a = analyses.get(p.id)
        method = (a.method if a else "") or "-"
        result = (a.key_results[0] if a and a.key_results else "") or "-"
        lines.append(
            f"| {p.short_title or p.title} | {method} | {result} | {p.year or '-'} | {p.citation_count if p.citation_count is not None else '-'} |"
        )
    lines.append("")

    lines.append("## 四、研究空白与选题建议")
    lines.append("")
    for br, _ in by_branch.values():
        lines.append(f"### {br.name}")
        lines.append(f"- **研究空白**：{_strip_gap_prefix(br.gap_note) or '待补充'}")
        suggestion = _strip_suggestion_prefix(br.suggestion)
        lines.append(
            f"- **选题建议**：{suggestion or '结合跨子方向文献，优先选择有公开基准、可复现且近期高被引的方向切入。'}"
        )
        lines.append("")

    lines.append("## 五、参考文献")
    lines.append("")
    for idx, (_, p) in enumerate(pairs, start=1):
        lines.append(f"[{idx}] {_format_ppt_reference(p)}")
    lines.append("")
    return "\n".join(lines)


async def deliver_from_run(
    run: ResearchRun,
    action: Literal["pptx", "citations", "review"],
    selected_paper_ids: list[str],
    institution: dict[str, Any] | None,
    citation_format: str,
    llm_config: LLMConfig | None,
    aggregator: PaperAggregator,
    filename: str | None = None,
    store: ResearchRunStore | None = None,
) -> dict[str, Any]:
    """Generate citations, structured review Markdown, or group-meeting PPTX (with deep analysis)."""
    pairs = _resolve_selected_nodes(run, selected_paper_ids)
    if not pairs:
        return {"error": "当前文献地图为空或未选中有效论文。"}

    if action == "citations":
        identifiers = [p.doi or p.arxiv_id or p.openalex_id for _, p in pairs]
        identifiers = [x for x in identifiers if x]
        if identifiers:
            res = await mcp_server.export_citations(identifiers=identifiers, fmt=citation_format)  # type: ignore[arg-type]
            formatted_text = res.get("citations") or res.get("formatted_text") or ""
            if formatted_text:
                return {**res, "formatted_text": formatted_text}
        # Fallback formatting from cached map nodes
        lines = []
        for idx, (_, p) in enumerate(pairs, start=1):
            author_str = p.authors[0] if p.authors else "Unknown"
            ref_id = f" DOI:{p.doi}" if p.doi else (f" arXiv:{p.arxiv_id}" if p.arxiv_id else "")
            lines.append(f"[{idx}] {author_str}. {p.title}[J]. {p.venue or 'Journal'}, {p.year or '-'}.{ref_id}")
        return {"format": citation_format, "formatted_text": "\n".join(lines), "count": len(lines)}

    if action == "review":
        analyses = await _ensure_paper_analyses(run, pairs, aggregator, llm_config)
        md = _build_review_markdown(run, pairs, analyses)
        run.synthesis_markdown = md
        if store is not None:
            await store.save(run)
        return {"markdown": md, "count": len(pairs)}

    # action == "pptx"
    analyses = await _ensure_paper_analyses(run, pairs, aggregator, llm_config)
    if store is not None:
        await store.save(run)
    inst = institution or {}
    slides = _build_research_pptx_slides(run, pairs, institution=inst, analyses=analyses)
    out_name = filename or "research_landscape_report.pptx"
    return await execute_studio_tool(
        "generate_meeting_pptx",
        {"output_path": out_name, "slides": slides, "institution": inst},
        institution_override=inst,
    )
