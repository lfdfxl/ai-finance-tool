/* AI 分析分支：管理员登录与设置入口的页面接线测试（只读文件，不加载浏览器模块）。 */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
const appJs = readFileSync(new URL("../assets/app.js", import.meta.url), "utf8");
const adminJs = readFileSync(new URL("../assets/admin.js", import.meta.url), "utf8");

test("普通用户看不到设置：设置按钮默认 hidden，登录入口独立存在", () => {
  const settings = html.match(/<button id="settingsBtn"[^>]*>/);
  assert.ok(settings, "缺少 #settingsBtn");
  assert.match(settings[0], /hidden/, "设置按钮必须默认隐藏，管理员登录后才显示");
  assert.ok(html.includes('id="adminLoginBtn"'), "缺少管理员登录入口");
  assert.ok(!/id="settingsBtn"[^>]*>\s*<span[^>]*>⚙<\/span>\s*设置[\s\S]{0,40}?hidden/.test(html));
  const oldPlaceholder = /settingsBtn[^\n]*暂未开放/;
  assert.ok(!oldPlaceholder.test(appJs), "旧的「设置暂未开放」占位逻辑必须移除");
});

test("管理员登录弹窗与三个设置面板节点齐备", () => {
  for (const id of [
    "adminLoginModal", "adminLoginForm", "adminUser", "adminPassword", "adminLoginError",
    "adminPanel", "adminPanelClose", "adminLogout", "adminTabUsers", "adminTabModules",
    "adminTabFeatures", "adminUserAdd", "adminUserForm", "adminModuleRole",
    "adminModuleSave", "adminFeatureTable", "adminPanelError"
  ]) {
    assert.ok(html.includes('id="' + id + '"'), "缺少 #" + id);
  }
  for (const tab of ["users", "modules", "features"]) {
    assert.ok(html.includes('data-admin-tab="' + tab + '"'), "缺少设置页签 " + tab);
  }
  assert.match(html, /id="adminLoginModal"[^>]*hidden/);
  assert.match(html, /id="adminPanel"[^>]*hidden/);
});

test("app.js 已接入管理员模块，且普通用户权限由后端下发的配置决定", () => {
  assert.match(appJs, /import \{ initAdmin \} from "\.\/admin\.js"/);
  assert.match(appJs, /initAdmin\(\)/);
  assert.match(adminJs, /\/access\/effective/, "应从后端读取当前生效的模块权限与功能开关");
  assert.match(adminJs, /Bearer /, "管理员接口必须携带令牌");
  assert.match(adminJs, /sessionStorage/, "令牌只放会话存储，关闭标签页即失效");
  assert.match(adminJs, /data-fund-pane/, "模块权限应同时隐藏基金子视图面板");
});
