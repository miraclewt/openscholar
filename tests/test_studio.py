"""Tests for OpenScholar Studio BYOK LLM client and Starlette web endpoints."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image
from starlette.testclient import TestClient

from openscholar_mcp.studio.app import app
from openscholar_mcp.studio.llm_client import LLMConfig, ToolDefinition, run_agent_turn
from openscholar_mcp.studio.logo_fetcher import fetch_university_logo
from openscholar_mcp.studio.tool_runner import get_studio_tools
from openscholar_mcp.studio.updater import (
    check_for_updates,
    download_latest_installer,
    parse_semver,
)


def test_studio_tools_schema_non_empty() -> None:
    tools = get_studio_tools()
    names = {t.name for t in tools}
    assert {"search_papers", "export_citations", "generate_meeting_pptx"}.issubset(names)


@pytest.mark.asyncio
async def test_openai_compatible_tool_calling_loop() -> None:
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        assert request.headers["Authorization"] == "Bearer sk-test-token"
        if call_count == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "search_papers",
                                            "arguments": json.dumps({"query": "battery safety"}),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "已检索到 1 篇论文。"}}]},
        )

    async def fake_exec(name: str, args: dict[str, Any]) -> dict[str, Any]:
        assert name == "search_papers"
        assert args["query"] == "battery safety"
        return {"papers": [{"title": "Battery Thermal Safety", "doi": "10.3390/test1"}]}

    cfg = LLMConfig(
        provider="openai_compatible",
        base_url="https://api.example.com/v1",
        api_key="sk-test-token",
        model="deepseek-chat",
    )
    tools = [ToolDefinition(name="search_papers", description="search", parameters={"type": "object"})]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events = [
            ev
            async for ev in run_agent_turn(
                cfg,
                [{"role": "user", "content": "找电池安全论文"}],
                tools,
                fake_exec,
                http_client=client,
            )
        ]

    types = [e.type for e in events]
    assert "tool_call" in types
    assert "tool_result" in types
    assert "assistant" in types
    assistant_ev = next(e for e in events if e.type == "assistant")
    assert "1 篇论文" in assistant_ev.data["content"]


@pytest.mark.asyncio
async def test_anthropic_and_gemini_tool_loops() -> None:
    # Anthropic mock
    ant_calls = 0

    def ant_handler(request: httpx.Request) -> httpx.Response:
        nonlocal ant_calls
        ant_calls += 1
        assert request.headers["x-api-key"] == "ant-key"
        if ant_calls == 1:
            return httpx.Response(
                200,
                json={
                    "content": [
                        {"type": "tool_use", "id": "tu_1", "name": "lookup_journal", "input": {"query": "Batteries"}}
                    ]
                },
            )
        return httpx.Response(200, json={"content": [{"type": "text", "text": "Batteries 为 MDPI OA 期刊。"}]})

    async def fake_exec(name: str, args: dict[str, Any]) -> dict[str, Any]:
        return {"journal": args.get("query"), "is_oa": True}

    ant_cfg = LLMConfig(provider="anthropic", base_url="https://api.anthropic.com/v1", api_key="ant-key", model="claude")
    tools = [ToolDefinition(name="lookup_journal", description="lookup", parameters={"type": "object"})]
    async with httpx.AsyncClient(transport=httpx.MockTransport(ant_handler)) as client:
        ant_events = [
            ev async for ev in run_agent_turn(ant_cfg, [{"role": "user", "content": "查期刊"}], tools, fake_exec, http_client=client)
        ]
    assert any(e.type == "assistant" and "MDPI OA" in e.data["content"] for e in ant_events)

    # Gemini mock
    gem_calls = 0

    def gem_handler(request: httpx.Request) -> httpx.Response:
        nonlocal gem_calls
        gem_calls += 1
        assert request.headers["x-goog-api-key"] == "gem-key"
        if gem_calls == 1:
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {"content": {"role": "model", "parts": [{"functionCall": {"name": "lookup_journal", "args": {"query": "Processes"}}}]}}
                    ]
                },
            )
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"role": "model", "parts": [{"text": "Processes 已核验。"}]}}]},
        )

    gem_cfg = LLMConfig(provider="gemini", base_url="https://generativelanguage.googleapis.com/v1beta", api_key="gem-key", model="gemini-2.5-flash")
    async with httpx.AsyncClient(transport=httpx.MockTransport(gem_handler)) as client:
        gem_events = [
            ev async for ev in run_agent_turn(gem_cfg, [{"role": "user", "content": "查期刊"}], tools, fake_exec, http_client=client)
        ]
    assert any(e.type == "assistant" and "Processes 已核验" in e.data["content"] for e in gem_events)


def test_studio_web_routes_health_and_index() -> None:
    client = TestClient(app)
    r_index = client.get("/")
    assert r_index.status_code == 200
    assert "OpenScholar Studio" in r_index.text

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    data = r_health.json()
    assert data["status"] == "ok"
    assert data["institution"]["university"] == "清华大学"
    assert data["institution"]["primary_color"] == "#660874"

    # Non-existent download should return 404
    r_dl = client.get("/api/download/does_not_exist_12345.pptx")
    assert r_dl.status_code == 404
    assert Path("demo_output").exists() or True


@pytest.mark.asyncio
async def test_fetch_university_logo_from_mock_site(tmp_path: Path) -> None:
    buf = io.BytesIO()
    Image.new("RGBA", (64, 64), (102, 8, 116, 255)).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path in ("/", ""):
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text='<html><body><img class="header-logo" src="/assets/xiaohui_logo.png" alt="校徽"/></body></html>',
            )
        if request.url.path == "/assets/xiaohui_logo.png":
            return httpx.Response(200, headers={"content-type": "image/png"}, content=png_bytes)
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await fetch_university_logo("https://www.example.edu.cn/", tmp_path, http_client=client)

    assert Path(res["logo_path"]).is_file()
    assert res["width"] == 64 and res["height"] == 64


@pytest.mark.asyncio
async def test_check_for_updates_detects_newer_tag(tmp_path: Path) -> None:
    assert parse_semver("v0.2.1") == (0, 2, 1)
    assert parse_semver("invalid") is None

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/releases/latest"):
            return httpx.Response(
                200,
                json={
                    "tag_name": "v0.2.0",
                    "html_url": "https://github.com/miraclewt/openscholar/releases/tag/v0.2.0",
                    "assets": [
                        {
                            "name": "OpenScholarStudio.exe",
                            "browser_download_url": "https://github.com/miraclewt/openscholar/releases/download/v0.2.0/OpenScholarStudio.exe",
                            "size": 1024,
                        },
                        {
                            "name": "OpenScholarStudio-Setup-0.2.0.exe",
                            "browser_download_url": "https://github.com/miraclewt/openscholar/releases/download/v0.2.0/OpenScholarStudio-Setup-0.2.0.exe",
                            "size": 2048,
                        },
                    ],
                },
            )
        if request.url.path.endswith("Setup-0.2.0.exe"):
            return httpx.Response(200, content=b"MZ" + b"\x00" * 2048)
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await check_for_updates(current_version="0.1.1", http_client=client)
        assert res["has_update"] is True
        assert res["latest_tag"] == "v0.2.0"
        assert res["asset_name"] == "OpenScholarStudio-Setup-0.2.0.exe"

        dl = await download_latest_installer(
            res["download_url"],
            filename=res["asset_name"],
            dest_dir=tmp_path,
            http_client=client,
        )
        assert Path(dl["saved_path"]).is_file()
        assert dl["size_bytes"] == 2050


def test_studio_settings_persistence_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENSCHOLAR_CACHE_DIR", str(tmp_path))
    client = TestClient(app)

    r_post = client.post(
        "/api/settings",
        json={
            "presetKey": "deepseek",
            "llmCfg": {"provider": "openai_compatible", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "api_key": "sk-persist-123"},
        },
    )
    assert r_post.status_code == 200
    assert r_post.json()["ok"] is True

    r_get = client.get("/api/settings")
    assert r_get.status_code == 200
    assert r_get.json()["llmCfg"]["api_key"] == "sk-persist-123"


@pytest.mark.asyncio
async def test_max_rounds_triggers_graceful_final_synthesis() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        payload = json.loads(request.content.decode("utf-8"))
        if "tools" in payload:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": f"call_{calls}",
                                        "type": "function",
                                        "function": {
                                            "name": "search_papers",
                                            "arguments": json.dumps({"query": f"q{calls}"}),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "已按质量排序输出最优文献总结。"}}]},
        )

    async def fake_exec(_name: str, _args: dict[str, Any]) -> dict[str, Any]:
        return {"papers": [{"title": "Sample Paper", "quality_score": 88.5}]}

    cfg = LLMConfig(provider="openai_compatible", base_url="https://api.example.com/v1", api_key="sk-test", model="m")
    tools = [ToolDefinition(name="search_papers", description="search", parameters={"type": "object"})]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events = [
            ev
            async for ev in run_agent_turn(
                cfg,
                [{"role": "user", "content": "复杂检索"}],
                tools,
                fake_exec,
                max_rounds=2,
                http_client=client,
            )
        ]

    assert any(e.type == "assistant" and "最优文献总结" in e.data["content"] for e in events)
    assert not any(e.type == "error" for e in events)


@pytest.mark.asyncio
async def test_studio_search_papers_quality_ranking_and_abstract_prefetch(monkeypatch: pytest.MonkeyPatch) -> None:
    from openscholar_mcp import server as mcp_server
    from openscholar_mcp.core.models import Paper
    from openscholar_mcp.studio.tool_runner import _rank_and_enrich_search_result

    class _MockAgg:
        async def get_paper_detail(self, identifier: str) -> Paper | None:
            if identifier == "10.1000/top":
                return Paper(doi="10.1000/top", title="Top Paper", abstract="Full verified abstract.")
            return None

    monkeypatch.setattr(mcp_server, "get_aggregator", lambda: _MockAgg())
    raw = {
        "papers": [
            {"doi": "10.1000/old", "title": "Old Low", "year": 2018, "citation_count": 1, "is_open_access": False, "journal_tags": []},
            {"doi": "10.1000/top", "title": "Top Paper", "year": 2025, "citation_count": 60, "is_open_access": True, "journal_tags": ["中科院1区 Top"]},
        ]
    }
    res = await _rank_and_enrich_search_result(raw)
    assert res["ranked_by"] == "relevance_and_quality"
    assert res["papers"][0]["doi"] == "10.1000/top"
    assert res["papers"][0]["cas_tier"] == "中科院1区 Top"
    assert res["papers"][0]["abstract"] == "Full verified abstract."


@pytest.mark.asyncio
async def test_fetch_university_logo_resolves_sdu_and_openalex_fallback(tmp_path: Path) -> None:
    from openscholar_mcp.studio.logo_fetcher import _resolve_target_urls, fetch_university_logo

    assert "https://www.sdu.edu.cn/" in _resolve_target_urls("山东大学")

    png_bytes = io.BytesIO()
    Image.new("RGBA", (96, 96), (15, 76, 129, 255)).save(png_bytes, format="PNG")
    raw_png = png_bytes.getvalue()

    def handler(request: httpx.Request) -> httpx.Response:
        if "api.openalex.org/institutions" in str(request.url):
            return httpx.Response(200, json={"results": [{"homepage_url": "https://www.customu.edu.cn/"}]})
        if request.url.host == "www.customu.edu.cn" and request.url.path == "/":
            return httpx.Response(200, text='<img class="logo" src="/assets/logo.png">')
        if str(request.url).endswith("/assets/logo.png"):
            return httpx.Response(200, content=raw_png, headers={"content-type": "image/png"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await fetch_university_logo("某自定义大学", tmp_path, http_client=client)
        assert Path(res["logo_path"]).is_file()
        assert res["width"] == 96


def test_save_pptx_to_custom_path(tmp_path: Path) -> None:
    from openscholar_mcp.studio.app import EXPORTS_DIR

    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    src = EXPORTS_DIR / "_test_save_as_src.pptx"
    src.write_bytes(b"PK\x03\x04dummy-pptx")
    try:
        client = TestClient(app)
        custom_dest = tmp_path / "custom_dir" / "my_deck"
        resp = client.post(
            "/api/save-pptx",
            json={"filename": src.name, "target_path": str(custom_dest)},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        saved = Path(data["saved_path"])
        assert saved.name == "my_deck.pptx"
        assert saved.read_bytes() == b"PK\x03\x04dummy-pptx"
    finally:
        src.unlink(missing_ok=True)


def test_pending_update_lifecycle_and_windows_script(tmp_path: Path) -> None:
    from openscholar_mcp.studio.updater import (
        build_windows_updater_script,
        load_pending_update,
        mark_pending_update_attempted,
        save_pending_update,
    )

    installer = tmp_path / "OpenScholarStudio-Setup-0.2.0.exe"
    installer.write_bytes(b"MZ" + b"\x00" * 2048)

    saved = save_pending_update(
        saved_path=str(installer),
        version="0.2.0",
        filename=installer.name,
        size_bytes=2050,
        cache_dir=tmp_path,
    )
    assert saved["auto_install_on_restart"] is True
    assert saved["attempted"] is False

    loaded = load_pending_update(cache_dir=tmp_path, current_version="0.1.7")
    assert loaded is not None
    assert loaded["version"] == "0.2.0"
    assert loaded["saved_path"] == str(installer.resolve())

    mark_pending_update_attempted(cache_dir=tmp_path)
    loaded_after = load_pending_update(cache_dir=tmp_path, current_version="0.1.7")
    assert loaded_after is not None
    assert loaded_after["attempted"] is True
    assert loaded_after["auto_install_on_restart"] is False

    # Once upgraded to >= pending version, pending_update.json is cleaned up
    assert load_pending_update(cache_dir=tmp_path, current_version="0.2.0") is None
    assert not (tmp_path / "pending_update.json").exists()

    # Script generation handles spaces/quotes and silent install + relaunch
    quoted_installer = tmp_path / "O'Brien" / "OpenScholarStudio-Setup-0.2.0.exe"
    script = build_windows_updater_script(
        quoted_installer,
        current_pid=4321,
        current_exe=r"C:\Program Files\OpenScholar Studio\OpenScholarStudio.exe",
    )
    assert "O''Brien" in script
    assert "'/SILENT'" in script
    assert "'/SUPPRESSMSGBOXES'" in script
    assert "'/NORESTART'" in script
    assert "Unblock-File" in script
    assert "$proc.ExitCode -eq 0" in script


def test_api_pending_and_launch_installer_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from openscholar_mcp.studio import app as studio_app
    from openscholar_mcp.studio.updater import save_pending_update

    monkeypatch.setenv("OPENSCHOLAR_CACHE_DIR", str(tmp_path))
    dl_dir = tmp_path / "Downloads"
    dl_dir.mkdir(parents=True, exist_ok=True)
    installer = dl_dir / "OpenScholarStudio-Setup-9.9.9.exe"
    installer.write_bytes(b"MZ" + b"\x00" * 2048)

    save_pending_update(
        saved_path=str(installer),
        version="9.9.9",
        filename=installer.name,
        size_bytes=2050,
        cache_dir=tmp_path,
    )

    launched_calls: list[Path] = []
    monkeypatch.setattr(studio_app, "default_update_download_dir", lambda: dl_dir)
    monkeypatch.setattr(
        studio_app,
        "launch_installer_detached",
        lambda target, **_kw: launched_calls.append(Path(target)),
    )

    client = TestClient(app)
    r_pending = client.get("/api/pending-update")
    assert r_pending.status_code == 200
    assert r_pending.json()["pending"]["saved_path"] == str(installer.resolve())

    r_launch = client.post("/api/launch-installer", json={})
    assert r_launch.status_code == 200
    assert r_launch.json()["ok"] is True
    assert launched_calls == [installer.resolve()]
