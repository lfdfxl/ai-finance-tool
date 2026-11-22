"""AI 网关单元测试：目标解析、请求体组装、上下文裁剪与错误处理。

覆盖:
    - ``ChatTarget.ready`` 对本地部署放宽密钥要求；
    - 思考强度按厂商风格翻译（qwen / ark / openai），off 时不发任何思考参数；
    - 上下文窗口裁剪保留 system、丢最旧消息；
    - /models 与 /chat/completions 的成功、鉴权失败、限流、空回复。
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.service.ai_gateway import (
    AiGateway,
    AiUpstreamError,
    ChatTarget,
    estimate_tokens,
    trim_messages,
)


def _target(**overrides) -> ChatTarget:
    base = dict(
        base_url="https://llm.example.com/v1",
        api_key="sk-test",
        vendor="deepseek",
        model_key="deepseek-chat",
        timeout=10,
        context_window=131072,
    )
    base.update(overrides)
    return ChatTarget(**base)  # type: ignore[arg-type]


def _gateway(handler) -> AiGateway:
    return AiGateway(timeout=5, client=httpx.Client(transport=httpx.MockTransport(handler)))


class TestTargetReadiness:
    def test_cloud_requires_key(self) -> None:
        assert _target().ready() is True
        assert _target(api_key="").ready() is False

    def test_local_allows_empty_key(self) -> None:
        assert _target(api_key="", is_local=True).ready() is True

    def test_missing_base_or_model_not_ready(self) -> None:
        assert _target(base_url="").ready() is False
        assert _target(model_key="").ready() is False


class TestPayload:
    def test_no_reasoning_params_when_off(self) -> None:
        payload = AiGateway().build_payload(_target(), [{"role": "user", "content": "hi"}])
        for key in ("enable_thinking", "thinking_budget", "thinking", "reasoning_effort"):
            assert key not in payload, f"off 时不应发送 {key}"
        assert payload["stream"] is False

    def test_qwen_style(self) -> None:
        payload = AiGateway().build_payload(
            _target(vendor="aliyun", reasoning="high"), [{"role": "user", "content": "hi"}]
        )
        assert payload["enable_thinking"] is True
        assert payload["thinking_budget"] == 8192

    def test_ark_style(self) -> None:
        payload = AiGateway().build_payload(
            _target(vendor="bytedance", reasoning="low"), [{"role": "user", "content": "hi"}]
        )
        assert payload["thinking"] == {"type": "enabled", "budget_tokens": 1024}

    def test_openai_style(self) -> None:
        payload = AiGateway().build_payload(
            _target(vendor="deepseek", reasoning="medium"), [{"role": "user", "content": "hi"}]
        )
        assert payload["reasoning_effort"] == "medium"

    def test_temperature_and_max_tokens(self) -> None:
        payload = AiGateway().build_payload(
            _target(temperature=0.3, max_tokens=2048), [{"role": "user", "content": "hi"}]
        )
        assert payload["temperature"] == 0.3
        assert payload["max_tokens"] == 2048

    def test_zero_max_tokens_omitted(self) -> None:
        payload = AiGateway().build_payload(_target(max_tokens=0), [{"role": "user", "content": "hi"}])
        assert "max_tokens" not in payload


class TestTrim:
    def test_keeps_system_and_latest(self) -> None:
        big = "字" * 4000
        messages = [
            {"role": "system", "content": "你是助手"},
            {"role": "user", "content": big},
            {"role": "assistant", "content": big},
            {"role": "user", "content": "最后的问题"},
        ]
        kept = trim_messages(messages, context_window=4096)
        assert kept[0]["role"] == "system", "system 必须保留"
        assert kept[-1]["content"] == "最后的问题"
        assert len(kept) < len(messages), "超窗口时应丢弃最旧的对话"

    def test_no_trim_when_within_window(self) -> None:
        messages = [{"role": "user", "content": "短问题"}]
        assert trim_messages(messages, context_window=131072) == messages

    def test_estimate_monotonic(self) -> None:
        assert estimate_tokens("a" * 100) > estimate_tokens("a" * 10)


class TestChat:
    def test_success(self) -> None:
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["auth"] = request.headers.get("Authorization")
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={
                "model": "deepseek-chat-v3",
                "choices": [{"message": {"content": "  处于中位  "}}],
            })

        reply = _gateway(handler).chat(_target(), [{"role": "user", "content": "hi"}])
        assert reply.reply == "处于中位"
        assert reply.model == "deepseek-chat-v3"
        assert seen["url"] == "https://llm.example.com/v1/chat/completions"
        assert seen["auth"] == "Bearer sk-test"
        assert seen["body"]["model"] == "deepseek-chat"

    def test_reasoning_content_fallback(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={
                "choices": [{"message": {"content": "", "reasoning_content": "推理过程"}}],
            })

        reply = _gateway(handler).chat(_target(), [{"role": "user", "content": "hi"}])
        assert reply.reply == "推理过程", "正文为空时用 reasoning_content 兜底"

    def test_auth_error_message(self) -> None:
        gw = _gateway(lambda r: httpx.Response(401, json={"error": "bad key"}))
        with pytest.raises(AiUpstreamError, match="密钥"):
            gw.chat(_target(), [{"role": "user", "content": "hi"}])

    def test_rate_limited(self) -> None:
        gw = _gateway(lambda r: httpx.Response(429))
        with pytest.raises(AiUpstreamError, match="限流"):
            gw.chat(_target(), [{"role": "user", "content": "hi"}])

    def test_empty_reply_rejected(self) -> None:
        gw = _gateway(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": " "}}]}))
        with pytest.raises(AiUpstreamError, match="空回复"):
            gw.chat(_target(), [{"role": "user", "content": "hi"}])

    def test_not_ready_does_not_call_network(self) -> None:
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
            calls.append(request)
            return httpx.Response(200, json={})

        with pytest.raises(AiUpstreamError, match="尚未配置"):
            _gateway(handler).chat(_target(api_key=""), [{"role": "user", "content": "hi"}])
        assert calls == []

    def test_network_error_wrapped(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("boom", request=request)

        with pytest.raises(AiUpstreamError, match="连接"):
            _gateway(handler).chat(_target(), [{"role": "user", "content": "hi"}])


class TestListModels:
    def test_success_sorted_unique(self) -> None:
        gw = _gateway(lambda r: httpx.Response(200, json={
            "data": [{"id": "b-model"}, {"id": "a-model"}, {"id": "a-model"}],
        }))
        assert gw.list_models("https://x/v1", "sk-1") == ["a-model", "b-model"]

    def test_missing_trailing_slash_ok(self) -> None:
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, json={"data": []})

        _gateway(handler).list_models("https://x/v1/", "sk-1")
        assert seen["url"] == "https://x/v1/models"

    def test_404_suggests_manual(self) -> None:
        gw = _gateway(lambda r: httpx.Response(404))
        with pytest.raises(AiUpstreamError, match="手动"):
            gw.list_models("https://x/v1", "sk-1")

    def test_no_base_url(self) -> None:
        with pytest.raises(AiUpstreamError, match="BaseURL"):
            AiGateway().list_models("", "sk-1")


class TestConnectionRetry:
    """连接层失败重试一次：厂商侧关闭空闲连接是常态，不该让用户看到报错。"""

    def test_read_error_then_success(self) -> None:
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            if len(calls) == 1:
                raise httpx.ReadError("server disconnected", request=request)
            return httpx.Response(200, json={
                "choices": [{"message": {"content": "重试成功"}}], "model": "m",
            })

        reply = _gateway(handler).chat(_target(), [{"role": "user", "content": "hi"}])
        assert reply.reply == "重试成功"
        assert len(calls) == 2, "应重试一次"

    def test_persistent_read_error_reports_hint(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadError("server disconnected", request=request)

        with pytest.raises(AiUpstreamError, match="连接被中断"):
            _gateway(handler).chat(_target(), [{"role": "user", "content": "hi"}])

    def test_read_timeout_not_retried(self) -> None:
        """读超时说明请求可能已被上游处理，重试会重复计费，因此不重试。"""
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            raise httpx.ReadTimeout("slow", request=request)

        with pytest.raises(AiUpstreamError, match="超时"):
            _gateway(handler).chat(_target(), [{"role": "user", "content": "hi"}])
        assert len(calls) == 1


class TestChatStream:
    """流式解析：思考增量与正文增量要分别给出，且兼容非 SSE 的上游。"""

    def _sse(self, *chunks: dict) -> bytes:
        body = b""
        for chunk in chunks:
            body += ("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode()
        return body + b"data: [DONE]\n\n"

    def test_reasoning_and_content_events(self) -> None:
        body = self._sse(
            {"choices": [{"delta": {"reasoning_content": "先看估值"}}]},
            {"choices": [{"delta": {"content": "当前"}}]},
            {"choices": [{"delta": {"content": "偏高"}}]},
        )
        gw = _gateway(lambda r: httpx.Response(200, content=body))
        events = list(gw.chat_stream(_target(), [{"role": "user", "content": "hi"}]))
        kinds = [e["type"] for e in events]
        assert kinds == ["reasoning", "content", "content"]
        assert "".join(e["text"] for e in events if e["type"] == "content") == "当前偏高"

    def test_stream_flag_in_payload(self) -> None:
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, content=self._sse({"choices": [{"delta": {"content": "x"}}]}))

        list(_gateway(handler).chat_stream(_target(), [{"role": "user", "content": "hi"}]))
        assert seen["body"]["stream"] is True

    def test_auth_error(self) -> None:
        gw = _gateway(lambda r: httpx.Response(401))
        with pytest.raises(AiUpstreamError, match="密钥"):
            list(gw.chat_stream(_target(), [{"role": "user", "content": "hi"}]))

    def test_not_ready_rejected(self) -> None:
        gw = _gateway(lambda r: httpx.Response(200, content=b""))
        with pytest.raises(AiUpstreamError, match="尚未配置"):
            list(gw.chat_stream(_target(api_key=""), [{"role": "user", "content": "hi"}]))

    def test_empty_stream_raises(self) -> None:
        gw = _gateway(lambda r: httpx.Response(200, content=b"data: [DONE]\n\n"))
        with pytest.raises(AiUpstreamError, match="没有返回任何内容"):
            list(gw.chat_stream(_target(), [{"role": "user", "content": "hi"}]))

    def test_plain_json_fallback(self) -> None:
        """少数实现被要求 stream 却一次性返回完整 JSON，不能当成空回复。"""
        payload = {"choices": [{"message": {"content": "整段回复"}}]}
        gw = _gateway(lambda r: httpx.Response(200, content=json.dumps(payload).encode()))
        events = list(gw.chat_stream(_target(), [{"role": "user", "content": "hi"}]))
        assert events == [{"type": "content", "text": "整段回复"}]

    def test_finish_reason_stops(self) -> None:
        body = (
            b'data: {"choices":[{"delta":{"content":"a"}}]}\n\n'
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
            b'data: {"choices":[{"delta":{"content":"should-not-appear"}}]}\n\n'
        )
        gw = _gateway(lambda r: httpx.Response(200, content=body))
        events = list(gw.chat_stream(_target(), [{"role": "user", "content": "hi"}]))
        assert "".join(e["text"] for e in events) == "a"
