import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const adminHtml = readFileSync(join(root, "admin.html"), "utf8");
const adminJs = readFileSync(join(root, "assets/admin.js"), "utf8");

test("管理页有三个首屏视图：初始化 / 初始化完成 / 登录", () => {
  for (const id of ["setupView", "setupDoneView", "loginView"]) {
    assert.ok(adminHtml.includes(`id="${id}"`), `缺少 #${id}`);
  }
  assert.ok(adminHtml.includes('id="setupForm"'));
  assert.ok(adminHtml.includes('id="setupUser"'));
  assert.ok(adminHtml.includes('id="setupPassword"'));
  assert.ok(adminHtml.includes('id="setupConfirm"'));
  assert.ok(adminHtml.includes('id="setupEnter"'));
});

test("启动时先查初始化状态，再决定引导页还是登录页", () => {
  const init = adminJs.slice(adminJs.indexOf("export function initAdmin"));
  assert.ok(init.indexOf("/setup/status") >= 0, "必须先请求 setup/status");
  assert.ok(init.indexOf("showSetup()") >= 0);
  assert.ok(init.indexOf("showLogin()") >= 0);
});

test("初始化请求走 skipAuth，不依赖已有令牌", () => {
  const block = adminJs.slice(adminJs.indexOf('request("/setup/admin"'), adminJs.indexOf("}).then(function (data)"));
  assert.ok(block.includes("skipAuth: true"));
  assert.ok(block.includes("confirmPassword"));
});

test("创建后先显示保存提醒，再进入后台", () => {
  assert.ok(adminJs.includes("function showSetupDone("));
  const done = adminJs.slice(adminJs.indexOf("function showSetupDone("), adminJs.indexOf("function submitSetup("));
  assert.ok(done.includes("setupDoneView"));
  const enter = adminJs.slice(adminJs.indexOf('el("setupEnter")'), adminJs.indexOf("// ----", adminJs.indexOf('el("setupEnter")')));
  assert.ok(enter.includes("showAdmin()"));
});

test("前端做与后端一致的密码基本校验", () => {
  const block = adminJs.slice(adminJs.indexOf("function submitSetup"), adminJs.indexOf("function submitLogin"));
  assert.ok(block.includes("密码至少 8 位"));
  assert.ok(block.includes("两次输入的密码不一致"));
  assert.ok(block.includes("3-32 位"));
});

test("初始化页明确提示密码只存哈希、不会再次显示", () => {
  assert.ok(/只保存[^<]*哈希|只保存密码哈希/.test(adminHtml));
  assert.ok(adminHtml.includes("无法找回明文"));
});
