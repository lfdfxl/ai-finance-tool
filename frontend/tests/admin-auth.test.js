import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const adminJs = readFileSync(join(root, "assets/admin.js"), "utf8");
const adminHtml = readFileSync(join(root, "admin.html"), "utf8");

/** 取两个标记之间的片段，便于对某一段逻辑做断言。 */
function slice(from, to) {
  const start = adminJs.indexOf(from);
  assert.ok(start >= 0, "找不到片段起点：" + from);
  const end = adminJs.indexOf(to, start + from.length);
  assert.ok(end > start, "找不到片段终点：" + to);
  return adminJs.slice(start, end);
}

test("登录接口走 skipAuth，密码错不会被当成会话过期", () => {
  const block = slice('request("/auth/login"', "}).then(function (data)");
  assert.ok(block.includes("skipAuth: true"), "登录请求必须带 skipAuth");
});

test("启动校验令牌走 silent，失败不提示", () => {
  const block = slice('request("/auth/me"', ".catch(function ()");
  assert.ok(block.includes("silent: true"), "启动校验必须静默");
  assert.ok(adminJs.includes(".catch(function () { showLogin(); })"));
});

test("401 分三种处理：登录 / 静默 / 会话失效", () => {
  const block = slice("if (r.status === 401)", "if (!body)");
  assert.ok(block.includes("if (skipAuth)"));
  assert.ok(block.includes("if (silent)"));
  assert.ok(block.includes("clearAuth()"));
  assert.ok(block.includes("登录状态已失效"));
});

test("不再出现「登录已过期，请重新登录」这种误导文案", () => {
  assert.ok(!adminJs.includes("登录已过期，请重新登录"));
  assert.ok(adminJs.includes("账号或密码错误"));
});

test("退出登录清空令牌与用户", () => {
  const block = slice("function clearAuth()", "function showLogin()");
  assert.ok(block.includes("sessionStorage.removeItem(TOKEN_KEY)"));
  const logout = slice("function logout()", "// ------------------------------------------------------------------ 面板");
  assert.ok(logout.includes("clearAuth();"));
});

test("admin.js 带版本参数，避免浏览器用旧缓存继续报错", () => {
  assert.ok(/src="\/assets\/admin\.js\?v=\d{8}[a-z]?"/.test(adminHtml));
});
