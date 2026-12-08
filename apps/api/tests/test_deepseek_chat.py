from __future__ import annotations

import json
from pathlib import Path

import httpx

from app.llm.deepseek_chat import DeepSeekChatExecutor, build_chat_messages
from app.services.explain import ExplanationContextBundle
from app.valuation.registry import MODEL_REGISTRY


def test_deepseek_chat_stream_forwards_content_and_usage() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["authorization"] = request.headers.get("authorization")
        seen["payload"] = json.loads(request.content)
        chunks = [
            {
                "model": "deepseek-flash",
                "choices": [
                    {
                        "delta": {"reasoning_content": "checking context"},
                        "finish_reason": None,
                    }
                ],
                "usage": None,
            },
            {
                "model": "deepseek-flash",
                "choices": [
                    {
                        "delta": {"content": "合理价格"},
                        "finish_reason": None,
                    }
                ],
                "usage": None,
            },
            {
                "model": "deepseek-flash",
                "choices": [
                    {
                        "delta": {"content": "来自公式与输入。"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 120,
                    "completion_tokens": 18,
                    "prompt_tokens_details": {"cached_tokens": 80},
                    "completion_tokens_details": {"reasoning_tokens": 6},
                },
            },
        ]
        body = "".join(
            f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
            for chunk in chunks
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(body + "data: [DONE]\n\n").encode(),
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    executor = DeepSeekChatExecutor(
        base_url="https://api.deepseek.com",
        token="sk-test",
        model="deepseek-flash",
        client=client,
    )
    chunks = list(
        executor.stream_chat(messages=[{"role": "user", "content": "hello"}])
    )

    assert seen["authorization"] == "Bearer sk-test"
    payload = seen["payload"]
    assert isinstance(payload, dict)
    assert payload["stream"] is True
    assert payload["thinking"] == {"type": "disabled"}
    assert "".join(chunk.content for chunk in chunks) == "合理价格来自公式与输入。"
    assert chunks[-1].usage is not None
    assert chunks[-1].usage.input_tokens == 120
    assert chunks[-1].usage.cached_input_tokens == 80
    assert chunks[-1].usage.output_tokens == 18
    assert chunks[-1].usage.reasoning_output_tokens == 6
    client.close()


def test_chat_messages_inject_formulas_assumptions_and_frozen_data(
    tmp_path: Path,
) -> None:
    context = ExplanationContextBundle(
        context_dir=tmp_path,
        prompt="",
        manifest={"prompt_sha256": "sha256:test"},
        packet_summary={
            "instrument": {"name": "示例银行"},
            "data_quality": {"status": "complete"},
        },
        selected_evidence={
            "facts": [{"label": "每股净资产", "value": 24.5}],
            "assumptions": [
                {
                    "key": "long_term_growth",
                    "value": 3.0,
                    "reason": "成熟银行长期增长基线",
                }
            ],
        },
        selected_model_results=[
            {
                "model_id": "pb_roe",
                "outputs": {"fair_price": 18.2},
            }
        ],
        selected_trace={"nodes": [{"node_id": "fair_price"}]},
        allowed_refs=frozenset(),
        instrument_id=1,
        run_id="run:test",
        selected_refs=(),
        quality_context={
            "radar": {
                "profile": "稳定型",
                "dimensions": [
                    {
                        "key": "balance_sheet",
                        "label": "资产负债表",
                        "score": 3.15,
                    }
                ],
            },
            "scoring_methodology": {
                "stable_profile": {
                    "资产负债率": "30% 及以下为 10 分，80% 及以上为 0 分"
                }
            },
        },
    )
    messages = build_chat_messages(
        context=context,
        question="合理价格怎么来的？",
        mode_hint="result_trace",
        history=[],
    )

    system = messages[0]["content"]
    assert "formula_definitions" in system
    assert MODEL_REGISTRY["pb_roe"].formula.description in system
    assert "PB_{fair}" in system
    assert "长期增长" in system
    assert "24.5" in system
    assert "资产负债表" in system
    assert "80% 及以上为 0 分" in system
    assert messages[-1]["content"].startswith("用户问题：合理价格怎么来的？")


def test_deep_thinking_enables_reasoning_mode() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        body = (
            'data: {"model":"deepseek-flash","choices":[{"delta":'
            '{"content":"结论"},"finish_reason":"stop"}],"usage":null}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=body.encode(),
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    executor = DeepSeekChatExecutor(
        base_url="https://api.deepseek.com",
        token="sk-test",
        model="deepseek-flash",
        client=client,
    )
    list(
        executor.stream_chat(
            messages=[{"role": "user", "content": "分析一下"}],
            deep_thinking=True,
        )
    )
    payload = seen["payload"]
    assert isinstance(payload, dict)
    assert payload["thinking"] == {"type": "enabled"}
    assert payload["reasoning_effort"] == "high"
    assert payload["max_tokens"] == 8192
    client.close()


def test_web_search_declares_server_tool_and_parses_citations() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        chunk = {
            "model": "deepseek-flash",
            "choices": [
                {
                    "delta": {
                        "content": "联网后的回答",
                        "annotations": [
                            {
                                "type": "url_citation",
                                "url_citation": {
                                    "url": "https://example.com/source",
                                    "title": "示例来源",
                                },
                            }
                        ],
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": None,
        }
        body = (
            f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
            "data: [DONE]\n\n"
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=body.encode(),
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    executor = DeepSeekChatExecutor(
        base_url="https://api.deepseek.com",
        token="sk-test",
        model="deepseek-flash",
        client=client,
    )
    chunks = list(
        executor.stream_chat(
            messages=[{"role": "user", "content": "查一下最新消息"}],
            web_search=True,
        )
    )
    payload = seen["payload"]
    assert isinstance(payload, dict)
    assert payload["tools"] == [{"type": "deepseek_web_search"}]
    assert chunks[-1].citations == (
        {
            "url": "https://example.com/source",
            "title": "示例来源",
        },
    )
    client.close()
