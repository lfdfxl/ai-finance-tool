/* 模型配置面板：内置厂商、自定义/本地接入、密钥不回显、测试连接与拉取模型。 */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const html = readFileSync(new URL("../admin.html", import.meta.url), "utf8");
const js = readFileSync(new URL("../assets/admin.js", import.meta.url), "utf8");
const css = readFileSync(new URL("../assets/admin.css", import.meta.url), "utf8");

test("模型配置面板：厂商选择、BaseURL、Key、超时、本地部署、测试连接齐全", () => {
  for (const id of [
    "adminTabAi", "aiProviderForm", "aiVendorSelect", "aiName", "aiBaseUrl", "aiApiKey",
    "aiTimeout", "aiIsLocal", "aiTestBtn", "aiSaveBtn", "aiProviderTable",
    "aiModelSection", "aiFetchModels", "aiModelAddBtn", "aiModelTable",
    "aiModelUpstream", "aiModelContext", "aiModelReasoning", "aiModelTemp", "aiModelMaxTokens"
  ]) {
    assert.ok(html.includes('id="' + id + '"'), "缺少 #" + id);
  }
});

test("前端只调管理侧 AI 接口，且不存明文密钥", () => {
  for (const path of [
    "/admin/ai-vendors", "/admin/ai-providers", "/admin/ai-models",
    "/admin/ai-providers/test", "/remote-models", "/ai-models/batch"
  ]) {
    assert.ok(js.includes(path), "缺少接口调用 " + path);
  }
  // 密钥输入框必须是密码类型，且不写入 localStorage/sessionStorage
  assert.match(html, /id="aiApiKey" type="password"/);
  assert.ok(!/localStorage[\s\S]{0,80}aiApiKey/.test(js), "密钥不得持久化到浏览器");
  assert.ok(!/sessionStorage[\s\S]{0,80}aiApiKey/.test(js), "密钥不得写入会话存储");
});

test("上下文长度默认 128k，思考强度四档", () => {
  assert.match(html, /id="aiModelContext"[^>]*value="131072"/);
  for (const level of ["off", "low", "medium", "high"]) {
    assert.ok(html.includes('value="' + level + '"'), "缺少思考强度档位 " + level);
  }
});

test("本地部署允许免密钥（勾选提示与文案）", () => {
  assert.match(js, /本地免密钥/);
  assert.match(js, /isLocal/);
});

test("模型参数在表格内即时保存（change 触发 PATCH）", () => {
  assert.match(js, /data-am-ctx/);
  assert.match(js, /data-am-reason/);
  assert.match(js, /data-am-max/);
  assert.match(js, /method: "PATCH"/);
});

test("拉取模型支持批量导入并把已存在项置灰", () => {
  assert.match(js, /data-remote/);
  assert.match(js, /已存在/);
  assert.match(js, /aiImportBatch/);
});

test("模型配置样式存在", () => {
  assert.match(css, /\.admin-field--wide/);
  assert.match(css, /\.admin-test-result\.is-ok/);
  assert.match(css, /\.admin-remote-list/);
});

test("配置页提供测试对话窗（管理员确认真实可用）", () => {
  for (const id of ["aiChatLog", "aiChatModel", "aiChatText", "aiChatSend", "aiChatMeta"]) {
    assert.ok(html.includes('id="' + id + '"'), "缺少 #" + id);
  }
  assert.match(js, /\/admin\/ai-test-chat/);
  assert.match(js, /appendChatBubble/, "应把提问与回复渲染成对话");
  assert.match(js, /不扣 VIP 配额/, "需说明测试不消耗配额");
  assert.match(css, /\.admin-chat-msg--user/);
  assert.match(css, /\.admin-chat-msg--error/);
});
