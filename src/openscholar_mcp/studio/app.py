"""Starlette web application and CLI entrypoint for OpenScholar Studio."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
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
    {"id": "generic", "university": "XX 大学", "university_en": "Academic Presentation", "primary_color": "#0F4C81", "motto": "博学笃志 · 求实创新", "logo_path": None},
    {"id": "tsinghua", "university": "清华大学", "university_en": "Tsinghua University", "primary_color": "#660874", "motto": "自强不息 · 厚德载物", "logo_path": "bundled:tsinghua"},
    {"id": "pku", "university": "北京大学", "university_en": "Peking University", "primary_color": "#8B0012", "motto": "思想自由 · 兼容并包", "logo_path": None},
    {"id": "zju", "university": "浙江大学", "university_en": "Zhejiang University", "primary_color": "#003F88", "motto": "求是 · 创新", "logo_path": None},
    {"id": "fudan", "university": "复旦大学", "university_en": "Fudan University", "primary_color": "#0E419C", "motto": "博学而笃志 · 切问而近思", "logo_path": None},
    {"id": "sjtu", "university": "上海交通大学", "university_en": "Shanghai Jiao Tong University", "primary_color": "#A71930", "motto": "饮水思源 · 爱国荣校", "logo_path": None},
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
    return JSONResponse(res)


async def api_download_update(request: Request) -> JSONResponse:
    body = await request.json()
    dl_url = (body.get("download_url") or "").strip()
    filename = (body.get("asset_name") or body.get("filename") or "").strip() or None
    expected_size = body.get("asset_size")
    if not dl_url:
        latest = await check_for_updates(current_version=__version__)
        dl_url = str(latest.get("download_url") or "")
        filename = filename or latest.get("asset_name")
        expected_size = expected_size or latest.get("asset_size")
    if not dl_url:
        return JSONResponse({"error": "当前 Release 暂未附带 .exe 安装包，请前往 GitHub Releases 下载"}, status_code=400)
    try:
        res = await download_latest_installer(
            dl_url,
            filename=filename,
            expected_size=int(expected_size) if expected_size else None,
        )
        return JSONResponse(res)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=400)


async def api_launch_installer(request: Request) -> JSONResponse:
    body = await request.json()
    raw_path = (body.get("saved_path") or "").strip()
    if not raw_path:
        return JSONResponse({"error": "缺少安装包路径"}, status_code=400)
    target = Path(raw_path).resolve()
    allowed_dir = default_update_download_dir().resolve()
    if not target.is_file() or target.parent != allowed_dir or target.suffix.lower() != ".exe":
        return JSONResponse({"error": "非法的安装包路径"}, status_code=400)
    try:
        if os.name == "nt" and hasattr(os, "startfile"):
            os.startfile(str(target))  # noqa: S606
        else:
            subprocess.Popen([str(target)], close_fds=True)
        if getattr(sys, "frozen", False):
            threading.Timer(0.6, lambda: os._exit(0)).start()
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
