"""BYOK external LLM client supporting OpenAI-compatible, Anthropic, and Gemini APIs."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

ProviderKind = Literal["openai_compatible", "anthropic", "gemini"]

DEFAULT_SYSTEM_PROMPT = """你是 OpenScholar 学术科研助手，面向研究生提供跨学科文献检索、OA 原文精读、标准引文导出与组会 PPTX 生成服务。

核心原则：
1. 绝不编造论文标题、作者、年份、DOI、arXiv ID 或实验数值；所有文献事实必须来自工具返回的真实数据。
2. search_papers 已内置去重、中科院分区匹配、五维质量打分排序，并会自动为前几篇最优文献预取摘要；通常只需 1-2 次检索即可直接基于高分文献回答，无需逐篇串行调用 get_paper_detail。
3. 需要引用网络时调用 explore_citations；需要精读全文时调用 get_open_access_fulltext；需要导出参考文献时调用 export_citations。
4. 仅当用户明确需要制作组会 PPT 时，再调用 generate_meeting_pptx。
5. 回答简洁、结构化、严谨，优先呈现最相关且质量最高的文献与结论。"""


class LLMConfig(BaseModel):
    """Runtime configuration for an external BYOK LLM endpoint."""

    provider: ProviderKind = "openai_compatible"
    base_url: str = "https://api.deepseek.com/v1"
    api_key: str = ""
    model: str = "deepseek-chat"
    temperature: float = 0.2
    max_tokens: int = 4096
    system_prompt: str = DEFAULT_SYSTEM_PROMPT


class ToolDefinition(BaseModel):
    """Provider-neutral JSON Schema tool definition."""

    name: str
    description: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class StreamEvent(BaseModel):
    """Event emitted to the Studio UI during an agent turn."""

    type: Literal[
        "thinking",
        "tool_call",
        "tool_result",
        "papers_found",
        "assistant",
        "pptx_ready",
        "error",
        "done",
    ]
    data: dict[str, Any] = Field(default_factory=dict)


ToolExecutor = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


def _to_openai_tools(tools: list[ToolDefinition]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            },
        }
        for t in tools
    ]


def _to_anthropic_tools(tools: list[ToolDefinition]) -> list[dict[str, Any]]:
    return [
        {
            "name": t.name,
            "description": t.description,
            "input_schema": t.parameters,
        }
        for t in tools
    ]


def _to_gemini_tools(tools: list[ToolDefinition]) -> list[dict[str, Any]]:
    return [
        {
            "functionDeclarations": [
                {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                }
                for t in tools
            ]
        }
    ]


def _safe_json_loads(raw: str | dict[str, Any] | None) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw or not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except json.JSONDecodeError:
        return {"_raw": raw}


def _extract_pptx_path(result: dict[str, Any]) -> str | None:
    path = result.get("pptx_path")
    if isinstance(path, str) and path.lower().endswith(".pptx"):
        return path
    return None


def _extract_papers(result: dict[str, Any]) -> list[dict[str, Any]]:
    papers = result.get("papers")
    if isinstance(papers, list) and papers:
        return [p for p in papers if isinstance(p, dict) and p.get("title")]
    single = result.get("paper")
    if isinstance(single, dict) and single.get("title"):
        return [single]
    return []


async def run_agent_turn(
    config: LLMConfig,
    messages: list[dict[str, str]],
    tools: list[ToolDefinition],
    execute_tool: ToolExecutor,
    max_rounds: int = 8,
    http_client: httpx.AsyncClient | None = None,
) -> AsyncIterator[StreamEvent]:
    """Run a multi-turn tool-calling loop against the user's external LLM token."""
    if not config.api_key.strip() and "localhost" not in config.base_url and "127.0.0.1" not in config.base_url:
        yield StreamEvent(type="error", data={"message": "请先在左侧配置外部模型的 API Key（本地 Ollama 可留空）。"})
        yield StreamEvent(type="done", data={})
        return

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=15.0))
    try:
        if config.provider == "openai_compatible":
            async for ev in _run_openai_loop(client, config, messages, tools, execute_tool, max_rounds):
                yield ev
        elif config.provider == "anthropic":
            async for ev in _run_anthropic_loop(client, config, messages, tools, execute_tool, max_rounds):
                yield ev
        elif config.provider == "gemini":
            async for ev in _run_gemini_loop(client, config, messages, tools, execute_tool, max_rounds):
                yield ev
        else:
            yield StreamEvent(type="error", data={"message": f"Unsupported provider: {config.provider}"})
    except httpx.HTTPStatusError as exc:
        body = exc.response.text[:600]
        yield StreamEvent(
            type="error",
            data={"message": f"模型接口返回 HTTP {exc.response.status_code}: {body}"},
        )
    except Exception as exc:  # noqa: BLE001
        yield StreamEvent(type="error", data={"message": f"请求外部模型失败: {exc}"})
    finally:
        if owns_client:
            await client.aclose()
        yield StreamEvent(type="done", data={})


async def _run_openai_loop(
    client: httpx.AsyncClient,
    config: LLMConfig,
    messages: list[dict[str, str]],
    tools: list[ToolDefinition],
    execute_tool: ToolExecutor,
    max_rounds: int,
) -> AsyncIterator[StreamEvent]:
    base = config.base_url.rstrip("/")
    url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if config.api_key.strip():
        headers["Authorization"] = f"Bearer {config.api_key.strip()}"

    conv: list[dict[str, Any]] = [{"role": "system", "content": config.system_prompt}]
    conv.extend({"role": m["role"], "content": m["content"]} for m in messages)
    oai_tools = _to_openai_tools(tools)

    for round_idx in range(1, max_rounds + 1):
        yield StreamEvent(type="thinking", data={"round": round_idx})
        payload: dict[str, Any] = {
            "model": config.model,
            "messages": conv,
            "temperature": config.temperature,
            "max_tokens": config.max_tokens,
        }
        if oai_tools:
            payload["tools"] = oai_tools
            payload["tool_choice"] = "auto"

        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()
        choice = (body.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        tool_calls = msg.get("tool_calls") or []
        content = msg.get("content") or ""

        if not tool_calls:
            yield StreamEvent(type="assistant", data={"content": content})
            return

        conv.append({"role": "assistant", "content": content or None, "tool_calls": tool_calls})
        for tc in tool_calls:
            tc_id = tc.get("id") or f"call_{round_idx}"
            fn = tc.get("function") or {}
            name = fn.get("name") or ""
            args = _safe_json_loads(fn.get("arguments"))
            yield StreamEvent(type="tool_call", data={"id": tc_id, "name": name, "arguments": args})
            result = await execute_tool(name, args)
            pptx_path = _extract_pptx_path(result)
            if pptx_path:
                yield StreamEvent(type="pptx_ready", data={"pptx_path": pptx_path})
            found_papers = _extract_papers(result)
            if found_papers:
                yield StreamEvent(type="papers_found", data={"papers": found_papers})
            yield StreamEvent(type="tool_result", data={"id": tc_id, "name": name, "result": result})
            conv.append(
                {
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )

    yield StreamEvent(type="thinking", data={"round": max_rounds + 1})
    conv.append(
        {
            "role": "user",
            "content": "请直接基于以上已经检索并按相关度与质量排序的真实文献，给出最优、结构化的最终回答（不要再调用工具）。",
        }
    )
    resp = await client.post(
        url,
        headers=headers,
        json={
            "model": config.model,
            "messages": conv,
            "temperature": config.temperature,
            "max_tokens": config.max_tokens,
        },
    )
    resp.raise_for_status()
    final_msg = ((resp.json().get("choices") or [{}])[0]).get("message") or {}
    yield StreamEvent(type="assistant", data={"content": final_msg.get("content") or ""})


async def _run_anthropic_loop(
    client: httpx.AsyncClient,
    config: LLMConfig,
    messages: list[dict[str, str]],
    tools: list[ToolDefinition],
    execute_tool: ToolExecutor,
    max_rounds: int,
) -> AsyncIterator[StreamEvent]:
    base = config.base_url.rstrip("/") or "https://api.anthropic.com/v1"
    url = base if base.endswith("/messages") else f"{base}/messages"
    headers = {
        "Content-Type": "application/json",
        "x-api-key": config.api_key.strip(),
        "anthropic-version": "2023-06-01",
    }
    conv: list[dict[str, Any]] = [
        {"role": m["role"], "content": m["content"]}
        for m in messages
        if m["role"] in ("user", "assistant")
    ]
    ant_tools = _to_anthropic_tools(tools)

    for round_idx in range(1, max_rounds + 1):
        yield StreamEvent(type="thinking", data={"round": round_idx})
        payload: dict[str, Any] = {
            "model": config.model,
            "system": config.system_prompt,
            "messages": conv,
            "max_tokens": config.max_tokens,
            "temperature": config.temperature,
        }
        if ant_tools:
            payload["tools"] = ant_tools

        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()
        blocks = body.get("content") or []
        tool_uses = [b for b in blocks if b.get("type") == "tool_use"]
        text_parts = [b.get("text", "") for b in blocks if b.get("type") == "text"]

        if not tool_uses:
            yield StreamEvent(type="assistant", data={"content": "\n".join(p for p in text_parts if p)})
            return

        conv.append({"role": "assistant", "content": blocks})
        tool_results_content: list[dict[str, Any]] = []
        for tu in tool_uses:
            tu_id = tu.get("id") or f"tu_{round_idx}"
            name = tu.get("name") or ""
            args = tu.get("input") if isinstance(tu.get("input"), dict) else {}
            yield StreamEvent(type="tool_call", data={"id": tu_id, "name": name, "arguments": args})
            result = await execute_tool(name, args)
            pptx_path = _extract_pptx_path(result)
            if pptx_path:
                yield StreamEvent(type="pptx_ready", data={"pptx_path": pptx_path})
            found_papers = _extract_papers(result)
            if found_papers:
                yield StreamEvent(type="papers_found", data={"papers": found_papers})
            yield StreamEvent(type="tool_result", data={"id": tu_id, "name": name, "result": result})
            tool_results_content.append(
                {
                    "type": "tool_result",
                    "tool_use_id": tu_id,
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )
        conv.append({"role": "user", "content": tool_results_content})

    yield StreamEvent(type="thinking", data={"round": max_rounds + 1})
    conv.append(
        {
            "role": "user",
            "content": "请直接基于以上已经检索并按相关度与质量排序的真实文献，给出最优、结构化的最终回答（不要再调用工具）。",
        }
    )
    final_resp = await client.post(
        url,
        headers=headers,
        json={
            "model": config.model,
            "system": config.system_prompt,
            "messages": conv,
            "max_tokens": config.max_tokens,
            "temperature": config.temperature,
        },
    )
    final_resp.raise_for_status()
    final_blocks = final_resp.json().get("content") or []
    final_texts = [b.get("text", "") for b in final_blocks if b.get("type") == "text"]
    yield StreamEvent(type="assistant", data={"content": "\n".join(p for p in final_texts if p)})


async def _run_gemini_loop(
    client: httpx.AsyncClient,
    config: LLMConfig,
    messages: list[dict[str, str]],
    tools: list[ToolDefinition],
    execute_tool: ToolExecutor,
    max_rounds: int,
) -> AsyncIterator[StreamEvent]:
    base = (config.base_url.rstrip("/") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    url = f"{base}/models/{config.model}:generateContent"
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": config.api_key.strip(),
    }
    contents: list[dict[str, Any]] = []
    for m in messages:
        role = "model" if m["role"] == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": m["content"]}]})
    gem_tools = _to_gemini_tools(tools)

    for round_idx in range(1, max_rounds + 1):
        yield StreamEvent(type="thinking", data={"round": round_idx})
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": config.system_prompt}]},
            "contents": contents,
            "generationConfig": {
                "temperature": config.temperature,
                "maxOutputTokens": config.max_tokens,
            },
        }
        if gem_tools:
            payload["tools"] = gem_tools

        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()
        cand = (body.get("candidates") or [{}])[0]
        model_content = cand.get("content") or {"role": "model", "parts": []}
        parts = model_content.get("parts") or []
        fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
        texts = [p.get("text", "") for p in parts if "text" in p]

        if not fn_calls:
            yield StreamEvent(type="assistant", data={"content": "\n".join(t for t in texts if t)})
            return

        contents.append(model_content)
        resp_parts: list[dict[str, Any]] = []
        for idx, fc in enumerate(fn_calls):
            name = fc.get("name") or ""
            args = fc.get("args") if isinstance(fc.get("args"), dict) else {}
            call_id = f"gem_{round_idx}_{idx}"
            yield StreamEvent(type="tool_call", data={"id": call_id, "name": name, "arguments": args})
            result = await execute_tool(name, args)
            pptx_path = _extract_pptx_path(result)
            if pptx_path:
                yield StreamEvent(type="pptx_ready", data={"pptx_path": pptx_path})
            found_papers = _extract_papers(result)
            if found_papers:
                yield StreamEvent(type="papers_found", data={"papers": found_papers})
            yield StreamEvent(type="tool_result", data={"id": call_id, "name": name, "result": result})
            resp_parts.append(
                {
                    "functionResponse": {
                        "name": name,
                        "response": result,
                    }
                }
            )
        contents.append({"role": "user", "parts": resp_parts})

    yield StreamEvent(type="thinking", data={"round": max_rounds + 1})
    contents.append(
        {
            "role": "user",
            "parts": [{"text": "请直接基于以上已经检索并按相关度与质量排序的真实文献，给出最优、结构化的最终回答（不要再调用工具）。"}],
        }
    )
    final_resp = await client.post(
        url,
        headers=headers,
        json={
            "systemInstruction": {"parts": [{"text": config.system_prompt}]},
            "contents": contents,
            "generationConfig": {
                "temperature": config.temperature,
                "maxOutputTokens": config.max_tokens,
            },
        },
    )
    final_resp.raise_for_status()
    final_cand = (final_resp.json().get("candidates") or [{}])[0]
    final_parts = (final_cand.get("content") or {}).get("parts") or []
    final_texts = [p.get("text", "") for p in final_parts if "text" in p]
    yield StreamEvent(type="assistant", data={"content": "\n".join(t for t in final_texts if t)})


def _parse_json_object(raw_text: str) -> dict[str, Any] | None:
    """Extract and parse the first JSON object from a model text response."""
    text = raw_text.strip()
    if not text:
        return None
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(text[start : end + 1])
                return parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                return None
        return None


async def complete_json(
    config: LLMConfig | None,
    system_prompt: str,
    user_prompt: str,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any] | None:
    """Make a single non-tool LLM call and parse a JSON object; returns None on degradation."""
    if config is None:
        return None
    if (
        not config.api_key.strip()
        and "localhost" not in config.base_url
        and "127.0.0.1" not in config.base_url
    ):
        return None

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=12.0))
    try:
        raw_text = ""
        if config.provider == "openai_compatible":
            base = config.base_url.rstrip("/")
            url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
            headers = {"Content-Type": "application/json"}
            if config.api_key.strip():
                headers["Authorization"] = f"Bearer {config.api_key.strip()}"
            resp = await client.post(
                url,
                headers=headers,
                json={
                    "model": config.model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": config.temperature,
                    "max_tokens": config.max_tokens,
                },
            )
            resp.raise_for_status()
            body = resp.json()
            choice = (body.get("choices") or [{}])[0]
            raw_text = (choice.get("message") or {}).get("content") or ""
        elif config.provider == "anthropic":
            base = (config.base_url.rstrip("/") or "https://api.anthropic.com/v1").rstrip("/")
            url = base if base.endswith("/messages") else f"{base}/messages"
            resp = await client.post(
                url,
                headers={
                    "Content-Type": "application/json",
                    "x-api-key": config.api_key.strip(),
                    "anthropic-version": "2023-06-01",
                },
                json={
                    "model": config.model,
                    "system": system_prompt,
                    "messages": [{"role": "user", "content": user_prompt}],
                    "max_tokens": config.max_tokens,
                    "temperature": config.temperature,
                },
            )
            resp.raise_for_status()
            blocks = resp.json().get("content") or []
            raw_text = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        elif config.provider == "gemini":
            base = (
                config.base_url.rstrip("/")
                or "https://generativelanguage.googleapis.com/v1beta"
            ).rstrip("/")
            url = f"{base}/models/{config.model}:generateContent"
            resp = await client.post(
                url,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": config.api_key.strip(),
                },
                json={
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                    "generationConfig": {
                        "temperature": config.temperature,
                        "maxOutputTokens": config.max_tokens,
                    },
                },
            )
            resp.raise_for_status()
            cand = (resp.json().get("candidates") or [{}])[0]
            parts = (cand.get("content") or {}).get("parts") or []
            raw_text = "\n".join(p.get("text", "") for p in parts if "text" in p)
        return _parse_json_object(raw_text)
    except Exception:  # noqa: BLE001
        return None
    finally:
        if owns_client:
            await client.aclose()
