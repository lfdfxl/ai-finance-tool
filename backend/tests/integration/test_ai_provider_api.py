"""管理员配置大模型厂商的接口测试（离线，不访问真实厂商）。"""

from __future__ import annotations


from tests.conftest import TEST_ADMIN_PASSWORD
from typing import Dict, List

from fastapi.testclient import TestClient

ADMIN = ("admin", TEST_ADMIN_PASSWORD)


def _token(client: TestClient) -> str:
    r = client.post("/api/v1/auth/login", json={"username": ADMIN[0], "password": ADMIN[1]})
    assert r.status_code == 200, r.text[:400]
    return r.json()["data"]["token"]


def _auth(token: str) -> Dict[str, str]:
    return {"Authorization": "Bearer " + token}


class FakeGateway:
    """只实现 list_models / chat 的最小假上游。"""

    def __init__(self) -> None:
        self.models = ["m-one", "m-two"]
        self.last_base = ""
        self.last_key = ""

    def list_models(self, base_url: str, api_key: str, timeout: float = 30) -> List[str]:
        self.last_base, self.last_key = base_url, api_key
        return list(self.models)

    def chat(self, target, messages, allow_empty: bool = False):  # pragma: no cover - 本文件不测
        raise AssertionError("不应调用 chat")


def _install(client: TestClient, gateway: FakeGateway) -> None:
    client.app.state.container.ai_provider_service.gateway = gateway  # type: ignore[attr-defined]


class TestVendorPresets:
    def test_builtin_vendors_cover_domestic_and_local(self, client: TestClient) -> None:
        token = _token(client)
        r = client.get("/api/v1/admin/ai-vendors", headers=_auth(token))
        assert r.status_code == 200, r.text[:400]
        data = r.json()["data"]
        vendors = {v["vendor"]: v for v in data}
        for key in ["aliyun", "tencent", "deepseek", "bytedance", "siliconflow", "custom", "local"]:
            assert key in vendors, f"缺少内置厂商 {key}"
        # 根地址必须是 OpenAI 兼容的根路径，不能带 /chat/completions
        assert vendors["aliyun"]["baseUrl"].endswith("/compatible-mode/v1")
        assert vendors["tencent"]["baseUrl"] == "https://api.hunyuan.cloud.tencent.com/v1"
        assert vendors["deepseek"]["baseUrl"] == "https://api.deepseek.com/v1"
        assert vendors["bytedance"]["baseUrl"] == "https://ark.cn-beijing.volces.com/api/v3"
        assert vendors["siliconflow"]["baseUrl"] == "https://api.siliconflow.cn/v1"
        assert vendors["local"]["isLocal"] is True
        for v in data:
            assert "/chat/completions" not in v["baseUrl"]
        # 预设里不得出现任何密钥字段
        assert "apiKey" not in str(data)

    def test_reasoning_style_mapping_present(self, client: TestClient) -> None:
        token = _token(client)
        data = client.get("/api/v1/admin/ai-vendors", headers=_auth(token)).json()["data"]
        styles = {v["vendor"]: v["reasoningStyle"] for v in data}
        assert styles["aliyun"] == "qwen"
        assert styles["bytedance"] == "ark"
        assert styles["deepseek"] == "openai"


class TestProviderCrud:
    def test_create_stores_encrypted_key_and_hint(self, client: TestClient) -> None:
        from app.domain.models import AiProviderRow

        token = _token(client)
        r = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json={
            "vendor": "deepseek", "name": "DeepSeek 主账号",
            "baseUrl": "https://api.deepseek.com/v1", "apiKey": "sk-example-9876",
            "timeoutSeconds": 45,
        })
        assert r.status_code == 200, r.text[:400]
        item = r.json()["data"]
        assert item["apiKeyHint"].endswith("9876")
        assert item["hasApiKey"] is True
        assert "sk-example" not in r.text, "出参绝不能回显明文密钥"

        with client.app.state.container.db.session() as s:  # type: ignore[attr-defined]
            row = s.get(AiProviderRow, item["id"])
            assert row is not None
            assert "sk-example-9876" not in row.api_key_enc, "库里必须是密文"
            assert row.api_key_enc.startswith("v1$")
            assert row.timeout_seconds == 45

    def test_cloud_vendor_requires_key_but_local_does_not(self, client: TestClient) -> None:
        token = _token(client)
        bad = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json={
            "vendor": "aliyun", "name": "百炼", "baseUrl": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "apiKey": "",
        })
        assert bad.status_code == 400
        assert "API Key" in bad.json()["message"]

        ok = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json={
            "vendor": "local", "name": "本机 Ollama",
            "baseUrl": "http://127.0.0.1:11434/v1", "apiKey": "",
        })
        assert ok.status_code == 200, ok.text[:400]
        assert ok.json()["data"]["isLocal"] is True
        assert ok.json()["data"]["hasApiKey"] is False

    def test_base_url_must_have_scheme_and_unknown_vendor_rejected(self, client: TestClient) -> None:
        token = _token(client)
        r = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json={
            "vendor": "deepseek", "name": "坏地址", "baseUrl": "api.deepseek.com/v1",
            "apiKey": "sk-x",
        })
        assert r.status_code == 400
        assert "http" in r.json()["message"]

        r2 = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json={
            "vendor": "evil-vendor", "name": "未知", "baseUrl": "https://x.example/v1",
            "apiKey": "sk-x",
        })
        assert r2.status_code == 400
        assert "未知厂商" in r2.json()["message"]

    def test_duplicate_name_and_key_update_semantics(self, client: TestClient) -> None:
        token = _token(client)
        body = {"vendor": "deepseek", "name": "主账号",
                "baseUrl": "https://api.deepseek.com/v1", "apiKey": "sk-old-1111"}
        first = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json=body)
        assert first.status_code == 200
        pid = first.json()["data"]["id"]

        dup = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json=body)
        assert dup.status_code == 400

        # 空字符串 = 不改密钥
        keep = client.patch(f"/api/v1/admin/ai-providers/{pid}", headers=_auth(token),
                            json={"name": "主账号改", "apiKey": ""})
        assert keep.status_code == 200
        assert keep.json()["data"]["apiKeyHint"].endswith("1111")
        assert keep.json()["data"]["name"] == "主账号改"

        # 传新值 = 覆盖
        changed = client.patch(f"/api/v1/admin/ai-providers/{pid}", headers=_auth(token),
                               json={"apiKey": "sk-new-2222"})
        assert changed.json()["data"]["apiKeyHint"].endswith("2222")


class TestConnectivity:
    def test_test_endpoint_uses_provided_key(self, client: TestClient) -> None:
        token = _token(client)
        gateway = FakeGateway()
        _install(client, gateway)
        r = client.post("/api/v1/admin/ai-providers/test", headers=_auth(token), json={
            "baseUrl": "https://api.deepseek.com/v1", "apiKey": "sk-test-1",
        })
        assert r.status_code == 200, r.text[:400]
        data = r.json()["data"]
        assert data["ok"] is True
        assert data["models"] == ["m-one", "m-two"]
        assert gateway.last_key == "sk-test-1"

    def test_test_endpoint_reuses_stored_key_when_blank(self, client: TestClient) -> None:
        token = _token(client)
        gateway = FakeGateway()
        _install(client, gateway)
        created = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json={
            "vendor": "deepseek", "name": "复用密钥",
            "baseUrl": "https://api.deepseek.com/v1", "apiKey": "sk-stored-7777",
        }).json()["data"]
        r = client.post("/api/v1/admin/ai-providers/test", headers=_auth(token), json={
            "baseUrl": "https://api.deepseek.com/v1", "apiKey": "",
            "providerId": created["id"],
        })
        assert r.json()["data"]["ok"] is True
        assert gateway.last_key == "sk-stored-7777", "应解密库里的密钥去测试"

    def test_test_endpoint_reports_failure(self, client: TestClient) -> None:
        from app.service.ai_gateway import AiUpstreamError

        class Failing(FakeGateway):
            def list_models(self, base_url, api_key, timeout=30):
                raise AiUpstreamError("密钥无效或无权访问该地址")

        token = _token(client)
        _install(client, Failing())
        r = client.post("/api/v1/admin/ai-providers/test", headers=_auth(token), json={
            "baseUrl": "https://api.deepseek.com/v1", "apiKey": "sk-bad",
        })
        assert r.status_code == 200, "测试失败应返回 ok=false 而不是 5xx"
        assert r.json()["data"]["ok"] is False
        assert "密钥" in r.json()["data"]["message"]

    def test_remote_models_and_batch_import(self, client: TestClient) -> None:
        token = _token(client)
        _install(client, FakeGateway())
        created = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json={
            "vendor": "deepseek", "name": "批量",
            "baseUrl": "https://api.deepseek.com/v1", "apiKey": "sk-batch",
        }).json()["data"]

        remote = client.get(f"/api/v1/admin/ai-providers/{created['id']}/remote-models",
                            headers=_auth(token))
        assert remote.status_code == 200, remote.text[:400]
        assert remote.json()["data"] == ["m-one", "m-two"]

        batch = client.post("/api/v1/admin/ai-models/batch", headers=_auth(token), json={
            "providerId": created["id"], "models": ["m-one", "m-two"],
            "contextWindow": 128000, "reasoning": "medium",
        })
        assert batch.status_code == 200, batch.text[:400]
        items = batch.json()["data"]
        assert {m["modelKey"] for m in items} == {"m-one", "m-two"}
        assert all(m["contextWindow"] == 128000 for m in items)
        assert all(m["reasoning"] == "medium" for m in items)


class TestModels:
    def test_model_defaults_to_128k_and_custom_value(self, client: TestClient) -> None:
        token = _token(client)
        provider = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json={
            "vendor": "deepseek", "name": "默认窗口",
            "baseUrl": "https://api.deepseek.com/v1", "apiKey": "sk-1",
        }).json()["data"]

        default = client.post("/api/v1/admin/ai-models", headers=_auth(token), json={
            "providerId": provider["id"], "upstreamModel": "deepseek-chat",
        })
        assert default.status_code == 200, default.text[:400]
        assert default.json()["data"]["contextWindow"] == 131072, "默认上下文 128k"

        small = client.post("/api/v1/admin/ai-models", headers=_auth(token), json={
            "providerId": provider["id"], "upstreamModel": "small-model",
            "contextWindow": 8192, "reasoning": "high", "temperature": 0.3, "maxTokens": 2048,
        })
        data = small.json()["data"]
        assert data["contextWindow"] == 8192
        assert data["reasoning"] == "high"
        assert data["temperature"] == "0.3"
        assert data["maxTokens"] == 2048

    def test_same_upstream_name_across_providers(self, client: TestClient) -> None:
        token = _token(client)
        p1 = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json={
            "vendor": "aliyun", "name": "百炼 A",
            "baseUrl": "https://dashscope.aliyuncs.com/compatible-mode/v1", "apiKey": "sk-a",
        }).json()["data"]
        p2 = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json={
            "vendor": "siliconflow", "name": "硅基 B",
            "baseUrl": "https://api.siliconflow.cn/v1", "apiKey": "sk-b",
        }).json()["data"]

        first = client.post("/api/v1/admin/ai-models", headers=_auth(token), json={
            "providerId": p1["id"], "upstreamModel": "qwen-plus",
        }).json()["data"]
        second = client.post("/api/v1/admin/ai-models", headers=_auth(token), json={
            "providerId": p2["id"], "upstreamModel": "qwen-plus",
        }).json()["data"]

        assert first["modelKey"] == "qwen-plus"
        assert second["modelKey"] == f"qwen-plus#{p2['id']}", "同名模型用后缀区分授权标识"
        assert second["upstreamModel"] == "qwen-plus", "发给厂商的模型名保持原名"

    def test_only_one_default_model_per_provider(self, client: TestClient) -> None:
        token = _token(client)
        provider = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json={
            "vendor": "deepseek", "name": "默认模型",
            "baseUrl": "https://api.deepseek.com/v1", "apiKey": "sk-d",
        }).json()["data"]
        a = client.post("/api/v1/admin/ai-models", headers=_auth(token), json={
            "providerId": provider["id"], "upstreamModel": "a-model", "isDefault": True,
        }).json()["data"]
        b = client.post("/api/v1/admin/ai-models", headers=_auth(token), json={
            "providerId": provider["id"], "upstreamModel": "b-model", "isDefault": True,
        }).json()["data"]
        models = client.get("/api/v1/admin/ai-models", headers=_auth(token),
                            params={"providerId": provider["id"]}).json()["data"]
        defaults = [m["modelKey"] for m in models if m["isDefault"]]
        assert defaults == [b["modelKey"]], f"应只保留最后一个默认模型，实际 {defaults}"
        assert a["modelKey"] in {m["modelKey"] for m in models}

    def test_delete_provider_cascades_models_and_grants(self, client: TestClient) -> None:
        token = _token(client)
        provider = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json={
            "vendor": "deepseek", "name": "待删",
            "baseUrl": "https://api.deepseek.com/v1", "apiKey": "sk-del",
        }).json()["data"]
        model = client.post("/api/v1/admin/ai-models", headers=_auth(token), json={
            "providerId": provider["id"], "upstreamModel": "to-delete",
        }).json()["data"]
        client.post("/api/v1/admin/vip-users", headers=_auth(token), json={
            "username": "vip_cascade", "password": "Vip@12345678",
            "models": [model["modelKey"]],
        })

        assert client.delete(f"/api/v1/admin/ai-providers/{provider['id']}",
                             headers=_auth(token)).status_code == 200
        assert client.get("/api/v1/admin/ai-models", headers=_auth(token)).json()["data"] == []

        from app.repository.vip_repo import VipModelRepository, VipUserRepository

        with client.app.state.container.db.session() as s:  # type: ignore[attr-defined]
            vip = VipUserRepository(s).get_by_username("vip_cascade")
            assert vip is not None
            assert VipModelRepository(s).granted(vip.id) == {}, "授权行应随模型一起清理"


class TestChatTest:
    """管理员在配置页做真实对话（需求：确认测试成功）。"""

    def _provider_with_model(self, client, token, **model_overrides):
        provider = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json={
            "vendor": "deepseek", "name": "对话测试",
            "baseUrl": "https://api.deepseek.com/v1", "apiKey": "sk-chat",
        }).json()["data"]
        body = {"providerId": provider["id"], "upstreamModel": "deepseek-chat"}
        body.update(model_overrides)
        model = client.post("/api/v1/admin/ai-models", headers=_auth(token), json=body).json()["data"]
        return provider, model

    def test_chat_returns_reply_and_latency(self, client: TestClient) -> None:
        from app.service.ai_gateway import AiReply

        class Chatty(FakeGateway):
            def chat(self, target, messages, allow_empty=False):
                assert target.model_key == "deepseek-chat"
                assert messages[0]["content"] == "你好"
                return AiReply(reply="你好，我是模型", model="deepseek-chat-v3", latency_ms=123)

        token = _token(client)
        _install(client, Chatty())
        _, model = self._provider_with_model(client, token)
        r = client.post("/api/v1/admin/ai-test-chat", headers=_auth(token), json={
            "modelKey": model["modelKey"],
            "messages": [{"role": "user", "content": "你好"}],
        })
        assert r.status_code == 200, r.text[:400]
        data = r.json()["data"]
        assert data["reply"] == "你好，我是模型"
        assert data["model"] == "deepseek-chat-v3"
        assert data["latencyMs"] == 123

    def test_chat_does_not_touch_vip_quota(self, client: TestClient) -> None:
        from app.service.ai_gateway import AiReply

        class Chatty(FakeGateway):
            def chat(self, target, messages, allow_empty=False):
                return AiReply(reply="ok", model=target.model_key, latency_ms=5)

        token = _token(client)
        _install(client, Chatty())
        _, model = self._provider_with_model(client, token)
        client.post("/api/v1/admin/vip-users", headers=_auth(token), json={
            "username": "vip_chat", "password": "Vip@12345678", "models": [model["modelKey"]],
        })
        client.post("/api/v1/admin/ai-test-chat", headers=_auth(token), json={
            "modelKey": model["modelKey"], "messages": [{"role": "user", "content": "hi"}],
        })
        listed = client.get("/api/v1/admin/vip-users", headers=_auth(token)).json()["data"]
        assert listed[0]["quotaUsed"] == 0, "管理员测试不应扣任何 VIP 配额"
        assert listed[0]["todayUsed"] == 0

    def test_chat_rejects_unknown_model_and_disabled_provider(self, client: TestClient) -> None:
        token = _token(client)
        r = client.post("/api/v1/admin/ai-test-chat", headers=_auth(token), json={
            "modelKey": "not-exist", "messages": [{"role": "user", "content": "hi"}],
        })
        assert r.status_code == 400

        provider, model = self._provider_with_model(client, token)
        client.patch(f"/api/v1/admin/ai-providers/{provider['id']}", headers=_auth(token),
                     json={"enabled": False})
        r2 = client.post("/api/v1/admin/ai-test-chat", headers=_auth(token), json={
            "modelKey": model["modelKey"], "messages": [{"role": "user", "content": "hi"}],
        })
        assert r2.status_code == 400
        assert "停用" in r2.json()["message"]

    def test_chat_upstream_failure_is_503_with_message(self, client: TestClient) -> None:
        from app.service.ai_gateway import AiUpstreamError

        class Broken(FakeGateway):
            def chat(self, target, messages, allow_empty=False):
                raise AiUpstreamError("密钥无效或已过期")

        token = _token(client)
        _install(client, Broken())
        _, model = self._provider_with_model(client, token)
        r = client.post("/api/v1/admin/ai-test-chat", headers=_auth(token), json={
            "modelKey": model["modelKey"], "messages": [{"role": "user", "content": "hi"}],
        })
        assert r.status_code == 503
        assert "密钥无效" in r.json()["message"]


class TestChatTest:
    """管理员在配置页做真实对话（需求：确认测试成功）。"""

    def _provider_with_model(self, client, token, **model_overrides):
        provider = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json={
            "vendor": "deepseek", "name": "对话测试",
            "baseUrl": "https://api.deepseek.com/v1", "apiKey": "sk-chat",
        }).json()["data"]
        body = {"providerId": provider["id"], "upstreamModel": "deepseek-chat"}
        body.update(model_overrides)
        model = client.post("/api/v1/admin/ai-models", headers=_auth(token), json=body).json()["data"]
        return provider, model

    def test_chat_returns_reply_and_latency(self, client: TestClient) -> None:
        from app.service.ai_gateway import AiReply

        class Chatty(FakeGateway):
            def chat(self, target, messages, allow_empty=False):
                assert target.model_key == "deepseek-chat"
                assert messages[0]["content"] == "你好"
                return AiReply(reply="你好，我是模型", model="deepseek-chat-v3", latency_ms=123)

        token = _token(client)
        _install(client, Chatty())
        _, model = self._provider_with_model(client, token)
        r = client.post("/api/v1/admin/ai-test-chat", headers=_auth(token), json={
            "modelKey": model["modelKey"],
            "messages": [{"role": "user", "content": "你好"}],
        })
        assert r.status_code == 200, r.text[:400]
        data = r.json()["data"]
        assert data["reply"] == "你好，我是模型"
        assert data["model"] == "deepseek-chat-v3"
        assert data["latencyMs"] == 123

    def test_chat_does_not_touch_vip_quota(self, client: TestClient) -> None:
        from app.service.ai_gateway import AiReply

        class Chatty(FakeGateway):
            def chat(self, target, messages, allow_empty=False):
                return AiReply(reply="ok", model=target.model_key, latency_ms=5)

        token = _token(client)
        _install(client, Chatty())
        _, model = self._provider_with_model(client, token)
        client.post("/api/v1/admin/vip-users", headers=_auth(token), json={
            "username": "vip_chat", "password": "Vip@12345678", "models": [model["modelKey"]],
        })
        client.post("/api/v1/admin/ai-test-chat", headers=_auth(token), json={
            "modelKey": model["modelKey"], "messages": [{"role": "user", "content": "hi"}],
        })
        listed = client.get("/api/v1/admin/vip-users", headers=_auth(token)).json()["data"]
        assert listed[0]["quotaUsed"] == 0, "管理员测试不应扣任何 VIP 配额"
        assert listed[0]["todayUsed"] == 0

    def test_chat_rejects_unknown_model_and_disabled_provider(self, client: TestClient) -> None:
        token = _token(client)
        r = client.post("/api/v1/admin/ai-test-chat", headers=_auth(token), json={
            "modelKey": "not-exist", "messages": [{"role": "user", "content": "hi"}],
        })
        assert r.status_code == 400

        provider, model = self._provider_with_model(client, token)
        client.patch(f"/api/v1/admin/ai-providers/{provider['id']}", headers=_auth(token),
                     json={"enabled": False})
        r2 = client.post("/api/v1/admin/ai-test-chat", headers=_auth(token), json={
            "modelKey": model["modelKey"], "messages": [{"role": "user", "content": "hi"}],
        })
        assert r2.status_code == 400
        assert "停用" in r2.json()["message"]

    def test_chat_upstream_failure_is_503_with_message(self, client: TestClient) -> None:
        from app.service.ai_gateway import AiUpstreamError

        class Broken(FakeGateway):
            def chat(self, target, messages, allow_empty=False):
                raise AiUpstreamError("密钥无效或已过期")

        token = _token(client)
        _install(client, Broken())
        _, model = self._provider_with_model(client, token)
        r = client.post("/api/v1/admin/ai-test-chat", headers=_auth(token), json={
            "modelKey": model["modelKey"], "messages": [{"role": "user", "content": "hi"}],
        })
        assert r.status_code == 503
        assert "密钥无效" in r.json()["message"]
