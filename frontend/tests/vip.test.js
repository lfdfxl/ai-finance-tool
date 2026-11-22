/* VIP AI 助手（8848 普通页）：入口存在、只调 VIP 接口、令牌与管理员分开。 */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
const vipJs = readFileSync(new URL("../assets/vip.js", import.meta.url), "utf8");
const adminJs = readFileSync(new URL("../assets/admin.js", import.meta.url), "utf8");
const appCss = readFileSync(new URL("../assets/app.css", import.meta.url), "utf8");

test("普通页提供 AI 助手入口与抽屉 DOM", () => {
  assert.match(html, /id="aiAssistantBtn"/, "顶栏应有 AI 助手入口");
  assert.match(html, /id="aiDrawer"[^>]*hidden/, "抽屉默认隐藏");
  for (const id of ["aiLoginForm", "aiUsername", "aiPassword", "aiPanel", "aiModel", "aiMessages", "aiAskForm", "aiInput", "aiUsage"]) {
    assert.ok(html.includes('id="' + id + '"'), "缺少 #" + id);
  }
  assert.match(html, /\/assets\/vip\.js/, "普通页应加载 vip.js");
});

test("vip.js 只调用 VIP 自助接口，不含任何管理接口", () => {
  assert.match(vipJs, /\/vip\/auth\/login/);
  assert.match(vipJs, /\/vip\/auth\/me/);
  assert.match(vipJs, /\/vip\/ai\/chat/);
  assert.ok(!vipJs.includes("/admin/"), "普通页脚本不得出现管理接口");
  assert.ok(!/["']\/auth\/login["']/.test(vipJs), "不得走管理员登录接口");
});

test("VIP 令牌与管理员令牌分开存放，且必须自启动", () => {
  assert.match(vipJs, /affin\.vipToken/);
  assert.ok(!vipJs.includes("affin.adminToken"), "两套令牌不能共用同一个 key");
  assert.match(adminJs, /affin\.adminToken/);
  assert.match(vipJs, /DOMContentLoaded["']?\s*,\s*initVipAssistant/, "DOM 就绪后绑定");
  assert.match(vipJs, /else\s*\{?\s*initVipAssistant\(\)/, "DOM 已就绪时直接调用");
});

test("未配置模型服务时前端明确提示且禁用发送", () => {
  assert.match(vipJs, /configured/);
  assert.match(vipJs, /submitBtn|aiSend/, "应有发送按钮开关逻辑");
  assert.match(vipJs, /不会消耗次数/, "提示文案要说明不扣次数");
});

test("抽屉样式存在且用 !hidden 覆盖 display:flex", () => {
  assert.match(appCss, /\.ai-drawer\s*\{/);
  assert.match(appCss, /\.ai-drawer\[hidden\]\s*\{\s*display:\s*none\s*!important/);
  assert.match(appCss, /\.ai-msg--user/);
  assert.match(appCss, /\.ai-msg--assistant/);
});

test("app.css 版本号随样式变更递增（避免浏览器用旧缓存）", () => {
  const m = html.match(/app\.css\?v=(\d+)([a-z])/);
  assert.ok(m, "应带版本号");
  assert.ok(Number(m[1]) >= 20261122, "版本号不应回退");
});

test("VIP 提问会附带当前页面上下文（system 消息）", () => {
  assert.match(vipJs, /__affinContext/, "应读取页面暴露的上下文快照");
  assert.match(vipJs, /role: "system"/, "上下文应以 system 消息发送");
  assert.match(vipJs, /buildSystemMessage/);
  assert.match(vipJs, /不要编造数值|不要给投资建议/);
  assert.match(html, /id="aiUseContext"/, "应提供附带页面数据的开关");
  assert.match(html, /id="aiContextSize"/, "应显示附带的数据量");
  assert.match(vipJs, /affin\.aiUseContext/, "开关状态应记忆");
});

test("app.js 暴露页面上下文快照供 AI 使用", () => {
  const appJs = readFileSync(new URL("../assets/app.js", import.meta.url), "utf8");
  assert.match(appJs, /window\.__affinContext\s*=\s*buildAiContext/);
  assert.match(appJs, /【当前页面】/);
  assert.match(appJs, /【图表摘要】/);
  assert.match(appJs, /【当前页面表格（已截断）】/);
  assert.match(appJs, /4000/, "上下文应有长度上限");
  assert.match(appJs, /tableDigest/, "应只采集可见表格");
});
