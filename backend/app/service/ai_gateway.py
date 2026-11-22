"""AI 上游网关：OpenAI 兼容的 /chat/completions 与 /models。

职责边界:
    "用哪个厂商、哪个地址、哪个密钥"由数据库里的厂商配置决定（管理员在
    管理后台维护）；本模块只负责按配置把请求发出去、按厂商风格翻译
    「思考强度」、按上下文窗口裁剪历史、并把各种失败归成一类可读错误。

未配置策略:
    目标不完整（缺 base_url，或非本地部署却缺密钥）时由业务层直接拒绝，
    不扣调用次数 —— 管理员还没接通服务，用户不该为"点了一下"买单。
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Dict, Iterator, List, Optional, Sequence

import httpx

from app.domain.ai_vendors import REASONING_BUDGET, VENDOR_MAP

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 60.0
#: 上下文裁剪的保守系数：中文约 1.5 字/token、英文约 4 字符/token，取 0.7 折中
CHARS_PER_TOKEN = 0.7
#: 给模型输出预留的余量（占窗口比例）
OUTPUT_RESERVE_RATIO = 0.25


class AiUpstreamError(RuntimeError):
    """上游调用失败（网络、鉴权、限流、返回格式异常）。"""


@dataclass
class ChatTarget:
    """一次调用所需的全部上游信息（由厂商配置 + 模型配置拼出）。"""

    base_url: str
    api_key: str
    vendor: str
    model_key: str
    timeout: float = DEFAULT_TIMEOUT
    reasoning: str = "off"
    temperature: Optional[float] = None
    max_tokens: int = 0
    context_window: int = 131072
    is_local: bool = False

    def ready(self) -> bool:
        """配置是否足以发起调用（本地部署允许空密钥）。"""
        if not self.base_url.strip() or not self.model_key.strip():
            return False
        return bool(self.api_key.strip()) or self.is_local


@dataclass
class AiReply:
    """一次成功的上游回复。"""

    reply: str
    model: str
    latency_ms: int
    reasoning: str = ""


def estimate_tokens(text: str) -> int:
    """粗略估算 token 数（用于上下文裁剪，不追求精确）。"""
    return int(len(text) * CHARS_PER_TOKEN) + 1


def trim_messages(
    messages: Sequence[Dict[str, str]], context_window: int
) -> List[Dict[str, str]]:
    """按上下文窗口保留 system 与最近的消息。

    裁剪是"从最旧的对话开始丢"，system 消息始终保留；若最后一条用户消息
    本身就超出预算，仍然保留它（宁可让上游报超长，也不要发出空请求）。
    """
    if context_window <= 0:
        return list(messages)
    budget = int(context_window * (1 - OUTPUT_RESERVE_RATIO))
    systems = [m for m in messages if m.get("role") == "system"]
    rest = [m for m in messages if m.get("role") != "system"]
    used = sum(estimate_tokens(m.get("content", "")) for m in systems)
    kept: List[Dict[str, str]] = []
    for msg in reversed(rest):
        cost = estimate_tokens(msg.get("content", ""))
        if used + cost > budget and kept:
            break
        kept.append(msg)
        used += cost
    kept.reverse()
    return systems + kept


class AiGateway:
    """OpenAI 兼容客户端。

    Args:
        timeout: 默认超时（厂商配置里的 timeout_seconds 会覆盖）。
        client: 可注入的 httpx.Client（测试用）。

    关于连接复用（2026-11-22 实测踩坑）:
        共享 ``httpx.Client`` 的连接池会复用空闲的 keep-alive 连接。厂商侧
        （实测硅基流动）通常在十几秒后关闭空闲连接，而客户端还留着它的句柄；
        下一个 POST 复用到这条"半死"连接时，服务端直接 RST，客户端抛
        ``ReadError``（"Server disconnected without sending a response"）。
        表现极具误导性：``GET /models``（幂等，httpcore 会自动重试）一切正常，
        只有 ``POST /chat/completions`` 报"连接异常"，且**厂商后台查不到这次调用**
        —— 因为请求根本没进入应用层。
        两道修法同时上：① ``max_keepalive_connections=0`` 让每个请求用完即关，
        ② 连接层异常自动重试一次（此时请求尚未被上游处理，不会重复计费）。
    """

    #: 连接层异常（请求未获得任何响应，重试安全）
    RETRYABLE = (
        httpx.ConnectError,
        httpx.ConnectTimeout,
        httpx.ReadError,
        httpx.WriteError,
        httpx.RemoteProtocolError,
        httpx.LocalProtocolError,
    )

    def __init__(self, timeout: float = DEFAULT_TIMEOUT, client: Optional[httpx.Client] = None) -> None:
        self.timeout = timeout
        self._client = client or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=0),
        )

    def close(self) -> None:
        """关闭底层连接池。"""
        self._client.close()

    # ------------------------------------------------------------------ 基础
    @staticmethod
    def _headers(api_key: str) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = "Bearer " + api_key
        return headers

    def _send(self, method: str, url: str, **kwargs) -> httpx.Response:
        """发送请求，对"连接层失败"重试一次。"""
        last: Optional[Exception] = None
        for attempt in (1, 2):
            try:
                return self._client.request(method, url, **kwargs)
            except self.RETRYABLE as exc:
                last = exc
                if attempt == 1:
                    logger.info(
                        "AI 上游连接层失败，重试一次 method=%s err=%s",
                        method, type(exc).__name__,
                    )
                    time.sleep(0.4)
                    continue
                logger.warning(
                    "AI 上游连接失败（重试后仍失败）method=%s err=%s", method, type(exc).__name__
                )
                raise
        raise last  # type: ignore[misc]

    def list_models(self, base_url: str, api_key: str, timeout: float = 30.0) -> List[str]:
        """拉取厂商模型清单（``GET {base}/models``）。

        Returns:
            模型 id 列表（去重、排序）。

        Raises:
            AiUpstreamError: 网络异常、鉴权失败或返回格式异常。
        """
        base = (base_url or "").strip().rstrip("/")
        if not base:
            raise AiUpstreamError("缺少 BaseURL")
        try:
            resp = self._send("GET", f"{base}/models", headers=self._headers(api_key), timeout=timeout)
        except httpx.HTTPError as exc:
            raise AiUpstreamError("连接失败，请检查 BaseURL 与网络") from exc
        if resp.status_code in (401, 403):
            raise AiUpstreamError("密钥无效或无权访问该地址")
        if resp.status_code == 404:
            raise AiUpstreamError("该地址没有 /models 接口，请手动填写模型名")
        if resp.status_code >= 400:
            raise AiUpstreamError(f"厂商返回 {resp.status_code}")
        try:
            payload = resp.json()
            items = payload.get("data") if isinstance(payload, dict) else payload
            ids = [str(m.get("id")) for m in (items or []) if isinstance(m, dict) and m.get("id")]
        except (ValueError, AttributeError) as exc:
            raise AiUpstreamError("模型列表返回格式异常") from exc
        return sorted(set(ids))[:500]

    def test(self, target: ChatTarget) -> str:
        """连通性测试：发一条最短的对话请求，返回上游回显的模型名。"""
        messages = [{"role": "user", "content": "ping"}]
        reply = self.chat(target, messages, allow_empty=True)
        return reply.model or target.model_key

    # ------------------------------------------------------------------ 对话
    def build_payload(
        self, target: ChatTarget, messages: Sequence[Dict[str, str]], stream: bool = False
    ) -> Dict[str, object]:
        """组装请求体，含厂商风格的思考强度参数（可单测）。"""
        payload: Dict[str, object] = {
            "model": target.model_key,
            "messages": trim_messages(messages, target.context_window),
            "stream": stream,
        }
        if target.temperature is not None:
            payload["temperature"] = target.temperature
        if target.max_tokens and target.max_tokens > 0:
            payload["max_tokens"] = target.max_tokens
        level = (target.reasoning or "off").lower()
        budget = REASONING_BUDGET.get(level)
        if budget:
            style = str(VENDOR_MAP.get(target.vendor, {}).get("reasoningStyle", "openai"))
            if style == "qwen":
                payload["enable_thinking"] = True
                payload["thinking_budget"] = budget
            elif style == "ark":
                payload["thinking"] = {"type": "enabled", "budget_tokens": budget}
            else:
                payload["reasoning_effort"] = level
        return payload

    def chat(
        self,
        target: ChatTarget,
        messages: Sequence[Dict[str, str]],
        allow_empty: bool = False,
    ) -> AiReply:
        """发起一次非流式对话补全。

        Args:
            target: 上游信息（地址、密钥、模型、参数）。
            messages: OpenAI 格式消息列表。
            allow_empty: 测试连通性时允许空回复（有的模型对 ping 只回空）。

        Raises:
            AiUpstreamError: 未配置、网络异常、鉴权失败或返回格式异常。
        """
        if not target.ready():
            raise AiUpstreamError("AI 模型服务尚未配置完整，请联系管理员")
        body = self.build_payload(target, messages)
        started = time.perf_counter()
        try:
            resp = self._send(
                "POST",
                f"{target.base_url.strip().rstrip('/')}/chat/completions",
                headers=self._headers(target.api_key),
                json=body,
                timeout=target.timeout or self.timeout,
            )
        except httpx.TimeoutException as exc:
            logger.warning("AI 上游超时 vendor=%s err=%s", target.vendor, type(exc).__name__)
            raise AiUpstreamError("AI 上游响应超时，请稍后重试或调大该厂商的超时设置") from exc
        except httpx.HTTPError as exc:
            logger.warning("AI 上游请求异常 vendor=%s err=%s", target.vendor, type(exc).__name__)
            raise AiUpstreamError(
                "与 AI 上游的连接被中断（已自动重试一次），请再试一次；"
                "若持续失败请检查本机代理或防火墙设置"
            ) from exc

        latency_ms = int((time.perf_counter() - started) * 1000)
        if resp.status_code in (401, 403):
            logger.warning("AI 上游鉴权失败 vendor=%s status=%s", target.vendor, resp.status_code)
            raise AiUpstreamError("密钥无效或已过期，请联系管理员更新")
        if resp.status_code == 429:
            raise AiUpstreamError("厂商限流，请稍后重试")
        if resp.status_code >= 400:
            logger.warning("AI 上游返回错误 vendor=%s status=%s", target.vendor, resp.status_code)
            raise AiUpstreamError(f"AI 上游返回 {resp.status_code}，请稍后重试")
        try:
            payload = resp.json()
            choice = (payload.get("choices") or [{}])[0]
            message = choice.get("message") or {}
            text = (message.get("content") or "").strip()
            thought = (message.get("reasoning_content") or "").strip()
        except (ValueError, AttributeError, IndexError) as exc:
            raise AiUpstreamError("AI 上游返回格式异常") from exc
        if not text:
            if thought:
                # 部分推理模型把内容放在 reasoning_content，正文为空时用它兜底
                text, thought = thought, ""
            elif allow_empty:
                text = ""
            else:
                raise AiUpstreamError("AI 上游返回空回复")
        return AiReply(
            reply=text,
            model=str(payload.get("model") or target.model_key),
            latency_ms=latency_ms,
            reasoning=thought,
        )

    # ------------------------------------------------------------------ 流式
    def chat_stream(
        self, target: ChatTarget, messages: Sequence[Dict[str, str]]
    ) -> Iterator[Dict[str, str]]:
        """流式对话：逐块产出 ``{"type": "reasoning"|"content", "text": ...}``。

        为什么必须流式:
            推理模型（如硅基流动上的 XingChen、DeepSeek-R1 系）先输出几十秒的
            思考过程，然后才吐正文。非流式接口在这段时间里什么都不返回，用户会
            以为应用卡死。流式还能把 ``reasoning_content`` 单独展示成"思考过程"。

        Raises:
            AiUpstreamError: 未配置、HTTP 错误、或上游返回无法解析的流。
        """
        if not target.ready():
            raise AiUpstreamError("AI 模型服务尚未配置完整，请联系管理员")
        body = self.build_payload(target, messages, stream=True)
        url = f"{target.base_url.strip().rstrip('/')}/chat/completions"
        try:
            with self._client.stream(
                "POST", url, headers=self._headers(target.api_key), json=body,
                timeout=target.timeout or self.timeout,
            ) as resp:
                if resp.status_code in (401, 403):
                    raise AiUpstreamError("密钥无效或已过期，请联系管理员更新")
                if resp.status_code == 429:
                    raise AiUpstreamError("厂商限流，请稍后重试")
                if resp.status_code >= 400:
                    logger.warning("AI 流式上游返回错误 vendor=%s status=%s",
                                   target.vendor, resp.status_code)
                    raise AiUpstreamError(f"AI 上游返回 {resp.status_code}，请稍后重试")
                yield from self._parse_stream(resp)
        except httpx.TimeoutException as exc:
            raise AiUpstreamError("AI 上游响应超时，请稍后重试或调大该厂商的超时设置") from exc
        except httpx.HTTPError as exc:
            logger.warning("AI 流式请求异常 vendor=%s err=%s", target.vendor, type(exc).__name__)
            raise AiUpstreamError("与 AI 上游的连接被中断，请再试一次") from exc

    @staticmethod
    def _parse_stream(resp: httpx.Response) -> Iterator[Dict[str, str]]:
        """解析 OpenAI 兼容的 SSE 流。

        兼容两种上游行为：
            - 标准 SSE（``data: {...}`` 逐块，末行 ``data: [DONE]``）；
            - 少数实现被要求 stream 却一次性返回完整 JSON —— 此时按普通响应解析，
              整段作为一次 content 事件吐出，前端不会卡住。
        """
        produced = False
        for raw in resp.iter_lines():
            line = (raw or "").strip()
            if not line:
                continue
            if not line.startswith("data:"):
                # 非 SSE：可能是整段 JSON（无 data: 前缀）
                if line.startswith("{"):
                    try:
                        payload = json.loads(line)
                    except ValueError:
                        continue
                    for event in _events_from_chunk(payload):
                        produced = True
                        yield event
                continue
            data = line[5:].strip()
            if data in ("[DONE]", "DONE"):
                break
            try:
                payload = json.loads(data)
            except ValueError:
                continue
            for event in _events_from_chunk(payload):
                produced = True
                yield event
            if payload.get("choices") and (payload["choices"][0].get("finish_reason")):
                break
        if not produced:
            raise AiUpstreamError("AI 上游没有返回任何内容")


def _events_from_chunk(payload: Dict[str, object]) -> Iterator[Dict[str, str]]:
    """从单个 SSE chunk 里抽出思考增量与正文增量。"""
    choices = payload.get("choices") or []
    if not isinstance(choices, list) or not choices:
        return
    first = choices[0] if isinstance(choices[0], dict) else {}
    delta = first.get("delta")
    if not isinstance(delta, dict):
        # 非流式格式兜底：message.content
        message = first.get("message")
        delta = message if isinstance(message, dict) else {}
    thought = delta.get("reasoning_content") or delta.get("reasoning") or ""
    content = delta.get("content") or ""
    if isinstance(thought, str) and thought:
        yield {"type": "reasoning", "text": thought}
    if isinstance(content, str) and content:
        yield {"type": "content", "text": content}
