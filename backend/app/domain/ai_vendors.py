"""内置大模型厂商预设（AI 分析分支）。

为什么要预设:
    管理员配置模型时最容易错的是 BaseURL（少一段 ``/v1``、用了控制台域名、
    用了非兼容模式端点）。预设把高置信度的 OpenAI 兼容根地址固化下来，
    管理员只需选厂商 → 填 Key → 拉取模型列表。

口径说明:
    - 这些地址均为各厂商公开的 **OpenAI 兼容** 根地址（不含 ``/chat/completions``）；
    - 厂商会新增模型、调整计费或迁移端点，"示例模型"只是快速开始的候选，
      真实可用清单以管理员点「拉取模型列表」的结果或厂商控制台为准；
    - 所有厂商都允许管理员改写 BaseURL（自定义/本地部署尤其必须改）。

``reasoning_style`` 决定「思考强度」怎么翻译成请求参数：
    - ``qwen``：``enable_thinking`` + ``thinking_budget``（阿里百炼、硅基流动的 Qwen 系）
    - ``ark``：``thinking: {type, budget_tokens}``（字节火山方舟）
    - ``openai``：``reasoning_effort``（OpenAI 规范，DeepSeek / 混元 / 自定义 / 本地）
"""

from __future__ import annotations

from typing import Dict, List, Tuple

#: 思考强度 -> 预算 token（qwen / ark 两种风格共用）
REASONING_BUDGET: Dict[str, int] = {"low": 1024, "medium": 4096, "high": 8192}
#: 允许的思考强度
REASONING_LEVELS: Tuple[str, ...] = ("off", "low", "medium", "high")


VENDORS: Tuple[Dict[str, object], ...] = (
    {
        "vendor": "aliyun",
        "label": "阿里云百炼（通义千问）",
        "baseUrl": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "reasoningStyle": "qwen",
        "isLocal": False,
        "sampleModels": ["qwen-plus", "qwen-max", "qwen-turbo"],
        "hint": "使用「兼容模式」地址；Key 在百炼控制台创建。",
    },
    {
        "vendor": "tencent",
        "label": "腾讯混元（TokenHub）",
        "baseUrl": "https://api.hunyuan.cloud.tencent.com/v1",
        "reasoningStyle": "openai",
        "isLocal": False,
        "sampleModels": ["hunyuan-turbos-latest"],
        "hint": "混元已迁移至 TokenHub，Key 需为 TokenHub 的 API Key（sk- 开头）。",
    },
    {
        "vendor": "deepseek",
        "label": "DeepSeek",
        "baseUrl": "https://api.deepseek.com/v1",
        "reasoningStyle": "openai",
        "isLocal": False,
        "sampleModels": ["deepseek-chat", "deepseek-reasoner"],
        "hint": "对话用 deepseek-chat，推理用 deepseek-reasoner。",
    },
    {
        "vendor": "bytedance",
        "label": "字节跳动 · 火山方舟",
        "baseUrl": "https://ark.cn-beijing.volces.com/api/v3",
        "reasoningStyle": "ark",
        "isLocal": False,
        "sampleModels": [],
        "hint": "模型名可填推理接入点 ID（ep- 开头）或模型名，请从方舟控制台复制。",
    },
    {
        "vendor": "siliconflow",
        "label": "硅基流动 SiliconFlow",
        "baseUrl": "https://api.siliconflow.cn/v1",
        "reasoningStyle": "qwen",
        "isLocal": False,
        "sampleModels": ["Qwen/Qwen2.5-72B-Instruct"],
        "hint": "模型名带「组织/模型」前缀，例如 deepseek-ai/DeepSeek-V3。",
    },
    {
        "vendor": "zhipu",
        "label": "智谱 BigModel（GLM）",
        "baseUrl": "https://open.bigmodel.cn/api/paas/v4",
        "reasoningStyle": "openai",
        "isLocal": False,
        "sampleModels": ["glm-4-flash"],
        "hint": "注意版本路径是 /api/paas/v4，不是 /v1。",
    },
    {
        "vendor": "moonshot",
        "label": "月之暗面 Kimi",
        "baseUrl": "https://api.moonshot.cn/v1",
        "reasoningStyle": "openai",
        "isLocal": False,
        "sampleModels": ["moonshot-v1-8k"],
        "hint": "模型名以控制台为准，可用「拉取模型列表」获取。",
    },
    {
        "vendor": "minimax",
        "label": "MiniMax",
        "baseUrl": "https://api.minimax.chat/v1",
        "reasoningStyle": "openai",
        "isLocal": False,
        "sampleModels": [],
        "hint": "模型名以控制台为准，可用「拉取模型列表」获取。",
    },
    {
        "vendor": "openai",
        "label": "OpenAI（官方或中转）",
        "baseUrl": "https://api.openai.com/v1",
        "reasoningStyle": "openai",
        "isLocal": False,
        "sampleModels": [],
        "hint": "国内网络需自备可达的中转地址；中转也走「自定义」更灵活。",
    },
    {
        "vendor": "custom",
        "label": "自定义（OpenAI 兼容）",
        "baseUrl": "",
        "reasoningStyle": "openai",
        "isLocal": False,
        "sampleModels": [],
        "hint": "任何兼容 /chat/completions 与 /models 的服务，填完整根地址（通常以 /v1 结尾）。",
    },
    {
        "vendor": "local",
        "label": "本地部署（Ollama / vLLM / LM Studio）",
        "baseUrl": "http://127.0.0.1:11434/v1",
        "reasoningStyle": "openai",
        "isLocal": True,
        "sampleModels": [],
        "hint": "Ollama 默认 11434；vLLM 默认 8000；LM Studio 默认 1234。允许不填密钥。",
    },
)

VENDOR_MAP: Dict[str, Dict[str, object]] = {v["vendor"]: v for v in VENDORS}  # type: ignore[misc]


def vendor_options() -> List[Dict[str, object]]:
    """给前端的厂商预设列表（不含任何密钥）。"""
    return [
        {
            "vendor": v["vendor"],
            "label": v["label"],
            "baseUrl": v["baseUrl"],
            "isLocal": v["isLocal"],
            "sampleModels": v["sampleModels"],
            "hint": v["hint"],
            "reasoningStyle": v["reasoningStyle"],
        }
        for v in VENDORS
    ]
