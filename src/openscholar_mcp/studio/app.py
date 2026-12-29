"""Starlette web application and CLI entrypoint for OpenScholar Studio."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import threading
import webbrowser
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from openscholar_mcp import __version__
from openscholar_mcp import server as mcp_server
from openscholar_mcp.config import get_settings
from openscholar_mcp.core.journal_tags import JournalTagMatcher
from openscholar_mcp.core.ppt_bridge import default_institution_from_settings
from openscholar_mcp.studio.llm_client import LLMConfig, run_agent_turn
from openscholar_mcp.studio.logo_fetcher import fetch_university_logo
from openscholar_mcp.studio.research_engine import (
    ResearchMode,
    ResearchRunStore,
    SubQueryPlan,
    deliver_from_run,
    execute_research_map,
    plan_research_run,
)
from openscholar_mcp.studio.tool_runner import EXPORTS_DIR, execute_studio_tool, get_studio_tools
from openscholar_mcp.studio.updater import (
    check_for_updates,
    default_update_download_dir,
    download_latest_installer,
    extract_version_from_filename,
    launch_installer_detached,
    load_pending_update,
    mark_pending_update_attempted,
    save_pending_update,
)

_run_store: ResearchRunStore | None = None


def get_run_store() -> ResearchRunStore:
    global _run_store
    if _run_store is None:
        _run_store = ResearchRunStore(get_settings().cache_dir / "research_runs.db")
    return _run_store


def set_run_store(store: ResearchRunStore | None) -> None:
    global _run_store
    _run_store = store

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_INDEX = STATIC_DIR / "index.html"
UPLOADS_DIR = EXPORTS_DIR / "uploads"

UNIVERSITY_PRESETS = [
    {"id": "generic", "university": "通用高校模板", "university_en": "Academic Presentation", "primary_color": "#0F4C81", "motto": "博学笃志 · 求实创新", "logo_path": None},
    # 985 高校（全部 39 所）
    {"id": "tsinghua", "university": "清华大学", "university_en": "Tsinghua University", "primary_color": "#660874", "motto": "自强不息 · 厚德载物", "logo_path": "bundled:tsinghua"},
    {"id": "pku", "university": "北京大学", "university_en": "Peking University", "primary_color": "#8B0012", "motto": "思想自由 · 兼容并包", "logo_path": None},
    {"id": "zju", "university": "浙江大学", "university_en": "Zhejiang University", "primary_color": "#003F88", "motto": "求是 · 创新", "logo_path": None},
    {"id": "fudan", "university": "复旦大学", "university_en": "Fudan University", "primary_color": "#0E419C", "motto": "博学而笃志 · 切问而近思", "logo_path": None},
    {"id": "sjtu", "university": "上海交通大学", "university_en": "Shanghai Jiao Tong University", "primary_color": "#A71930", "motto": "饮水思源 · 爱国荣校", "logo_path": None},
    {"id": "ustc", "university": "中国科学技术大学", "university_en": "University of Science and Technology of China", "primary_color": "#004B8D", "motto": "红专并进 · 理实交融", "logo_path": None},
    {"id": "nju", "university": "南京大学", "university_en": "Nanjing University", "primary_color": "#6A005F", "motto": "诚朴雄伟 · 励学敦行", "logo_path": None},
    {"id": "whu", "university": "武汉大学", "university_en": "Wuhan University", "primary_color": "#115740", "motto": "自强 · 弘毅 · 求是 · 拓新", "logo_path": None},
    {"id": "hust", "university": "华中科技大学", "university_en": "Huazhong University of Science and Technology", "primary_color": "#005596", "motto": "明德厚学 · 求是创新", "logo_path": None},
    {"id": "sysu", "university": "中山大学", "university_en": "Sun Yat-sen University", "primary_color": "#005826", "motto": "博学 · 审问 · 慎思 · 明辨 · 笃行", "logo_path": None},
    {"id": "hit", "university": "哈尔滨工业大学", "university_en": "Harbin Institute of Technology", "primary_color": "#003C71", "motto": "规格严格 · 功夫到家", "logo_path": None},
    {"id": "xjtu", "university": "西安交通大学", "university_en": "Xi'an Jiaotong University", "primary_color": "#00539B", "motto": "精勤求学 · 敦笃励志 · 果毅力行 · 忠恕任事", "logo_path": None},
    {"id": "buaa", "university": "北京航空航天大学", "university_en": "Beihang University", "primary_color": "#005BAC", "motto": "德才兼备 · 知行合一", "logo_path": None},
    {"id": "tongji", "university": "同济大学", "university_en": "Tongji University", "primary_color": "#004D95", "motto": "同舟共济", "logo_path": None},
    {"id": "nankai", "university": "南开大学", "university_en": "Nankai University", "primary_color": "#7D2377", "motto": "允公允能 · 日新月异", "logo_path": None},
    {"id": "tju", "university": "天津大学", "university_en": "Tianjin University", "primary_color": "#004C97", "motto": "实事求是", "logo_path": None},
    {"id": "xmu", "university": "厦门大学", "university_en": "Xiamen University", "primary_color": "#0B4EA2", "motto": "自强不息 · 止于至善", "logo_path": None},
    {"id": "scu", "university": "四川大学", "university_en": "Sichuan University", "primary_color": "#9E1B32", "motto": "海纳百川 · 有容乃大", "logo_path": None},
    {"id": "seu", "university": "东南大学", "university_en": "Southeast University", "primary_color": "#004E97", "motto": "止于至善", "logo_path": None},
    {"id": "bit", "university": "北京理工大学", "university_en": "Beijing Institute of Technology", "primary_color": "#005030", "motto": "德以明理 · 学以精工", "logo_path": None},
    {"id": "sdu", "university": "山东大学", "university_en": "Shandong University", "primary_color": "#9A1B26", "motto": "学无止境 · 气有浩然", "logo_path": None},
    {"id": "jlu", "university": "吉林大学", "university_en": "Jilin University", "primary_color": "#004B8D", "motto": "求实创新 · 励志图强", "logo_path": None},
    {"id": "csu", "university": "中南大学", "university_en": "Central South University", "primary_color": "#004D95", "motto": "知行合一 · 经世致用", "logo_path": None},
    {"id": "hnu", "university": "湖南大学", "university_en": "Hunan University", "primary_color": "#8E1B24", "motto": "实事求是 · 敢为人先", "logo_path": None},
    {"id": "cqu", "university": "重庆大学", "university_en": "Chongqing University", "primary_color": "#004B87", "motto": "耐劳苦 · 尚俭朴 · 勤学业 · 爱国家", "logo_path": None},
    {"id": "uestc", "university": "电子科技大学", "university_en": "University of Electronic Science and Technology of China", "primary_color": "#004098", "motto": "求实求真 · 大气大为", "logo_path": None},
    {"id": "dlut", "university": "大连理工大学", "university_en": "Dalian University of Technology", "primary_color": "#004C97", "motto": "海纳百川 · 自强不息 · 厚德笃学 · 知行合一", "logo_path": None},
    {"id": "nwpu", "university": "西北工业大学", "university_en": "Northwestern Polytechnical University", "primary_color": "#004B97", "motto": "公诚勇毅", "logo_path": None},
    {"id": "lzu", "university": "兰州大学", "university_en": "Lanzhou University", "primary_color": "#004B87", "motto": "自强不息 · 独树一帜", "logo_path": None},
    {"id": "ouc", "university": "中国海洋大学", "university_en": "Ocean University of China", "primary_color": "#005596", "motto": "海纳百川 · 取则行远", "logo_path": None},
    {"id": "scut", "university": "华南理工大学", "university_en": "South China University of Technology", "primary_color": "#00539B", "motto": "博学慎思 · 明辨笃行", "logo_path": None},
    {"id": "bnu", "university": "北京师范大学", "university_en": "Beijing Normal University", "primary_color": "#003E7E", "motto": "学为人师 · 行为世范", "logo_path": None},
    {"id": "ecnu", "university": "华东师范大学", "university_en": "East China Normal University", "primary_color": "#9E1B32", "motto": "求实创造 · 为人师表", "logo_path": None},
    {"id": "cau", "university": "中国农业大学", "university_en": "China Agricultural University", "primary_color": "#005826", "motto": "解民生之多艰 · 育天下之英才", "logo_path": None},
    {"id": "ruc", "university": "中国人民大学", "university_en": "Renmin University of China", "primary_color": "#8E1B24", "motto": "实事求是", "logo_path": None},
    {"id": "neu", "university": "东北大学", "university_en": "Northeastern University", "primary_color": "#004B87", "motto": "自强不息 · 知行合一", "logo_path": None},
    {"id": "nwafu", "university": "西北农林科技大学", "university_en": "Northwest A&F University", "primary_color": "#005826", "motto": "诚朴勇毅", "logo_path": None},
    {"id": "muc", "university": "中央民族大学", "university_en": "Minzu University of China", "primary_color": "#8E1B24", "motto": "美美与共 · 知行合一", "logo_path": None},
    {"id": "nudt", "university": "国防科技大学", "university_en": "National University of Defense Technology", "primary_color": "#003366", "motto": "厚德博学 · 强军兴国", "logo_path": None},
    # 顶尖 211 / 双一流及中国科学院
    {"id": "ucas", "university": "中国科学院大学", "university_en": "University of Chinese Academy of Sciences", "primary_color": "#003E7E", "motto": "博学笃志 · 格物明德", "logo_path": None},
    {"id": "ustb", "university": "北京科技大学", "university_en": "University of Science and Technology Beijing", "primary_color": "#004B8D", "motto": "求实鼎新", "logo_path": None},
    {"id": "bjtu", "university": "北京交通大学", "university_en": "Beijing Jiaotong University", "primary_color": "#004B8D", "motto": "知行", "logo_path": None},
    {"id": "bupt", "university": "北京邮电大学", "university_en": "Beijing University of Posts and Telecommunications", "primary_color": "#004B8D", "motto": "厚德博学 · 敬业乐群", "logo_path": None},
    {"id": "nuaa", "university": "南京航空航天大学", "university_en": "Nanjing University of Aeronautics and Astronautics", "primary_color": "#004B8D", "motto": "智周万物 · 道济天下", "logo_path": None},
    {"id": "njust", "university": "南京理工大学", "university_en": "Nanjing University of Science and Technology", "primary_color": "#5B2C6F", "motto": "进德修业 · 志道鼎新", "logo_path": None},
    {"id": "xidian", "university": "西安电子科技大学", "university_en": "Xidian University", "primary_color": "#004B8D", "motto": "厚德 · 求真 · 砺学 · 笃行", "logo_path": None},
    {"id": "hrbeu", "university": "哈尔滨工程大学", "university_en": "Harbin Engineering University", "primary_color": "#004B8D", "motto": "大工至善 · 大学至真", "logo_path": None},
    {"id": "whut", "university": "武汉理工大学", "university_en": "Wuhan University of Technology", "primary_color": "#004B8D", "motto": "厚德博学 · 追求卓越", "logo_path": None},
    {"id": "suda", "university": "苏州大学", "university_en": "Soochow University", "primary_color": "#8E1B24", "motto": "养天地正气 · 法古今完人", "logo_path": None},
    {"id": "ecust", "university": "华东理工大学", "university_en": "East China University of Science and Technology", "primary_color": "#004B8D", "motto": "勤奋求实 · 励志明德", "logo_path": None},
    {"id": "swjtu", "university": "西南交通大学", "university_en": "Southwest Jiaotong University", "primary_color": "#004B8D", "motto": "竢实扬华 · 自强不息", "logo_path": None},
    {"id": "jnu", "university": "暨南大学", "university_en": "Jinan University", "primary_color": "#005826", "motto": "忠信笃敬", "logo_path": None},
    {"id": "sustech", "university": "南方科技大学", "university_en": "Southern University of Science and Technology", "primary_color": "#E65100", "motto": "明德求是 · 日新自强", "logo_path": None},
    {"id": "szu", "university": "深圳大学", "university_en": "Shenzhen University", "primary_color": "#8E1B24", "motto": "自立 · 自律 · 自强", "logo_path": None},
]


def _sse_line(event_type: str, data: dict[str, Any]) -> str:
    return f"event: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def index(_request: Request) -> HTMLResponse:
    html_text = STATIC_INDEX.read_text(encoding="utf-8")
    return HTMLResponse(html_text)


async def health(_request: Request) -> JSONResponse:
    settings = get_settings()
    inst = default_institution_from_settings(settings)
    agg = mcp_server.get_aggregator()
    return JSONResponse(
        {
            "status": "ok",
            "version": __version__,
            "ppt_master_ready": settings.resolve_ppt_master_dir() is not None,
            "journal_tags_count": agg._tag_matcher.count(),
            "institution": {
                "university": inst.university,
                "primary_color": inst.primary_color,
                "motto": inst.motto,
                "presenter": inst.presenter or "",
                "advisor": inst.advisor or "",
                "contact": inst.contact or "",
            },
            "presets": UNIVERSITY_PRESETS,
        }
    )


async def test_llm(request: Request) -> JSONResponse:
    body = await request.json()
    cfg = LLMConfig.model_validate(body.get("llm") or body)
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=10.0)) as client:
        try:
            if cfg.provider == "openai_compatible":
                base = cfg.base_url.rstrip("/")
                url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
                headers = {"Content-Type": "application/json"}
                if cfg.api_key.strip():
                    headers["Authorization"] = f"Bearer {cfg.api_key.strip()}"
                resp = await client.post(
                    url,
                    headers=headers,
                    json={
                        "model": cfg.model,
                        "messages": [{"role": "user", "content": "Reply with OK"}],
                        "max_tokens": 16,
                    },
                )
                resp.raise_for_status()
            elif cfg.provider == "anthropic":
                base = (cfg.base_url.rstrip("/") or "https://api.anthropic.com/v1").rstrip("/")
                url = base if base.endswith("/messages") else f"{base}/messages"
                resp = await client.post(
                    url,
                    headers={
                        "Content-Type": "application/json",
                        "x-api-key": cfg.api_key.strip(),
                        "anthropic-version": "2023-06-01",
                    },
                    json={
                        "model": cfg.model,
                        "messages": [{"role": "user", "content": "Reply with OK"}],
                        "max_tokens": 16,
                    },
                )
                resp.raise_for_status()
            elif cfg.provider == "gemini":
                base = (
                    cfg.base_url.rstrip("/")
                    or "https://generativelanguage.googleapis.com/v1beta"
                ).rstrip("/")
                url = f"{base}/models/{cfg.model}:generateContent"
                resp = await client.post(
                    url,
                    headers={
                        "Content-Type": "application/json",
                        "x-goog-api-key": cfg.api_key.strip(),
                    },
                    json={"contents": [{"role": "user", "parts": [{"text": "Reply with OK"}]}]},
                )
                resp.raise_for_status()
            return JSONResponse({"ok": True, "message": f"连接成功 ({cfg.model})"})
        except httpx.HTTPStatusError as exc:
            return JSONResponse(
                {"ok": False, "message": f"HTTP {exc.response.status_code}: {exc.response.text[:300]}"},
                status_code=400,
            )
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)


async def chat_stream(request: Request) -> StreamingResponse:
    body = await request.json()
    cfg = LLMConfig.model_validate(body.get("llm") or {})
    messages = body.get("messages") or []
    institution = body.get("institution") or None
    tools = get_studio_tools()

    async def _executor(name: str, args: dict[str, Any]) -> dict[str, Any]:
        return await execute_studio_tool(name, args, institution_override=institution)

    async def _event_gen() -> AsyncIterator[str]:
        async for ev in run_agent_turn(cfg, messages, tools, _executor):
            yield _sse_line(ev.type, ev.data)

    return StreamingResponse(_event_gen(), media_type="text/event-stream")


async def api_search(request: Request) -> JSONResponse:
    body = await request.json()
    result = await mcp_server.search_papers(
        query=body.get("query", ""),
        limit=int(body.get("limit", 10)),
        year_from=body.get("year_from"),
        year_to=body.get("year_to"),
        mdpi_only=bool(body.get("mdpi_only", False)),
        open_access_only=bool(body.get("open_access_only", False)),
        sources=body.get("sources"),
    )
    return JSONResponse(result)


async def api_export_citations(request: Request) -> JSONResponse:
    body = await request.json()
    result = await mcp_server.export_citations(
        identifiers=body.get("identifiers") or [],
        fmt=body.get("format", "gbt7714"),
    )
    if "formatted_text" not in result and "citations" in result:
        result = {**result, "formatted_text": result["citations"]}
    return JSONResponse(result)


async def api_generate_pptx(request: Request) -> JSONResponse:
    body = await request.json()
    topic = (body.get("topic") or "学术文献组会汇报").strip()
    subtitle = (body.get("subtitle") or "OpenScholar 检索核验与精读总结").strip()
    papers = body.get("papers") or []
    institution = body.get("institution") or {}
    filename = body.get("filename") or "openscholar_meeting_report.pptx"

    slides: list[dict[str, Any]]
    if body.get("slides"):
        slides = body["slides"]
    else:
        toc_items = [
            {"num": "01", "title": "研究背景与核心要点", "subtitle": "检索主题与关键文献聚焦"},
            {"num": "02", "title": "多文献横向对比矩阵", "subtitle": "来源、开放获取状态与被引频次"},
            {"num": "03", "title": "核验参考文献", "subtitle": "标准引文格式汇总"},
        ]
        pillars = []
        for idx, p in enumerate(papers[:3], start=1):
            venue = p.get("venue") or "学术期刊"
            yr = p.get("year") or "未知年份"
            title = (p.get("title") or "Untitled")[:42]
            abs_txt = (p.get("abstract") or "已通过官方元数据接口核验，建议结合 OA 全文进一步精读。")[:90]
            pillars.append(
                {
                    "badge": f"{idx:02d}",
                    "heading": f"{title}...",
                    "body": abs_txt,
                    "highlight": f"{venue} ({yr})",
                }
            )
        if not pillars:
            pillars = [
                {"badge": "01", "heading": "真实来源核验", "body": "支持 OpenAlex、Crossref (MDPI)、arXiv 与 Europe PMC 联合检索。", "highlight": "零虚假文献"},
                {"badge": "02", "heading": "克制科研视觉", "body": "白灰主画布 + 单一校色顶底条 + 学术三线表。", "highlight": "清华风格母版"},
                {"badge": "03", "heading": "原生可编辑输出", "body": "直接编译为单个 .pptx 文件，无中间过程文件残留。", "highlight": "即下即讲"},
            ]

        table_rows = []
        refs = []
        for p in papers[:6]:
            authors = p.get("authors") or []
            first_author = authors[0].get("name") if authors and isinstance(authors[0], dict) else "Unknown"
            yr = str(p.get("year") or "-")
            venue = (p.get("venue") or "-")[:22]
            oa = "OA" if p.get("is_open_access") else "Closed"
            cites = str(p.get("citation_count") if p.get("citation_count") is not None else "-")
            t = (p.get("title") or "")[:44]
            table_rows.append([f"{first_author} ({yr})", venue, oa, cites, t])
            ident = p.get("doi") or p.get("arxiv_id") or ""
            refs.append(f"{first_author}. {p.get('title')}[J]. {venue}, {yr}. {ident}".strip())

        if not table_rows:
            table_rows = [["示例作者 (2025)", "Nanomaterials", "OA", "12", "请在文献检索页勾选论文后生成"]]
        if not refs:
            refs = ["[1] 请先在文献检索页勾选真实文献，或由 AI 助手自动检索并生成参考文献。"]

        slides = [
            {
                "layout": "cover",
                "title": topic,
                "subtitle": subtitle,
                "author": institution.get("presenter") or "汇报人",
            },
            {"layout": "toc", "title": "汇报目录", "toc_items": toc_items},
            {"layout": "pillars", "title": f"{topic} — 核心文献要点", "cards": pillars},
            {
                "layout": "comparison_table",
                "title": "多文献横向对比矩阵",
                "table_headers": ["第一作者 (年份)", "期刊 / 平台", "OA", "被引", "核心题目"],
                "table_rows": table_rows,
                "column_widths": [1.5, 1.3, 0.7, 0.6, 3.8],
            },
            {"layout": "references", "title": "参考文献", "bullets": refs},
            {
                "layout": "closing",
                "title": "致谢与交流",
                "subtitle": "感谢聆听 · 敬请批评指正",
                "author": institution.get("presenter") or "",
                "contact_info": institution.get("contact") or "",
            },
        ]

    result = await execute_studio_tool(
        "generate_meeting_pptx",
        {"output_path": filename, "slides": slides, "institution": institution},
        institution_override=institution,
    )
    return JSONResponse(result)


async def upload_logo(request: Request) -> JSONResponse:
    form = await request.form()
    file = form.get("file")
    if file is None or not hasattr(file, "read"):
        return JSONResponse({"error": "No file uploaded"}, status_code=400)
    raw = await file.read()
    if len(raw) > 5 * 1024 * 1024:
        return JSONResponse({"error": "Logo file too large (max 5MB)"}, status_code=400)
    suffix = Path(getattr(file, "filename", "logo.png")).suffix.lower()
    if suffix not in (".png", ".jpg", ".jpeg", ".webp"):
        suffix = ".png"
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    dest = (UPLOADS_DIR / f"custom_logo{suffix}").resolve()
    dest.write_bytes(raw)
    return JSONResponse({
        "logo_path": str(dest),
        "filename": dest.name,
        "preview_url": f"/api/logo-preview/{dest.name}",
    })


async def fetch_logo(request: Request) -> JSONResponse:
    body = await request.json()
    query = (body.get("url") or body.get("university") or "").strip()
    if not query:
        return JSONResponse({"error": "请填写学校名称或官网地址"}, status_code=400)
    try:
        res = await fetch_university_logo(query, UPLOADS_DIR)
        res["preview_url"] = f"/api/logo-preview/{res['filename']}"
        return JSONResponse(res)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=400)


async def logo_preview(request: Request) -> FileResponse | JSONResponse:
    filename = Path(request.path_params["filename"]).name
    target = (UPLOADS_DIR / filename).resolve()
    if not target.is_file() or target.parent != UPLOADS_DIR.resolve():
        return JSONResponse({"error": "Logo not found"}, status_code=404)
    return FileResponse(path=target)


async def download_pptx(request: Request) -> FileResponse | JSONResponse:
    filename = Path(request.path_params["filename"]).name
    target = (EXPORTS_DIR / filename).resolve()
    if not target.is_file() or target.parent != EXPORTS_DIR:
        return JSONResponse({"error": "File not found"}, status_code=404)
    return FileResponse(
        path=target,
        filename=filename,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
    )


async def api_save_pptx(request: Request) -> JSONResponse:
    """Copy a generated PPTX in EXPORTS_DIR to a user-chosen path (native Save As dialog in desktop)."""
    body = await request.json()
    filename = Path(str(body.get("filename") or "")).name
    if not filename:
        return JSONResponse({"error": "缺少文件名"}, status_code=400)
    src = (EXPORTS_DIR / filename).resolve()
    if not src.is_file() or src.parent != EXPORTS_DIR:
        return JSONResponse({"error": "未找到对应的 PPTX 文件"}, status_code=404)

    raw_target = (body.get("target_path") or "").strip()
    if not raw_target:
        try:
            import webview

            if webview.windows:
                default_dir = Path.home() / "Desktop"
                if not default_dir.is_dir():
                    default_dir = Path.home()
                picked = webview.windows[0].create_file_dialog(
                    webview.SAVE_DIALOG,
                    directory=str(default_dir),
                    save_filename=filename,
                    file_types=("PowerPoint (*.pptx)", "All files (*.*)"),
                )
                if not picked:
                    return JSONResponse({"ok": False, "cancelled": True})
                raw_target = str(picked[0] if isinstance(picked, (list, tuple)) else picked)
            else:
                return JSONResponse({"ok": False, "fallback_download": True})
        except Exception:  # noqa: BLE001
            return JSONResponse({"ok": False, "fallback_download": True})

    dest = Path(raw_target).expanduser().resolve()
    if dest.suffix.lower() != ".pptx":
        dest = dest.with_suffix(".pptx")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    return JSONResponse({"ok": True, "saved_path": str(dest), "filename": dest.name})


async def research_plan(request: Request) -> JSONResponse:
    body = await request.json()
    topic = (body.get("topic") or "").strip()
    if not topic:
        return JSONResponse({"error": "请填写研究方向"}, status_code=400)
    mode: ResearchMode = "deep" if body.get("mode") == "deep" else "fast"
    year_from = int(body.get("year_from") or 2024)
    year_to = int(body.get("year_to") or 2026)
    llm_raw = body.get("llm")
    llm_cfg = LLMConfig.model_validate(llm_raw) if isinstance(llm_raw, dict) else None
    run = await plan_research_run(
        topic=topic,
        mode=mode,
        year_from=year_from,
        year_to=year_to,
        llm_config=llm_cfg,
        store=get_run_store(),
    )
    return JSONResponse({"run": run.model_dump()})


async def research_build_map(request: Request) -> StreamingResponse | JSONResponse:
    run_id = request.path_params["run_id"]
    store = get_run_store()
    run = await store.get(run_id)
    if run is None:
        return JSONResponse({"error": "调研任务不存在"}, status_code=404)

    body = await request.json()
    if isinstance(body.get("queries"), list):
        run.queries = [SubQueryPlan.model_validate(q) for q in body["queries"]]
    if body.get("year_from"):
        run.year_from = int(body["year_from"])
    if body.get("year_to"):
        run.year_to = int(body["year_to"])
    if body.get("mode") in ("fast", "deep"):
        run.mode = body["mode"]
    llm_raw = body.get("llm")
    llm_cfg = LLMConfig.model_validate(llm_raw) if isinstance(llm_raw, dict) else None
    agg = mcp_server.get_aggregator()

    async def _gen() -> AsyncIterator[str]:
        async for ev in execute_research_map(run, agg, store, llm_config=llm_cfg):
            yield _sse_line(ev["type"], ev["data"])

    return StreamingResponse(_gen(), media_type="text/event-stream")


async def research_list_runs(_request: Request) -> JSONResponse:
    runs = await get_run_store().list_runs(limit=30)
    return JSONResponse({"runs": runs})


async def research_get_run(request: Request) -> JSONResponse:
    run = await get_run_store().get(request.path_params["run_id"])
    if run is None:
        return JSONResponse({"error": "调研任务不存在"}, status_code=404)
    return JSONResponse({"run": run.model_dump()})


async def research_select_papers(request: Request) -> JSONResponse:
    store = get_run_store()
    run = await store.get(request.path_params["run_id"])
    if run is None:
        return JSONResponse({"error": "调研任务不存在"}, status_code=404)
    body = await request.json()
    run.selected_paper_ids = [str(x) for x in (body.get("selected_paper_ids") or [])]
    await store.save(run)
    return JSONResponse({"ok": True, "selected_count": len(run.selected_paper_ids)})


async def research_deliver(request: Request) -> JSONResponse:
    store = get_run_store()
    run = await store.get(request.path_params["run_id"])
    if run is None:
        return JSONResponse({"error": "调研任务不存在"}, status_code=404)
    body = await request.json()
    action = body.get("action") or "citations"
    if action not in ("pptx", "citations", "review"):
        return JSONResponse({"error": f"不支持的交付类型: {action}"}, status_code=400)
    selected_ids = body.get("selected_paper_ids")
    if not isinstance(selected_ids, list):
        selected_ids = run.selected_paper_ids
    llm_raw = body.get("llm")
    llm_cfg = LLMConfig.model_validate(llm_raw) if isinstance(llm_raw, dict) else None
    result = await deliver_from_run(
        run=run,
        action=action,
        selected_paper_ids=[str(x) for x in selected_ids],
        institution=body.get("institution"),
        citation_format=str(body.get("format") or "gbt7714"),
        llm_config=llm_cfg,
        aggregator=mcp_server.get_aggregator(),
        filename=body.get("filename"),
    )
    if action == "review" and result.get("markdown"):
        run.synthesis_markdown = result["markdown"]
        await store.save(run)
    return JSONResponse(result)


async def upload_journal_tags(request: Request) -> JSONResponse:
    form = await request.form()
    file = form.get("file")
    if file is None or not hasattr(file, "read"):
        return JSONResponse({"error": "未上传文件"}, status_code=400)
    raw = await file.read()
    if len(raw) > 20 * 1024 * 1024:
        return JSONResponse({"error": "分区表文件过大（上限 20MB）"}, status_code=400)
    suffix = Path(getattr(file, "filename", "journal_tags.csv")).suffix.lower()
    if suffix not in (".csv", ".json"):
        return JSONResponse({"error": "仅支持 .csv 或 .json 格式的分区表"}, status_code=400)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    dest = (UPLOADS_DIR / f"journal_tags{suffix}").resolve()
    dest.write_bytes(raw)
    matcher = JournalTagMatcher(dest, load_default_cas=True)
    agg = mcp_server.get_aggregator()
    agg._tag_matcher = matcher
    return JSONResponse({"path": str(dest), "filename": dest.name, "count": matcher.count()})


async def api_check_update(_request: Request) -> JSONResponse:
    res = await check_for_updates(current_version=__version__)
    pending = load_pending_update(current_version=__version__)
    if pending:
        res["pending_update"] = pending
    return JSONResponse(res)


async def api_pending_update(_request: Request) -> JSONResponse:
    return JSONResponse({"pending": load_pending_update(current_version=__version__)})


async def api_download_update(request: Request) -> JSONResponse:
    body = await request.json()
    dl_url = (body.get("download_url") or "").strip()
    filename = (body.get("asset_name") or body.get("filename") or "").strip() or None
    expected_size = body.get("asset_size")
    latest_version = (body.get("latest_version") or "").strip() or None
    if not dl_url:
        latest = await check_for_updates(current_version=__version__)
        dl_url = str(latest.get("download_url") or "")
        filename = filename or latest.get("asset_name")
        expected_size = expected_size or latest.get("asset_size")
        latest_version = latest_version or latest.get("latest_version") or latest.get("latest_tag")
    if not dl_url:
        return JSONResponse({"error": "当前 Release 暂未附带 .exe 安装包，请前往 GitHub Releases 下载"}, status_code=400)
    try:
        res = await download_latest_installer(
            dl_url,
            filename=filename,
            expected_size=int(expected_size) if expected_size else None,
        )
        ver = (latest_version or "").lstrip("vV") or extract_version_from_filename(res["filename"])
        save_pending_update(
            saved_path=res["saved_path"],
            version=ver,
            filename=res["filename"],
            size_bytes=res["size_bytes"],
            auto_install_on_restart=True,
        )
        if ver:
            res["version"] = ver
        return JSONResponse(res)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=400)


async def api_launch_installer(request: Request) -> JSONResponse:
    body = await request.json()
    raw_path = (body.get("saved_path") or "").strip()
    if not raw_path:
        pending = load_pending_update(current_version=__version__)
        raw_path = str(pending.get("saved_path") or "") if pending else ""
    if not raw_path:
        return JSONResponse({"error": "缺少安装包路径"}, status_code=400)
    target = Path(raw_path).resolve()
    allowed_dir = default_update_download_dir().resolve()
    if not target.is_file() or target.parent != allowed_dir or target.suffix.lower() != ".exe":
        return JSONResponse({"error": "非法的安装包路径"}, status_code=400)
    try:
        mark_pending_update_attempted()
        launch_installer_detached(
            target,
            current_pid=os.getpid(),
            current_exe=sys.executable,
        )
        is_desktop = getattr(sys, "frozen", False) or os.environ.get("OPENSCHOLAR_DESKTOP") == "1"
        if is_desktop and "PYTEST_CURRENT_TEST" not in os.environ:
            threading.Timer(0.5, lambda: os._exit(0)).start()
        return JSONResponse({"ok": True, "launched": str(target), "restarting": True})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": f"启动安装程序失败: {exc}"}, status_code=400)


def _studio_settings_path() -> Path:
    return (get_settings().cache_dir / "studio_settings.json").resolve()


async def api_get_settings(_request: Request) -> JSONResponse:
    path = _studio_settings_path()
    if not path.is_file():
        return JSONResponse({})
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return JSONResponse(data if isinstance(data, dict) else {})
    except Exception:  # noqa: BLE001
        return JSONResponse({})


async def api_save_settings(request: Request) -> JSONResponse:
    body = await request.json()
    if not isinstance(body, dict):
        return JSONResponse({"error": "Invalid settings payload"}, status_code=400)
    path = _studio_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except Exception:  # noqa: BLE001
            existing = {}
    for key in ("presetKey", "llmCfg", "institution"):
        if key in body:
            existing[key] = body[key]
    path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    return JSONResponse({"ok": True})


def create_app() -> Starlette:
    """Create the OpenScholar Studio ASGI application."""
    routes: list[Any] = [
        Route("/", index, methods=["GET"]),
        Route("/api/health", health, methods=["GET"]),
        Route("/api/settings", api_get_settings, methods=["GET"]),
        Route("/api/settings", api_save_settings, methods=["POST"]),
        Route("/api/check-update", api_check_update, methods=["GET"]),
        Route("/api/pending-update", api_pending_update, methods=["GET"]),
        Route("/api/download-update", api_download_update, methods=["POST"]),
        Route("/api/launch-installer", api_launch_installer, methods=["POST"]),
        Route("/api/test-llm", test_llm, methods=["POST"]),
        Route("/api/chat", chat_stream, methods=["POST"]),
        Route("/api/search", api_search, methods=["POST"]),
        Route("/api/export-citations", api_export_citations, methods=["POST"]),
        Route("/api/generate-pptx", api_generate_pptx, methods=["POST"]),
        Route("/api/save-pptx", api_save_pptx, methods=["POST"]),
        Route("/api/upload-logo", upload_logo, methods=["POST"]),
        Route("/api/fetch-logo", fetch_logo, methods=["POST"]),
        Route("/api/logo-preview/{filename:str}", logo_preview, methods=["GET"]),
        Route("/api/upload-journal-tags", upload_journal_tags, methods=["POST"]),
        Route("/api/research/plan", research_plan, methods=["POST"]),
        Route("/api/research/runs", research_list_runs, methods=["GET"]),
        Route("/api/research/{run_id:str}/build-map", research_build_map, methods=["POST"]),
        Route("/api/research/{run_id:str}/select", research_select_papers, methods=["POST"]),
        Route("/api/research/{run_id:str}/deliver", research_deliver, methods=["POST"]),
        Route("/api/research/{run_id:str}", research_get_run, methods=["GET"]),
        Route("/api/download/{filename:str}", download_pptx, methods=["GET"]),
    ]
    assets_dir = STATIC_DIR / "assets"
    if assets_dir.is_dir():
        routes.append(Mount("/assets", app=StaticFiles(directory=str(assets_dir)), name="assets"))
    return Starlette(routes=routes)


app = create_app()


def main() -> None:
    """CLI entrypoint for `openscholar-studio`."""
    parser = argparse.ArgumentParser(description="Run OpenScholar Studio local web client")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    print(f"OpenScholar Studio running at {url}")
    if not args.no_browser:
        webbrowser.open(url)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
