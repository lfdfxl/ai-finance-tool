"""VIP 用户组、调用配额、模型范围与跨表隔离的接口测试（离线）。

覆盖点:
    - VIP 与管理员分表、令牌 typ 隔离（VIP 令牌不得进入管理接口，反之亦然）；
    - 配额双维度（累计 / 每日）限制与成功后才计数、失败自动回退；
    - 模型范围：只允许已配置厂商下、且已授权给该用户的模型；
    - 注入尝试：账号白名单、任意模型名、跨身份查询全部被拒；
    - 普通端口(8848) 上管理路由不存在；
    - 厂商密钥无法解密时拒绝调用且不扣次数。
"""

from __future__ import annotations


from tests.conftest import TEST_ADMIN_PASSWORD
from typing import Dict, List, Optional

from fastapi.testclient import TestClient

from app.service.ai_gateway import AiReply, AiUpstreamError

ADMIN = ("admin", TEST_ADMIN_PASSWORD)


def _admin_token(client: TestClient) -> str:
    r = client.post("/api/v1/auth/login", json={"username": ADMIN[0], "password": ADMIN[1]})
    assert r.status_code == 200, r.text[:400]
    return r.json()["data"]["token"]


def _auth(token: str) -> Dict[str, str]:
    return {"Authorization": "Bearer " + token}


def _create_provider(client: TestClient, token: str, **overrides) -> dict:
    body = {
        "vendor": "deepseek",
        "name": "DeepSeek 测试",
        "baseUrl": "https://api.deepseek.com/v1",
        "apiKey": "sk-test-abcd1234",
        "timeoutSeconds": 30,
    }
    body.update(overrides)
    r = client.post("/api/v1/admin/ai-providers", headers=_auth(token), json=body)
    assert r.status_code == 200, r.text[:400]
    return r.json()["data"]


def _create_model(client: TestClient, token: str, provider_id: int, **overrides) -> dict:
    body = {
        "providerId": provider_id,
        "upstreamModel": "deepseek-chat",
        "displayName": "DeepSeek 对话",
        "contextWindow": 131072,
        "reasoning": "off",
    }
    body.update(overrides)
    r = client.post("/api/v1/admin/ai-models", headers=_auth(token), json=body)
    assert r.status_code == 200, r.text[:400]
    return r.json()["data"]


def _setup_model(client: TestClient, token: str, **model_overrides) -> str:
    """建厂商 + 一个模型，返回模型授权标识。"""
    provider = _create_provider(client, token)
    model = _create_model(client, token, provider["id"], **model_overrides)
    return model["modelKey"]


def _create_vip(client: TestClient, token: str, models: Optional[List[str]] = None, **overrides) -> dict:
    body = {
        "username": "vip01",
        "password": "Vip@12345678",
        "displayName": "VIP 一号",
        "quotaTotal": 10,
        "quotaDaily": 5,
        "models": ["deepseek-chat"],
    }
    if models is not None:
        body["models"] = models
    body.update(overrides)
    r = client.post("/api/v1/admin/vip-users", headers=_auth(token), json=body)
    assert r.status_code == 200, r.text[:400]
    return r.json()["data"]


def _vip_login(client: TestClient, username: str = "vip01", password: str = "Vip@12345678") -> str:
    r = client.post("/api/v1/vip/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text[:400]
    data = r.json()["data"]
    assert data["role"] == "VIP"
    return data["token"]


class FakeGateway:
    """可控的假上游：既能返回固定回复，也能抛错模拟超时。"""

    def __init__(self, reply: str = "测试回复", error: Optional[str] = None) -> None:
        self.reply = reply
        self.error = error
        self.calls: List[tuple] = []

    def chat(self, target, messages, allow_empty: bool = False) -> AiReply:
        self.calls.append((target, messages))
        if self.error:
            raise AiUpstreamError(self.error)
        return AiReply(reply=self.reply, model=target.model_key, latency_ms=42)

    def list_models(self, base_url: str, api_key: str, timeout: float = 30) -> List[str]:
        return ["deepseek-chat", "deepseek-reasoner"]

    def chat_stream(self, target, messages):
        self.calls.append((target, messages))
        if self.error:
            raise AiUpstreamError(self.error)
        yield {"type": "reasoning", "text": "先看估值位置。"}
        yield {"type": "content", "text": "当前偏"}
        yield {"type": "content", "text": "高。"}

    def chat_stream(self, target, messages):
        self.calls.append((target, messages))
        if self.error:
            raise AiUpstreamError(self.error)
        yield {"type": "reasoning", "text": "先看估值位置。"}
        yield {"type": "content", "text": "当前偏"}
        yield {"type": "content", "text": "高。"}


def _install_gateway(client: TestClient, gateway: FakeGateway) -> None:
    container = client.app.state.container  # type: ignore[attr-defined]
    container.vip_service.gateway = gateway
    container.ai_provider_service.gateway = gateway


class TestVipAdmin:
    def test_create_list_and_delete_vip(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        created = _create_vip(client, token, models=[key])
        assert created["username"] == "vip01"
        assert created["quotaTotal"] == 10 and created["remaining"] == 10
        assert created["models"] == [key], "只授权刚配置的那个模型"

        listed = client.get("/api/v1/admin/vip-users", headers=_auth(token)).json()["data"]
        assert [u["username"] for u in listed] == ["vip01"]
        # VIP 不出现在管理员账号列表里（两张表，两套接口）
        users = client.get("/api/v1/admin/users", headers=_auth(token)).json()["data"]
        assert all(u["username"] != "vip01" for u in users)

        deleted = client.delete(f"/api/v1/admin/vip-users/{created['id']}", headers=_auth(token))
        assert deleted.status_code == 200
        assert client.get("/api/v1/admin/vip-users", headers=_auth(token)).json()["data"] == []

    def test_username_whitelist_blocks_injection_attempts(self, client: TestClient) -> None:
        token = _admin_token(client)
        for bad in ["vip' OR 1=1--", "vip;DROP TABLE vip_users", "vip\"--", "v"]:
            r = client.post("/api/v1/admin/vip-users", headers=_auth(token), json={
                "username": bad, "password": "Vip@12345678",
            })
            assert r.status_code == 400, f"{bad} 应被拒绝，实际 {r.status_code}"
        assert client.get("/api/v1/admin/vip-users", headers=_auth(token)).status_code == 200

    def test_duplicate_name_across_tables_rejected(self, client: TestClient) -> None:
        token = _admin_token(client)
        r = client.post("/api/v1/admin/vip-users", headers=_auth(token), json={
            "username": "admin", "password": "Vip@12345678",
        })
        assert r.status_code == 400
        assert "占用" in r.json()["message"]

        _create_vip(client, token, username="vip_dup", models=[])
        r2 = client.post("/api/v1/admin/users", headers=_auth(token), json={
            "username": "vip_dup", "password": "User@12345678", "role": "USER",
        })
        assert r2.status_code == 400

    def test_unknown_model_rejected(self, client: TestClient) -> None:
        token = _admin_token(client)
        r = client.post("/api/v1/admin/vip-users", headers=_auth(token), json={
            "username": "vip_bad", "password": "Vip@12345678",
            "models": ["evil-model'; DROP TABLE vip_users;--"],
        })
        assert r.status_code == 400
        assert "未知模型" in r.json()["message"]

    def test_quota_and_model_scope_updates(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        vip = _create_vip(client, token, models=[key])
        r = client.put(f"/api/v1/admin/vip-users/{vip['id']}/quota", headers=_auth(token),
                       json={"quotaTotal": 30, "quotaDaily": 3, "resetUsed": True})
        assert r.status_code == 200, r.text[:400]
        assert r.json()["data"]["quotaTotal"] == 30
        assert r.json()["data"]["todayUsed"] == 0

        # 再建一个模型用于授权范围调整
        provider_id = vip["models"] and client.get(
            "/api/v1/admin/ai-models", headers=_auth(token)
        ).json()["data"][0]["providerId"]
        second = _create_model(client, token, provider_id, upstreamModel="deepseek-reasoner",
                               displayName="DeepSeek 推理")
        r2 = client.put(f"/api/v1/admin/vip-users/{vip['id']}/models", headers=_auth(token),
                        json={"models": [key, second["modelKey"]]})
        assert r2.status_code == 200
        assert sorted(r2.json()["data"]["models"]) == sorted([key, second["modelKey"]])

        catalog = client.get("/api/v1/admin/vip-models", headers=_auth(token)).json()["data"]
        assert {m["modelKey"] for m in catalog} == {key, second["modelKey"]}


class TestVipIsolation:
    def test_vip_token_cannot_use_admin_endpoints(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        _create_vip(client, token, models=[key])
        vip_token = _vip_login(client)

        for path in ["/api/v1/admin/users", "/api/v1/admin/vip-users", "/api/v1/admin/feature-flags",
                     "/api/v1/admin/ai-providers", "/api/v1/admin/ai-models"]:
            r = client.get(path, headers=_auth(vip_token))
            assert r.status_code == 401, f"{path} 对 VIP 令牌应 401，实际 {r.status_code}"

        me = client.get("/api/v1/auth/me", headers=_auth(vip_token))
        assert me.status_code == 401

    def test_admin_token_cannot_use_vip_endpoints(self, client: TestClient) -> None:
        token = _admin_token(client)
        r = client.get("/api/v1/vip/auth/me", headers=_auth(token))
        assert r.status_code == 401
        r2 = client.post("/api/v1/vip/ai/chat", headers=_auth(token),
                         json={"messages": [{"role": "user", "content": "hi"}]})
        assert r2.status_code == 401

    def test_vip_me_only_sees_own_data(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        _create_vip(client, token, username="vip_a", models=[key])
        _create_vip(client, token, username="vip_b", models=[key])
        token_a = _vip_login(client, "vip_a")
        me = client.get("/api/v1/vip/auth/me", headers=_auth(token_a))
        assert me.status_code == 200, me.text[:400]
        data = me.json()["data"]
        assert data["username"] == "vip_a"
        assert data["role"] == "VIP"
        assert "password" not in str(data), "出参不得包含口令信息"
        assert data["usage"]["quotaTotal"] == 10
        assert data["usage"]["models"][0]["contextWindow"] == 131072
        assert data["usage"]["models"][0]["providerName"] == "DeepSeek 测试"

    def test_admin_routes_absent_on_public_port(self, client_factory) -> None:
        with client_factory([], ACCESS_MODE="public") as c:
            assert c.get("/api/v1/admin/vip-users").status_code == 404
            assert c.get("/api/v1/admin/ai-providers").status_code == 404
            assert c.post("/api/v1/vip/auth/login",
                          json={"username": "nobody", "password": "x"}).status_code == 401


class TestVipAiCall:
    def test_no_usable_model_does_not_consume_quota(self, client: TestClient) -> None:
        """还没配厂商时：拒绝调用，且一次都不扣。"""
        token = _admin_token(client)
        _create_vip(client, token, models=[])
        vip_token = _vip_login(client)

        r = client.post("/api/v1/vip/ai/chat", headers=_auth(vip_token),
                        json={"messages": [{"role": "user", "content": "你好"}]})
        assert r.status_code == 403
        assert "尚未" in r.json()["message"]

        listed = client.get("/api/v1/admin/vip-users", headers=_auth(token)).json()["data"]
        assert listed[0]["quotaUsed"] == 0, "没有可用模型时不得扣次数"

    def test_broken_api_key_rejected_without_charging(self, client: TestClient) -> None:
        """AUTH_SECRET_KEY 变更导致密文不可解：拒绝且不扣次数。"""
        from app.domain.models import AiProviderRow

        token = _admin_token(client)
        key = _setup_model(client, token)
        _create_vip(client, token, models=[key])
        with client.app.state.container.db.session() as s:  # type: ignore[attr-defined]
            row = s.query(AiProviderRow).first()
            assert row is not None
            row.api_key_enc = "v1$broken$broken$broken"
            s.commit()

        vip_token = _vip_login(client)
        r = client.post("/api/v1/vip/ai/chat", headers=_auth(vip_token),
                        json={"messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 400
        assert "无法解密" in r.json()["message"]
        listed = client.get("/api/v1/admin/vip-users", headers=_auth(token)).json()["data"]
        assert listed[0]["quotaUsed"] == 0

    def test_success_consumes_quota_and_records_usage(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        _create_vip(client, token, models=[key])
        _install_gateway(client, FakeGateway("你好，我是测试回复"))
        vip_token = _vip_login(client)

        r = client.post("/api/v1/vip/ai/chat", headers=_auth(vip_token), json={
            "model": key,
            "messages": [{"role": "user", "content": "分析一下茅台"}],
        })
        assert r.status_code == 200, r.text[:400]
        data = r.json()["data"]
        assert data["reply"] == "你好，我是测试回复"
        assert data["remaining"] == 9
        assert data["todayUsed"] == 1

        usage = client.get("/api/v1/vip/usage", headers=_auth(vip_token)).json()["data"]
        assert usage["quotaUsed"] == 1 and usage["remaining"] == 9
        assert usage["recentCalls"][0]["status"] == "OK"
        assert usage["recentCalls"][0]["model"] == key

    def test_model_out_of_scope_rejected(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        _create_vip(client, token, models=[key])
        gateway = FakeGateway()
        _install_gateway(client, gateway)
        vip_token = _vip_login(client)

        r = client.post("/api/v1/vip/ai/chat", headers=_auth(vip_token), json={
            "model": "qwen-plus", "messages": [{"role": "user", "content": "hi"}],
        })
        assert r.status_code == 403
        assert "授权范围" in r.json()["message"]
        assert gateway.calls == [], "未授权模型不得触发上游调用"

        r2 = client.post("/api/v1/vip/ai/chat", headers=_auth(vip_token), json={
            "model": "../etc/passwd", "messages": [{"role": "user", "content": "hi"}],
        })
        assert r2.status_code == 403

    def test_total_quota_exhausted(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        _create_vip(client, token, models=[key], quotaTotal=1, quotaDaily=10)
        _install_gateway(client, FakeGateway())
        vip_token = _vip_login(client)
        body = {"messages": [{"role": "user", "content": "hi"}]}

        assert client.post("/api/v1/vip/ai/chat", headers=_auth(vip_token), json=body).status_code == 200
        second = client.post("/api/v1/vip/ai/chat", headers=_auth(vip_token), json=body)
        assert second.status_code == 403
        assert "累计" in second.json()["message"]

    def test_daily_quota_exhausted(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        _create_vip(client, token, models=[key], quotaTotal=100, quotaDaily=1)
        _install_gateway(client, FakeGateway())
        vip_token = _vip_login(client)
        body = {"messages": [{"role": "user", "content": "hi"}]}

        assert client.post("/api/v1/vip/ai/chat", headers=_auth(vip_token), json=body).status_code == 200
        second = client.post("/api/v1/vip/ai/chat", headers=_auth(vip_token), json=body)
        assert second.status_code == 403
        assert "今日" in second.json()["message"]

    def test_upstream_failure_refunds_quota(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        _create_vip(client, token, models=[key])
        _install_gateway(client, FakeGateway(error="上游超时"))
        vip_token = _vip_login(client)

        r = client.post("/api/v1/vip/ai/chat", headers=_auth(vip_token),
                        json={"messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 503
        assert "超时" in r.json()["message"]

        listed = client.get("/api/v1/admin/vip-users", headers=_auth(token)).json()["data"]
        assert listed[0]["quotaUsed"] == 0, "上游失败应回退额度"
        usage = client.get("/api/v1/vip/usage", headers=_auth(vip_token)).json()["data"]
        assert usage["recentCalls"][0]["status"] == "ERROR"

    def test_feature_flag_off_blocks_ai(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        _create_vip(client, token, models=[key])
        gateway = FakeGateway()
        _install_gateway(client, gateway)
        vip_token = _vip_login(client)

        assert client.put("/api/v1/admin/feature-flags/ai_app", headers=_auth(token),
                          json={"enabled": False}).status_code == 200
        r = client.post("/api/v1/vip/ai/chat", headers=_auth(vip_token),
                        json={"messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 403
        assert "停用" in r.json()["message"]
        assert gateway.calls == []

    def test_disabled_provider_makes_model_unavailable(self, client: TestClient) -> None:
        token = _admin_token(client)
        provider = _create_provider(client, token)
        model = _create_model(client, token, provider["id"])
        _create_vip(client, token, models=[model["modelKey"]])
        vip_token = _vip_login(client)

        client.patch(f"/api/v1/admin/ai-providers/{provider['id']}", headers=_auth(token),
                     json={"enabled": False})
        r = client.post("/api/v1/vip/ai/chat", headers=_auth(vip_token),
                        json={"messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 403

    def test_disabled_vip_cannot_login(self, client: TestClient) -> None:
        token = _admin_token(client)
        vip = _create_vip(client, token, models=[])
        client.patch(f"/api/v1/admin/vip-users/{vip['id']}", headers=_auth(token),
                     json={"enabled": False})
        r = client.post("/api/v1/vip/auth/login", json={
            "username": "vip01", "password": "Vip@12345678",
        })
        assert r.status_code == 401

    def test_old_token_dies_after_password_change(self, client: TestClient) -> None:
        """改密后旧令牌立即失效，不用等 8 小时自然过期。"""
        token = _admin_token(client)
        vip = _create_vip(client, token, models=[])
        old_token = _vip_login(client)
        assert client.get("/api/v1/vip/auth/me", headers=_auth(old_token)).status_code == 200

        r = client.patch(f"/api/v1/admin/vip-users/{vip['id']}", headers=_auth(token),
                         json={"password": "NewVip@98765"})
        assert r.status_code == 200, r.text[:400]

        assert client.get("/api/v1/vip/auth/me", headers=_auth(old_token)).status_code == 401
        # 新口令能登录
        r = client.post("/api/v1/vip/auth/login", json={
            "username": "vip01", "password": "NewVip@98765",
        })
        assert r.status_code == 200, r.text[:400]

    def test_weak_password_rejected(self, client: TestClient) -> None:
        """纯数字口令不允许 —— 公网可登录的账号不能靠 8 位数字顶着。"""
        token = _admin_token(client)
        body = {
            "username": "vip02", "password": "87654321", "displayName": "弱口令",
            "quotaTotal": 10, "quotaDaily": 5, "note": "", "models": [],
        }
        r = client.post("/api/v1/admin/vip-users", headers=_auth(token), json=body)
        assert r.status_code == 400
        assert "至少两类" in r.text


class TestVipChatStream:
    """流式调用：能实时拿到思考与正文，且记账口径与非流式一致。"""

    def _events(self, text: str) -> List[dict]:
        import json as _json

        out = []
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                try:
                    out.append(_json.loads(line[5:].strip()))
                except ValueError:
                    continue
        return out

    def test_requires_login(self, client: TestClient) -> None:
        r = client.post("/api/v1/vip/ai/chat/stream",
                        json={"messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 401

    def test_stream_emits_reasoning_content_and_done(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        _create_vip(client, token, models=[key])
        _install_gateway(client, FakeGateway())
        vip_token = _vip_login(client)

        r = client.post("/api/v1/vip/ai/chat/stream", headers=_auth(vip_token), json={
            "model": key, "messages": [{"role": "user", "content": "现在能买吗"}],
        })
        assert r.status_code == 200, r.text[:300]
        assert "text/event-stream" in r.headers.get("content-type", "")
        events = self._events(r.text)
        kinds = [e["type"] for e in events]
        assert kinds[0] == "start"
        assert "reasoning" in kinds, "必须把思考过程单独推送，否则前端只能干等"
        assert "content" in kinds
        done = events[-1]
        assert done["type"] == "done"
        assert done["reply"] == "当前偏高。"
        assert done["remaining"] == 9 and done["todayUsed"] == 1

        usage = client.get("/api/v1/vip/usage", headers=_auth(vip_token)).json()["data"]
        assert usage["quotaUsed"] == 1
        assert usage["recentCalls"][0]["status"] == "OK"

    def test_stream_error_refunds_and_emits_event(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        _create_vip(client, token, models=[key])
        _install_gateway(client, FakeGateway(error="厂商限流"))
        vip_token = _vip_login(client)

        r = client.post("/api/v1/vip/ai/chat/stream", headers=_auth(vip_token),
                        json={"messages": [{"role": "user", "content": "hi"}]})
        events = self._events(r.text)
        assert events[-1]["type"] == "error"
        assert "限流" in events[-1]["message"]

        listed = client.get("/api/v1/admin/vip-users", headers=_auth(token)).json()["data"]
        assert listed[0]["quotaUsed"] == 0, "流式失败同样要回退额度"
        usage = client.get("/api/v1/vip/usage", headers=_auth(vip_token)).json()["data"]
        assert usage["recentCalls"][0]["status"] == "ERROR"

    def test_stream_business_error_as_event(self, client: TestClient) -> None:
        """流已开始后才发现没有可用模型：以 error 事件下发而不是断流。"""
        token = _admin_token(client)
        _create_vip(client, token, models=[])
        vip_token = _vip_login(client)
        r = client.post("/api/v1/vip/ai/chat/stream", headers=_auth(vip_token),
                        json={"messages": [{"role": "user", "content": "hi"}]})
        events = self._events(r.text)
        assert events[-1]["type"] == "error"
        assert "尚未" in events[-1]["message"]

    def test_stream_rejects_unauthorized_model(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        _create_vip(client, token, models=[key])
        _install_gateway(client, FakeGateway())
        vip_token = _vip_login(client)
        r = client.post("/api/v1/vip/ai/chat/stream", headers=_auth(vip_token), json={
            "model": "qwen-plus", "messages": [{"role": "user", "content": "hi"}],
        })
        events = self._events(r.text)
        assert events[-1]["type"] == "error"
        assert "授权范围" in events[-1]["message"]


class TestVipChatStream:
    """流式调用：能实时拿到思考与正文，且记账口径与非流式一致。"""

    def _events(self, text: str) -> List[dict]:
        import json as _json

        out = []
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                try:
                    out.append(_json.loads(line[5:].strip()))
                except ValueError:
                    continue
        return out

    def test_requires_login(self, client: TestClient) -> None:
        r = client.post("/api/v1/vip/ai/chat/stream",
                        json={"messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 401

    def test_stream_emits_reasoning_content_and_done(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        _create_vip(client, token, models=[key])
        _install_gateway(client, FakeGateway())
        vip_token = _vip_login(client)

        r = client.post("/api/v1/vip/ai/chat/stream", headers=_auth(vip_token), json={
            "model": key, "messages": [{"role": "user", "content": "现在能买吗"}],
        })
        assert r.status_code == 200, r.text[:300]
        assert "text/event-stream" in r.headers.get("content-type", "")
        events = self._events(r.text)
        kinds = [e["type"] for e in events]
        assert kinds[0] == "start"
        assert "reasoning" in kinds, "必须把思考过程单独推送，否则前端只能干等"
        assert "content" in kinds
        done = events[-1]
        assert done["type"] == "done"
        assert done["reply"] == "当前偏高。"
        assert done["remaining"] == 9 and done["todayUsed"] == 1

        usage = client.get("/api/v1/vip/usage", headers=_auth(vip_token)).json()["data"]
        assert usage["quotaUsed"] == 1
        assert usage["recentCalls"][0]["status"] == "OK"

    def test_stream_error_refunds_and_emits_event(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        _create_vip(client, token, models=[key])
        _install_gateway(client, FakeGateway(error="厂商限流"))
        vip_token = _vip_login(client)

        r = client.post("/api/v1/vip/ai/chat/stream", headers=_auth(vip_token),
                        json={"messages": [{"role": "user", "content": "hi"}]})
        events = self._events(r.text)
        assert events[-1]["type"] == "error"
        assert "限流" in events[-1]["message"]

        listed = client.get("/api/v1/admin/vip-users", headers=_auth(token)).json()["data"]
        assert listed[0]["quotaUsed"] == 0, "流式失败同样要回退额度"
        usage = client.get("/api/v1/vip/usage", headers=_auth(vip_token)).json()["data"]
        assert usage["recentCalls"][0]["status"] == "ERROR"

    def test_stream_business_error_as_event(self, client: TestClient) -> None:
        """流已开始后才发现没有可用模型：以 error 事件下发而不是断流。"""
        token = _admin_token(client)
        _create_vip(client, token, models=[])
        vip_token = _vip_login(client)
        r = client.post("/api/v1/vip/ai/chat/stream", headers=_auth(vip_token),
                        json={"messages": [{"role": "user", "content": "hi"}]})
        events = self._events(r.text)
        assert events[-1]["type"] == "error"
        assert "尚未" in events[-1]["message"]

    def test_stream_rejects_unauthorized_model(self, client: TestClient) -> None:
        token = _admin_token(client)
        key = _setup_model(client, token)
        _create_vip(client, token, models=[key])
        _install_gateway(client, FakeGateway())
        vip_token = _vip_login(client)
        r = client.post("/api/v1/vip/ai/chat/stream", headers=_auth(vip_token), json={
            "model": "qwen-plus", "messages": [{"role": "user", "content": "hi"}],
        })
        events = self._events(r.text)
        assert events[-1]["type"] == "error"
        assert "授权范围" in events[-1]["message"]
